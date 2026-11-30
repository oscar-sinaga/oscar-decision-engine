"""Decision runtime service.

Orchestrates one production decision:
payload → active strategy plan → engine execution → decision + immutable
trace + manual-review case + business audit event, all persisted in one
transaction. If any mandatory persistence (including the audit event) fails,
the whole decision fails — no silent unaudited decisions (docs/18 §12).
"""

import hmac
import json
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine.executor import ENGINE_VERSION, ExecutablePlan, ExecutionResult, run_strategy
from app.engine.features import build_base_features
from app.modules.audit.service import record_audit_event
from app.modules.auth.models import User
from app.modules.decisions.models import Application, Decision, DecisionTrace
from app.modules.decisions.schemas import (
    DecisionReplayResponse,
    DecisionRequest,
    DecisionResponse,
    ReasonCodeItem,
    TraceResponse,
    TraceStrategyRef,
)
from app.modules.manual_review.models import ManualReviewCase
from app.modules.manual_review.service import sla_due_at
from app.modules.reason_codes.models import ReasonCode
from app.modules.strategies.models import StrategyVersion
from app.modules.strategies.plan_builder import (
    build_plan,
    plan_fingerprint,
    resolve_active_strategy_version,
)
from app.shared.config import get_settings
from app.shared.domain.enums import (
    ApplicationStatus,
    CasePriority,
    CaseStatus,
    DecisionType,
    ExecutionMode,
)
from app.shared.domain.errors import ConflictError, ValidationFailedError
from app.shared.logging import get_correlation_id, get_logger, get_request_id
from app.shared.utils.ids import display_id
from app.shared.utils.masking import redact, sanitize_snapshot

logger = get_logger("oscar.decisions")

REVIEW_DECISIONS = {DecisionType.MANUAL_REVIEW, DecisionType.FRAUD_INVESTIGATION}


def _request_fingerprint(payload: dict[str, Any], actor_id: Any) -> str:
    """Fingerprint full canonical request and caller, before masking any inputs."""
    canonical = json.dumps(
        {"actor_id": str(actor_id), "request": payload},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return sha256(canonical).hexdigest()


def _replay_input_digest(plan: ExecutablePlan, payload: dict[str, Any]) -> str:
    inputs = build_base_features(payload, payload_paths=plan.payload_feature_types)
    data = json.dumps(inputs, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    # Domain separation prevents reuse as an auth token. No raw identifiers are retained here.
    key = hmac.digest(get_settings().jwt_secret.encode(), b"oscar.replay.input.v1", "sha256")
    return hmac.new(key, data.encode("utf-8"), sha256).hexdigest()


def _check_idempotency_match(existing: Decision, fingerprint: str) -> None:
    if existing.request_fingerprint != fingerprint:
        # Old records have no fingerprint and must not be blindly replayed.
        raise ConflictError(
            "Idempotency-Key was already used for a different request or client; "
            "submit a new unique key"
        )


async def execute_decision(
    session: AsyncSession,
    request: DecisionRequest,
    *,
    actor: User,
    idempotency_key: str | None = None,
) -> DecisionResponse:
    payload = request.to_payload()
    fingerprint = _request_fingerprint(payload, actor.id) if idempotency_key else None
    if idempotency_key:
        existing = await session.scalar(
            select(Decision).where(Decision.idempotency_key == idempotency_key)
        )
        if existing is not None:
            assert fingerprint is not None
            _check_idempotency_match(existing, fingerprint)
            logger.info(
                "decision.idempotent_replay",
                extra={"decision_id": existing.decision_id, "idempotency_key_present": True},
            )
            return await build_decision_response(session, existing)
    strategy_version = await resolve_active_strategy_version(
        session, request.product_type.value, request.segment
    )
    plan = await build_plan(session, strategy_version)
    result = run_strategy(plan, payload)

    snapshot = sanitize_snapshot(payload)

    application = Application(
        application_id=request.application_id,
        product_type=request.product_type,
        channel=request.channel,
        applicant_id=str(request.applicant.get("customer_id") or "") or None,
        status=ApplicationStatus.RECEIVED,
        payload_snapshot=snapshot,
    )
    session.add(application)
    # Assign python-side UUID defaults before other rows reference them.
    await session.flush()

    if result.validation_failures:
        application.status = ApplicationStatus.ERROR
        record_audit_event(
            session,
            event_type="DECISION_VALIDATION_FAILED",
            entity_type="APPLICATION",
            entity_id=request.application_id,
            action="EXECUTE_DECISION",
            actor=actor,
            metadata={
                "strategy_version": f"{plan.strategy_code}_V{plan.strategy_version}",
                "missing_fields": [f.field for f in result.validation_failures],
            },
        )
        await session.commit()
        raise ValidationFailedError(
            "Application payload is missing required decision inputs",
            details=[f.model_dump() for f in result.validation_failures],
        )

    decision = _build_decision_row(request, application, strategy_version.id, result)
    decision.idempotency_key = idempotency_key
    decision.request_fingerprint = fingerprint
    session.add(decision)
    try:
        await session.flush()
    except IntegrityError:
        # Idempotency race: another request with the same key persisted first.
        await session.rollback()
        if idempotency_key:
            existing = await session.scalar(
                select(Decision).where(Decision.idempotency_key == idempotency_key)
            )
            if existing is not None:
                assert fingerprint is not None
                _check_idempotency_match(existing, fingerprint)
                return await build_decision_response(session, existing)
        raise

    replay_digest = _replay_input_digest(plan, payload)
    trace = _build_trace_row(
        decision,
        snapshot,
        result,
        evidence={
            "engine_version": ENGINE_VERSION,
            "policy_fingerprint": plan_fingerprint(plan),
            "as_of": result.as_of,
            "input_digest": replay_digest,
            "can_replay_snapshot": hmac.compare_digest(
                replay_digest, _replay_input_digest(plan, snapshot)
            ),
        },
    )
    session.add(trace)

    case: ManualReviewCase | None = None
    if result.final_decision in REVIEW_DECISIONS:
        priority = (
            CasePriority.HIGH
            if result.final_decision is DecisionType.FRAUD_INVESTIGATION
            else CasePriority.MEDIUM
        )
        case = ManualReviewCase(
            case_id=display_id("CASE"),
            application_pk=application.id,
            decision_pk=decision.id,
            system_decision=result.final_decision,
            status=CaseStatus.NEW,
            priority=priority,
            sla_due_at=sla_due_at(priority, datetime.now(UTC)),
        )
        session.add(case)
        application.status = ApplicationStatus.PENDING_REVIEW
    else:
        application.status = ApplicationStatus.DECIDED

    record_audit_event(
        session,
        event_type="DECISION_EXECUTED",
        entity_type="DECISION",
        entity_id=decision.decision_id,
        entity_version=f"{plan.strategy_code}_V{plan.strategy_version}",
        action="EXECUTE_DECISION",
        actor=actor,
        after_value={
            "decision": result.final_decision.value,
            "reason_codes": result.reason_codes,
            "risk_grade": result.risk_grade,
        },
        metadata={
            "application_id": request.application_id,
            "product_type": request.product_type.value,
            "channel": request.channel,
            "trace_id": trace.trace_id,
            "manual_review_case_id": case.case_id if case else None,
        },
    )
    if case is not None:
        record_audit_event(
            session,
            event_type="MANUAL_REVIEW_CASE_CREATED",
            entity_type="MANUAL_REVIEW_CASE",
            entity_id=case.case_id,
            action="CREATE_CASE",
            actor=actor,
            after_value={
                "system_decision": result.final_decision.value,
                "priority": case.priority.value,
                "status": case.status.value,
            },
            metadata={"decision_id": decision.decision_id},
        )

    await session.commit()

    logger.info(
        "decision.executed",
        extra={
            "decision_id": decision.decision_id,
            "application_id": request.application_id,
            "decision": result.final_decision.value,
            "strategy_version": f"{plan.strategy_code}_V{plan.strategy_version}",
            "duration_ms": result.latency_ms,
        },
    )
    return await build_decision_response(session, decision, case_id=case.case_id if case else None)


def _build_decision_row(
    request: DecisionRequest,
    application: Application,
    strategy_version_id: Any,
    result: ExecutionResult,
) -> Decision:
    return Decision(
        decision_id=display_id("DEC"),
        application_pk=application.id,
        external_application_id=request.application_id,
        decision=result.final_decision,
        risk_grade=result.risk_grade,
        score=Decimal(str(result.score)) if result.score is not None else None,
        approved_limit=(
            Decimal(str(result.approved_limit)) if result.approved_limit is not None else None
        ),
        approved_tenor_months=result.approved_tenor_months,
        pricing_rate=(
            Decimal(str(result.pricing_rate)) if result.pricing_rate is not None else None
        ),
        reason_codes_json=[{"code": code} for code in result.reason_codes],
        strategy_version_id=strategy_version_id,
        execution_mode=ExecutionMode.PRODUCTION,
    )


def _decision_output(result: ExecutionResult) -> dict[str, Any]:
    return {
        "decision": result.final_decision.value,
        "reason_codes": result.reason_codes,
        "risk_grade": result.risk_grade,
        "score": result.score,
        "approved_limit": result.approved_limit,
        "approved_tenor_months": result.approved_tenor_months,
        "pricing_rate": result.pricing_rate,
    }


def _build_trace_row(
    decision: Decision,
    snapshot: dict[str, Any],
    result: ExecutionResult,
    *,
    evidence: dict[str, Any],
) -> DecisionTrace:
    return DecisionTrace(
        trace_id=display_id("TRC"),
        decision_pk=decision.id,
        execution_mode=ExecutionMode.PRODUCTION,
        input_snapshot=snapshot,
        feature_values=sanitize_snapshot(result.feature_values),
        step_results=redact(result.step_results),
        score_results=redact(result.score_result),
        final_output=_decision_output(result),
        errors=redact(result.errors),
        replay_evidence=evidence,
        latency_ms=result.latency_ms,
        request_id=get_request_id(),
        correlation_id=get_correlation_id(),
    )


async def resolve_reason_messages(session: AsyncSession, codes: list[str]) -> list[ReasonCodeItem]:
    if not codes:
        return []
    rows = await session.scalars(select(ReasonCode).where(ReasonCode.code.in_(codes)))
    messages = {row.code: row.internal_message for row in rows}
    return [ReasonCodeItem(code=code, message=messages.get(code, code)) for code in codes]


async def build_decision_response(
    session: AsyncSession, decision: Decision, *, case_id: str | None = None
) -> DecisionResponse:
    from app.modules.strategies.models import Strategy

    trace = await session.scalar(
        select(DecisionTrace).where(DecisionTrace.decision_pk == decision.id)
    )
    strategy_version = await session.get(StrategyVersion, decision.strategy_version_id)
    strategy = (
        await session.get(Strategy, strategy_version.strategy_id) if strategy_version else None
    )
    if case_id is None:
        case = await session.scalar(
            select(ManualReviewCase).where(ManualReviewCase.decision_pk == decision.id)
        )
        case_id = case.case_id if case else None

    codes = [item["code"] for item in decision.reason_codes_json]
    return DecisionResponse(
        decision_id=decision.decision_id,
        application_id=decision.external_application_id,
        decision=decision.decision,
        risk_grade=decision.risk_grade,
        score=float(decision.score) if decision.score is not None else None,
        approved_limit=(
            float(decision.approved_limit) if decision.approved_limit is not None else None
        ),
        approved_tenor_months=decision.approved_tenor_months,
        pricing_rate=float(decision.pricing_rate) if decision.pricing_rate is not None else None,
        reason_codes=await resolve_reason_messages(session, codes),
        strategy_version=(
            f"{strategy.strategy_code}_V{strategy_version.version}"
            if strategy and strategy_version
            else str(decision.strategy_version_id)
        ),
        trace_id=trace.trace_id if trace else "",
        manual_review_case_id=case_id,
        execution_mode=decision.execution_mode,
        execution_time_ms=trace.latency_ms if trace else 0,
        correlation_id=get_correlation_id(),
        created_at=decision.created_at.isoformat() if decision.created_at else None,
    )


async def build_trace_response(session: AsyncSession, decision: Decision) -> TraceResponse | None:
    from app.modules.strategies.models import Strategy

    trace = await session.scalar(
        select(DecisionTrace).where(DecisionTrace.decision_pk == decision.id)
    )
    if trace is None:
        return None
    strategy_version = await session.get(StrategyVersion, decision.strategy_version_id)
    strategy = (
        await session.get(Strategy, strategy_version.strategy_id) if strategy_version else None
    )
    evidence = trace.replay_evidence or {}
    return TraceResponse(
        trace_id=trace.trace_id,
        decision_id=decision.decision_id,
        application_id=decision.external_application_id,
        execution_mode=trace.execution_mode,
        strategy=TraceStrategyRef(
            strategy_id=str(strategy.id) if strategy else None,
            version_id=str(strategy_version.id) if strategy_version else None,
            strategy_code=strategy.strategy_code if strategy else "UNKNOWN",
            version=strategy_version.version if strategy_version else 0,
            execution="GRAPH",
        ),
        input_snapshot=sanitize_snapshot(trace.input_snapshot),
        feature_values=sanitize_snapshot(trace.feature_values),
        outputs=sanitize_snapshot(
            {
                key: value
                for key, value in trace.feature_values.items()
                if key.startswith("outputs.")
            }
        ),
        steps=redact(trace.step_results),
        score_result=redact(trace.score_results),
        final_decision=redact(trace.final_output),
        errors=redact(trace.errors),
        metadata={
            "latency_ms": trace.latency_ms,
            "request_id": trace.request_id,
            "correlation_id": trace.correlation_id,
            "engine_version": evidence.get("engine_version"),
            "policy_fingerprint": evidence.get("policy_fingerprint"),
            "as_of": evidence.get("as_of"),
            "replay_available": evidence.get("engine_version") == ENGINE_VERSION,
            "replay_requires_original_payload": (
                bool(evidence) and not evidence.get("can_replay_snapshot", False)
            ),
        },
        created_at=trace.created_at.isoformat() if trace.created_at else "",
    )


async def replay_decision(
    session: AsyncSession, decision: Decision, request: DecisionRequest | None, actor: User
) -> DecisionReplayResponse:
    trace = await session.scalar(
        select(DecisionTrace).where(DecisionTrace.decision_pk == decision.id)
    )
    evidence = trace.replay_evidence if trace else None
    if trace is None or not evidence or evidence.get("engine_version") != ENGINE_VERSION:
        raise ConflictError("This decision does not have reproducible evidence for this executor")
    strategy_version = await session.get(StrategyVersion, decision.strategy_version_id)
    if strategy_version is None or strategy_version.policy_snapshot is None:
        raise ConflictError("The frozen policy for this historical decision is unavailable")
    plan = await build_plan(session, strategy_version)
    fingerprint = plan_fingerprint(plan)
    if fingerprint != evidence.get("policy_fingerprint"):
        raise ConflictError("The frozen policy does not match the recorded fingerprint")
    payload = request.to_payload() if request else trace.input_snapshot
    if not hmac.compare_digest(_replay_input_digest(plan, payload), evidence["input_digest"]):
        raise ValidationFailedError(
            "Replay requires the matching original decision inputs and signing key",
            details=[{"field": "payload", "issue": "replay input digest mismatch"}],
        )
    as_of = datetime.fromisoformat(evidence["as_of"])
    result = run_strategy(plan, payload, as_of=as_of)
    actual = _decision_output(result)
    matches = actual == trace.final_output
    record_audit_event(
        session,
        event_type="DECISION_REPLAYED",
        entity_type="DECISION_TRACE",
        entity_id=trace.trace_id,
        action="REPLAY_DECISION",
        actor=actor,
        metadata={
            "decision_id": decision.decision_id,
            "matches": matches,
            "policy_fingerprint": fingerprint,
        },
    )
    await session.commit()
    return DecisionReplayResponse(
        decision_id=decision.decision_id,
        policy_fingerprint=fingerprint,
        engine_version=ENGINE_VERSION,
        as_of=as_of,
        matches=matches,
        original=redact(trace.final_output),
        replayed=redact(actual),
    )
