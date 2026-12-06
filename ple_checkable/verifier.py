"""Deterministic physics, dimensional, conservation, boundary, and clash verifier."""

from __future__ import annotations

import ast
import hashlib
import json
import math
import operator
from typing import Any

from ple_checkable.models import (
    CandidateDraft,
    ConflictCertificate,
    ConstraintPredicate,
    HardGateStatus,
    QuantityClaim,
    VerificationFinding,
    VerificationReport,
)
from ple_checkable.units import (
    UnitConversionError,
    convert_value,
    detect_common_scale_error,
    format_dim,
    parse_unit,
)

CHECKER_VERSION = "0.7.0"

_SAFE_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
}
_SAFE_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_SAFE_FUNCS = {
    "sqrt": math.sqrt,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "abs": abs,
    "min": min,
    "max": max,
    "log": math.log,
    "log10": math.log10,
    "exp": math.exp,
    "ceil": math.ceil,
    "floor": math.floor,
    "pi": math.pi,
}
_BUILTINS = {"pi", "e", *(_SAFE_FUNCS.keys())}


def _normalize_formula_expr(expr: str) -> str:
    if ";" in expr:
        expr = expr.split(";")[-1]
    if "=" in expr and "==" not in expr and "<=" not in expr and ">=" not in expr:
        expr = expr.split("=")[-1]
    return expr.strip().replace("^", "**").replace("'", "_prime")


def extract_formula_symbols(expr: str) -> set[str]:
    """Extracts identifier symbols referenced by an algebraic formula safely via AST."""
    if not expr or not expr.strip():
        return set()
    syms: set[str] = set()
    parts = [p.strip() for p in expr.split(";") if p.strip()]
    for part in parts:
        segs = part.split("=") if ("=" in part and "==" not in part and "<=" not in part and ">=" not in part) else [part]
        for seg in segs:
            norm = seg.strip().replace("^", "**").replace("'", "_prime")
            if not norm:
                continue
            try:
                tree = ast.parse(norm, mode="eval")
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and node.id not in _BUILTINS:
                    syms.add(node.id)
    return syms


def safe_eval_formula(expr: str, env: dict[str, float]) -> float:
    """Safely evaluates an algebraic formula AST using only numerical inputs and math ops."""
    if not expr or not expr.strip():
        raise ValueError("Empty formula expression")
    norm = _normalize_formula_expr(expr)
    try:
        tree = ast.parse(norm, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Invalid formula syntax: {exc.msg}") from exc
    return float(_eval_ast(tree.body, env))


def _eval_ast(node: ast.AST, env: dict[str, float]) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        val = float(node.value)
        if not math.isfinite(val):
            raise ValueError("Non-finite constant in formula")
        return val
    if isinstance(node, ast.Name):
        if node.id in env:
            val = float(env[node.id])
            if not math.isfinite(val):
                raise ValueError(f"Non-finite symbol in formula: {node.id}")
            return val
        if node.id == "pi":
            return math.pi
        if node.id == "e":
            return math.e
        raise ValueError(f"Undefined symbol in formula: {node.id}")
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARY:
        return float(_SAFE_UNARY[type(node.op)](_eval_ast(node.operand, env)))
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BINOPS:
        left = _eval_ast(node.left, env)
        right = _eval_ast(node.right, env)
        if isinstance(node.op, (ast.Div, ast.Mod)) and right == 0:
            raise ValueError("Division or modulo by zero in formula")
        try:
            res = float(_SAFE_BINOPS[type(node.op)](left, right))
        except (ZeroDivisionError, OverflowError, ValueError, TypeError) as exc:
            raise ValueError(f"Arithmetic error in formula: {exc}") from exc
        if not math.isfinite(res):
            raise ValueError("Non-finite intermediate in formula")
        return res
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        if node.keywords:
            raise ValueError(f"Keyword arguments disallowed in formula call `{node.func.id}`")
        fname = node.func.id
        if fname not in _SAFE_FUNCS or not callable(_SAFE_FUNCS[fname]):
            raise ValueError(f"Unsupported function call: {fname}")
        args = [_eval_ast(a, env) for a in node.args]
        try:
            res = float(_SAFE_FUNCS[fname](*args))
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"Function `{fname}` evaluation error: {exc}") from exc
        if not math.isfinite(res):
            raise ValueError(f"Non-finite function result in {fname}")
        return res
    raise ValueError(f"Disallowed AST node in formula: {type(node).__name__}")


def hash_candidate(draft: CandidateDraft) -> str:
    """Computes a stable SHA-256 short digest over a candidate's structural payload."""
    payload = {
        "claims": [c.model_dump() for c in draft.claims],
        "design_variables": draft.design_variables,
        "routing_boxes": draft.routing_boxes,
        "deliverables_written": sorted(draft.deliverables_written),
        "final_answer": draft.final_answer,
    }
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:12]


def _given_numeric_map(task_inputs: dict[str, Any]) -> dict[str, tuple[float, str]]:
    """Extracts authoritative, immutable numeric task givens and constants."""
    givens: dict[str, tuple[float, str]] = {}
    for bucket in ("known_constants", "given"):
        raw_map = task_inputs.get(bucket) or {}
        if not isinstance(raw_map, dict):
            continue
        for k, v in raw_map.items():
            if isinstance(v, dict) and isinstance(v.get("value"), (int, float)) and not isinstance(v.get("value"), bool):
                givens[str(k)] = (float(v["value"]), str(v.get("unit") or ""))
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                givens[str(k)] = (float(v), "")
    return givens


def _resolve_raw_quantity(
    var_name: str,
    draft: CandidateDraft,
    claim_by_var: dict[str, QuantityClaim],
    givens: dict[str, tuple[float, str]],
) -> tuple[float | None, str, str, str, str, str]:
    """Unified value+unit resolver across immutable givens, design_variables, claims, and final_answer.

    Returns `(value, unit, step_id, temperature_mode, pressure_mode, source_kind)`.
    """
    claim = claim_by_var.get(var_name)
    if var_name in givens:
        gval, gunit = givens[var_name]
        return gval, gunit, "GIVEN", "unspecified", "unspecified", "given"

    if var_name in draft.design_variables:
        v = draft.design_variables[var_name]
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            unit = str(
                draft.design_variables.get(f"{var_name}_unit")
                or (claim.unit if claim is not None else "")
            )
            step_id = claim.step_id if claim is not None else "DESIGN"
            tmode = claim.temperature_mode if claim is not None else "unspecified"
            pmode = claim.pressure_mode if claim is not None else "unspecified"
            return float(v), unit, step_id, tmode, pmode, "design"

    if claim is not None and claim.value is not None:
        return (
            float(claim.value),
            claim.unit,
            claim.step_id,
            claim.temperature_mode,
            claim.pressure_mode,
            "claim",
        )

    if var_name in draft.final_answer:
        fa = draft.final_answer[var_name]
        if isinstance(fa, dict) and isinstance(fa.get("value"), (int, float)) and not isinstance(fa.get("value"), bool):
            return (
                float(fa["value"]),
                str(fa.get("unit") or ""),
                "FINAL",
                str(fa.get("temperature_mode") or "unspecified"),
                str(fa.get("pressure_mode") or "unspecified"),
                "final_answer",
            )
        if isinstance(fa, (int, float)) and not isinstance(fa, bool):
            return float(fa), "", "FINAL", "unspecified", "unspecified", "final_answer"

    return None, "", "DESIGN", "unspecified", "unspecified", "missing"


def resolve_quantity_in_unit(
    var_name: str,
    target_unit: str,
    draft: CandidateDraft,
    claim_by_var: dict[str, QuantityClaim],
    givens: dict[str, tuple[float, str]],
    *,
    require_explicit_unit: bool = False,
    fallback_src_unit: str = "",
) -> tuple[float | None, str, str | None, str]:
    """Resolves `var_name` and converts into `target_unit` via ONE canonical path.

    Returns `(converted_value, step_id, error_message, resolved_source_unit)`.
    """
    raw_val, src_unit, step_id, temp_mode, press_mode, source_kind = _resolve_raw_quantity(
        var_name, draft, claim_by_var, givens
    )
    if not src_unit and fallback_src_unit and source_kind != "given":
        src_unit = fallback_src_unit
    if raw_val is None or not math.isfinite(raw_val):
        return None, step_id, f"Missing or non-finite value for `{var_name}`", ""

    if target_unit:
        try:
            target_def = parse_unit(target_unit)
        except UnitConversionError as exc:
            return None, step_id, str(exc), src_unit
        if source_kind != "given" and require_explicit_unit and target_def.dim != (0, 0, 0, 0, 0) and not src_unit:
            return (
                None,
                step_id,
                f"Explicit unit required for dimensional `{var_name}` from {source_kind} (expected {target_unit})",
                "",
            )
        eff_src = src_unit or target_unit
        try:
            parse_unit(eff_src)
        except UnitConversionError as exc:
            return None, step_id, str(exc), eff_src
        if eff_src != target_unit or temp_mode != "unspecified" or press_mode != "unspecified":
            try:
                converted = convert_value(
                    raw_val,
                    eff_src,
                    target_unit,
                    temperature_mode=temp_mode,
                    pressure_mode=press_mode,
                )
                return converted, step_id, None, target_unit
            except UnitConversionError as exc:
                return None, step_id, str(exc), eff_src
        return raw_val, step_id, None, eff_src

    if src_unit:
        try:
            parse_unit(src_unit)
        except UnitConversionError as exc:
            return None, step_id, str(exc), src_unit
    return raw_val, step_id, None, src_unit


def _check_immutable_givens(
    draft: CandidateDraft,
    claim_by_var: dict[str, QuantityClaim],
    givens: dict[str, tuple[float, str]],
) -> list[VerificationFinding]:
    """Rejects candidate mutations (design_variables, claims, or final_answer) of immutable givens."""
    findings: list[VerificationFinding] = []
    for k, (gval, gunit) in givens.items():
        claim = claim_by_var.get(k)
        cand_samples: list[tuple[float, str, str, str, str]] = []
        if k in draft.design_variables:
            dv = draft.design_variables[k]
            if isinstance(dv, (int, float)) and not isinstance(dv, bool):
                dunit = str(
                    draft.design_variables.get(f"{k}_unit")
                    or (claim.unit if claim is not None else "")
                )
                cand_samples.append((
                    float(dv),
                    dunit,
                    claim.step_id if claim is not None else "DESIGN",
                    claim.temperature_mode if claim is not None else "unspecified",
                    claim.pressure_mode if claim is not None else "unspecified",
                ))
        if claim is not None and claim.value is not None:
            cand_samples.append((
                float(claim.value),
                claim.unit,
                claim.step_id,
                claim.temperature_mode,
                claim.pressure_mode,
            ))
        if k in draft.final_answer:
            fa = draft.final_answer[k]
            if isinstance(fa, dict) and isinstance(fa.get("value"), (int, float)) and not isinstance(fa.get("value"), bool):
                cand_samples.append((
                    float(fa["value"]),
                    str(fa.get("unit") or ""),
                    "FINAL",
                    str(fa.get("temperature_mode") or "unspecified"),
                    str(fa.get("pressure_mode") or "unspecified"),
                ))
            elif isinstance(fa, (int, float)) and not isinstance(fa, bool):
                cand_samples.append((float(fa), "", "FINAL", "unspecified", "unspecified"))

        for raw_cval, cand_unit, step_id, tmode, pmode in cand_samples:
            if not math.isfinite(raw_cval):
                findings.append(
                    VerificationFinding(
                        predicate_id=f"IMMUTABLE_GIVEN_{k}",
                        step_id=step_id,
                        law_category="boundary",
                        hard_or_soft="hard",
                        status=HardGateStatus.FAIL,
                        expected=f"{gval:.6g} {gunit}".strip(),
                        observed="non-finite value",
                        unit=gunit,
                        signed_margin=-1.0,
                        normalized_residual=2.0,
                        message=f"Candidate emitted non-finite value for immutable given `{k}`.",
                        dependent_variables=[k],
                    )
                )
                break
            cval = raw_cval
            if gunit and cand_unit:
                try:
                    cval = convert_value(
                        raw_cval, cand_unit, gunit, temperature_mode=tmode, pressure_mode=pmode
                    )
                except UnitConversionError as exc:
                    findings.append(
                        VerificationFinding(
                            predicate_id=f"IMMUTABLE_GIVEN_{k}",
                            step_id=step_id,
                            law_category="convention",
                            hard_or_soft="hard",
                            status=HardGateStatus.FAIL,
                            expected=f"{gval:.6g} {gunit}".strip(),
                            observed=f"{raw_cval:.6g} {cand_unit} ({exc})",
                            unit=gunit,
                            signed_margin=-1.0,
                            normalized_residual=2.0,
                            message=f"Candidate altered unit of immutable given `{k}`: {exc}",
                            dependent_variables=[k],
                        )
                    )
                    break
            scale = max(abs(gval), 1e-6)
            rel_err = abs(cval - gval) / scale
            if rel_err > 1e-4:
                findings.append(
                    VerificationFinding(
                        predicate_id=f"IMMUTABLE_GIVEN_{k}",
                        step_id=step_id,
                        law_category="boundary",
                        hard_or_soft="hard",
                        status=HardGateStatus.FAIL,
                        expected=f"{gval:.6g} {gunit}".strip(),
                        observed=f"{raw_cval:.6g} {cand_unit or gunit}".strip(),
                        unit=gunit,
                        signed_margin=-rel_err,
                        normalized_residual=min(2.0 + rel_err, 10.0),
                        message=(
                            f"Immutable task given `{k}` cannot be overwritten by candidate "
                            f"(expected {gval:.6g} {gunit}, candidate emitted {raw_cval:.6g} {cand_unit or gunit})."
                        ),
                        dependent_variables=[k],
                    )
                )
                break
    return findings


def _check_cross_representation_consistency(
    draft: CandidateDraft,
    pred_units: dict[str, str],
) -> list[VerificationFinding]:
    """Fails closed on duplicate claims, non-finite candidate values, or cross-channel contradictions."""
    claims_by_var: dict[str, list[QuantityClaim]] = {}
    for c in draft.claims:
        claims_by_var.setdefault(c.variable, []).append(c)

    keys: set[str] = set(claims_by_var.keys()) | {
        k for k in draft.design_variables if not str(k).endswith("_unit")
    } | {k for k in draft.final_answer if not str(k).endswith("_unit")}

    findings: list[VerificationFinding] = []
    for k in sorted(keys):
        samples: list[tuple[str, float, str, str, str, str]] = []
        nonfinite_err: str | None = None
        for idx_c, c in enumerate(claims_by_var.get(k, [])):
            if c.value is not None:
                if not math.isfinite(float(c.value)):
                    nonfinite_err = f"Non-finite value in claim[{idx_c}] `{k}`"
                    break
                samples.append((f"claim[{idx_c}]" if len(claims_by_var[k]) > 1 else "claim", float(c.value), c.unit, c.step_id, c.temperature_mode, c.pressure_mode))
        if k in draft.design_variables:
            dv = draft.design_variables[k]
            if isinstance(dv, (int, float)) and not isinstance(dv, bool):
                if not math.isfinite(float(dv)):
                    nonfinite_err = f"Non-finite value in design_variables `{k}`"
                else:
                    du = str(draft.design_variables.get(f"{k}_unit") or "")
                    samples.append(("design_variables", float(dv), du, "DESIGN", "unspecified", "unspecified"))
        if k in draft.final_answer:
            fa = draft.final_answer[k]
            if isinstance(fa, dict) and isinstance(fa.get("value"), (int, float)) and not isinstance(fa.get("value"), bool):
                if not math.isfinite(float(fa["value"])):
                    nonfinite_err = f"Non-finite value in final_answer `{k}`"
                else:
                    samples.append((
                        "final_answer",
                        float(fa["value"]),
                        str(fa.get("unit") or ""),
                        "FINAL",
                        str(fa.get("temperature_mode") or "unspecified"),
                        str(fa.get("pressure_mode") or "unspecified"),
                    ))
            elif isinstance(fa, (int, float)) and not isinstance(fa, bool):
                if not math.isfinite(float(fa)):
                    nonfinite_err = f"Non-finite value in final_answer `{k}`"
                else:
                    samples.append(("final_answer", float(fa), "", "FINAL", "unspecified", "unspecified"))

        if nonfinite_err:
            findings.append(
                VerificationFinding(
                    predicate_id=f"CONSISTENCY_{k}",
                    step_id="CONSISTENCY",
                    law_category="boundary",
                    hard_or_soft="hard",
                    status=HardGateStatus.FAIL,
                    expected=f"finite value for `{k}`",
                    observed=nonfinite_err,
                    unit=pred_units.get(k, ""),
                    signed_margin=-1.0,
                    normalized_residual=2.0,
                    message=nonfinite_err,
                    dependent_variables=[k],
                )
            )
            continue

        if len(samples) < 2:
            continue

        # Anchor on first explicit unit if any, else predicate unit
        anchor_src, anchor_raw, anchor_u, anchor_step, anchor_tm, anchor_pm = samples[0]
        target_u = anchor_u or next((s[2] for s in samples if s[2]), "") or pred_units.get(k, "")
        try:
            if anchor_u and target_u and (anchor_u != target_u or anchor_tm != "unspecified" or anchor_pm != "unspecified"):
                anchor_val = convert_value(anchor_raw, anchor_u, target_u, temperature_mode=anchor_tm, pressure_mode=anchor_pm)
            else:
                anchor_val = anchor_raw
        except UnitConversionError as exc:
            findings.append(
                VerificationFinding(
                    predicate_id=f"CONSISTENCY_{k}",
                    step_id=anchor_step,
                    law_category="dimensional",
                    hard_or_soft="hard",
                    status=HardGateStatus.FAIL,
                    expected=f"consistent units for `{k}` ({target_u})",
                    observed=f"{anchor_src}: {anchor_raw:.6g} {anchor_u} ({exc})",
                    unit=target_u,
                    signed_margin=-1.0,
                    normalized_residual=2.0,
                    message=f"Cross-representation unit mismatch for `{k}` in {anchor_src}: {exc}",
                    dependent_variables=[k],
                )
            )
            continue

        for src_name, raw_v, u_s, step_s, tm_s, pm_s in samples[1:]:
            if u_s and target_u:
                try:
                    cmp_v = convert_value(raw_v, u_s, target_u, temperature_mode=tm_s, pressure_mode=pm_s)
                except UnitConversionError as exc:
                    findings.append(
                        VerificationFinding(
                            predicate_id=f"CONSISTENCY_{k}",
                            step_id=step_s,
                            law_category="dimensional",
                            hard_or_soft="hard",
                            status=HardGateStatus.FAIL,
                            expected=f"{anchor_src}: {anchor_val:.6g} {target_u}".strip(),
                            observed=f"{src_name}: {raw_v:.6g} {u_s} ({exc})",
                            unit=target_u,
                            signed_margin=-1.0,
                            normalized_residual=2.0,
                            message=f"Cross-representation unit mismatch for `{k}` between {anchor_src} and {src_name}: {exc}",
                            dependent_variables=[k],
                        )
                    )
                    break
            else:
                cmp_v = raw_v
            scale = max(abs(anchor_val), abs(cmp_v), 1e-6)
            rel_err = abs(cmp_v - anchor_val) / scale
            if rel_err > 0.015:
                findings.append(
                    VerificationFinding(
                        predicate_id=f"CONSISTENCY_{k}",
                        step_id=step_s,
                        law_category="conservation",
                        hard_or_soft="hard",
                        status=HardGateStatus.FAIL,
                        expected=f"{anchor_src}={anchor_val:.6g} {target_u}".strip(),
                        observed=f"{src_name}={raw_v:.6g} {u_s or target_u}".strip(),
                        unit=target_u,
                        signed_margin=-rel_err,
                        normalized_residual=min(1.0 + rel_err, 10.0),
                        message=(
                            f"Cross-representation contradiction for `{k}`: "
                            f"{anchor_src} reports {anchor_val:.6g} {target_u}, while {src_name} reports {raw_v:.6g} {u_s or target_u}."
                        ),
                        dependent_variables=[k],
                    )
                )
                break
    return findings


def verify_candidate(
    draft: CandidateDraft,
    predicates: list[ConstraintPredicate],
    task_inputs: dict[str, Any] | None = None,
) -> VerificationReport:
    """Deterministically verifies a `CandidateDraft` against immutable givens, laws, and predicates.

    Scored fraction `p` and hard gate `G` are computed strictly over the frozen task ledger
    (immutable given checks, declared conservation laws, and extracted task predicates),
    keeping auxiliary `FORMULA_*` self-consistency diagnostics invariant to commentary changes.
    """
    task_inputs = task_inputs or {}
    findings: list[VerificationFinding] = []
    claim_by_var: dict[str, QuantityClaim] = {c.variable: c for c in draft.claims}
    givens = _given_numeric_map(task_inputs)
    pred_units = {p.quantity: p.unit for p in predicates if p.unit}

    # 1. Immutable given & cross-representation integrity checks
    given_violations = _check_immutable_givens(draft, claim_by_var, givens)
    consistency_violations = _check_cross_representation_consistency(draft, pred_units)
    integrity_violations = given_violations + consistency_violations

    # 2. Check universal physics conservation / balance laws declared on task_inputs
    task_findings: list[VerificationFinding] = []
    for law_idx, law in enumerate(task_inputs.get("conservation_laws") or []):
        task_findings.append(
            _check_conservation_law(law_idx, law, draft, claim_by_var, task_inputs, givens, pred_units)
        )

    # 3. Check all frozen task predicates (classify strictly by origin, never predicate_id prefix)
    for pred in predicates:
        task_findings.append(_evaluate_predicate(pred, draft, claim_by_var, task_inputs, givens, pred_units))

    # 4. Auxiliary self-consistency of claimed formulas (excluded from frozen task ledger denominator)
    has_task_ledger = bool(predicates or (task_inputs.get("conservation_laws") or []))
    aux_findings: list[VerificationFinding] = []
    for claim in draft.claims:
        if claim.formula and claim.value is not None:
            f_finding = _check_claim_formula(
                claim,
                draft,
                task_inputs,
                givens,
                hard_when_discrepant=(not has_task_ledger),
                is_auxiliary=has_task_ledger,
            )
            if f_finding is not None:
                aux_findings.append(f_finding)

    findings = [*integrity_violations, *task_findings, *aux_findings]

    # Freeze denominator strictly to task-defined predicates + conservation laws by provenance origin
    # (never alter denominator on tampering or drop soft UNKNOWNs; given/consistency checks fail G separately).
    task_ledger = task_findings if has_task_ledger else list(findings)
    scored_findings = task_ledger

    hard_findings = [f for f in scored_findings if f.hard_or_soft == "hard"]
    soft_findings = [f for f in scored_findings if f.hard_or_soft == "soft"]

    hard_passed = sum(1 for f in hard_findings if f.status == HardGateStatus.PASS)
    hard_total = len(hard_findings)
    hard_unknown = sum(1 for f in hard_findings if f.status == HardGateStatus.UNKNOWN)
    soft_passed = sum(1 for f in soft_findings if f.status == HardGateStatus.PASS)
    soft_total = len(soft_findings)
    unknown_count = hard_unknown

    hard_conflicts = list(integrity_violations) + [f for f in hard_findings if f.status != HardGateStatus.PASS]
    total_residual = sum(f.normalized_residual for f in hard_conflicts)

    # Include ALL task-ledger predicates (even soft UNKNOWN) so omitting a soft quantity never inflates p
    evaluated = list(scored_findings)
    total_constraints = len(evaluated)
    total_passed = sum(1 for f in evaluated if f.status == HardGateStatus.PASS)
    p_frac = (total_passed / total_constraints) if total_constraints > 0 else 0.0
    all_hard = (not integrity_violations) and hard_total > 0 and hard_passed == hard_total and hard_unknown == 0
    hard_gate_g = 1 if all_hard else 0

    # Build coupled dependency closure across conservation laws & predicates so coupled steps
    # (e.g. I_x and delta_in in LAW_DELTA, or routing coordinate steps on C_CLASH) are not frozen.
    coupled_vars = expand_coupled_variables(hard_conflicts, predicates, task_inputs)
    has_clash_conflict = any(f.law_category == "clash" for f in hard_conflicts)
    clash_units = {f.unit for f in hard_conflicts if f.law_category == "clash" and f.unit}

    violated_steps = sorted(
        {f.step_id for f in hard_conflicts if f.step_id}
        | {
            c.step_id
            for c in draft.claims
            if c.step_id
            and (
                c.variable in coupled_vars
                or (has_clash_conflict and c.unit in clash_units)
            )
        }
    )

    step_has_hard_pass = {f.step_id for f in hard_findings if f.step_id and f.status == HardGateStatus.PASS}
    step_has_any_fail = {
        f.step_id for f in findings if f.step_id and f.status != HardGateStatus.PASS
    }
    generic_buckets = {"DESIGN", "GENERAL", "CLOSURE"}
    candidate_steps = step_has_hard_pass | {c.step_id for c in draft.claims if c.step_id}
    preserved_steps = sorted(
        s
        for s in candidate_steps
        if s
        and s not in generic_buckets
        and s not in violated_steps
        and s not in step_has_any_fail
        and (s in step_has_hard_pass or s in {c.step_id for c in draft.claims})
    )

    return VerificationReport(
        candidate_hash=hash_candidate(draft),
        all_hard_passed=all_hard,
        hard_passed=hard_passed,
        hard_total=hard_total,
        soft_passed=soft_passed,
        soft_total=soft_total,
        unknown_count=unknown_count,
        total_normalized_residual=round(total_residual, 6),
        constraint_fraction_p=round(p_frac, 6),
        hard_gate_G=hard_gate_g,
        findings=findings,
        conflicts=hard_conflicts,
        preserved_steps=preserved_steps,
        violated_steps=violated_steps,
    )


def expand_coupled_variables(
    findings_subset: list[VerificationFinding],
    predicates: list[ConstraintPredicate],
    task_inputs: dict[str, Any],
) -> set[str]:
    """Finds all variables coupled to `findings_subset` via conservation laws or dynamic targets."""
    adj: dict[str, set[str]] = {}

    def _link(vars_set: set[str]) -> None:
        cleaned = {v for v in vars_set if v}
        for v in cleaned:
            adj.setdefault(v, set()).update(cleaned - {v})

    for law in task_inputs.get("conservation_laws") or []:
        kind = str(law.get("kind") or "")
        if kind == "expression_equality":
            _link(extract_formula_symbols(str(law.get("lhs") or "")) | extract_formula_symbols(str(law.get("rhs") or "")))
        elif kind == "static_equilibrium":
            syms: set[str] = set()
            for t in law.get("terms") or []:
                syms |= extract_formula_symbols(str(t))
            _link(syms)

    for p in predicates:
        if isinstance(p.target_value, str) and p.operator != "present":
            _link({p.quantity} | extract_formula_symbols(p.target_value))

    seeds: set[str] = set()
    for f in findings_subset:
        seeds.update(f.dependent_variables)

    visited = set(seeds)
    queue = list(seeds)
    while queue:
        cur = queue.pop()
        for nxt in adj.get(cur, ()):
            if nxt not in visited:
                visited.add(nxt)
                queue.append(nxt)
    return visited


def _check_claim_formula(
    claim: QuantityClaim,
    draft: CandidateDraft,
    task_inputs: dict[str, Any],
    givens: dict[str, tuple[float, str]],
    *,
    hard_when_discrepant: bool = True,
    is_auxiliary: bool = False,
) -> VerificationFinding | None:
    if any(op in claim.formula for op in (">=", "<=", "==", ">", "<")):
        return None
    if not claim.inputs_used and not draft.design_variables and not givens:
        return None

    env: dict[str, float] = {}
    for c in draft.claims:
        if c.value is not None and math.isfinite(c.value):
            env[c.variable] = float(c.value)
    for k, v in draft.design_variables.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
            env[str(k)] = float(v)
    for k, v in claim.inputs_used.items():
        key = str(k)
        env[key] = float(v)
        if "'" in key:
            env[key.replace("'", "_prime")] = float(v)
    # Authoritative immutable givens win if exact key matches
    for k, (gval, _) in givens.items():
        env[k] = gval

    try:
        recomputed = safe_eval_formula(claim.formula, env)
    except (ValueError, ZeroDivisionError, OverflowError, TypeError) as exc:
        if not claim.inputs_used:
            return None
        return VerificationFinding(
            predicate_id=f"FORMULA_{claim.step_id}_{claim.variable}",
            step_id=claim.step_id,
            law_category="conservation",
            hard_or_soft="soft",
            status=HardGateStatus.UNKNOWN,
            expected=f"evaluable formula ({claim.formula})",
            observed=f"unparsed: {exc}",
            unit=claim.unit,
            signed_margin=-0.1,
            normalized_residual=0.1,
            message=f"Step {claim.step_id} formula for {claim.variable} could not be parsed cleanly: {exc}",
            is_auxiliary=is_auxiliary,
            dependent_variables=[claim.variable],
        )

    assert claim.value is not None
    denom = max(abs(recomputed), 1e-9)
    rel_err = abs(claim.value - recomputed) / denom
    if rel_err > 0.015:
        trap = detect_common_scale_error(claim.value, recomputed)
        trap_msg = f" [{trap}]" if trap else ""
        return VerificationFinding(
            predicate_id=f"FORMULA_{claim.step_id}_{claim.variable}",
            step_id=claim.step_id,
            law_category="dimensional",
            hard_or_soft="hard" if hard_when_discrepant else "soft",
            status=HardGateStatus.FAIL,
            expected=f"{recomputed:.6g} {claim.unit}".strip(),
            observed=f"{claim.value:.6g} {claim.unit}".strip(),
            unit=claim.unit,
            signed_margin=-rel_err,
            normalized_residual=min(rel_err, 10.0),
            message=(
                f"Step {claim.step_id} arithmetic/unit discrepancy for {claim.variable}: "
                f"claimed {claim.value:.6g}, formula `{claim.formula}` gives {recomputed:.6g}{trap_msg}"
            ),
            is_auxiliary=is_auxiliary,
            dependent_variables=sorted({claim.variable} | extract_formula_symbols(claim.formula)),
        )
    return VerificationFinding(
        predicate_id=f"FORMULA_{claim.step_id}_{claim.variable}",
        step_id=claim.step_id,
        law_category="dimensional",
        hard_or_soft="soft",
        status=HardGateStatus.PASS,
        expected=f"{recomputed:.6g}",
        observed=f"{claim.value:.6g}",
        unit=claim.unit,
        signed_margin=max(0.0, 0.015 - rel_err),
        normalized_residual=0.0,
        message=f"Step {claim.step_id} formula consistency verified for {claim.variable}.",
        is_auxiliary=is_auxiliary,
        dependent_variables=sorted({claim.variable} | extract_formula_symbols(claim.formula)),
    )


def _lookup_numeric(
    var_name: str,
    target_unit: str,
    draft: CandidateDraft,
    claim_by_var: dict[str, QuantityClaim],
    givens: dict[str, tuple[float, str]],
    *,
    require_explicit_unit: bool = False,
) -> tuple[float | None, str, str | None]:
    """Looks up a variable via canonical `resolve_quantity_in_unit`."""
    val, step_id, err, _ = resolve_quantity_in_unit(
        var_name,
        target_unit,
        draft,
        claim_by_var,
        givens,
        require_explicit_unit=require_explicit_unit,
    )
    return val, step_id, err


def _build_env(
    draft: CandidateDraft,
    task_inputs: dict[str, Any],
    givens: dict[str, tuple[float, str]] | None = None,
    pred_units: dict[str, str] | None = None,
) -> dict[str, float]:
    """Builds unit-normalized evaluation env via unified resolver with immutable task givens pinned."""
    env: dict[str, float] = {}
    p_units = pred_units or {}
    gmap = givens if givens is not None else _given_numeric_map(task_inputs)
    claim_by_var = {c.variable: c for c in draft.claims}

    candidate_keys: set[str] = (
        set(claim_by_var.keys())
        | {k for k, v in draft.design_variables.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
        | set(gmap.keys())
        | set(draft.final_answer.keys())
    )
    for k in candidate_keys:
        if k.endswith("_unit"):
            continue
        target_u = p_units.get(k, "")
        val, _, err, _ = resolve_quantity_in_unit(
            k, target_u, draft, claim_by_var, gmap, require_explicit_unit=False
        )
        if err is None and val is not None and math.isfinite(val):
            env[k] = val
    return env


def _infer_exact_expr_scale_and_dim(
    expr_str: str,
    sym_units: dict[str, str],
) -> tuple[float | None, tuple[int, int, int, int, int] | None, str | None]:
    """Infers exact SI scale factor & `[M, L, T, I, Theta]` dim when an AST contains multiplicative units."""
    norm = _normalize_formula_expr(expr_str)
    if not norm:
        return None, None, None
    try:
        tree = ast.parse(norm, mode="eval").body
    except SyntaxError:
        return None, None, None

    zero_dim = (0, 0, 0, 0, 0)

    def _walk(node: ast.AST) -> tuple[float | None, tuple[int, int, int, int, int] | None, str | None, bool]:
        if isinstance(node, ast.Name):
            if node.id in ("pi", "e"):
                return 1.0, zero_dim, None, True
            u = sym_units.get(node.id, "")
            if not u:
                return None, None, None, False
            try:
                udef = parse_unit(u)
                if udef.offset_to_si != 0.0:
                    return None, udef.dim, f"Affine unit `{u}` cannot participate cleanly in compound products", False
                return udef.scale, udef.dim, None, False
            except UnitConversionError as exc:
                return None, None, f"Invalid unit for `{node.id}` ({u!r}): {exc}", False
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            v = float(node.value)
            if not math.isfinite(v):
                return None, None, "Non-finite constant in equilibrium term", False
            return 1.0, zero_dim, None, True
        if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARY:
            return _walk(node.operand)
        if isinstance(node, ast.BinOp):
            s1, d1, e1, u1 = _walk(node.left)
            if e1:
                return None, None, e1, False
            s2, d2, e2, u2 = _walk(node.right)
            if e2:
                return None, None, e2, False
            if isinstance(node.op, (ast.Add, ast.Sub)):
                if isinstance(node.left, ast.Constant) and float(node.left.value) == 0.0:
                    return s2, d2, None, u2
                if isinstance(node.right, ast.Constant) and float(node.right.value) == 0.0:
                    return s1, d1, None, u1
                if d1 is not None and d2 is not None:
                    if d1 != d2:
                        return None, None, f"Incompatible dimensions {d1} vs {d2} in term `{expr_str}`", False
                    if s1 is not None and s2 is not None and abs(s1 - s2) / max(abs(s1), abs(s2), 1e-12) <= 1e-6:
                        return s1, d1, None, False
                    return None, d1, None, False
                return None, None, None, False
            if isinstance(node.op, ast.Mult):
                if s1 is not None and d1 is not None and s2 is not None and d2 is not None:
                    return s1 * s2, tuple(a + b for a, b in zip(d1, d2)), None, (u1 and u2)  # type: ignore[return-value]
                return None, None, None, False
            if isinstance(node.op, ast.Div):
                if s1 is not None and d1 is not None and s2 is not None and d2 is not None and s2 != 0.0:
                    return s1 / s2, tuple(a - b for a, b in zip(d1, d2)), None, (u1 and u2)  # type: ignore[return-value]
                return None, None, None, False
            if isinstance(node.op, ast.Pow) and isinstance(node.right, ast.Constant) and isinstance(node.right.value, int):
                if s1 is not None and d1 is not None:
                    p = int(node.right.value)
                    return (s1 ** p), tuple(a * p for a in d1), None, u1  # type: ignore[return-value]
        return None, None, None, False

    sc, dim, err, _ = _walk(tree)
    return sc, dim, err


def _is_unit_preserving_linear_expr(expr: str) -> bool:
    """Returns True when an AST is dimension-preserving linear (`X`, `X + 0`, `1 * X`, `X / 1`, `-X + Y`)."""
    norm = _normalize_formula_expr(expr)
    if not norm:
        return False
    try:
        tree = ast.parse(norm, mode="eval").body
    except SyntaxError:
        return False

    def _is_unit_scalar(node: ast.AST) -> bool:
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return abs(float(node.value)) == 1.0
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            return _is_unit_scalar(node.operand)
        return False

    def _ok(node: ast.AST) -> bool:
        if isinstance(node, ast.Name):
            return node.id not in _BUILTINS
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value) == 0.0
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            return _ok(node.operand)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
            return _ok(node.left) and _ok(node.right)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult):
            return (_is_unit_scalar(node.left) and _ok(node.right)) or (
                _ok(node.left) and _is_unit_scalar(node.right)
            )
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            return _ok(node.left) and _is_unit_scalar(node.right)
        return False

    return _ok(tree)


def _is_pure_additive_expr(expr: str) -> bool:
    """Backwards-compatible alias for linear unit-preserving expressions (`F = X`, `F = X + 0`, `F = 1 * X`)."""
    return _is_unit_preserving_linear_expr(expr)


def _check_conservation_law(
    idx: int,
    law: dict[str, Any],
    draft: CandidateDraft,
    claim_by_var: dict[str, QuantityClaim],
    task_inputs: dict[str, Any],
    givens: dict[str, tuple[float, str]],
    pred_units: dict[str, str],
) -> VerificationFinding:
    """Evaluates physical closure laws with schema validation, unit normalization, and immutable givens."""
    law_id = str(law.get("id") or f"LAW_{idx + 1}")
    kind = str(law.get("kind") or "")
    try:
        tol = float(law.get("rel_tol", 0.02))
    except (TypeError, ValueError):
        tol = float("nan")
    if not math.isfinite(tol) or tol < 0.0:
        return VerificationFinding(
            predicate_id=law_id,
            step_id=str(law.get("step_id") or "CLOSURE"),
            law_category="conservation",
            hard_or_soft="hard",
            status=HardGateStatus.FAIL,
            expected="finite non-negative rel_tol",
            observed=repr(law.get("rel_tol")),
            unit=str(law.get("unit") or ""),
            signed_margin=-1.0,
            normalized_residual=2.0,
            message=f"Malformed conservation law `{law_id}`: non-finite or negative rel_tol.",
        )

    unit = str(law.get("unit") or "")
    try:
        min_scale = float(law.get("min_scale", 1e-6))
    except (TypeError, ValueError):
        min_scale = float("nan")
    if not math.isfinite(min_scale) or min_scale <= 0.0:
        return VerificationFinding(
            predicate_id=law_id,
            step_id=str(law.get("step_id") or "CLOSURE"),
            law_category="conservation",
            hard_or_soft="hard",
            status=HardGateStatus.FAIL,
            expected="finite positive min_scale",
            observed=repr(law.get("min_scale")),
            unit=unit,
            signed_margin=-1.0,
            normalized_residual=2.0,
            message=f"Malformed conservation law `{law_id}`: non-finite or non-positive min_scale.",
        )
    operand_units_raw = law.get("operand_units")
    operand_units: dict[str, str] = (
        {str(k): str(v) for k, v in operand_units_raw.items() if v}
        if isinstance(operand_units_raw, dict)
        else {}
    )

    lhs_expr = str(law.get("lhs") or "")
    rhs_expr = str(law.get("rhs") or "")
    lhs_var = lhs_expr.strip() if lhs_expr.strip().isidentifier() else ""

    if kind == "expression_equality":
        if not lhs_expr.strip() or not rhs_expr.strip():
            return VerificationFinding(
                predicate_id=law_id,
                step_id=str(law.get("step_id") or "CLOSURE"),
                law_category="conservation",
                hard_or_soft="hard",
                status=HardGateStatus.FAIL,
                expected="non-empty lhs and rhs expressions",
                observed=f"lhs={lhs_expr!r}, rhs={rhs_expr!r}",
                unit=unit,
                signed_margin=-1.0,
                normalized_residual=2.0,
                message=f"Malformed conservation law `{law_id}`: empty lhs or rhs.",
            )
        dep_syms = sorted(extract_formula_symbols(lhs_expr) | extract_formula_symbols(rhs_expr))
    elif kind == "static_equilibrium":
        raw_terms = law.get("terms")
        if not isinstance(raw_terms, list) or len(raw_terms) == 0:
            return VerificationFinding(
                predicate_id=law_id,
                step_id=str(law.get("step_id") or "CLOSURE"),
                law_category="equilibrium",
                hard_or_soft="hard",
                status=HardGateStatus.FAIL,
                expected="non-empty equilibrium terms list",
                observed=repr(raw_terms),
                unit=unit,
                signed_margin=-1.0,
                normalized_residual=2.0,
                message=f"Malformed static_equilibrium law `{law_id}`: non-empty `terms` required (cannot pass vacuously).",
            )
        s: set[str] = set()
        for t in raw_terms:
            if not str(t).strip():
                return VerificationFinding(
                    predicate_id=law_id,
                    step_id=str(law.get("step_id") or "CLOSURE"),
                    law_category="equilibrium",
                    hard_or_soft="hard",
                    status=HardGateStatus.FAIL,
                    expected="non-empty expression in every equilibrium term",
                    observed=repr(raw_terms),
                    unit=unit,
                    signed_margin=-1.0,
                    normalized_residual=2.0,
                    message=f"Malformed static_equilibrium law `{law_id}`: empty term element.",
                )
            s |= extract_formula_symbols(str(t))
        dep_syms = sorted(s)
    else:
        dep_syms = []

    step_id = str(law.get("step_id") or "")
    if not step_id:
        if lhs_var and lhs_var in claim_by_var:
            step_id = claim_by_var[lhs_var].step_id
        else:
            for sym in dep_syms:
                if sym in claim_by_var:
                    step_id = claim_by_var[sym].step_id
                    break
        if not step_id:
            step_id = "CLOSURE"

    env: dict[str, float] = {}
    eq_unit = unit
    if kind == "static_equilibrium" and not eq_unit:
        for sym in dep_syms:
            _, su, _, _, _, _ = _resolve_raw_quantity(sym, draft, claim_by_var, givens)
            if su:
                eq_unit = su
                break
        if not eq_unit:
            for sym in dep_syms:
                if pred_units.get(sym):
                    eq_unit = pred_units[sym]
                    break

    eq_dim_required = False
    if kind == "static_equilibrium" and eq_unit:
        try:
            eq_dim_required = parse_unit(eq_unit).dim != (0, 0, 0, 0, 0)
        except UnitConversionError as exc:
            return VerificationFinding(
                predicate_id=law_id,
                step_id=step_id,
                law_category="dimensional",
                hard_or_soft="hard",
                status=HardGateStatus.FAIL,
                expected=f"valid equilibrium unit for {law_id}",
                observed=f"{eq_unit!r} ({exc})",
                unit=eq_unit,
                signed_margin=-1.0,
                normalized_residual=2.0,
                message=f"Equilibrium `{law_id}` invalid target unit: {exc}",
                dependent_variables=dep_syms,
            )

    law_dim_vec = None
    law_mat_state = ""
    if unit:
        try:
            law_u_def = parse_unit(unit)
            law_dim_vec = law_u_def.dim
            law_mat_state = law_u_def.material_state
        except UnitConversionError:
            law_dim_vec = None

    linear_eq_syms: set[str] = set()
    compound_eq_syms: set[str] = set()
    if kind == "static_equilibrium":
        for t in law.get("terms") or []:
            t_str = str(t)
            t_syms = extract_formula_symbols(t_str)
            if _is_unit_preserving_linear_expr(t_str):
                linear_eq_syms |= t_syms
            else:
                compound_eq_syms |= t_syms
        eq_linear_only_syms = linear_eq_syms - compound_eq_syms
        any_eq_typed = bool(law.get("require_explicit_units")) or any(
            bool(_resolve_raw_quantity(sym, draft, claim_by_var, givens)[1]) for sym in dep_syms
        )
    else:
        eq_linear_only_syms = set()
        any_eq_typed = False

    is_linear_rhs = kind == "expression_equality" and _is_unit_preserving_linear_expr(rhs_expr)
    common_add_unit = unit
    if is_linear_rhs and not common_add_unit and lhs_var:
        _, lhs_raw_u, _, _, _, _ = _resolve_raw_quantity(lhs_var, draft, claim_by_var, givens)
        common_add_unit = operand_units.get(lhs_var) or pred_units.get(lhs_var) or lhs_raw_u

    for sym in dep_syms:
        if kind == "static_equilibrium":
            if sym in compound_eq_syms and not (sym in eq_linear_only_syms):
                # Product terms (e.g. `F * L`) keep declared operand units unless explicitly unified
                expected_u = operand_units.get(sym) or pred_units.get(sym) or ""
            else:
                expected_u = eq_unit or pred_units.get(sym, "")
            req_explicit = bool(eq_dim_required and any_eq_typed)
            fb_src_u = operand_units.get(sym, "")
        elif is_linear_rhs and common_add_unit:
            # Linear unit-preserving laws (`F = X`, `F = X + 0`, `F = 1 * X`) enforce common dimensions
            expected_u = common_add_unit
            fb_src_u = operand_units.get(sym) or (pred_units.get(sym, "") if sym != lhs_var else "")
            req_explicit = False
        else:
            expected_u = operand_units.get(sym) or pred_units.get(sym) or (unit if sym == lhs_var else "")
            req_explicit = False
            fb_src_u = operand_units.get(sym, "")

        val, _, err, _ = resolve_quantity_in_unit(
            sym,
            expected_u,
            draft,
            claim_by_var,
            givens,
            require_explicit_unit=req_explicit,
            fallback_src_unit=fb_src_u,
        )
        if err is not None or val is None:
            is_missing = "Missing or non-finite value" in (err or "")
            return VerificationFinding(
                predicate_id=law_id,
                step_id=step_id,
                law_category="equilibrium" if (kind == "static_equilibrium" and is_missing) else ("dimensional" if not is_missing else "conservation"),
                hard_or_soft="hard",
                status=HardGateStatus.UNKNOWN if is_missing else HardGateStatus.FAIL,
                expected=f"{sym} in {expected_u or 'valid units'}",
                observed=err or "missing",
                unit=unit or eq_unit,
                signed_margin=-1.0,
                normalized_residual=2.0,
                message=f"Conservation law `{law_id}` cannot validate `{sym}`: {err}",
                dependent_variables=dep_syms,
            )
        env[sym] = val

    try:
        if kind == "expression_equality":
            lhs_val = safe_eval_formula(lhs_expr, env)
            rhs_val = safe_eval_formula(rhs_expr, env)
            scale = max(abs(rhs_val), abs(lhs_val), min_scale)
            rel_err = abs(lhs_val - rhs_val) / scale
            passed = rel_err <= tol
            trap = detect_common_scale_error(lhs_val, rhs_val) if not passed else None
            msg = (
                f"Conservation closure `{law.get('label', law_id)}` satisfied "
                f"(lhs={lhs_val:.4g}, rhs={rhs_val:.4g}, rel_err={rel_err:.2%})."
                if passed
                else f"Conservation closure `{law.get('label', law_id)}` VIOLATED: "
                f"lhs={lhs_val:.4g} vs rhs={rhs_val:.4g} (rel_err={rel_err:.2%} > {tol:.1%})"
                + (f" [{trap}]" if trap else "")
            )
            return VerificationFinding(
                predicate_id=law_id,
                step_id=step_id,
                law_category="conservation",
                hard_or_soft="hard",
                status=HardGateStatus.PASS if passed else HardGateStatus.FAIL,
                expected=f"{rhs_val:.6g} {unit}".strip(),
                observed=f"{lhs_val:.6g} {unit}".strip(),
                unit=unit,
                signed_margin=round(tol - rel_err, 6),
                normalized_residual=0.0 if passed else round(min(rel_err / max(tol, 1e-6), 10000.0), 6),
                message=msg,
                dependent_variables=dep_syms,
            )
        if kind == "static_equilibrium":
            term_scales: list[float] = []
            if eq_dim_required:
                eq_udef = parse_unit(eq_unit)
                eq_target_dim = eq_udef.dim
                eq_target_scale = eq_udef.scale or 1.0
                sym_units_for_dim: dict[str, str] = {}
                for s_name in dep_syms:
                    _, s_raw_u, _, _, _, _ = _resolve_raw_quantity(s_name, draft, claim_by_var, givens)
                    u_chosen = operand_units.get(s_name) or pred_units.get(s_name) or s_raw_u
                    if s_name in eq_linear_only_syms:
                        u_chosen = eq_unit or u_chosen
                    if u_chosen:
                        sym_units_for_dim[s_name] = u_chosen
                for t_raw in law.get("terms") or []:
                    t_str = str(t_raw)
                    t_scale, t_dim, t_err = _infer_exact_expr_scale_and_dim(t_str, sym_units_for_dim)
                    if t_err or (t_dim is not None and t_dim != eq_target_dim):
                        return VerificationFinding(
                            predicate_id=law_id,
                            step_id=step_id,
                            law_category="dimensional",
                            hard_or_soft="hard",
                            status=HardGateStatus.FAIL,
                            expected=f"dimension matching {eq_unit} {eq_target_dim}",
                            observed=t_err or f"term `{t_raw}` has dim {t_dim}",
                            unit=eq_unit,
                            signed_margin=-1.0,
                            normalized_residual=2.0,
                            message=f"Equilibrium `{law_id}` dimensional mismatch in `{t_raw}`: {t_err or f'{t_dim} != {eq_target_dim}'}.",
                            dependent_variables=dep_syms,
                        )
                    if not _is_unit_preserving_linear_expr(t_str):
                        if t_scale is None or t_dim is None:
                            return VerificationFinding(
                                predicate_id=law_id,
                                step_id=step_id,
                                law_category="dimensional",
                                hard_or_soft="hard",
                                status=HardGateStatus.FAIL,
                                expected=f"dimensionally normalizable compound term in {eq_unit}",
                                observed=f"term `{t_raw}` could not be dimensionally normalized",
                                unit=eq_unit,
                                signed_margin=-1.0,
                                normalized_residual=2.0,
                                message=f"Equilibrium `{law_id}` compound term `{t_raw}` lacks verifiable dimensions/units for `{eq_unit}`.",
                                dependent_variables=dep_syms,
                            )
                        # Convert compound product magnitudes (e.g. `2 * 1 kip * 12 in`) cleanly into `eq_unit` (`kip*ft`)
                        term_scales.append(t_scale / eq_target_scale)
                    else:
                        term_scales.append(1.0)
            else:
                term_scales = [1.0 for _ in (law.get("terms") or [])]
            raw_terms_vals = [safe_eval_formula(str(t), env) for t in law.get("terms", [])]
            terms = [rv * mult for rv, mult in zip(raw_terms_vals, term_scales)]
            net = sum(terms)
            scale = max(sum(abs(t) for t in terms), min_scale)
            rel_err = abs(net) / scale
            passed = rel_err <= tol
            out_unit = unit or eq_unit
            return VerificationFinding(
                predicate_id=law_id,
                step_id=step_id,
                law_category="equilibrium",
                hard_or_soft="hard",
                status=HardGateStatus.PASS if passed else HardGateStatus.FAIL,
                expected=f"0 ± {tol * scale:.4g} {out_unit}".strip(),
                observed=f"{net:.4g} {out_unit}".strip(),
                unit=out_unit,
                signed_margin=round(tol - rel_err, 6),
                normalized_residual=0.0 if passed else round(min(rel_err / max(tol, 1e-6), 10000.0), 6),
                message=(
                    f"Equilibrium `{law.get('label', law_id)}` closes (residual={net:.4g} {out_unit})."
                    if passed
                    else f"Equilibrium `{law.get('label', law_id)}` UNBALANCED: net={net:.4g} {out_unit}."
                ),
                dependent_variables=dep_syms,
            )
    except (ValueError, ZeroDivisionError, OverflowError, TypeError) as exc:
        return VerificationFinding(
            predicate_id=law_id,
            step_id=step_id,
            law_category="conservation",
            hard_or_soft="hard",
            status=HardGateStatus.UNKNOWN,
            expected="all closure variables defined",
            observed=str(exc),
            unit=unit,
            signed_margin=-1.0,
            normalized_residual=2.0,
            message=f"Cannot evaluate conservation law `{law_id}`: {exc}",
            dependent_variables=dep_syms,
        )

    return VerificationFinding(
        predicate_id=law_id,
        step_id=step_id,
        law_category="conservation",
        hard_or_soft="hard",
        status=HardGateStatus.UNKNOWN,
        expected=f"known law kind ({kind})",
        observed="unsupported",
        unit=unit,
        signed_margin=-1.0,
        normalized_residual=2.0,
        message=f"Unsupported conservation law kind `{kind}`; marked UNKNOWN.",
        dependent_variables=dep_syms,
    )


def _evaluate_predicate(
    pred: ConstraintPredicate,
    draft: CandidateDraft,
    claim_by_var: dict[str, QuantityClaim],
    task_inputs: dict[str, Any],
    givens: dict[str, tuple[float, str]],
    pred_units: dict[str, str],
) -> VerificationFinding:
    # 1. Deliverable presence check (supports both file paths and trailing-slash directory deliverables)
    if pred.operator == "present":
        target_path = str(pred.target_value or pred.quantity)
        norm_target = target_path.rstrip("/")
        is_dir_target = target_path.endswith("/")
        matched = any(
            p == target_path
            or p.rstrip("/") == norm_target
            or (is_dir_target and p.lstrip("/").startswith(norm_target.lstrip("/") + "/"))
            for p in draft.deliverables_written
        )
        return VerificationFinding(
            predicate_id=pred.id,
            step_id="DELIVERABLE",
            law_category="deliverable",
            hard_or_soft=pred.hard_or_soft,
            status=HardGateStatus.PASS if matched else HardGateStatus.FAIL,
            expected=f"deliverable `{target_path}` present",
            observed="present" if matched else "missing",
            signed_margin=1.0 if matched else -1.0,
            normalized_residual=0.0 if matched else 1.0,
            message=(
                f"Deliverable `{target_path}` recorded."
                if matched
                else f"Required deliverable `{target_path}` missing from candidate output."
            ),
        )

    # 2. Geometric 3D AABB clash check (for MEP / structural routing)
    if pred.operator == "no_clash":
        return _check_aabb_clashes(pred, draft, task_inputs)

    # 3. Numeric / dimensional / bound predicate
    val, step_id, err = _lookup_numeric(
        pred.quantity,
        pred.unit,
        draft,
        claim_by_var,
        givens,
        require_explicit_unit=(pred.law_category == "dimensional"),
    )
    dep_vars = [pred.quantity]
    if isinstance(pred.target_value, str):
        dep_vars = sorted({pred.quantity} | extract_formula_symbols(pred.target_value))

    if err is not None or val is None:
        return VerificationFinding(
            predicate_id=pred.id,
            step_id=step_id,
            law_category=pred.law_category,
            hard_or_soft=pred.hard_or_soft,
            status=HardGateStatus.UNKNOWN if "Missing" in (err or "") else HardGateStatus.FAIL,
            expected=f"{pred.operator} {pred.target_value} {pred.unit}".strip(),
            observed=err or "missing",
            unit=pred.unit,
            signed_margin=-1.0,
            normalized_residual=2.0,
            message=f"Predicate {pred.id} ({pred.quantity}) failed check: {err}",
            dependent_variables=dep_vars,
        )

    # Convention check: warn if temperature/pressure/geometry convention required
    claim = claim_by_var.get(pred.quantity)
    if (
        pred.law_category == "convention"
        and claim is not None
        and pred.unit.lower().startswith("delta")
        and claim.temperature_mode == "absolute"
    ):
        return VerificationFinding(
            predicate_id=pred.id,
            step_id=step_id,
            law_category="convention",
            hard_or_soft=pred.hard_or_soft,
            status=HardGateStatus.FAIL,
            expected=f"temperature difference ({pred.unit})",
            observed="treated as absolute temperature",
            unit=pred.unit,
            signed_margin=-1.0,
            normalized_residual=2.0,
            message=f"Step {step_id} used absolute temperature mode where delta temperature `{pred.unit}` is required.",
            dependent_variables=dep_vars,
        )

    # Evaluate dynamic expression target if target_value is a string formula
    target_num: float
    if isinstance(pred.target_value, str):
        try:
            env = _build_env(draft, task_inputs, givens, pred_units)
            if pred.unit and _is_unit_preserving_linear_expr(pred.target_value):
                # Enforce exact target dimension match with pred.unit on linear dynamic bounds
                for sym in sorted(extract_formula_symbols(pred.target_value)):
                    sval, _, serr, _ = resolve_quantity_in_unit(
                        sym,
                        pred.unit,
                        draft,
                        claim_by_var,
                        givens,
                        require_explicit_unit=(pred.law_category == "dimensional"),
                    )
                    if serr is not None or sval is None:
                        is_missing = "Missing" in (serr or "")
                        return VerificationFinding(
                            predicate_id=pred.id,
                            step_id=step_id,
                            law_category=pred.law_category if is_missing else "dimensional",
                            hard_or_soft=pred.hard_or_soft,
                            status=HardGateStatus.UNKNOWN if is_missing else HardGateStatus.FAIL,
                            expected=f"{pred.target_value} in {pred.unit}",
                            observed=serr or "missing",
                            unit=pred.unit,
                            signed_margin=-1.0,
                            normalized_residual=2.0,
                            message=f"Dynamic target for {pred.id} failed unit resolution: {serr}",
                            dependent_variables=dep_vars,
                        )
                    env[sym] = sval
            target_num = safe_eval_formula(pred.target_value, env)
        except (ValueError, UnitConversionError, ZeroDivisionError, OverflowError, TypeError) as exc:
            return VerificationFinding(
                predicate_id=pred.id,
                step_id=step_id,
                law_category=pred.law_category,
                hard_or_soft=pred.hard_or_soft,
                status=HardGateStatus.UNKNOWN,
                expected=pred.target_value,
                observed=f"formula err: {exc}",
                unit=pred.unit,
                signed_margin=-1.0,
                normalized_residual=2.0,
                message=f"Cannot evaluate target expression for {pred.id}: {exc}",
                dependent_variables=dep_vars,
            )
    elif isinstance(pred.target_value, (int, float)):
        target_num = float(pred.target_value)
    else:
        return VerificationFinding(
            predicate_id=pred.id,
            step_id=step_id,
            law_category=pred.law_category,
            hard_or_soft=pred.hard_or_soft,
            status=HardGateStatus.UNKNOWN,
            expected=str(pred.target_value),
            observed=str(val),
            unit=pred.unit,
            signed_margin=-1.0,
            normalized_residual=2.0,
            message=f"Non-numeric target for {pred.id}; marked UNKNOWN.",
            dependent_variables=dep_vars,
        )

    scale = max(abs(target_num), 1e-6)

    def _eval_cmp(v_cmp: float) -> tuple[bool, float]:
        if pred.operator == "<=":
            return v_cmp <= target_num + pred.tolerance * scale, target_num - v_cmp
        if pred.operator == "<":
            return v_cmp < target_num, target_num - v_cmp
        if pred.operator == ">=":
            return v_cmp >= target_num - pred.tolerance * scale, v_cmp - target_num
        if pred.operator == ">":
            return v_cmp > target_num, v_cmp - target_num
        rel_err = abs(v_cmp - target_num) / scale
        return rel_err <= pred.tolerance, (pred.tolerance - rel_err) * scale

    passed, signed_margin = _eval_cmp(val)
    # Enforce hard feasibility across ALL explicit candidate channels (design_variables, claims, final_answer),
    # even if pred.quantity is a given (prevents 1e-4 given jitter crossing a strict `<`/`>` limit) or incompatible unit.
    if passed and pred.operator in ("<=", "<", ">=", ">"):
        extra_samples: list[tuple[float, str, str, str]] = []
        for c in draft.claims:
            if c.variable == pred.quantity and c.value is not None and math.isfinite(float(c.value)):
                extra_samples.append((float(c.value), c.unit, c.temperature_mode, c.pressure_mode))
        if pred.quantity in draft.design_variables:
            dv = draft.design_variables[pred.quantity]
            if isinstance(dv, (int, float)) and not isinstance(dv, bool) and math.isfinite(float(dv)):
                extra_samples.append((float(dv), str(draft.design_variables.get(f"{pred.quantity}_unit") or ""), "unspecified", "unspecified"))
        if pred.quantity in draft.final_answer:
            fa = draft.final_answer[pred.quantity]
            if isinstance(fa, dict) and isinstance(fa.get("value"), (int, float)) and not isinstance(fa.get("value"), bool):
                extra_samples.append((float(fa["value"]), str(fa.get("unit") or ""), str(fa.get("temperature_mode") or "unspecified"), str(fa.get("pressure_mode") or "unspecified")))
            elif isinstance(fa, (int, float)) and not isinstance(fa, bool):
                extra_samples.append((float(fa), "", "unspecified", "unspecified"))
        for raw_s, su, tm, pm in extra_samples:
            try:
                conv_s = convert_value(raw_s, su, pred.unit, temperature_mode=tm, pressure_mode=pm) if (su and pred.unit) else raw_s
            except UnitConversionError as exc:
                return VerificationFinding(
                    predicate_id=pred.id,
                    step_id=step_id,
                    law_category="dimensional",
                    hard_or_soft=pred.hard_or_soft,
                    status=HardGateStatus.FAIL,
                    expected=f"{pred.operator} {target_num:.6g} {pred.unit}".strip(),
                    observed=f"{raw_s} {su} ({exc})",
                    unit=pred.unit,
                    signed_margin=-1.0,
                    normalized_residual=2.0,
                    message=f"Channel unit incompatibility for `{pred.quantity}` on {pred.id}: {exc}",
                    dependent_variables=dep_vars,
                )
            ok_s, margin_s = _eval_cmp(conv_s)
            if not ok_s:
                passed = False
                val = conv_s
                signed_margin = margin_s
                break

    residual = 0.0 if passed else max(1e-4, min(abs(signed_margin) / scale, 10000.0))
    trap = (
        detect_common_scale_error(val, target_num)
        if (not passed and pred.operator in ("==", "within_rel_tol"))
        else None
    )
    clause_note = f" [{pred.code_clause}]" if pred.code_clause else ""
    trap_note = f" ({trap})" if trap else ""
    return VerificationFinding(
        predicate_id=pred.id,
        step_id=step_id,
        law_category=pred.law_category,
        hard_or_soft=pred.hard_or_soft,
        status=HardGateStatus.PASS if passed else HardGateStatus.FAIL,
        expected=f"{pred.operator} {target_num:.6g} {pred.unit}".strip(),
        observed=f"{val:.6g} {pred.unit}".strip(),
        unit=pred.unit,
        signed_margin=round(signed_margin, 6),
        normalized_residual=round(residual, 6),
        message=(
            f"{pred.id}{clause_note}: `{pred.quantity}` = {val:.6g} {pred.unit} satisfies {pred.operator} {target_num:.6g}."
            if passed
            else f"{pred.id}{clause_note}: `{pred.quantity}` = {val:.6g} {pred.unit} VIOLATES {pred.operator} {target_num:.6g} (margin {signed_margin:.4g}){trap_note}."
        ),
        dependent_variables=dep_vars,
    )


def _validate_aabb_box(box: dict[str, Any], idx: int) -> tuple[bool, str]:
    coords = ("x0", "y0", "z0", "x1", "y1", "z1")
    for k in coords:
        if k not in box:
            return False, f"box[{idx}] missing coordinate `{k}`"
        try:
            v = float(box[k])
        except (TypeError, ValueError):
            return False, f"box[{idx}] non-numeric `{k}`"
        if not math.isfinite(v):
            return False, f"box[{idx}] non-finite `{k}`"
    if float(box["x1"]) <= float(box["x0"]) or float(box["y1"]) <= float(box["y0"]) or float(box["z1"]) <= float(box["z0"]):
        return False, f"box[{idx}] ({box.get('id', 'route')}) has non-positive extent (require x1>x0, y1>y0, z1>z0)"
    return True, ""


def _aabb_box_summary(b: dict[str, Any]) -> str:
    return (
        f"[x={float(b['x0']):.2f}..{float(b['x1']):.2f}, "
        f"y={float(b['y0']):.2f}..{float(b['y1']):.2f}, "
        f"z={float(b['z0']):.2f}..{float(b['z1']):.2f}]"
    )


def _check_aabb_clashes(
    pred: ConstraintPredicate,
    draft: CandidateDraft,
    task_inputs: dict[str, Any],
) -> VerificationFinding:
    """Checks 3D axis-aligned bounding boxes (routing_boxes + fixed obstacles) with continuous residuals."""
    target_cfg = pred.target_value if isinstance(pred.target_value, dict) else {}
    raw_clearance = target_cfg.get("clearance_m", 0.0)
    try:
        clearance = float(raw_clearance)
    except (TypeError, ValueError):
        clearance = float("nan")
    if not math.isfinite(clearance) or clearance < 0.0:
        return VerificationFinding(
            predicate_id=pred.id,
            step_id="ROUTING",
            law_category="clash",
            hard_or_soft=pred.hard_or_soft,
            status=HardGateStatus.UNKNOWN,
            expected="finite non-negative clearance_m",
            observed=repr(raw_clearance),
            unit="m",
            signed_margin=-1.0,
            normalized_residual=5.0,
            message=f"Malformed no_clash predicate `{pred.id}`: invalid clearance_m={raw_clearance!r}.",
            dependent_variables=["routing_boxes"],
        )
    required_systems = [str(s) for s in (target_cfg.get("required_systems") or [])]
    min_boxes = int(target_cfg.get("min_boxes", 1))

    obstacles = list(task_inputs.get("obstacles") or [])
    for idx, obs in enumerate(obstacles):
        ok_obs, err_obs = _validate_aabb_box(obs, idx)
        if not ok_obs:
            return VerificationFinding(
                predicate_id=pred.id,
                step_id="ROUTING",
                law_category="clash",
                hard_or_soft=pred.hard_or_soft,
                status=HardGateStatus.UNKNOWN,
                expected="valid obstacle 3D AABB coordinates",
                observed=err_obs,
                unit="m",
                signed_margin=-1.0,
                normalized_residual=5.0,
                message=f"Malformed obstacle AABB specification: {err_obs}.",
                dependent_variables=["routing_boxes"],
            )
    boxes = list(draft.routing_boxes)
    if not boxes:
        return VerificationFinding(
            predicate_id=pred.id,
            step_id="ROUTING",
            law_category="clash",
            hard_or_soft=pred.hard_or_soft,
            status=HardGateStatus.UNKNOWN,
            expected=f"non-empty routing_boxes with >= {clearance} m clearance",
            observed="0 routing boxes",
            unit="m",
            signed_margin=-1.0,
            normalized_residual=5.0,
            message="No routing bounding boxes found to verify clash-free clearance.",
            dependent_variables=["routing_boxes"],
        )

    malformed: list[str] = []
    for idx, b in enumerate(boxes):
        ok, err_msg = _validate_aabb_box(b, idx)
        if not ok:
            malformed.append(err_msg)
    if malformed:
        return VerificationFinding(
            predicate_id=pred.id,
            step_id="ROUTING",
            law_category="clash",
            hard_or_soft=pred.hard_or_soft,
            status=HardGateStatus.FAIL,
            expected="valid finite 3D AABB routing boxes (x1>x0, y1>y0, z1>z0)",
            observed="; ".join(malformed[:3]),
            unit="m",
            signed_margin=-1.0,
            normalized_residual=5.0 + float(len(malformed)),
            message=f"Malformed routing AABB geometry: {'; '.join(malformed[:4])}.",
            dependent_variables=["routing_boxes"],
        )

    if len(boxes) < min_boxes:
        return VerificationFinding(
            predicate_id=pred.id,
            step_id="ROUTING",
            law_category="clash",
            hard_or_soft=pred.hard_or_soft,
            status=HardGateStatus.FAIL,
            expected=f">= {min_boxes} routing boxes",
            observed=f"{len(boxes)} routing box(es)",
            unit="m",
            signed_margin=-float(min_boxes - len(boxes)),
            normalized_residual=4.0 + float(min_boxes - len(boxes)),
            message=f"Incomplete routing_boxes: expected >= {min_boxes} boxes, got {len(boxes)}.",
            dependent_variables=["routing_boxes"],
        )

    if required_systems:
        present_sys = {str(b.get("system") or b.get("id") or "") for b in boxes}
        missing_sys = [s for s in required_systems if s not in present_sys]
        if missing_sys:
            return VerificationFinding(
                predicate_id=pred.id,
                step_id="ROUTING",
                law_category="clash",
                hard_or_soft=pred.hard_or_soft,
                status=HardGateStatus.FAIL,
                expected=f"routing systems {required_systems}",
                observed=f"missing {', '.join(missing_sys)}",
                unit="m",
                signed_margin=-float(len(missing_sys)),
                normalized_residual=4.0 + float(len(missing_sys)),
                message=f"Routing missing required system(s): {', '.join(missing_sys)}.",
                dependent_variables=["routing_boxes"],
            )

    clashes: list[str] = []
    penetrations: list[float] = []
    min_gap = float("inf")
    for b in boxes:
        bid = str(b.get("id") or b.get("system") or "route")
        for obs in obstacles:
            oid = str(obs.get("id") or "obstacle")
            gap = _aabb_signed_gap(b, obs, clearance)
            min_gap = min(min_gap, gap)
            if gap < -1e-9:
                pen = -gap
                penetrations.append(pen)
                clashes.append(
                    f"{bid} {_aabb_box_summary(b)} vs {oid} {_aabb_box_summary(obs)} "
                    f"(deficit={pen:.3f}m, need >= {clearance:.2f}m clearance)"
                )

    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            b1, b2 = boxes[i], boxes[j]
            if b1.get("system") and b1.get("system") == b2.get("system"):
                # Same-system segments may connect end-to-end, but strict volumetric overlap is a self-clash
                ox = min(float(b1["x1"]), float(b2["x1"])) - max(float(b1["x0"]), float(b2["x0"]))
                oy = min(float(b1["y1"]), float(b2["y1"])) - max(float(b1["y0"]), float(b2["y0"]))
                oz = min(float(b1["z1"]), float(b2["z1"])) - max(float(b1["z0"]), float(b2["z0"]))
                if ox > 1e-6 and oy > 1e-6 and oz > 1e-6:
                    pen = min(ox, oy, oz)
                    penetrations.append(pen)
                    clashes.append(
                        f"{b1.get('id', i)} self-overlap {b2.get('id', j)} (overlap={pen:.3f}m)"
                    )
                continue
            gap = _aabb_signed_gap(b1, b2, clearance)
            min_gap = min(min_gap, gap)
            if gap < -1e-9:
                pen = -gap
                penetrations.append(pen)
                clashes.append(
                    f"{b1.get('id', i)} {_aabb_box_summary(b1)} vs {b2.get('id', j)} {_aabb_box_summary(b2)} "
                    f"(deficit={pen:.3f}m, need >= {clearance:.2f}m)"
                )

    passed = len(clashes) == 0
    margin = (0.0 if -1e-9 <= min_gap < 0.0 else min_gap) if math.isfinite(min_gap) else 0.0
    total_pen = sum(penetrations)
    # Mathematically continuous residual across both clash counts and clearance deficits:
    # vanishes strictly at zero violations and never jumps discontinuously as a pair clears.
    cont_residual = (
        0.0
        if passed
        else round(
            total_pen / max(clearance, 0.1) if total_pen > 0 else 1e-4 * float(len(clashes)),
            6,
        )
    )
    return VerificationFinding(
        predicate_id=pred.id,
        step_id="ROUTING",
        law_category="clash",
        hard_or_soft=pred.hard_or_soft,
        status=HardGateStatus.PASS if passed else HardGateStatus.FAIL,
        expected=f"0 clashes (clearance >= {clearance:.3f} m)",
        observed=f"{len(clashes)} clash(es), sum_deficit={total_pen:.3f}m" if clashes else f"0 clashes (min gap {margin:.3f} m)",
        unit="m",
        signed_margin=round(margin, 4),
        normalized_residual=cont_residual,
        message=(
            f"All {len(boxes)} routed volumes are clash-free against {len(obstacles)} obstacles (min gap {margin:.3f} m)."
            if passed
            else f"Detected {len(clashes)} geometric clash(es): {'; '.join(clashes[:4])}."
        ),
        dependent_variables=["routing_boxes"],
    )


def _aabb_signed_gap(a: dict[str, Any], b: dict[str, Any], clearance: float) -> float:
    """Returns minimum signed separation between two AABBs minus required clearance."""
    ax0, ay0, az0 = float(a["x0"]), float(a["y0"]), float(a["z0"])
    ax1, ay1, az1 = float(a["x1"]), float(a["y1"]), float(a["z1"])
    bx0, by0, bz0 = float(b["x0"]), float(b["y0"]), float(b["z0"])
    bx1, by1, bz1 = float(b["x1"]), float(b["y1"]), float(b["z1"])
    dx = max(ax0 - bx1, bx0 - ax1, 0.0)
    dy = max(ay0 - by1, by0 - ay1, 0.0)
    dz = max(az0 - bz1, bz0 - az1, 0.0)
    sep = math.sqrt(dx * dx + dy * dy + dz * dz)
    if dx == 0.0 and dy == 0.0 and dz == 0.0:
        ox = min(ax1, bx1) - max(ax0, bx0)
        oy = min(ay1, by1) - max(ay0, by0)
        oz = min(az1, bz1) - max(az0, bz0)
        return -min(ox, oy, oz) - clearance
    return sep - clearance


def _solve_monotonic_bound(
    rhs_expr: str,
    var_name: str,
    base_env: dict[str, float],
    operator_str: str,
    target_val: float,
) -> tuple[str, float | None]:
    """Probes finite-difference sensitivity & approximate feasible threshold for a single free variable."""
    cur = base_env.get(var_name)
    if cur is None or not math.isfinite(cur):
        return "", None
    delta = max(abs(cur) * 0.15, 0.1)
    lo_probe = cur - delta
    hi_probe = cur + delta
    try:
        y_cur = safe_eval_formula(rhs_expr, base_env)
        y_hi = safe_eval_formula(rhs_expr, {**base_env, var_name: hi_probe})
        y_lo = safe_eval_formula(rhs_expr, {**base_env, var_name: lo_probe})
    except ValueError:
        return "", None

    if not (math.isfinite(y_cur) and math.isfinite(y_hi) and math.isfinite(y_lo)):
        return "", None
    slope_sign = 1 if y_hi > y_lo else (-1 if y_hi < y_lo else 0)
    if slope_sign == 0:
        return "", None

    want_y_up = operator_str in (">=", ">") and y_cur < target_val
    want_y_down = operator_str in ("<=", "<") and y_cur > target_val
    if not (want_y_up or want_y_down):
        return "", None

    move_dir = "increase" if ((want_y_up and slope_sign > 0) or (want_y_down and slope_sign < 0)) else "decrease"
    thresh: float | None = None
    a = cur
    b = cur
    found_bracket = False
    step = max(abs(cur) * 0.5, 1.0)
    for _ in range(24):
        nxt = a + step if move_dir == "increase" else a - step
        try:
            y_nxt = safe_eval_formula(rhs_expr, {**base_env, var_name: nxt})
        except ValueError:
            # Step halfway if domain singularity (e.g. crossing zero in 1/x)
            step *= 0.5
            if step < 1e-6:
                break
            continue
        if not math.isfinite(y_nxt):
            step *= 0.5
            continue
        if (want_y_down and y_nxt <= target_val) or (want_y_up and y_nxt >= target_val):
            b = nxt
            found_bracket = True
            break
        a = nxt
        step *= 2.0
    if found_bracket:
        lo_x, hi_x = min(a, b), max(a, b)
        for _ in range(28):
            mid = 0.5 * (lo_x + hi_x)
            try:
                y_mid = safe_eval_formula(rhs_expr, {**base_env, var_name: mid})
                y_low = safe_eval_formula(rhs_expr, {**base_env, var_name: lo_x})
            except ValueError:
                break
            if (y_low - target_val) * (y_mid - target_val) <= 0:
                hi_x = mid
            else:
                lo_x = mid
        thresh = 0.5 * (lo_x + hi_x)
    return move_dir, thresh


def _compute_coupled_sensitivity_hints(
    report: VerificationReport,
    predicates: list[ConstraintPredicate],
    task_inputs: dict[str, Any],
    draft: CandidateDraft | None,
) -> list[str]:
    """Computes task-agnostic numerical sensitivity & threshold hints for coupled conservation laws."""
    if draft is None:
        return []
    laws = [
        law for law in (task_inputs.get("conservation_laws") or []) if law.get("kind") == "expression_equality"
    ]
    if not laws:
        return []

    givens = _given_numeric_map(task_inputs)
    pred_units = {p.quantity: p.unit for p in predicates if p.unit}
    env = _build_env(draft, task_inputs, givens, pred_units)
    bound_by_var: dict[str, ConstraintPredicate] = {
        p.quantity: p
        for p in predicates
        if p.operator in ("<=", "<", ">=", ">") and isinstance(p.target_value, (int, float))
    }
    failing_ids = {f.predicate_id for f in report.conflicts}
    failing_vars: set[str] = set()
    for f in report.conflicts:
        failing_vars.update(f.dependent_variables)

    hints: list[str] = []
    for law in laws:
        law_id = str(law.get("id") or "LAW")
        lhs = str(law.get("lhs") or "").strip()
        rhs = str(law.get("rhs") or "").strip()
        if not lhs.isidentifier() or not rhs:
            continue
        bound_pred = bound_by_var.get(lhs)
        if bound_pred is None:
            continue
        if law_id not in failing_ids and bound_pred.id not in failing_ids and lhs not in failing_vars:
            continue

        free_syms = sorted(sym for sym in extract_formula_symbols(rhs) if sym not in givens and sym in env)
        if len(free_syms) != 1:
            continue
        indep = free_syms[0]
        try:
            rhs_val = safe_eval_formula(rhs, env)
        except ValueError:
            continue
        target_num = float(bound_pred.target_value)  # type: ignore[arg-type]
        move_dir, thresh = _solve_monotonic_bound(rhs, indep, env, bound_pred.operator, target_num)
        if not move_dir:
            continue
        op_cmp = ">=" if move_dir == "increase" else "<="
        safe_thresh = thresh * (1.005 if move_dir == "increase" else 0.995) if thresh is not None else None
        thresh_note = f" (e.g. `{indep}` {op_cmp} {safe_thresh:.4g})" if safe_thresh is not None else ""
        hints.append(
            f"  * Coupled sensitivity [{law_id} -> {bound_pred.id}]: at current `{indep}`={env[indep]:.4g}, "
            f"`{lhs}` evaluates to {rhs_val:.4g} {bound_pred.unit}, which VIOLATES `{bound_pred.id}` ({bound_pred.operator} {target_num:.4g}). "
            f"Do NOT set `{lhs}`={rhs_val:.4g} alone — {move_dir} `{indep}`{thresh_note} and recompute `{lhs}` so BOTH {law_id} and {bound_pred.id} pass."
        )
    return hints


def _bound_from_givens(givens: dict[str, tuple[float, str]], suffix: str, default: float) -> float:
    for k, (v, _) in givens.items():
        if k.lower().endswith(suffix):
            return float(v)
    return default


def _compute_aabb_escape_hints(
    report: VerificationReport,
    predicates: list[ConstraintPredicate],
    task_inputs: dict[str, Any],
    draft: CandidateDraft | None,
) -> list[str]:
    """Computes verified single-axis placement hints against obstacles, peer routes, and domain bounds."""
    if draft is None or not any(f.law_category == "clash" for f in report.conflicts):
        return []
    clash_pred = next((p for p in predicates if p.operator == "no_clash"), None)
    cfg = clash_pred.target_value if (clash_pred and isinstance(clash_pred.target_value, dict)) else {}
    try:
        clearance = float(cfg.get("clearance_m", 0.0))
    except (TypeError, ValueError, OverflowError):
        return []
    if not math.isfinite(clearance) or clearance < 0.0:
        return []

    givens = _given_numeric_map(task_inputs)
    z_min = _bound_from_givens(givens, "_z_min", float("-inf"))
    z_max = _bound_from_givens(givens, "_z_max", float("inf"))
    y_min = _bound_from_givens(givens, "_y_min", float("-inf"))
    y_max = _bound_from_givens(givens, "_y_max", float("inf"))
    obstacles = [o for o in (task_inputs.get("obstacles") or []) if _validate_aabb_box(o, 0)[0]]
    if not obstacles:
        return []

    hints: list[str] = []
    if not draft.routing_boxes:
        for obs in obstacles[:4]:
            oid = str(obs.get("id") or "obstacle")
            hints.append(
                f"  * Obstacle `{oid}` occupies x=[{float(obs['x0']):.2f}..{float(obs['x1']):.2f}], "
                f"y=[{float(obs['y0']):.2f}..{float(obs['y1']):.2f}], z=[{float(obs['z0']):.2f}..{float(obs['z1']):.2f}] "
                f"(keep >= {clearance:.2f} m clearance on at least one separating axis)."
            )
        return hints

    valid_routes = [
        (i, b) for i, b in enumerate(draft.routing_boxes) if _validate_aabb_box(b, i)[0]
    ]

    def _placement_verified(cand_box: dict[str, Any], self_idx: int, self_sys: str) -> bool:
        for o in obstacles:
            if _aabb_signed_gap(cand_box, o, clearance) < -1e-9:
                return False
        for pj, pb in valid_routes:
            if pj == self_idx:
                continue
            if self_sys and pb.get("system") == self_sys:
                # Same-system segments may abut, but strict volumetric overlap is a self-clash
                ox = min(float(cand_box["x1"]), float(pb["x1"])) - max(float(cand_box["x0"]), float(pb["x0"]))
                oy = min(float(cand_box["y1"]), float(pb["y1"])) - max(float(cand_box["y0"]), float(pb["y0"]))
                oz = min(float(cand_box["z1"]), float(pb["z1"])) - max(float(cand_box["z0"]), float(pb["z0"]))
                if ox > 1e-6 and oy > 1e-6 and oz > 1e-6:
                    return False
                continue
            if _aabb_signed_gap(cand_box, pb, clearance) < -1e-9:
                return False
        return True

    for idx, box in valid_routes[:4]:
        bid = str(box.get("id") or box.get("system") or f"box_{idx}")
        bsys = str(box.get("system") or "")
        dy = float(box["y1"]) - float(box["y0"])
        dz = float(box["z1"]) - float(box["z0"])
        for obs in obstacles:
            if _aabb_signed_gap(box, obs, clearance) >= -1e-9:
                continue
            oid = str(obs.get("id") or "obstacle")
            oy0, oz0 = float(obs["y0"]), float(obs["z0"])
            oy1, oz1 = float(obs["y1"]), float(obs["z1"])
            options: list[str] = []
            if oy0 - clearance - dy >= y_min - 1e-6:
                cand = {**box, "y0": oy0 - clearance - dy, "y1": oy0 - clearance}
                if _placement_verified(cand, idx, bsys):
                    options.append(f"y1 <= {oy0 - clearance:.2f} (keep dy={dy:.2f}m)")
            if oy1 + clearance + dy <= y_max + 1e-6:
                cand = {**box, "y0": oy1 + clearance, "y1": oy1 + clearance + dy}
                if _placement_verified(cand, idx, bsys):
                    options.append(f"y0 >= {oy1 + clearance:.2f} (keep dy={dy:.2f}m)")
            if oz0 - clearance - dz >= z_min - 1e-6:
                cand = {**box, "z0": oz0 - clearance - dz, "z1": oz0 - clearance}
                if _placement_verified(cand, idx, bsys):
                    options.append(f"z1 <= {oz0 - clearance:.2f} (keep dz={dz:.2f}m)")
            if oz1 + clearance + dz <= z_max + 1e-6:
                cand = {**box, "z0": oz1 + clearance, "z1": oz1 + clearance + dz}
                if _placement_verified(cand, idx, bsys):
                    options.append(f"z0 >= {oz1 + clearance:.2f} (keep dz={dz:.2f}m)")
            opt_txt = " OR ".join(options) if options else "adjust box axes/dimensions jointly to clear obstacle & peer routes"
            hints.append(
                f"  * Spatial hint (`{bid}` dz={dz:.2f}m, dy={dy:.2f}m vs `{oid}`): {opt_txt}."
            )
    return hints[:6]


def build_conflict_certificate(
    round_index: int,
    report: VerificationReport,
    *,
    required_variables: list[str] | None = None,
    present_variables: set[str] | None = None,
    task_inputs: dict[str, Any] | None = None,
    predicates: list[ConstraintPredicate] | None = None,
    draft: CandidateDraft | None = None,
) -> ConflictCertificate:
    """Builds a minimal, dependency-aware `ConflictCertificate` naming exact broken steps & coupled equations."""
    failed_predicates = [f.predicate_id for f in report.conflicts]
    violated_steps = report.violated_steps or ["GENERAL"]
    dep_set: set[str] = set()
    for f in report.conflicts:
        dep_set.update(f.dependent_variables)
    dep_vars = sorted(dep_set)

    bullet_lines = [
        f"- [{f.predicate_id} | Step {f.step_id} | {f.law_category}] Expected `{f.expected}`, observed `{f.observed}`: {f.message}"
        for f in report.conflicts[:8]
    ]

    # Surface coupled conservation laws touching any failing variable so multi-variable adjustments
    # (e.g. changing I_x AND recomputing delta_in simultaneously) happen in one atomic patch.
    coupled_law_notes: list[str] = []
    for law in (task_inputs or {}).get("conservation_laws") or []:
        if law.get("kind") == "expression_equality":
            syms = extract_formula_symbols(str(law.get("lhs") or "")) | extract_formula_symbols(str(law.get("rhs") or ""))
            if syms & dep_set:
                coupled_law_notes.append(f"  * {law.get('id', 'LAW')}: {law.get('lhs')} == {law.get('rhs')}")
    sens_hints = _compute_coupled_sensitivity_hints(
        report, predicates or [], task_inputs or {}, draft
    )
    clash_hints = _compute_aabb_escape_hints(
        report, predicates or [], task_inputs or {}, draft
    )
    law_note = (
        "\nCoupled conservation equations involving failing variables (recompute ALL coupled variables consistently whenever any design variable changes):\n"
        + "\n".join(coupled_law_notes[:6] + sens_hints)
        if (coupled_law_notes or sens_hints)
        else ""
    )
    spatial_note = (
        "\n3D AABB Single-Axis Placement Hints (verified against obstacles & peer routes):\n" + "\n".join(clash_hints)
        if clash_hints
        else ""
    )

    missing_req = [
        v for v in (required_variables or []) if present_variables is None or v not in present_variables
    ]
    missing_note = (
        f"\nMissing/unmatched required keys in design_variables: {', '.join(missing_req)} — include ALL exact keys."
        if missing_req
        else ""
    )
    preserved_note = (
        f"Preserve verified steps ({', '.join(report.preserved_steps)}) without altering their values."
        if report.preserved_steps
        else "Return a complete corrected JSON candidate."
    )
    instruction = (
        f"Targeted Repair Round {round_index}: Fix ONLY the failing constraints below.\n"
        + "\n".join(bullet_lines)
        + law_note
        + spatial_note
        + missing_note
        + f"\n{preserved_note}\nReturn updated JSON with patched `claims`, `design_variables`, `routing_boxes`, and `final_answer`."
    )
    return ConflictCertificate(
        round_index=round_index,
        failed_predicates=failed_predicates,
        violated_steps=violated_steps,
        preserved_steps=report.preserved_steps,
        dependent_variables=dep_vars,
        findings=report.conflicts,
        repair_instruction=instruction,
    )


def format_dim_debug(unit_str: str) -> str:
    """Returns canonical dimension label for diagnostic UI display."""
    return format_dim(parse_unit(unit_str).dim)
