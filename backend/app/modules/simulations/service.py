"""Side-effect-free simulation service (docs/12).

Simulation runs the same engine as production but persists **only**
simulation records: no application, decision, decision-trace, or
manual-review rows are created, and no production configuration is touched.
"""

import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import zip_longest
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.engine.executor import ENGINE_VERSION, ExecutablePlan, ExecutionResult, run_strategy
from app.modules.audit.service import record_audit_event
from app.modules.auth.models import User
from app.modules.decisions.schemas import DecisionRequest
from app.modules.simulations.models import Simulation, SimulationResult
from app.modules.simulations.schemas import (
    BaselineReference,
    BatchSimulationRequest,
    BatchSimulationResponse,
    ChangedCase,
    ComparisonCoverage,
    DecisionShift,
    ExpectedOutcome,
    RuleCoverage,
    SegmentImpact,
    SimulationDifference,
    SimulationEvidence,
    SimulationOutcome,
    SingleSimulationRequest,
    SingleSimulationResponse,
    StrategyAggregate,
)
from app.modules.strategies.models import StrategyVersion
from app.modules.strategies.plan_builder import (
    build_plan,
    get_strategy_version,
    plan_fingerprint,
    resolve_active_strategy_version,
)
from app.shared.domain.enums import (
    DecisionType,
    ExecutionMode,
    SimulationStatus,
    SimulationType,
)
from app.shared.domain.errors import ConfigurationError, NotFoundError
from app.shared.logging import get_correlation_id, get_logger, get_request_id
from app.shared.utils.ids import display_id
from app.shared.utils.masking import redact, sanitize_snapshot

logger = get_logger("oscar.simulations")

_APPROVE_DECISIONS = {DecisionType.APPROVE.value, DecisionType.APPROVE_WITH_CONDITION.value}
_REVIEW_DECISIONS = {DecisionType.MANUAL_REVIEW.value, DecisionType.FRAUD_INVESTIGATION.value}

_COMPARED_FIELDS = (
    "decision",
    "risk_grade",
    "score",
    "approved_limit",
    "approved_tenor_months",
    "pricing_rate",
    "reason_codes",
    "validation_failures",
)


@dataclass
class _EvidenceCheck:
    issues: set[str] = field(default_factory=set)
    expectations_checked: int = 0
    expectations_passed: int = 0
    valid_case_count: int = 0

    def record(
        self,
        plan: ExecutablePlan,
        item: DecisionRequest,
        outcome: SimulationOutcome,
        expected: ExpectedOutcome | None,
        *,
        runtime_errors: bool,
    ) -> list[str]:
        issues: list[str] = []
        if (item.product_type.value, item.segment) != (plan.product_type, plan.segment):
            issues.append("TARGET_CONTEXT_MISMATCH")
        provided = expected.model_dump(mode="json", exclude_unset=True) if expected else {}
        actual = outcome.model_dump()
        if not provided:
            issues.append("EXPECTED_OUTCOME_REQUIRED")
        else:
            self.expectations_checked += 1
            if all(actual[key] == value for key, value in provided.items()):
                self.expectations_passed += 1
            else:
                issues.append("EXPECTATION_MISMATCH")
        if outcome.decision == DecisionType.ERROR.value:
            if expected is None or expected.decision is not DecisionType.ERROR:
                issues.append("UNEXPECTED_ERROR")
        elif runtime_errors and outcome.decision not in _REVIEW_DECISIONS:
            issues.append("UNEXPECTED_RUNTIME_ERROR")
        elif not issues and not runtime_errors:
            self.valid_case_count += 1
        self.issues.update(issues)
        return issues

    def summary(self) -> SimulationEvidence:
        issues = self.issues.copy()
        if not self.valid_case_count:
            issues.add("SUCCESSFUL_CASE_REQUIRED")
        return SimulationEvidence(
            eligible=not issues,
            issues=sorted(issues),
            expectations_checked=self.expectations_checked,
            expectations_passed=self.expectations_passed,
        )


def _outcome(plan: ExecutablePlan, result: ExecutionResult) -> SimulationOutcome:
    return SimulationOutcome(
        strategy_version=f"{plan.strategy_code}_V{plan.strategy_version}",
        decision=result.final_decision.value,
        risk_grade=result.risk_grade,
        score=result.score,
        approved_limit=result.approved_limit,
        approved_tenor_months=result.approved_tenor_months,
        pricing_rate=result.pricing_rate,
        reason_codes=result.reason_codes,
        validation_failures=[f.model_dump() for f in result.validation_failures],
    )


def _simulation_trace(
    plan: ExecutablePlan, result: ExecutionResult, payload: dict[str, Any]
) -> dict[str, Any]:
    return {
        "execution_mode": ExecutionMode.SIMULATION.value,
        "strategy": {
            "strategy_code": plan.strategy_code,
            "version": plan.strategy_version,
            "version_id": plan.strategy_version_id,
            "execution": "GRAPH",
            "plan_fingerprint": plan_fingerprint(plan),
        },
        "input_snapshot": sanitize_snapshot(payload),
        "feature_values": sanitize_snapshot(result.feature_values),
        "outputs": sanitize_snapshot(
            {
                key: value
                for key, value in result.feature_values.items()
                if key.startswith("outputs.")
            }
        ),
        "steps": redact(result.step_results),
        "score_result": redact(result.score_result),
        "final_decision": {
            "decision": result.final_decision.value,
            "reason_codes": result.reason_codes,
        },
        "errors": redact(result.errors),
        "metadata": {
            "latency_ms": result.latency_ms,
            "request_id": get_request_id(),
            "correlation_id": get_correlation_id(),
            "executed_at": result.executed_at,
            "as_of": result.as_of,
            "engine_version": ENGINE_VERSION,
        },
    }


def _differences(active: SimulationOutcome, draft: SimulationOutcome) -> list[SimulationDifference]:
    diffs: list[SimulationDifference] = []
    for field_name in _COMPARED_FIELDS:
        active_value = getattr(active, field_name)
        draft_value = getattr(draft, field_name)
        if active_value != draft_value:
            diffs.append(
                SimulationDifference(field=field_name, active=active_value, draft=draft_value)
            )
    return diffs


async def _version_by_id(session: AsyncSession, strategy_version_id: str) -> StrategyVersion:
    try:
        version_uuid = uuid.UUID(strategy_version_id)
    except ValueError as exc:
        raise NotFoundError(f"Strategy version '{strategy_version_id}' not found") from exc
    version = await get_strategy_version(session, version_uuid)
    if version is None:
        raise NotFoundError(f"Strategy version '{strategy_version_id}' not found")
    return version


async def _resolve_target_version(
    session: AsyncSession, request: SingleSimulationRequest
) -> StrategyVersion:
    if request.strategy_version_id is not None:
        return await _version_by_id(session, request.strategy_version_id)
    return await resolve_active_strategy_version(
        session,
        request.application_payload.product_type.value,
        request.application_payload.segment,
    )


async def _active_version_or_none(
    session: AsyncSession, product_type: str, segment: str
) -> StrategyVersion | None:
    try:
        return await resolve_active_strategy_version(session, product_type, segment)
    except ConfigurationError:
        return None


async def run_single_simulation(
    session: AsyncSession, request: SingleSimulationRequest, actor: User
) -> SingleSimulationResponse:
    payload = request.application_payload.to_payload()

    target_version = await _resolve_target_version(session, request)
    target_plan = await build_plan(session, target_version)
    as_of = (request.as_of or datetime.now(UTC)).astimezone(UTC)
    target_result = run_strategy(target_plan, payload, as_of=as_of)
    draft_outcome = _outcome(target_plan, target_result)
    draft_trace = _simulation_trace(target_plan, target_result, payload)
    check = _EvidenceCheck()
    check.record(
        target_plan,
        request.application_payload,
        draft_outcome,
        request.expected,
        runtime_errors=bool(target_result.errors),
    )
    evidence = check.summary()

    active_outcome: SimulationOutcome | None = None
    active_trace: dict[str, Any] | None = None
    differences: list[SimulationDifference] = []
    compare_version: StrategyVersion | None = None
    comparison_status: Literal["PAIRED", "SAME_VERSION", "NO_ACTIVE", "NOT_REQUESTED"] = (
        "NOT_REQUESTED"
    )
    if request.compare_with_active:
        compare_version = await _active_version_or_none(
            session,
            request.application_payload.product_type.value,
            request.application_payload.segment,
        )
        if compare_version is None:
            comparison_status = "NO_ACTIVE"
        elif compare_version.id == target_version.id:
            comparison_status = "SAME_VERSION"
            compare_version = None
        else:
            comparison_status = "PAIRED"
            active_plan = await build_plan(session, compare_version)
            active_result = run_strategy(active_plan, payload, as_of=as_of)
            active_outcome = _outcome(active_plan, active_result)
            active_trace = _simulation_trace(active_plan, active_result, payload)
            differences = _differences(active_outcome, draft_outcome)

    simulation = Simulation(
        simulation_id=display_id("SIM"),
        name=request.simulation_name,
        type=SimulationType.SINGLE,
        status=SimulationStatus.COMPLETED,
        strategy_version_id=target_version.id,
        compare_strategy_version_id=compare_version.id if compare_version else None,
        created_by=actor.id,
    )
    session.add(simulation)
    await session.flush()
    response = SingleSimulationResponse(
        simulation_id=simulation.simulation_id,
        draft_result=draft_outcome,
        active_result=active_outcome,
        differences=differences,
        draft_trace=draft_trace,
        active_trace=active_trace,
        evidence=evidence,
        comparison_status=comparison_status,
    )
    session.add(
        SimulationResult(
            simulation_pk=simulation.id,
            result_json={
                **response.model_dump(
                    mode="json", exclude={"draft_trace", "active_trace", "differences"}
                ),
                "expected": request.expected.model_dump(mode="json", exclude_unset=True)
                if request.expected
                else None,
            },
            trace_json={
                "draft_trace": draft_trace,
                "active_trace": active_trace,
                "as_of": as_of.isoformat(),
                "engine_version": ENGINE_VERSION,
            },
            difference_json=[d.model_dump() for d in differences],
        )
    )
    record_audit_event(
        session,
        event_type="SIMULATION_EXECUTED",
        entity_type="SIMULATION",
        entity_id=simulation.simulation_id,
        action="RUN_SIMULATION",
        actor=actor,
        after_value={
            "strategy_version": draft_outcome.strategy_version,
            "decision": draft_outcome.decision,
            "compared_with_active": active_outcome is not None,
            "eligible_for_approval": evidence.eligible,
        },
        metadata={"simulation_name": request.simulation_name},
    )
    await session.commit()
    logger.info(
        "simulation.executed",
        extra={
            "simulation_id": simulation.simulation_id,
            "strategy_version": draft_outcome.strategy_version,
            "decision": draft_outcome.decision,
            "duration_ms": target_result.latency_ms,
        },
    )
    return response


def _aggregate(strategy_version: str, results: list[SimulationOutcome]) -> StrategyAggregate:
    total = len(results)
    decision_counts: Counter[str] = Counter()
    reason_dist: Counter[str] = Counter()
    grade_dist: Counter[str] = Counter()
    for result in results:
        decision_counts[result.decision] += 1
        for code in result.reason_codes:
            reason_dist[code] += 1
        if result.risk_grade:
            grade_dist[result.risk_grade] += 1

    def rate(values: set[str]) -> float:
        if total == 0:
            return 0.0
        return round(sum(decision_counts.get(v, 0) for v in values) / total, 4)

    return StrategyAggregate(
        strategy_version=strategy_version,
        decision_counts=dict(decision_counts),
        approval_rate=rate(_APPROVE_DECISIONS),
        reject_rate=rate({DecisionType.REJECT.value}),
        manual_review_rate=rate(_REVIEW_DECISIONS),
        error_rate=rate({DecisionType.ERROR.value}),
        reason_code_distribution=dict(reason_dist.most_common()),
        risk_grade_distribution=dict(sorted(grade_dist.items())),
    )


def _first_changed_step(
    active: ExecutionResult, target: ExecutionResult
) -> tuple[str | None, str | None]:
    empty_step: dict[str, Any] = {}
    steps = zip_longest(active.step_results, target.step_results, fillvalue=empty_step)
    for before, after in steps:
        old_step = {key: value for key, value in before.items() if key != "duration_ms"}
        new_step = {key: value for key, value in after.items() if key != "duration_ms"}
        if old_step != new_step:
            return before.get("node_key"), after.get("node_key")
    return None, None


async def run_batch_simulation(
    session: AsyncSession, request: BatchSimulationRequest, actor: User
) -> BatchSimulationResponse:
    """Policy impact analysis over a synthetic population (docs/12 §7).

    Persists only simulation records; no production rows are created. The
    candidate (target) strategy version is applied to every payload; the active
    strategy for each payload's product/segment provides the comparison.
    """
    target_version = await _version_by_id(session, request.strategy_version_id)
    target_plan = await build_plan(session, target_version)
    target_label = f"{target_plan.strategy_code}_V{target_plan.strategy_version}"
    as_of = (request.as_of or datetime.now(UTC)).astimezone(UTC)

    active_plan_cache: dict[tuple[str, str], ExecutablePlan | None] = {}

    async def active_plan_for(product: str, segment: str) -> ExecutablePlan | None:
        key = (product, segment)
        if key not in active_plan_cache:
            version = await _active_version_or_none(session, product, segment)
            active_plan_cache[key] = await build_plan(session, version) if version else None
        return active_plan_cache[key]

    expectations = {scenario.record_index: scenario for scenario in request.expectations}
    scenario_results: list[dict[str, Any]] = []
    check = _EvidenceCheck()
    branch_coverage: dict[str, Counter[str]] = {
        key: Counter({"TRUE": 0, "FALSE": 0})
        for key, node in target_plan.nodes.items()
        if node.node_type.value == "CONDITION"
    }
    # Include all resolved rules, even on branches that no case visited.
    coverage = {
        (node_id, rule.rule_code, rule.version): RuleCoverage(
            node=node_id, code=rule.rule_code, version=rule.version
        )
        for node_id, node in target_plan.nodes.items()
        for rule in node.rules
    }
    target_results: list[SimulationOutcome] = []
    active_results: list[SimulationOutcome] = []
    paired_results: list[SimulationOutcome] = []
    changed_cases: list[ChangedCase] = []
    shifts: Counter[tuple[str, str]] = Counter()
    segment_rows: dict[str, dict[str, Counter[str]]] = {}
    baseline_pairs: Counter[tuple[str, str]] = Counter()
    excluded: Counter[str] = Counter()

    for index, item in enumerate(request.application_payloads):
        payload = item.to_payload()
        target_result = run_strategy(target_plan, payload, as_of=as_of)
        target = _outcome(target_plan, target_result)
        target_results.append(target)
        for step in target_result.step_results:
            for event in step.get("rule_results", []):
                entry = coverage[step["node_key"], event["rule_code"], event["version"]]
                entry.evaluated += 1
                entry.matched += int(event["matched"])
            if step.get("taken_edge") is not None:
                branch_coverage[step["node_key"]][step["taken_edge"]] += 1
        scenario = expectations.get(index)
        issues = check.record(
            target_plan,
            item,
            target,
            scenario.expected if scenario else None,
            runtime_errors=bool(target_result.errors),
        )
        if scenario:
            expected = scenario.expected.model_dump(mode="json", exclude_unset=True)
            scenario_results.append(
                {
                    "record_index": index,
                    "scenario_type": scenario.scenario_type,
                    "expected": expected,
                    "actual": target.model_dump(include=set(expected)),
                    "issues": issues,
                }
            )

        product = item.product_type.value
        segment_key = f"{product}/{item.segment}/{item.channel}"
        seg = segment_rows.setdefault(
            segment_key, {"target": Counter(), "active": Counter(), "paired": Counter()}
        )
        seg["target"][target.decision] += 1
        if not request.compare_with_active:
            excluded["NOT_REQUESTED"] += 1
            continue
        active_plan = await active_plan_for(product, item.segment)
        if active_plan is None:
            excluded["NO_ACTIVE_STRATEGY"] += 1
            continue
        active_result = run_strategy(active_plan, payload, as_of=as_of)
        active = _outcome(active_plan, active_result)
        active_results.append(active)
        paired_results.append(target)
        seg["active"][active.decision] += 1
        seg["paired"][target.decision] += 1
        shifts[(active.decision, target.decision)] += 1
        baseline_pairs[(product, item.segment)] += 1
        differences = _differences(active, target)
        if differences:
            baseline_node, target_node = _first_changed_step(active_result, target_result)
            changed_cases.append(
                ChangedCase(
                    record_index=index,
                    active_reasons=active.reason_codes,
                    target_reasons=target.reason_codes,
                    active_decision=active.decision,
                    target_decision=target.decision,
                    changed_fields=[difference.field for difference in differences],
                    first_changed_node=target_node,
                    baseline_node=baseline_node,
                    differences=differences,
                )
            )

    target_aggregate = _aggregate(target_label, target_results)
    active_aggregate = _aggregate("ACTIVE", active_results) if active_results else None
    paired_aggregate = _aggregate(target_label, paired_results) if paired_results else None
    decision_shifts = [
        DecisionShift(from_decision=from_d, to_decision=to_d, count=count)
        for (from_d, to_d), count in sorted(shifts.items(), key=lambda kv: -kv[1])
        if from_d != to_d
    ]
    segment_impact = [
        SegmentImpact(
            segment=key,
            total=sum(counters["target"].values()),
            target_decision_counts=dict(counters["target"]),
            active_decision_counts=(
                dict(counters["active"]) if request.compare_with_active else None
            ),
            paired_count=sum(counters["paired"].values()),
            paired_target_decision_counts=dict(counters["paired"]),
        )
        for key, counters in sorted(segment_rows.items())
    ]
    baselines = [
        BaselineReference(
            strategy_version_id=plan.strategy_version_id,
            strategy_version=f"{plan.strategy_code}_V{plan.strategy_version}",
            product_type=product,
            segment=segment,
            plan_fingerprint=plan_fingerprint(plan),
            paired_count=baseline_pairs[product, segment],
        )
        for (product, segment), plan in sorted(active_plan_cache.items())
        if plan is not None
    ]

    simulation = Simulation(
        simulation_id=display_id("SIM"),
        name=request.simulation_name,
        type=SimulationType.BATCH,
        status=SimulationStatus.COMPLETED,
        strategy_version_id=target_version.id,
        created_by=actor.id,
    )
    session.add(simulation)
    await session.flush()
    response = BatchSimulationResponse(
        simulation_id=simulation.simulation_id,
        total_records=len(target_results),
        target=target_aggregate,
        active=active_aggregate,
        paired_target=paired_aggregate,
        decision_shifts=decision_shifts,
        segment_impact=segment_impact,
        comparison=ComparisonCoverage(
            paired_count=len(paired_results),
            unpaired_count=len(target_results) - len(paired_results),
            excluded_reasons=dict(excluded),
            approval_delta=(
                round(paired_aggregate.approval_rate - active_aggregate.approval_rate, 4)
                if paired_aggregate is not None and active_aggregate is not None
                else None
            ),
        ),
        baselines=baselines,
        changed_cases=changed_cases,
        rule_coverage=list(coverage.values()),
        branch_coverage={key: dict(counts) for key, counts in branch_coverage.items()},
        evidence=check.summary(),
    )
    session.add(
        SimulationResult(
            simulation_pk=simulation.id,
            result_json={
                **response.model_dump(mode="json"),
                "scenario_results": scenario_results,
            },
            trace_json={
                "execution_mode": ExecutionMode.SIMULATION.value,
                "plan_fingerprint": plan_fingerprint(target_plan),
                "as_of": as_of.isoformat(),
                "engine_version": ENGINE_VERSION,
            },
            difference_json=[s.model_dump() for s in decision_shifts],
        )
    )
    record_audit_event(
        session,
        event_type="SIMULATION_EXECUTED",
        entity_type="SIMULATION",
        entity_id=simulation.simulation_id,
        action="RUN_BATCH_SIMULATION",
        actor=actor,
        after_value={
            "strategy_version": target_label,
            "total_records": len(target_results),
            "compared_with_active": active_aggregate is not None,
        },
        metadata={"simulation_name": request.simulation_name},
    )
    await session.commit()
    logger.info(
        "simulation.batch_executed",
        extra={
            "simulation_id": simulation.simulation_id,
            "strategy_version": target_label,
            "total_records": len(target_results),
        },
    )
    return response
