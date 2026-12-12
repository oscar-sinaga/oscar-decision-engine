"""Simulation API schemas (docs/07 §4, docs/12)."""

from datetime import datetime
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from app.modules.decisions.schemas import DecisionRequest
from app.shared.domain.enums import DecisionType, SimulationStatus, SimulationType


class ExpectedOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    decision: DecisionType
    risk_grade: str | None = Field(default=None, max_length=5)
    score: float | None = None
    approved_limit: float | None = None
    approved_tenor_months: int | None = None
    pricing_rate: float | None = None
    reason_codes: list[str] | None = Field(default=None, max_length=100)


class SimulationEvidence(BaseModel):
    eligible: bool
    issues: list[str]
    expectations_checked: int
    expectations_passed: int


class ScenarioExpectation(BaseModel):
    application_id: str | None = Field(default=None, max_length=100)
    model_config = ConfigDict(extra="forbid")

    record_index: int = Field(ge=0, lt=5000)
    expected: ExpectedOutcome
    scenario_type: Literal["NORMAL", "BOUNDARY", "NEGATIVE"] = "NORMAL"


class SingleSimulationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    simulation_name: str = Field(default="", max_length=200)
    application_payload: DecisionRequest
    # Target strategy version (draft or active). Defaults to the active
    # strategy for the payload's product/segment.
    strategy_version_id: str | None = None
    compare_with_active: bool = False
    as_of: AwareDatetime | None = None
    expected: ExpectedOutcome | None = None


class SimulationOutcome(BaseModel):
    strategy_version: str
    decision: str
    risk_grade: str | None
    score: float | None
    approved_limit: float | None
    approved_tenor_months: int | None
    pricing_rate: float | None
    reason_codes: list[str]
    validation_failures: list[dict[str, Any]]


class SimulationDifference(BaseModel):
    field: str
    active: Any
    draft: Any


class SingleSimulationResponse(BaseModel):
    simulation_id: str
    mode: str = "SIMULATION"
    draft_result: SimulationOutcome
    active_result: SimulationOutcome | None = None
    differences: list[SimulationDifference] = []
    draft_trace: dict[str, Any]
    active_trace: dict[str, Any] | None
    evidence: SimulationEvidence
    comparison_status: Literal["PAIRED", "SAME_VERSION", "NO_ACTIVE", "NOT_REQUESTED"]


class BatchSimulationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    simulation_name: str = Field(default="", max_length=200)
    # Candidate (target) strategy version to evaluate the population against.
    strategy_version_id: str
    application_payloads: list[DecisionRequest] = Field(min_length=1, max_length=5000)
    compare_with_active: bool = True
    as_of: AwareDatetime | None = None
    expectations: list[ScenarioExpectation] = Field(default_factory=list, max_length=5000)

    @model_validator(mode="after")
    def check_expectation_indices(self) -> "BatchSimulationRequest":
        indices = [scenario.record_index for scenario in self.expectations]
        if len(set(indices)) != len(indices) or any(
            index >= len(self.application_payloads) for index in indices
        ):
            raise ValueError("Expectations must each reference a distinct application row")
        if any(case.application_id is not None for case in self.expectations):
            ids = [row.application_id for row in self.application_payloads]
            if len(set(ids)) != len(ids) or any(
                case.application_id != ids[case.record_index] for case in self.expectations
            ):
                raise ValueError("Every expectation must match its unique application")
        return self


class StrategyAggregate(BaseModel):
    strategy_version: str
    decision_counts: dict[str, int]
    approval_rate: float
    reject_rate: float
    manual_review_rate: float
    error_rate: float
    reason_code_distribution: dict[str, int]
    risk_grade_distribution: dict[str, int]


class DecisionShift(BaseModel):
    from_decision: str
    to_decision: str
    count: int


class SegmentImpact(BaseModel):
    segment: str
    total: int
    target_decision_counts: dict[str, int]
    active_decision_counts: dict[str, int] | None
    paired_count: int
    paired_target_decision_counts: dict[str, int]


class ComparisonCoverage(BaseModel):
    paired_count: int
    unpaired_count: int
    excluded_reasons: dict[str, int]
    approval_delta: float | None


class BaselineReference(BaseModel):
    strategy_version_id: str
    strategy_version: str
    product_type: str
    segment: str
    plan_fingerprint: str
    paired_count: int


class RuleCoverage(BaseModel):
    node: str
    code: str
    version: int
    evaluated: int = 0
    matched: int = 0


class ChangedCase(BaseModel):
    target_reasons: list[str] = Field(default_factory=list)
    active_reasons: list[str] = Field(default_factory=list)
    record_index: int
    active_decision: str
    target_decision: str
    changed_fields: list[str]
    first_changed_node: str | None
    baseline_node: str | None
    differences: list[SimulationDifference]


class BatchSimulationResponse(BaseModel):
    simulation_id: str
    mode: str = "SIMULATION"
    total_records: int
    target: StrategyAggregate
    active: StrategyAggregate | None = None
    paired_target: StrategyAggregate | None = None
    decision_shifts: list[DecisionShift] = []
    segment_impact: list[SegmentImpact] = []
    comparison: ComparisonCoverage
    baselines: list[BaselineReference] = []
    changed_cases: list[ChangedCase] = []
    rule_coverage: list[RuleCoverage] = Field(default_factory=list)
    branch_coverage: dict[str, dict[str, int]] = Field(default_factory=dict)
    evidence: SimulationEvidence


class SimulationListItem(BaseModel):
    simulation_id: str
    name: str
    type: SimulationType
    status: SimulationStatus
    strategy_version_id: str
    compare_strategy_version_id: str | None
    created_at: datetime


class SimulationDetailResponse(SimulationListItem):
    strategy_id: str
    result: dict[str, Any]
    trace: dict[str, Any]
    differences: list[dict[str, Any]] | None
