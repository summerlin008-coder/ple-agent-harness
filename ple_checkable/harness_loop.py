"""Transactional Checkable Verification-and-Repair Loop and Paired Comparison Arms."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Protocol

from ple_checkable.extractor import extract_candidate_draft, extract_constraint_ledger
from ple_checkable.models import (
    AttemptRecord,
    CandidateDraft,
    ConflictCertificate,
    ConstraintPredicate,
    VerificationReport,
)
from ple_checkable.verifier import build_conflict_certificate, verify_candidate


@dataclass
class ModelResponse:
    """Standardized LLM turn response used by both offline & live evaluation engines."""

    content: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_sec: float = 0.0


class ChatModelClient(Protocol):
    """Protocol for synchronous/async model invocation in ablation runs."""

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.0,
    ) -> ModelResponse: ...


SOLVER_SYSTEM_PROMPT = """You are a licensed physical engineering calculation agent.
Solve the engineering problem rigorously from first principles and governing code clauses.
Do NOT guess or skip unit conversions. Double-check:
- US Customary vs SI conversions (ft vs in factor 12, kips vs lbf factor 1000, kW vs W factor 1000)
- Temperature delta (dF / dC) vs absolute temperature (degF / degC)
- Gauge vs absolute pressure, radius vs diameter, and 3-phase sqrt(3) factors.

Output MUST be a single JSON object (inside ```json ... ```) matching this exact schema:
{
  "assumptions": ["string", ...],
  "claims": [
    {
      "step_id": "S1",
      "variable": "exact_variable_name",
      "value": 123.45,
      "unit": "unit_string",
      "formula": "algebraic formula using variable names in inputs_used",
      "inputs_used": {"param_a": 10.0},
      "code_clause": "e.g. ASCE 7-22 Eq. 12.10-1",
      "temperature_mode": "unspecified|absolute|delta"
    }
  ],
  "design_variables": {"var_name": 123.45},
  "routing_boxes": [],
  "deliverables_written": ["path/if/requested"],
  "final_answer": {"key": "value"},
  "summary": "Concise engineering summary of results and compliance."
}"""


def build_task_prompt(task_spec: dict[str, Any]) -> str:
    """Formats a self-contained engineering prompt from a benchmark task spec."""
    given = json.dumps(task_spec.get("given") or {}, indent=2)
    constraints = json.dumps(
        [
            {
                "id": c.get("id"),
                "quantity": c.get("quantity"),
                "unit": c.get("unit"),
                "operator": c.get("operator"),
                "target_value": c.get("target_value"),
                "code_clause": c.get("code_clause", ""),
                "description": c.get("description", ""),
            }
            for c in (task_spec.get("constraints") or [])
        ],
        indent=2,
    )
    required_vars = task_spec.get("required_variables") or []
    deliverables = task_spec.get("deliverables") or []
    obstacles = task_spec.get("obstacles") or []
    extra_obstacles = (
        f"\nFixed Obstacles (3D AABB coordinates in m):\n{json.dumps(obstacles, indent=2)}"
        if obstacles
        else ""
    )
    return (
        f"Title: {task_spec['title']}\n"
        f"Discipline: {task_spec['domain']}\n\n"
        f"Problem Statement:\n{task_spec['prompt']}\n\n"
        f"Given Inputs:\n{given}\n\n"
        f"Governing Constraints & Required Output Units:\n{constraints}\n\n"
        f"Required Output Variable Names (must appear in claims or design_variables): {required_vars}\n"
        f"Requested Deliverable Paths (include in deliverables_written): {deliverables}"
        f"{extra_obstacles}\n\n"
        "Respond with the complete JSON object matching the required schema."
    )


def _rank_key(rep: VerificationReport) -> tuple[int, int, float, int]:
    """Lexicographic safety ranking: full gate > fewer failures > smaller residual > soft passes."""
    return (
        1 if rep.all_hard_passed else 0,
        rep.hard_passed,
        -rep.unknown_count,
        -rep.total_normalized_residual,
    )


def _closure_passed_count(rep: VerificationReport) -> int:
    return sum(
        1
        for f in rep.findings
        if f.hard_or_soft == "hard"
        and f.law_category in ("conservation", "equilibrium", "clash", "deliverable")
        and f.status.value == "pass"
    )


def _is_strictly_better(candidate: VerificationReport, incumbent: VerificationReport) -> bool:
    """Returns True if candidate improves verified completeness, closure, or hard feasibility."""
    if candidate.all_hard_passed and not incumbent.all_hard_passed:
        return True
    # Resolving UNKNOWN / missing variables always improves verifiability
    if candidate.unknown_count < incumbent.unknown_count:
        return True
    if candidate.unknown_count > incumbent.unknown_count:
        return False
    # Improving physical conservation / clash closure beats spurious unclosed passes
    cand_closure = _closure_passed_count(candidate)
    inc_closure = _closure_passed_count(incumbent)
    if cand_closure > inc_closure:
        return True
    if cand_closure < inc_closure:
        return False
    if candidate.hard_passed > incumbent.hard_passed:
        return True
    if candidate.hard_passed < incumbent.hard_passed:
        return False
    return candidate.total_normalized_residual < incumbent.total_normalized_residual - 1e-6


def merge_candidate_patch(incumbent: CandidateDraft, patch: CandidateDraft) -> CandidateDraft:
    """Merges a targeted repair response into the incumbent while syncing claims & variables."""
    if not patch.claims and not patch.design_variables and not patch.routing_boxes:
        return incumbent

    merged_design = dict(incumbent.design_variables)
    merged_design.update(patch.design_variables)

    merged_claims = {c.variable: c.model_copy(deep=True) for c in incumbent.claims}
    for c in patch.claims:
        merged_claims[c.variable] = c.model_copy(deep=True)
    # Keep claims synced to updated design_variables so stale Attempt-1 values never shadow repairs
    for k, v in merged_design.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool) and k in merged_claims:
            merged_claims[k].value = float(v)

    merged_boxes = patch.routing_boxes if patch.routing_boxes else incumbent.routing_boxes
    merged_deliverables = sorted(
        set(incumbent.deliverables_written) | set(patch.deliverables_written)
    )
    merged_assumptions = patch.assumptions or incumbent.assumptions
    merged_final = {**incumbent.final_answer, **patch.final_answer}

    return CandidateDraft(
        claims=list(merged_claims.values()),
        design_variables=merged_design,
        routing_boxes=merged_boxes,
        deliverables_written=merged_deliverables,
        assumptions=merged_assumptions,
        final_answer=merged_final,
        summary=patch.summary or incumbent.summary,
        raw_text=patch.raw_text,
    )


async def run_harness_arm(
    arm: str,
    task_spec: dict[str, Any],
    client: ChatModelClient,
    *,
    call_budget: int = 4,
    timeout_sec: float = 120.0,
    strict_non_regression: bool = True,
) -> tuple[CandidateDraft, CandidateDraft, list[AttemptRecord], bool]:
    """Executes one ablation arm (`direct_answer`, `blind_retry`, `checkable_harness`).

    Returns `(initial_draft, final_selected_draft, attempts, timed_out)`.
    """
    predicates: list[ConstraintPredicate] = extract_constraint_ledger(task_spec)
    task_inputs = task_spec.get("task_inputs") or {
        "given": task_spec.get("given") or {},
        "conservation_laws": task_spec.get("conservation_laws") or [],
        "obstacles": task_spec.get("obstacles") or [],
    }
    prompt = build_task_prompt(task_spec)
    messages: list[dict[str, str]] = [
        {"role": "system", "content": SOLVER_SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]

    effective_budget = 1 if arm == "direct_answer" else max(1, call_budget)
    attempts: list[AttemptRecord] = []
    start_ts = time.monotonic()
    timed_out = False

    # Call 1: Initial Draft
    resp1 = await client.complete(messages, temperature=0.0)
    initial_draft = extract_candidate_draft(resp1.content)
    initial_report = verify_candidate(initial_draft, predicates, task_inputs)
    incumbent_draft = initial_draft
    incumbent_report = initial_report

    attempts.append(
        AttemptRecord(
            attempt_index=1,
            parent_hash=None,
            candidate_hash=initial_report.candidate_hash,
            hard_passed_before=0,
            hard_passed_after=initial_report.hard_passed,
            accepted=True,
            prompt_tokens=resp1.prompt_tokens,
            completion_tokens=resp1.completion_tokens,
            latency_sec=resp1.latency_sec,
            verification=initial_report,
        )
    )

    if arm == "direct_answer":
        return initial_draft, incumbent_draft, attempts, timed_out

    if arm == "checkable_harness" and initial_report.all_hard_passed:
        return initial_draft, incumbent_draft, attempts, timed_out

    messages.append({"role": "assistant", "content": resp1.content})

    for step in range(2, effective_budget + 1):
        if time.monotonic() - start_ts >= timeout_sec:
            timed_out = True
            break

        cert: ConflictCertificate | None = None
        if arm == "blind_retry":
            followup = (
                "Review your engineering solution critically from scratch. "
                "Check all calculations, unit conversions, conservation equations, "
                "and constraints, and provide your improved JSON solution."
            )
        else:
            present_vars = set(incumbent_draft.design_variables.keys()) | {
                c.variable for c in incumbent_draft.claims if c.value is not None
            }
            cert = build_conflict_certificate(
                step - 1,
                incumbent_report,
                required_variables=list(task_spec.get("required_variables") or []),
                present_variables=present_vars,
            )
            followup = cert.repair_instruction

        messages.append({"role": "user", "content": followup})
        resp = await client.complete(messages, temperature=0.0)
        messages.append({"role": "assistant", "content": resp.content})

        raw_patch = extract_candidate_draft(resp.content)
        candidate_draft = (
            merge_candidate_patch(incumbent_draft, raw_patch)
            if arm == "checkable_harness"
            else raw_patch
        )
        candidate_report = verify_candidate(candidate_draft, predicates, task_inputs)

        prev_passed_ids = {
            f.predicate_id
            for f in incumbent_report.findings
            if f.hard_or_soft == "hard" and f.status.value == "pass"
        }
        new_passed_ids = {
            f.predicate_id
            for f in candidate_report.findings
            if f.hard_or_soft == "hard" and f.status.value == "pass"
        }
        newly_failed = sorted(prev_passed_ids - new_passed_ids)
        repaired_ids = sorted(new_passed_ids - prev_passed_ids)

        accepted = True
        rollback_reason: str | None = None
        if arm == "checkable_harness" and strict_non_regression:
            completeness_improved = candidate_report.unknown_count < incumbent_report.unknown_count
            closure_improved = _closure_passed_count(candidate_report) > _closure_passed_count(incumbent_report)
            if newly_failed and not (completeness_improved or closure_improved):
                accepted = False
                rollback_reason = (
                    f"Rollback: patch regressed previously verified constraint(s): {', '.join(newly_failed)}"
                )
            elif not _is_strictly_better(candidate_report, incumbent_report):
                accepted = False
                rollback_reason = (
                    "Rollback: patch did not reduce hard constraint violations or normalized residual."
                )

        if accepted:
            parent_hash = incumbent_report.candidate_hash
            incumbent_draft = candidate_draft
            incumbent_report = candidate_report
        else:
            parent_hash = incumbent_report.candidate_hash

        attempts.append(
            AttemptRecord(
                attempt_index=step,
                parent_hash=parent_hash,
                candidate_hash=candidate_report.candidate_hash,
                target_constraint_ids=cert.failed_predicates if cert else [],
                patch_fields=sorted(raw_patch.design_variables.keys()),
                hard_passed_before=attempts[-1].hard_passed_after,
                hard_passed_after=candidate_report.hard_passed,
                newly_failed_ids=newly_failed,
                repaired_ids=repaired_ids,
                accepted=accepted,
                rollback_reason=rollback_reason,
                prompt_tokens=resp.prompt_tokens,
                completion_tokens=resp.completion_tokens,
                latency_sec=resp.latency_sec,
                certificate=cert,
                verification=candidate_report,
            )
        )

        if arm == "checkable_harness" and incumbent_report.all_hard_passed:
            break

    return initial_draft, incumbent_draft, attempts, timed_out


def format_verification_summary(report: VerificationReport) -> str:
    """Formats a human-readable engineering verification ledger."""
    lines = [
        (
            f"Candidate `{report.candidate_hash}` | Hard Gate G={report.hard_gate_G} "
            f"({report.hard_passed}/{report.hard_total} hard, {report.soft_passed}/{report.soft_total} soft, "
            f"unknown={report.unknown_count}, p={report.constraint_fraction_p:.3f})"
        )
    ]
    for f in report.findings:
        tag = f.status.value.upper()
        lines.append(f"  [{tag}] {f.predicate_id} ({f.step_id}): {f.message}")
    return "\n".join(lines)
