"""Operational and risk monitoring metrics (docs/07 §9, docs/18 §10).

Aggregates are computed over persisted decisions/traces/cases. Metric labels
never include PII or high-cardinality customer identifiers.
"""

from collections import Counter
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.dependencies import require_permission
from app.modules.auth.models import User
from app.modules.auth.permissions import Permissions
from app.modules.decisions.models import Application, Decision, DecisionTrace
from app.modules.manual_review.models import ManualReviewCase
from app.modules.manual_review.service import OPEN_STATUSES
from app.shared.database import get_session
from app.shared.domain.enums import ApplicationStatus, DecisionType, ProductType
from app.shared.logging.decision_metrics import WINDOW_SECONDS, DecisionHttpMetrics

router = APIRouter(prefix="/monitoring", tags=["monitoring"])

APPROVE_DECISIONS = {DecisionType.APPROVE, DecisionType.APPROVE_WITH_CONDITION}
REVIEW_DECISIONS = {DecisionType.MANUAL_REVIEW, DecisionType.FRAUD_INVESTIGATION}


class ReasonCodeCount(BaseModel):
    code: str
    count: int


class DecisionSummaryResponse(BaseModel):
    total_applications: int
    total_decisions: int
    validation_failure_count: int
    validation_failure_rate: float
    approval_rate: float
    reject_rate: float
    manual_review_rate: float
    error_rate: float
    decision_counts: dict[str, int]
    top_reason_codes: list[ReasonCodeCount]
    api_latency_p95_ms: float | None
    api_latency_sample_count: int
    api_latency_window_seconds: int
    engine_latency_p95_ms: float | None
    manual_review_queue_size: int


def _filtered(
    query: Select[Any],
    product_type: ProductType | None,
    channel: str | None,
    date_from: datetime | None,
    date_to: datetime | None,
) -> Select[Any]:
    query = query.join(Application, Decision.application_pk == Application.id)
    return _application_filters(query, product_type, channel, date_from, date_to, Decision)


def _application_filters(
    query: Select[Any],
    product_type: ProductType | None,
    channel: str | None,
    date_from: datetime | None,
    date_to: datetime | None,
    time_model: type[Decision] | type[Application] = Application,
) -> Select[Any]:
    if product_type is not None:
        query = query.where(Application.product_type == product_type)
    if channel is not None:
        query = query.where(Application.channel == channel)
    if date_from is not None:
        query = query.where(time_model.created_at >= date_from)
    if date_to is not None:
        query = query.where(time_model.created_at <= date_to)
    return query


@router.get("/decision-summary", response_model=DecisionSummaryResponse)
async def decision_summary(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    product_type: Annotated[ProductType | None, Query()] = None,
    channel: Annotated[str | None, Query()] = None,
    date_from: Annotated[datetime | None, Query()] = None,
    date_to: Annotated[datetime | None, Query()] = None,
    user: User = require_permission(Permissions.MONITORING_VIEW),
) -> DecisionSummaryResponse:
    decision_rows = (
        await session.execute(
            _filtered(
                select(Decision.decision, func.count())
                .select_from(Decision)
                .group_by(Decision.decision),
                product_type,
                channel,
                date_from,
                date_to,
            )
        )
    ).all()
    decision_counts: dict[str, int] = {
        str(decision): int(count) for decision, count in decision_rows
    }
    total_decisions = sum(decision_counts.values())
    has_decision = select(Decision.id).where(Decision.application_pk == Application.id).exists()
    counts = await session.execute(
        _application_filters(
            select(
                func.count(),
                func.count().filter(Application.status == ApplicationStatus.ERROR, ~has_decision),
            ).select_from(Application),
            product_type,
            channel,
            date_from,
            date_to,
        )
    )
    applications, validation_failures = counts.one()

    def rate(decisions: set[DecisionType]) -> float:
        if total_decisions == 0:
            return 0.0
        matched: int = sum(decision_counts.get(d.value, 0) for d in decisions)
        return round(matched / total_decisions, 4)

    reason_rows = (
        await session.scalars(
            _filtered(
                select(Decision.reason_codes_json).select_from(Decision),
                product_type,
                channel,
                date_from,
                date_to,
            )
        )
    ).all()
    reason_counter: Counter[str] = Counter()
    for codes in reason_rows:
        for item in codes:
            reason_counter[item["code"]] += 1

    engine_latency_p95 = await session.scalar(
        _filtered(
            select(func.percentile_cont(0.95).within_group(DecisionTrace.latency_ms))
            .select_from(Decision)
            .join(DecisionTrace, DecisionTrace.decision_pk == Decision.id),
            product_type,
            channel,
            date_from,
            date_to,
        )
    )

    queue_size = (
        await session.scalar(
            _application_filters(
                select(func.count())
                .select_from(ManualReviewCase)
                .join(Application, ManualReviewCase.application_pk == Application.id)
                .where(ManualReviewCase.status.in_(OPEN_STATUSES)),
                product_type,
                channel,
                date_from,
                date_to,
            )
        )
        or 0
    )

    http_metrics: DecisionHttpMetrics = request.app.state.decision_http_metrics
    api_latency_p95, api_samples = http_metrics.percentile_95()
    return DecisionSummaryResponse(
        total_applications=applications,
        total_decisions=total_decisions,
        validation_failure_count=validation_failures,
        validation_failure_rate=round(validation_failures / applications, 4) if applications else 0,
        approval_rate=rate(APPROVE_DECISIONS),
        reject_rate=rate({DecisionType.REJECT}),
        manual_review_rate=rate(REVIEW_DECISIONS),
        error_rate=rate({DecisionType.ERROR}),
        decision_counts=decision_counts,
        top_reason_codes=[
            ReasonCodeCount(code=code, count=count)
            for code, count in reason_counter.most_common(10)
        ],
        api_latency_p95_ms=api_latency_p95,
        api_latency_sample_count=api_samples,
        api_latency_window_seconds=WINDOW_SECONDS,
        engine_latency_p95_ms=float(engine_latency_p95) if engine_latency_p95 is not None else None,
        manual_review_queue_size=queue_size,
    )


class TrendBucket(BaseModel):
    date: str
    total: int
    decision_counts: dict[str, int]


class DecisionTrendResponse(BaseModel):
    interval: str
    buckets: list[TrendBucket]


@router.get("/decision-trend", response_model=DecisionTrendResponse)
async def decision_trend(
    session: Annotated[AsyncSession, Depends(get_session)],
    product_type: Annotated[ProductType | None, Query()] = None,
    channel: Annotated[str | None, Query()] = None,
    date_from: Annotated[datetime | None, Query()] = None,
    date_to: Annotated[datetime | None, Query()] = None,
    user: User = require_permission(Permissions.MONITORING_VIEW),
) -> DecisionTrendResponse:
    """Daily decision volume and outcome mix for dashboard trend charts."""
    day = func.date_trunc("day", Decision.created_at)
    query = _filtered(
        select(day.label("bucket"), Decision.decision, func.count())
        .select_from(Decision)
        .group_by("bucket", Decision.decision)
        .order_by("bucket"),
        product_type,
        channel,
        date_from,
        date_to,
    )
    rows = (await session.execute(query)).all()

    buckets: dict[str, dict[str, int]] = {}
    for bucket, decision, count in rows:
        key = bucket.date().isoformat()
        buckets.setdefault(key, {})[str(decision)] = int(count)

    return DecisionTrendResponse(
        interval="day",
        buckets=[
            TrendBucket(date=key, total=sum(counts.values()), decision_counts=counts)
            for key, counts in sorted(buckets.items())
        ],
    )
