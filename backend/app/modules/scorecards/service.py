"""Decision-table and scorecard management: validation, versioning, lifecycle, audit.

Both entities share the identity+versions pattern; this service implements the
lifecycle generically and validates configs with the engine parsers, so a
config that persists is guaranteed executable.
"""

import uuid
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.engine.decision_table import (
    HitPolicy,
    analyze_table_coverage,
    find_overlapping_rows,
    parse_decision_table_config,
)
from app.engine.scorecard import parse_scorecard_config
from app.modules.audit.service import record_audit_event
from app.modules.auth.models import User
from app.modules.features.models import Feature
from app.modules.governance.locking import lock_policy
from app.modules.governance.service import (
    ensure_independent_approver,
    open_approval_request,
    resolve_approval_request,
)
from app.modules.scorecards.models import (
    DecisionTable,
    DecisionTableVersion,
    Scorecard,
    ScorecardVersion,
)
from app.shared.domain.enums import ApprovalStatus, ConfigStatus, FeatureDataType
from app.shared.domain.errors import ConflictError, NotFoundError, ValidationFailedError
from app.shared.domain.version_lifecycle import (
    activate_version,
    ensure_editable,
    reject_version,
    submit_for_approval,
)


@dataclass(frozen=True)
class ConfigKind:
    entity_type: str
    identity_model: type[Any]
    version_model: type[Any]
    identity_fk: str


DECISION_TABLE_KIND = ConfigKind(
    entity_type="DECISION_TABLE",
    identity_model=DecisionTable,
    version_model=DecisionTableVersion,
    identity_fk="decision_table_id",
)
SCORECARD_KIND = ConfigKind(
    entity_type="SCORECARD",
    identity_model=Scorecard,
    version_model=ScorecardVersion,
    identity_fk="scorecard_id",
)


def validate_config(kind: ConfigKind, config: dict[str, Any]) -> list[dict[str, Any]]:
    """Validate a config with the engine parser. Returns non-blocking warnings."""
    try:
        if kind is DECISION_TABLE_KIND:
            parsed = parse_decision_table_config(config)
            unique = parsed.hit_policy is HitPolicy.UNIQUE
            findings: list[dict[str, Any]] = [
                {
                    "warning": "UNIQUE_OVERLAP" if unique else "OVERLAPPING_ROWS",
                    "rows": list(pair),
                    "detail": (
                        "Rows may match together. UNIQUE sends that input to the error fallback"
                        if unique
                        else "Rows can match the same input; hit policy decides the winner"
                    ),
                }
                for pair in find_overlapping_rows(parsed)
            ]
            return findings + analyze_table_coverage(parsed)
        parse_scorecard_config(config)
        return []
    except ValidationError as exc:
        raise ValidationFailedError(
            f"{kind.entity_type} configuration is invalid",
            details=[
                {"field": ".".join(str(part) for part in err["loc"]), "issue": err["msg"]}
                for err in exc.errors()
            ],
        ) from exc


async def validate_feature_references(
    kind: ConfigKind, session: AsyncSession, config: dict[str, Any]
) -> None:
    references: list[tuple[str, str, FeatureDataType | None]] = []
    if kind is DECISION_TABLE_KIND:
        table = parse_decision_table_config(config)
        for index, row in enumerate(table.rows):
            prefix = f"rows.{index}"
            references.extend(
                (f"{prefix}.conditions.{condition_index}.field", condition.field, None)
                for condition_index, condition in enumerate(row.conditions)
            )
            formula = row.output.approved_limit_pct_of
            if formula is not None:
                references.append(
                    (
                        f"{prefix}.output.approved_limit_pct_of.field",
                        formula.field,
                        FeatureDataType.NUMBER,
                    )
                )
    else:
        scorecard = parse_scorecard_config(config)
        references = [
            ("score_field", scorecard.score_field, FeatureDataType.NUMBER),
            ("model_version_field", scorecard.model_version_field, FeatureDataType.STRING),
        ]
    if not references:
        return
    paths = {path for _, path, _ in references}
    rows = await session.scalars(
        select(Feature).where(Feature.active.is_(True), Feature.path.in_(paths))
    )
    feature_types = {row.path: row.data_type for row in rows}
    details = [
        {"field": field, "issue": f"Unknown or inactive feature: {path}"}
        if path not in feature_types
        else {"field": field, "issue": f"Expected a {expected} feature: {path}"}
        for field, path, expected in references
        if path not in feature_types or (expected is not None and feature_types[path] != expected)
    ]
    if details:
        raise ValidationFailedError("Configuration has invalid feature references", details=details)


async def get_identity(kind: ConfigKind, session: AsyncSession, entity_id: uuid.UUID) -> Any:
    entity = await session.scalar(
        select(kind.identity_model)
        .where(kind.identity_model.id == entity_id)
        .options(selectinload(kind.identity_model.versions))
    )
    if entity is None:
        raise NotFoundError(f"{kind.entity_type} '{entity_id}' not found")
    return entity


def get_version(kind: ConfigKind, entity: Any, version_id: uuid.UUID) -> Any:
    for version in entity.versions:
        if version.id == version_id:
            return version
    raise NotFoundError(f"{kind.entity_type} version '{version_id}' not found")


async def create_config(
    kind: ConfigKind,
    session: AsyncSession,
    *,
    code: str,
    name: str,
    description: str,
    config: dict[str, Any],
    version_note: str,
    actor: User,
) -> tuple[Any, list[dict[str, Any]]]:
    await lock_policy(session)
    warnings = validate_config(kind, config)
    await validate_feature_references(kind, session, config)
    duplicate = await session.scalar(
        select(kind.identity_model).where(kind.identity_model.code == code)
    )
    if duplicate is not None:
        raise ConflictError(f"{kind.entity_type} code '{code}' already exists")

    entity = kind.identity_model(code=code, name=name, description=description)
    session.add(entity)
    await session.flush()
    version = kind.version_model(
        **{kind.identity_fk: entity.id},
        version=1,
        status=ConfigStatus.DRAFT,
        config_json=config,
        version_note=version_note,
        created_by=actor.id,
    )
    session.add(version)
    await session.flush()
    record_audit_event(
        session,
        event_type=f"{kind.entity_type}_CREATED",
        entity_type=kind.entity_type,
        entity_id=code,
        entity_version="1",
        action=f"CREATE_{kind.entity_type}",
        actor=actor,
        after_value={"name": name, "config": config, "status": ConfigStatus.DRAFT},
        metadata={"warnings": warnings},
    )
    await session.commit()
    return await get_identity(kind, session, entity.id), warnings


async def create_config_version(
    kind: ConfigKind,
    session: AsyncSession,
    entity: Any,
    *,
    config: dict[str, Any],
    version_note: str,
    actor: User,
) -> tuple[Any, list[dict[str, Any]]]:
    await lock_policy(session, entity)
    warnings = validate_config(kind, config)
    await validate_feature_references(kind, session, config)
    open_versions = [
        v
        for v in entity.versions
        if v.status in (ConfigStatus.DRAFT, ConfigStatus.PENDING_APPROVAL)
    ]
    if open_versions:
        raise ConflictError(
            f"{kind.entity_type} '{entity.code}' already has an open draft/pending version"
        )
    next_version = max((v.version for v in entity.versions), default=0) + 1
    version = kind.version_model(
        **{kind.identity_fk: entity.id},
        version=next_version,
        status=ConfigStatus.DRAFT,
        config_json=config,
        version_note=version_note,
        created_by=actor.id,
    )
    session.add(version)
    await session.flush()
    record_audit_event(
        session,
        event_type=f"{kind.entity_type}_VERSION_CREATED",
        entity_type=f"{kind.entity_type}_VERSION",
        entity_id=entity.code,
        entity_version=str(next_version),
        action=f"CREATE_{kind.entity_type}_VERSION",
        actor=actor,
        after_value={"config": config},
        metadata={"warnings": warnings},
    )
    await session.commit()
    return version, warnings


async def update_config_version(
    kind: ConfigKind,
    session: AsyncSession,
    entity: Any,
    version: Any,
    *,
    config: dict[str, Any],
    version_note: str,
    actor: User,
) -> tuple[Any, list[dict[str, Any]]]:
    await lock_policy(session, entity, version)
    ensure_editable(version)
    warnings = validate_config(kind, config)
    await validate_feature_references(kind, session, config)
    before = {"config": version.config_json}
    version.config_json = config
    version.version_note = version_note or version.version_note
    record_audit_event(
        session,
        event_type=f"{kind.entity_type}_VERSION_UPDATED",
        entity_type=f"{kind.entity_type}_VERSION",
        entity_id=entity.code,
        entity_version=str(version.version),
        action=f"UPDATE_{kind.entity_type}_VERSION",
        actor=actor,
        before_value=before,
        after_value={"config": config},
        metadata={"warnings": warnings},
    )
    await session.commit()
    return version, warnings


async def submit_config_version(
    kind: ConfigKind, session: AsyncSession, entity: Any, version: Any, actor: User
) -> Any:
    await lock_policy(session, entity, version)
    await validate_feature_references(kind, session, version.config_json)
    before = version.status
    submit_for_approval(version)
    open_approval_request(
        session,
        entity_type=f"{kind.entity_type}_VERSION",
        entity_id=entity.code,
        entity_version=str(version.version),
        requested_by=actor,
        change_summary=version.version_note,
    )
    record_audit_event(
        session,
        event_type=f"{kind.entity_type}_VERSION_SUBMITTED",
        entity_type=f"{kind.entity_type}_VERSION",
        entity_id=entity.code,
        entity_version=str(version.version),
        action="SUBMIT_FOR_APPROVAL",
        actor=actor,
        before_value={"status": before},
        after_value={"status": version.status},
    )
    await session.commit()
    return version


async def activate_config_version(
    kind: ConfigKind,
    session: AsyncSession,
    entity: Any,
    version: Any,
    actor: User,
    reason: str | None,
) -> Any:
    await lock_policy(session, entity, version)
    await validate_feature_references(kind, session, version.config_json)
    await ensure_independent_approver(
        session,
        version.created_by,
        actor,
        entity_type=f"{kind.entity_type}_VERSION",
        entity_id=entity.code,
        entity_version=str(version.version),
    )
    previous_active = next((v for v in entity.versions if v.status == ConfigStatus.ACTIVE), None)
    before = version.status
    activate_version(version, previous_active)
    version.approved_by = actor.id
    await resolve_approval_request(
        session,
        entity_type=f"{kind.entity_type}_VERSION",
        entity_id=entity.code,
        entity_version=str(version.version),
        status=ApprovalStatus.APPROVED,
        decided_by=actor,
        decision_reason=reason,
    )
    record_audit_event(
        session,
        event_type=f"{kind.entity_type}_VERSION_ACTIVATED",
        entity_type=f"{kind.entity_type}_VERSION",
        entity_id=entity.code,
        entity_version=str(version.version),
        action=f"ACTIVATE_{kind.entity_type}_VERSION",
        actor=actor,
        reason=reason,
        before_value={"status": before},
        after_value={
            "status": version.status,
            "retired_version": previous_active.version if previous_active else None,
        },
    )
    await session.commit()
    return version


async def reject_config_version(
    kind: ConfigKind,
    session: AsyncSession,
    entity: Any,
    version: Any,
    actor: User,
    reason: str,
) -> Any:
    await lock_policy(session, entity, version)
    entity_type = f"{kind.entity_type}_VERSION"
    await ensure_independent_approver(
        session,
        version.created_by,
        actor,
        entity_type=entity_type,
        entity_id=entity.code,
        entity_version=str(version.version),
    )
    before = version.status
    reject_version(version)
    await resolve_approval_request(
        session,
        entity_type=entity_type,
        entity_id=entity.code,
        entity_version=str(version.version),
        status=ApprovalStatus.REJECTED,
        decided_by=actor,
        decision_reason=reason,
    )
    record_audit_event(
        session,
        event_type=f"{entity_type}_REJECTED",
        entity_type=entity_type,
        entity_id=entity.code,
        entity_version=str(version.version),
        action=f"REJECT_{entity_type}",
        actor=actor,
        reason=reason,
        before_value={"status": before},
        after_value={"status": version.status},
    )
    await session.commit()
    return version
