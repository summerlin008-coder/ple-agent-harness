"""Typed domain models for assumption extraction, verification, repair, and ablation."""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class Domain(str, Enum):
    """Supported physical-engineering disciplines aligned with PLE."""

    STRUCTURAL = "structural"
    CIVIL = "civil"
    ELECTRICAL = "electrical"
    MECHANICAL = "mechanical"


class HardGateStatus(str, Enum):
    """Verification outcome status for a constraint predicate or physical law."""

    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"


class ConstraintPredicate(BaseModel):
    """Structured predicate extracted from a task specification or engineering code."""

    id: str
    source_span: str
    hard_or_soft: Literal["hard", "soft"] = "hard"
    law_category: Literal[
        "dimensional",
        "conservation",
        "equilibrium",
        "code_limit",
        "boundary",
        "clash",
        "deliverable",
        "convention",
    ] = "code_limit"
    quantity: str
    unit: str
    operator: Literal["<=", ">=", "==", "<", ">", "within_rel_tol", "no_clash", "present"]
    target_value: float | list[float] | dict[str, Any] | str | None = None
    tolerance: float = 1e-4
    code_clause: str = ""
    description: str = ""


class QuantityClaim(BaseModel):
    """An extracted physical quantity or step claim produced by an agent draft."""

    step_id: str
    variable: str
    value: float | None = None
    unit: str = ""
    formula: str = ""
    inputs_used: dict[str, float] = Field(default_factory=dict)
    assumptions: list[str] = Field(default_factory=list)
    code_clause: str = ""
    temperature_mode: Literal["absolute", "delta", "unspecified"] = "unspecified"
    pressure_mode: Literal["gauge", "absolute", "unspecified"] = "unspecified"
    geometry_mode: Literal["radius", "diameter", "unspecified"] = "unspecified"


class VerificationFinding(BaseModel):
    """Single deterministic check result with signed margin and provenance."""

    predicate_id: str
    step_id: str
    law_category: str
    hard_or_soft: Literal["hard", "soft"]
    status: HardGateStatus
    expected: str
    observed: str
    unit: str = ""
    signed_margin: float | None = None  # Positive = slack inside safe bound; negative = violation magnitude
    normalized_residual: float = 0.0
    message: str
    is_auxiliary: bool = False
    dependent_variables: list[str] = Field(default_factory=list)


class ConflictCertificate(BaseModel):
    """Minimal targeted repair certificate sent back to the model for bounded repair."""

    round_index: int
    failed_predicates: list[str]
    violated_steps: list[str]
    preserved_steps: list[str]
    dependent_variables: list[str]
    findings: list[VerificationFinding]
    repair_instruction: str


class VerificationReport(BaseModel):
    """Aggregate deterministic verification verdict over a candidate engineering draft."""

    candidate_hash: str
    all_hard_passed: bool
    hard_passed: int
    hard_total: int
    soft_passed: int
    soft_total: int
    unknown_count: int
    total_normalized_residual: float
    constraint_fraction_p: float
    hard_gate_G: int
    findings: list[VerificationFinding]
    conflicts: list[VerificationFinding]
    preserved_steps: list[str]
    violated_steps: list[str]


class CandidateDraft(BaseModel):
    """Structured engineering candidate emitted by a model or patched in repair."""

    claims: list[QuantityClaim] = Field(default_factory=list)
    design_variables: dict[str, Any] = Field(default_factory=dict)
    routing_boxes: list[dict[str, Any]] = Field(default_factory=list)
    deliverables_written: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    final_answer: dict[str, Any] = Field(default_factory=dict)
    summary: str = ""
    raw_text: str = ""


class AttemptRecord(BaseModel):
    """Transactional log of a single model attempt or repair iteration."""

    attempt_index: int
    parent_hash: str | None = None
    candidate_hash: str
    target_constraint_ids: list[str] = Field(default_factory=list)
    patch_fields: list[str] = Field(default_factory=list)
    hard_passed_before: int = 0
    hard_passed_after: int = 0
    parent_residual: float | None = None
    candidate_residual: float | None = None
    parent_worst_margin: float | None = None
    candidate_worst_margin: float | None = None
    newly_failed_ids: list[str] = Field(default_factory=list)
    repaired_ids: list[str] = Field(default_factory=list)
    accepted: bool = True
    rollback_reason: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_sec: float = 0.0
    certificate: ConflictCertificate | None = None
    verification: VerificationReport | None = None
    candidate: CandidateDraft | None = None


class ArmTaskOutcome(BaseModel):
    """Outcome of a single ablation arm on a single benchmark task."""

    task_id: str
    domain: Domain
    arm: Literal["direct_answer", "blind_retry", "checkable_harness"]
    model: str
    call_budget: int
    calls_used: int
    initial_passed: bool
    final_passed: bool
    repaired: bool
    broken: bool
    timed_out: bool
    p_fraction: float
    hard_gate_G: int
    objective_O_prime: float
    official_score: float
    checker_gate_prediction: bool
    failure_mode: str = "none"
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    wall_time_sec: float = 0.0
    selected_candidate_hash: str = ""
    attempts: list[AttemptRecord] = Field(default_factory=list)


class PairedTaskComparison(BaseModel):
    """Paired side-by-side deltas across the three ablation arms on one task."""

    task_id: str
    domain: Domain
    title: str
    direct_answer: ArmTaskOutcome
    blind_retry: ArmTaskOutcome
    checkable_harness: ArmTaskOutcome
    harness_vs_direct_delta: float
    harness_vs_blind_delta: float
    rescued_from_direct: bool
    rescued_from_blind: bool
    blind_regressed: bool
    harness_regressed: bool


class ArmMetrics(BaseModel):
    """Aggregate benchmark metrics for one arm across all tasks."""

    arm: Literal["direct_answer", "blind_retry", "checkable_harness"]
    tasks_total: int
    solved_count: int
    repaired_count: int
    broken_count: int
    timeout_count: int
    pass_rate: float
    mean_score: float
    mean_p_fraction: float
    mean_hard_gate: float
    total_calls: int
    total_prompt_tokens: int
    total_completion_tokens: int
    total_tokens: int
    total_cost_usd: float
    mean_latency_sec: float


class EvaluationReport(BaseModel):
    """Complete provenance-tagged paired ablation report."""

    provenance: Literal[
        "LIVE_MODEL_PAIRED_ABLATION",
        "DETERMINISTIC_FAULT_INJECTION_ABLATION",
        "OFFICIAL_PLE_DEV_SET",
    ]
    dataset_label: str
    dataset_status: str
    created_utc: str
    model: str
    call_budget: int
    checker_version: str
    arms: dict[str, ArmMetrics]
    paired_tasks: list[PairedTaskComparison]
    failure_taxonomy_counts: dict[str, int] = Field(default_factory=dict)
    reproducibility: dict[str, Any] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)
