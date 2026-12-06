"""Transactional Checkable Verification-and-Repair Loop and Paired Comparison Arms."""

from __future__ import annotations

import asyncio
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
from ple_checkable.verifier import (
    _given_numeric_map,
    build_conflict_certificate,
    expand_coupled_variables,
    resolve_quantity_in_unit,
    verify_candidate,
)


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


def extract_task_inputs(task_spec: dict[str, Any]) -> dict[str, Any]:
    """Builds canonical immutable `task_inputs` consistently across harness and scoring."""
    raw_ti = task_spec.get("task_inputs")
    if isinstance(raw_ti, dict):
        return {
            "given": raw_ti.get("given") or task_spec.get("given") or {},
            "conservation_laws": raw_ti.get("conservation_laws") or task_spec.get("conservation_laws") or [],
            "obstacles": raw_ti.get("obstacles") or task_spec.get("obstacles") or [],
            "known_constants": raw_ti.get("known_constants") or task_spec.get("known_constants") or {},
        }
    return {
        "given": task_spec.get("given") or {},
        "conservation_laws": task_spec.get("conservation_laws") or [],
        "obstacles": task_spec.get("obstacles") or [],
        "known_constants": task_spec.get("known_constants") or {},
    }


def build_task_prompt(task_spec: dict[str, Any]) -> str:
    """Formats a self-contained engineering prompt aligned with canonical `extract_task_inputs`."""
    ti = extract_task_inputs(task_spec)
    given = json.dumps(ti.get("given") or {}, indent=2)
    laws = ti.get("conservation_laws") or []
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
    obstacles = ti.get("obstacles") or []
    constants = ti.get("known_constants") or {}
    obj = task_spec.get("objective") or {}
    extra_laws = (
        f"\nGoverning Conservation & Balance Laws:\n{json.dumps(laws, indent=2)}"
        if laws
        else ""
    )
    extra_consts = (
        f"\nKnown Physical Constants:\n{json.dumps(constants, indent=2)}"
        if constants
        else ""
    )
    extra_obstacles = (
        f"\nFixed Obstacles (3D AABB coordinates in m):\n{json.dumps(obstacles, indent=2)}"
        if obstacles
        else ""
    )
    obj_note = ""
    if obj and obj.get("variable"):
        obj_note = (
            f"\nOptimization Objective (secondary to satisfying ALL hard constraints): "
            f"{obj.get('kind', 'minimize')} `{obj['variable']}` as tightly as feasible "
            f"(while keeping 100% hard-gate compliance)."
        )
    return (
        f"Title: {task_spec['title']}\n"
        f"Discipline: {task_spec['domain']}\n\n"
        f"Problem Statement:\n{task_spec['prompt']}\n\n"
        f"Given Inputs (immutable):\n{given}\n\n"
        f"Governing Constraints & Required Output Units:\n{constraints}"
        f"{extra_laws}{extra_consts}\n\n"
        f"Required Output Variable Names (must appear in claims or design_variables): {required_vars}\n"
        f"Requested Deliverable Paths (include in deliverables_written): {deliverables}"
        f"{extra_obstacles}{obj_note}\n\n"
        "Respond with the complete JSON object matching the required schema."
    )


def _closure_passed_count(rep: VerificationReport) -> int:
    return sum(
        1
        for f in rep.findings
        if not f.is_auxiliary
        and f.hard_or_soft == "hard"
        and f.law_category in ("conservation", "equilibrium", "clash", "deliverable")
        and f.status.value == "pass"
    )


def _compute_objective_o_prime(draft: CandidateDraft, task_spec: dict[str, Any]) -> float:
    obj = task_spec.get("objective") or {}
    if not obj:
        return 1.0
    var = str(obj.get("variable") or "")
    optimal = float(obj.get("optimal", 0.0))
    naive = float(obj.get("naive", 0.0))
    target_unit = str(obj.get("unit") or "")
    if not target_unit:
        for c in task_spec.get("constraints") or []:
            if c.get("quantity") == var and c.get("unit"):
                target_unit = str(c["unit"])
                break

    claim_by_var = {c.variable: c for c in draft.claims}
    givens = _given_numeric_map(extract_task_inputs(task_spec))
    num, _, err, _ = resolve_quantity_in_unit(
        var,
        target_unit,
        draft,
        claim_by_var,
        givens,
        require_explicit_unit=False,
    )
    if err is not None or num is None:
        return 0.0

    if num > 0 and optimal > 0 and naive > 0:
        if obj.get("kind") == "minimize":
            o_raw = min(1.0, optimal / num)
            o_naive = min(0.99, optimal / naive)
            return max(0.0, min(1.0, (o_raw - o_naive) / max(1.0 - o_naive, 1e-6)))
        o_raw = min(1.0, num / optimal)
        o_naive = min(0.99, naive / optimal)
        return max(0.0, min(1.0, (o_raw - o_naive) / max(1.0 - o_naive, 1e-6)))
    return 0.0


def _worst_hard_margin(rep: VerificationReport) -> float | None:
    margins = [
        f.signed_margin
        for f in rep.findings
        if not f.is_auxiliary and f.hard_or_soft == "hard" and f.signed_margin is not None
    ]
    return min(margins) if margins else None


def _is_strictly_better(
    candidate: VerificationReport,
    incumbent: VerificationReport,
    *,
    candidate_o_prime: float = 0.0,
    incumbent_o_prime: float = 0.0,
) -> bool:
    """Returns True if candidate improves hard feasibility, completeness, closure, residual, or feasible O'."""
    if candidate.all_hard_passed and not incumbent.all_hard_passed:
        return True
    if not candidate.all_hard_passed and incumbent.all_hard_passed:
        return False
    if candidate.all_hard_passed and incumbent.all_hard_passed:
        return candidate_o_prime > incumbent_o_prime + 1e-4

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


def _merge_routing_boxes(
    incumbent_boxes: list[dict[str, Any]], patch_boxes: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    if not patch_boxes:
        return incumbent_boxes
    if not incumbent_boxes or len(patch_boxes) >= len(incumbent_boxes):
        return patch_boxes
    # Preserve untouched systems when a partial patch supplies fewer boxes
    merged_by_key: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for idx, b in enumerate(incumbent_boxes):
        k = str(b.get("id") or b.get("system") or f"box_{idx}")
        merged_by_key[k] = dict(b)
        order.append(k)
    for idx, b in enumerate(patch_boxes):
        k = str(b.get("id") or b.get("system") or f"box_{idx}")
        if k not in merged_by_key:
            order.append(k)
        merged_by_key[k] = dict(b)
    return [merged_by_key[k] for k in order]


def merge_candidate_patch(incumbent: CandidateDraft, patch: CandidateDraft) -> CandidateDraft:
    """Merges a targeted repair response into the incumbent while syncing claims & variables."""
    if (
        not patch.claims
        and not patch.design_variables
        and not patch.routing_boxes
        and not patch.deliverables_written
        and not patch.final_answer
    ):
        return incumbent

    merged_design = dict(incumbent.design_variables)
    merged_design.update(patch.design_variables)
    patch_dv_keys = set(patch.design_variables.keys())

    # Preserve pre-existing duplicate claims in incumbent AND intra-patch duplicates cleanly
    patch_claims_by_var: dict[str, list[QuantityClaim]] = {}
    for c in patch.claims:
        patch_claims_by_var.setdefault(c.variable, []).append(c.model_copy(deep=True))

    merged_claims_by_var: dict[str, list[QuantityClaim]] = {}
    for c in incumbent.claims:
        merged_claims_by_var.setdefault(c.variable, []).append(c.model_copy(deep=True))
    for var_name, c_list in patch_claims_by_var.items():
        merged_claims_by_var[var_name] = c_list
        # Only propagate claims-only fixes into design_variables when patch omitted that variable from design_variables
        if len(c_list) == 1 and var_name not in patch_dv_keys and c_list[0].value is not None:
            merged_design[var_name] = float(c_list[0].value)
            if c_list[0].unit:
                merged_design[f"{var_name}_unit"] = c_list[0].unit

    # Only sync design_variables into inherited incumbent claims (k NOT explicitly claimed in patch.claims)
    # so raw patch contradictions between patch.claims[k] and patch.design_variables[k] remain intact!
    patch_claim_vars = set(patch_claims_by_var.keys())
    for k in patch_dv_keys:
        if k.endswith("_unit") or k in patch_claim_vars:
            continue
        v = merged_design.get(k)
        c_list = merged_claims_by_var.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and c_list and len(c_list) == 1:
            dv_unit = str(patch.design_variables.get(f"{k}_unit") or "")
            if dv_unit:
                c_list[0].unit = dv_unit
            c_list[0].value = float(v)

    merged_claims = [c for c_list in merged_claims_by_var.values() for c in c_list]

    merged_boxes = _merge_routing_boxes(incumbent.routing_boxes, patch.routing_boxes)
    merged_deliverables = sorted(
        set(incumbent.deliverables_written) | set(patch.deliverables_written)
    )
    merged_assumptions = patch.assumptions or incumbent.assumptions
    merged_final = {**incumbent.final_answer, **patch.final_answer}

    return CandidateDraft(
        claims=merged_claims,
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
    initial_response: ModelResponse | None = None,
    use_certificates: bool = True,
    enable_objective_polish: bool = True,
) -> tuple[CandidateDraft, CandidateDraft, list[AttemptRecord], bool]:
    """Executes one ablation arm (`direct_answer`, `blind_retry`, `checkable_harness`, `checkable_no_rollback`).

    Supports `initial_response` injection so all arms can fork cleanly from the identical Call-1 sample.
    Returns `(initial_draft, final_selected_draft, attempts, timed_out)`.
    """
    predicates: list[ConstraintPredicate] = extract_constraint_ledger(task_spec)
    task_inputs = extract_task_inputs(task_spec)
    prompt = build_task_prompt(task_spec)
    base_messages: list[dict[str, str]] = [
        {"role": "system", "content": SOLVER_SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]

    effective_budget = 1 if arm == "direct_answer" else max(1, call_budget)
    attempts: list[AttemptRecord] = []
    start_ts = time.monotonic()
    timed_out = False

    # Call 1: Initial Draft (forked when `initial_response` is supplied)
    if initial_response is not None:
        resp1 = initial_response
    else:
        try:
            resp1 = await asyncio.wait_for(
                client.complete(base_messages, temperature=0.0),
                timeout=max(1.0, timeout_sec),
            )
        except TimeoutError:
            empty = CandidateDraft()
            return empty, empty, attempts, True

    initial_draft = extract_candidate_draft(resp1.content)
    initial_report = verify_candidate(initial_draft, predicates, task_inputs)
    incumbent_draft = initial_draft
    incumbent_report = initial_report
    incumbent_o_prime = _compute_objective_o_prime(incumbent_draft, task_spec) if incumbent_report.all_hard_passed else 0.0

    attempts.append(
        AttemptRecord(
            attempt_index=1,
            parent_hash=None,
            candidate_hash=initial_report.candidate_hash,
            hard_passed_before=0,
            hard_passed_after=initial_report.hard_passed,
            parent_residual=None,
            candidate_residual=initial_report.total_normalized_residual,
            parent_worst_margin=None,
            candidate_worst_margin=_worst_hard_margin(initial_report),
            accepted=True,
            prompt_tokens=resp1.prompt_tokens,
            completion_tokens=resp1.completion_tokens,
            latency_sec=resp1.latency_sec,
            verification=initial_report,
            candidate=initial_draft.model_copy(update={"raw_text": ""}),
        )
    )

    if arm == "direct_answer":
        return initial_draft, incumbent_draft, attempts, timed_out

    is_checkable_arm = arm in ("checkable_harness", "checkable_no_rollback")
    use_rollback = strict_non_regression and arm == "checkable_harness"

    # Early-stop if all hard gates pass AND objective is already well-optimized (or no objective spec)
    needs_objective_polish = (
        enable_objective_polish
        and bool(task_spec.get("objective"))
        and incumbent_report.all_hard_passed
        and incumbent_o_prime < 0.25
        and effective_budget > 1
    )
    if is_checkable_arm and initial_report.all_hard_passed and not needs_objective_polish:
        return initial_draft, incumbent_draft, attempts, timed_out

    accepted_messages = [*base_messages, {"role": "assistant", "content": resp1.content}]
    blind_messages = list(accepted_messages)
    rejected_notes: list[str] = []

    for step in range(2, effective_budget + 1):
        elapsed = time.monotonic() - start_ts
        remaining = timeout_sec - elapsed
        if remaining <= 0.25:
            timed_out = True
            break

        cert: ConflictCertificate | None = None
        hist_messages = accepted_messages if (is_checkable_arm and use_rollback) else blind_messages
        if arm == "blind_retry" or not use_certificates:
            followup = (
                "Review your engineering solution critically from scratch. "
                "Check all calculations, unit conversions, conservation equations, "
                "and constraints, and provide your improved JSON solution."
            )
            call_messages = [*hist_messages, {"role": "user", "content": followup}]
        elif incumbent_report.all_hard_passed and task_spec.get("objective"):
            obj = task_spec["objective"]
            obj_var = obj["variable"]
            followup = (
                f"All hard constraints PASS (G=1), but optimization objective `{obj_var}` is currently suboptimal "
                f"(normalized objective O'={incumbent_o_prime:.3f}).\n"
                f"Bounded Optimization Round {step - 1}: {obj.get('kind', 'minimize')} `{obj_var}` further "
                f"while preserving ALL hard constraints, conservation laws, and deliverables.\n"
                "Return updated JSON with patched `claims`, `design_variables`, `routing_boxes`, and `final_answer`."
            )
            call_messages = [*accepted_messages, {"role": "user", "content": followup}]
        else:
            present_vars = set(incumbent_draft.design_variables.keys()) | {
                c.variable for c in incumbent_draft.claims if c.value is not None
            }
            cert = build_conflict_certificate(
                step - 1,
                incumbent_report,
                required_variables=list(task_spec.get("required_variables") or []),
                present_variables=present_vars,
                task_inputs=task_inputs,
                predicates=predicates,
                draft=incumbent_draft,
            )
            rollback_prefix = "\n".join(rejected_notes[-2:])
            followup = (
                (f"{rollback_prefix}\n\n" if rollback_prefix else "")
                + cert.repair_instruction
            )
            call_messages = [*accepted_messages, {"role": "user", "content": followup}]

        try:
            resp = await asyncio.wait_for(
                client.complete(call_messages, temperature=0.0),
                timeout=max(0.5, remaining),
            )
        except TimeoutError:
            timed_out = True
            break

        raw_patch = extract_candidate_draft(resp.content)
        candidate_draft = (
            merge_candidate_patch(incumbent_draft, raw_patch)
            if is_checkable_arm
            else raw_patch
        )
        candidate_report = verify_candidate(candidate_draft, predicates, task_inputs)
        candidate_o_prime = (
            _compute_objective_o_prime(candidate_draft, task_spec)
            if candidate_report.all_hard_passed
            else 0.0
        )

        prev_passed_ids = {
            f.predicate_id
            for f in incumbent_report.findings
            if not f.is_auxiliary and f.hard_or_soft == "hard" and f.status.value == "pass"
        }
        new_passed_ids = {
            f.predicate_id
            for f in candidate_report.findings
            if not f.is_auxiliary and f.hard_or_soft == "hard" and f.status.value == "pass"
        }
        newly_failed = sorted(prev_passed_ids - new_passed_ids)
        repaired_ids = sorted(new_passed_ids - prev_passed_ids)

        hard_before = incumbent_report.hard_passed
        parent_hash = incumbent_report.candidate_hash
        parent_res = incumbent_report.total_normalized_residual
        parent_margin = _worst_hard_margin(incumbent_report)
        cand_margin = _worst_hard_margin(candidate_report)

        accepted = True
        rollback_reason: str | None = None
        if is_checkable_arm and use_rollback:
            completeness_improved = candidate_report.unknown_count < incumbent_report.unknown_count
            closure_improved = _closure_passed_count(candidate_report) > _closure_passed_count(incumbent_report)
            # Only permit downstream predicate revelation when completeness or closure strictly improved
            # AND newly failed predicates fall within the coupled dependency component of repaired laws/variables.
            repaired_findings = [
                f for f in candidate_report.findings if f.predicate_id in set(repaired_ids)
            ]
            repaired_closure_vars = expand_coupled_variables(
                repaired_findings, predicates, task_inputs
            )
            unrelated_newly_failed = [
                pid
                for pid in newly_failed
                if not any(
                    (set(f.dependent_variables) & repaired_closure_vars)
                    for f in candidate_report.findings
                    if f.predicate_id == pid
                )
            ]

            if incumbent_report.all_hard_passed and not candidate_report.all_hard_passed:
                accepted = False
                rollback_reason = (
                    f"Rollback: optimization proposal violated hard gate(s): {', '.join(newly_failed) or 'hard gate'}."
                )
            elif newly_failed and (unrelated_newly_failed or not (completeness_improved or closure_improved)):
                accepted = False
                rollback_reason = (
                    f"Rollback: patch regressed previously verified constraint(s): {', '.join(newly_failed)}"
                )
            elif not _is_strictly_better(
                candidate_report,
                incumbent_report,
                candidate_o_prime=candidate_o_prime,
                incumbent_o_prime=incumbent_o_prime,
            ):
                accepted = False
                rollback_reason = (
                    f"Rollback: patch did not improve feasibility/residual "
                    f"(candidate residual={candidate_report.total_normalized_residual:.3f} vs retained parent {parent_res:.3f})."
                )

        if accepted:
            incumbent_draft = candidate_draft
            incumbent_report = candidate_report
            incumbent_o_prime = candidate_o_prime
            accepted_messages = [
                *accepted_messages,
                {"role": "user", "content": followup},
                {"role": "assistant", "content": resp.content},
            ]
            rejected_notes.clear()
        else:
            # Restore accepted context cleanly while warning against repeating rejected mutations
            rejected_notes.append(
                f"[Previous proposal `{candidate_report.candidate_hash}` was ROLLED BACK to accepted parent `{parent_hash}`: "
                f"{rollback_reason} Do NOT repeat those values.]"
            )

        blind_messages = [
            *blind_messages,
            {"role": "user", "content": followup},
            {"role": "assistant", "content": resp.content},
        ]

        attempts.append(
            AttemptRecord(
                attempt_index=step,
                parent_hash=parent_hash,
                candidate_hash=candidate_report.candidate_hash,
                target_constraint_ids=cert.failed_predicates if cert else [],
                patch_fields=sorted(raw_patch.design_variables.keys()),
                hard_passed_before=hard_before,
                hard_passed_after=candidate_report.hard_passed,
                parent_residual=parent_res,
                candidate_residual=candidate_report.total_normalized_residual,
                parent_worst_margin=parent_margin,
                candidate_worst_margin=cand_margin,
                newly_failed_ids=newly_failed,
                repaired_ids=repaired_ids,
                accepted=accepted,
                rollback_reason=rollback_reason,
                prompt_tokens=resp.prompt_tokens,
                completion_tokens=resp.completion_tokens,
                latency_sec=resp.latency_sec,
                certificate=cert,
                verification=candidate_report,
                candidate=candidate_draft.model_copy(update={"raw_text": ""}),
            )
        )

        if is_checkable_arm and incumbent_report.all_hard_passed:
            # Stop immediately once hard gates pass and either objective is strong or we already spent polish
            if not task_spec.get("objective") or incumbent_o_prime >= 0.25 or step >= 2:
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
