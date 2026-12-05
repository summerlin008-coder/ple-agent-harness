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

CHECKER_VERSION = "0.1.0"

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


def safe_eval_formula(expr: str, env: dict[str, float]) -> float:
    """Safely evaluates an algebraic formula AST using only numerical inputs and math ops."""
    if not expr or not expr.strip():
        raise ValueError("Empty formula expression")
    # Take the last semicolon-separated clause if LLM emitted chained steps
    if ";" in expr:
        expr = expr.split(";")[-1]
    # Support `lhs = rhs` by evaluating rhs
    if "=" in expr and "==" not in expr and "<=" not in expr and ">=" not in expr:
        expr = expr.split("=")[-1]
    # Normalize engineering prime notation (e.g. f_c' -> f_c_prime) and power operator
    expr = expr.strip().replace("^", "**").replace("'", "_prime")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Invalid formula syntax: {exc.msg}") from exc
    return float(_eval_ast(tree.body, env))


def _eval_ast(node: ast.AST, env: dict[str, float]) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.Name):
        if node.id in env:
            return float(env[node.id])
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
        if isinstance(node.op, ast.Div) and right == 0:
            raise ValueError("Division by zero in formula")
        return float(_SAFE_BINOPS[type(node.op)](left, right))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        fname = node.func.id
        if fname not in _SAFE_FUNCS or not callable(_SAFE_FUNCS[fname]):
            raise ValueError(f"Unsupported function call: {fname}")
        args = [_eval_ast(a, env) for a in node.args]
        return float(_SAFE_FUNCS[fname](*args))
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


def verify_candidate(
    draft: CandidateDraft,
    predicates: list[ConstraintPredicate],
    task_inputs: dict[str, Any] | None = None,
) -> VerificationReport:
    """Deterministically verifies a `CandidateDraft` against physical laws and `predicates`.

    Checks:
      1. Formula self-consistency (claimed arithmetic vs independent AST re-evaluation).
      2. Physical conservation laws declared in `task_inputs['conservation_laws']`.
      3. Task-agnostic predicates (unit compatibility, bounds, geometry/AABB clash, deliverables).
    Unsupported or missing-variable predicates are marked `UNKNOWN` (never silently `PASS`).
    """
    task_inputs = task_inputs or {}
    findings: list[VerificationFinding] = []
    claim_by_var: dict[str, QuantityClaim] = {c.variable: c for c in draft.claims}

    # 1. Check self-consistency of every claimed formula against claimed inputs
    #    Keep as soft diagnostic if authoritative task conservation_laws already exist for the task,
    #    so shorthand LLM formula strings never falsely veto a fully compliant numerical design.
    has_task_laws = bool(task_inputs.get("conservation_laws"))
    for claim in draft.claims:
        if claim.formula and claim.value is not None and claim.inputs_used:
            f_finding = _check_claim_formula(
                claim, task_inputs, hard_when_discrepant=(not has_task_laws)
            )
            if f_finding is not None:
                findings.append(f_finding)

    # 2. Check universal physics conservation / balance laws declared on task_inputs
    for law_idx, law in enumerate(task_inputs.get("conservation_laws") or []):
        findings.append(_check_conservation_law(law_idx, law, draft, claim_by_var, task_inputs))

    # 3. Check all extracted predicates
    for pred in predicates:
        findings.append(_evaluate_predicate(pred, draft, claim_by_var, task_inputs))

    hard_findings = [f for f in findings if f.hard_or_soft == "hard"]
    soft_findings = [f for f in findings if f.hard_or_soft == "soft"]

    hard_passed = sum(1 for f in hard_findings if f.status == HardGateStatus.PASS)
    hard_total = len(hard_findings)
    hard_unknown = sum(1 for f in hard_findings if f.status == HardGateStatus.UNKNOWN)
    soft_passed = sum(1 for f in soft_findings if f.status == HardGateStatus.PASS)
    soft_total = len(soft_findings)
    unknown_count = hard_unknown

    conflicts = [
        f
        for f in findings
        if (f.hard_or_soft == "hard" and f.status != HardGateStatus.PASS)
        or (f.hard_or_soft == "soft" and f.status == HardGateStatus.FAIL)
    ]
    hard_conflicts = [f for f in conflicts if f.hard_or_soft == "hard"]
    total_residual = sum(f.normalized_residual for f in hard_conflicts)

    # Fraction p of all evaluated constraints met (PLE formula s = 0.4*p + 0.6*G*O')
    evaluated = [f for f in findings if not (f.hard_or_soft == "soft" and f.status == HardGateStatus.UNKNOWN)]
    total_constraints = len(evaluated)
    total_passed = sum(1 for f in evaluated if f.status == HardGateStatus.PASS)
    p_frac = (total_passed / total_constraints) if total_constraints > 0 else 0.0
    all_hard = hard_total > 0 and hard_passed == hard_total and hard_unknown == 0
    hard_gate_g = 1 if all_hard else 0

    violated_steps = sorted({f.step_id for f in hard_conflicts if f.step_id})
    all_steps = {c.step_id for c in draft.claims} | {f.step_id for f in findings if f.step_id}
    preserved_steps = sorted(s for s in all_steps if s and s not in violated_steps)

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


def _check_claim_formula(
    claim: QuantityClaim,
    task_inputs: dict[str, Any],
    *,
    hard_when_discrepant: bool = True,
) -> VerificationFinding | None:
    env: dict[str, float] = {}
    for k, v in task_inputs.get("known_constants", {}).items():
        if isinstance(v, (int, float)):
            env[str(k)] = float(v)
    for k, v in claim.inputs_used.items():
        key = str(k)
        env[key] = float(v)
        if "'" in key:
            env[key.replace("'", "_prime")] = float(v)
    try:
        recomputed = safe_eval_formula(claim.formula, env)
    except ValueError as exc:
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
    )


def _lookup_numeric(
    var_name: str,
    target_unit: str,
    draft: CandidateDraft,
    claim_by_var: dict[str, QuantityClaim],
    task_inputs: dict[str, Any],
) -> tuple[float | None, str, str | None]:
    """Looks up a variable from claims/design_variables/task_inputs and converts units."""
    claim = claim_by_var.get(var_name)
    raw_val: float | None = None
    src_unit = ""
    step_id = "DESIGN"
    temp_mode = "unspecified"
    press_mode = "unspecified"

    # Lookup prefers explicit design_variables when numeric (ensuring patch merges take effect),
    # falling back to claim.value, final_answer, and task_inputs['given'].
    if var_name in draft.design_variables:
        v = draft.design_variables[var_name]
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            raw_val = float(v)
            src_unit = str(
                draft.design_variables.get(f"{var_name}_unit")
                or (claim.unit if claim is not None else "")
                or target_unit
            )
            if claim is not None:
                step_id = claim.step_id
                temp_mode = claim.temperature_mode
                press_mode = claim.pressure_mode
    elif claim is not None and claim.value is not None:
        raw_val = claim.value
        src_unit = claim.unit
        step_id = claim.step_id
        temp_mode = claim.temperature_mode
        press_mode = claim.pressure_mode
    elif var_name in draft.final_answer:
        v = draft.final_answer[var_name]
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            raw_val = float(v)
            src_unit = target_unit
    elif var_name in (task_inputs.get("given") or {}):
        g = task_inputs["given"][var_name]
        if isinstance(g, dict):
            raw_val = float(g["value"])
            src_unit = str(g.get("unit") or target_unit)
        elif isinstance(g, (int, float)):
            raw_val = float(g)
            src_unit = target_unit

    if raw_val is None or not math.isfinite(raw_val):
        return None, step_id, f"Missing or non-finite value for `{var_name}`"

    if target_unit and src_unit and src_unit != target_unit:
        try:
            converted = convert_value(
                raw_val,
                src_unit,
                target_unit,
                temperature_mode=temp_mode,
                pressure_mode=press_mode,
            )
            return converted, step_id, None
        except UnitConversionError as exc:
            return None, step_id, str(exc)

    return raw_val, step_id, None


def _check_conservation_law(
    idx: int,
    law: dict[str, Any],
    draft: CandidateDraft,
    claim_by_var: dict[str, QuantityClaim],
    task_inputs: dict[str, Any],
) -> VerificationFinding:
    """Evaluates physical closure laws (heat balance, 3-phase power, statics, Darcy, mass)."""
    law_id = str(law.get("id") or f"LAW_{idx + 1}")
    kind = str(law.get("kind") or "")
    tol = float(law.get("rel_tol", 0.02))
    unit = str(law.get("unit") or "")
    step_id = str(law.get("step_id") or "CLOSURE")

    # Build canonical evaluation dict from design_variables + claims + task_inputs['given']
    env: dict[str, float] = {}
    for k, v in (task_inputs.get("given") or {}).items():
        if isinstance(v, dict) and isinstance(v.get("value"), (int, float)):
            env[k] = float(v["value"])
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            env[k] = float(v)
    for c in draft.claims:
        if c.value is not None and c.variable not in env:
            env[c.variable] = c.value
            if c.step_id and step_id == "CLOSURE":
                step_id = c.step_id
    for k, v in draft.design_variables.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            env[k] = float(v)

    try:
        if kind == "expression_equality":
            lhs_val = safe_eval_formula(law["lhs"], env)
            rhs_val = safe_eval_formula(law["rhs"], env)
            scale = max(abs(rhs_val), abs(lhs_val), float(law.get("min_scale", 1e-6)))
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
                signed_margin=(tol - rel_err),
                normalized_residual=0.0 if passed else min(rel_err / max(tol, 1e-6), 10.0),
                message=msg,
            )
        if kind == "static_equilibrium":
            terms = [safe_eval_formula(t, env) for t in law.get("terms", [])]
            net = sum(terms)
            scale = max(sum(abs(t) for t in terms), 1.0)
            rel_err = abs(net) / scale
            passed = rel_err <= tol
            return VerificationFinding(
                predicate_id=law_id,
                step_id=step_id,
                law_category="equilibrium",
                hard_or_soft="hard",
                status=HardGateStatus.PASS if passed else HardGateStatus.FAIL,
                expected=f"0 ± {tol * scale:.4g} {unit}".strip(),
                observed=f"{net:.4g} {unit}".strip(),
                unit=unit,
                signed_margin=(tol - rel_err),
                normalized_residual=0.0 if passed else min(rel_err / max(tol, 1e-6), 10.0),
                message=(
                    f"Equilibrium `{law.get('label', law_id)}` closes (residual={net:.4g} {unit})."
                    if passed
                    else f"Equilibrium `{law.get('label', law_id)}` UNBALANCED: net={net:.4g} {unit}."
                ),
            )
    except ValueError as exc:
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
            normalized_residual=1.0,
            message=f"Cannot evaluate conservation law `{law_id}`: {exc}",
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
        normalized_residual=1.0,
        message=f"Unsupported conservation law kind `{kind}`; marked UNKNOWN.",
    )


def _evaluate_predicate(
    pred: ConstraintPredicate,
    draft: CandidateDraft,
    claim_by_var: dict[str, QuantityClaim],
    task_inputs: dict[str, Any],
) -> VerificationFinding:
    # 1. Deliverable presence check
    if pred.operator == "present":
        target_path = str(pred.target_value or pred.quantity)
        matched = any(
            p == target_path or p.endswith("/" + target_path.lstrip("/")) or target_path in p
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
    val, step_id, err = _lookup_numeric(pred.quantity, pred.unit, draft, claim_by_var, task_inputs)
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
            normalized_residual=1.0,
            message=f"Predicate {pred.id} ({pred.quantity}) failed check: {err}",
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
                normalized_residual=1.0,
                message=f"Step {step_id} used absolute temperature mode where delta temperature `{pred.unit}` is required.",
        )

    # Evaluate dynamic expression target if target_value is a string formula
    target_num: float
    if isinstance(pred.target_value, str):
        env = _build_env(draft, task_inputs)
        try:
            target_num = safe_eval_formula(pred.target_value, env)
        except ValueError as exc:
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
                normalized_residual=1.0,
                message=f"Cannot evaluate target expression for {pred.id}: {exc}",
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
            normalized_residual=1.0,
            message=f"Non-numeric target for {pred.id}; marked UNKNOWN.",
        )

    scale = max(abs(target_num), 1e-6)
    passed = False
    signed_margin = 0.0
    if pred.operator == "<=":
        signed_margin = target_num - val
        passed = val <= target_num + pred.tolerance * scale
    elif pred.operator == "<":
        signed_margin = target_num - val
        passed = val < target_num
    elif pred.operator == ">=":
        signed_margin = val - target_num
        passed = val >= target_num - pred.tolerance * scale
    elif pred.operator == ">":
        signed_margin = val - target_num
        passed = val > target_num
    elif pred.operator in ("==", "within_rel_tol"):
        rel_err = abs(val - target_num) / scale
        signed_margin = (pred.tolerance - rel_err) * scale
        passed = rel_err <= pred.tolerance

    residual = 0.0 if passed else min(abs(signed_margin) / scale, 10.0)
    trap = detect_common_scale_error(val, target_num) if (not passed and pred.operator in ("==", "within_rel_tol")) else None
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
    )


def _check_aabb_clashes(
    pred: ConstraintPredicate,
    draft: CandidateDraft,
    task_inputs: dict[str, Any],
) -> VerificationFinding:
    """Checks 3D axis-aligned bounding boxes (routing_boxes + fixed obstacles) for collisions."""
    clearance = float(
        pred.target_value.get("clearance_m", 0.0)
        if isinstance(pred.target_value, dict)
        else 0.0
    )
    obstacles = list(task_inputs.get("obstacles") or [])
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
            normalized_residual=1.0,
            message="No routing bounding boxes found to verify clash-free clearance.",
        )

    clashes: list[str] = []
    min_gap = float("inf")
    all_fixed = obstacles
    for b in boxes:
        bid = str(b.get("id") or b.get("system") or "route")
        for obs in all_fixed:
            oid = str(obs.get("id") or "obstacle")
            gap = _aabb_signed_gap(b, obs, clearance)
            min_gap = min(min_gap, gap)
            if gap < 0:
                clashes.append(f"{bid} vs {oid} (penetration={-gap:.3f}m)")
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            b1, b2 = boxes[i], boxes[j]
            if b1.get("system") and b1.get("system") == b2.get("system"):
                continue  # Connected segments of the same run may touch
            gap = _aabb_signed_gap(b1, b2, clearance)
            min_gap = min(min_gap, gap)
            if gap < 0:
                clashes.append(f"{b1.get('id', i)} vs {b2.get('id', j)} (penetration={-gap:.3f}m)")

    passed = len(clashes) == 0
    margin = min_gap if math.isfinite(min_gap) else 0.0
    return VerificationFinding(
        predicate_id=pred.id,
        step_id="ROUTING",
        law_category="clash",
        hard_or_soft=pred.hard_or_soft,
        status=HardGateStatus.PASS if passed else HardGateStatus.FAIL,
        expected=f"0 clashes (clearance >= {clearance:.3f} m)",
        observed=f"{len(clashes)} clash(es): {'; '.join(clashes[:4])}" if clashes else f"0 clashes (min gap {margin:.3f} m)",
        unit="m",
        signed_margin=round(margin, 4),
        normalized_residual=0.0 if passed else float(len(clashes)),
        message=(
            f"All {len(boxes)} routed volumes are clash-free against {len(all_fixed)} obstacles (min gap {margin:.3f} m)."
            if passed
            else f"Detected {len(clashes)} geometric clash(es): {'; '.join(clashes[:4])}."
        ),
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
        # Compute penetration depth as negative overlap
        ox = min(ax1, bx1) - max(ax0, bx0)
        oy = min(ay1, by1) - max(ay0, by0)
        oz = min(az1, bz1) - max(az0, bz0)
        return -min(ox, oy, oz) - clearance
    return sep - clearance


def _build_env(draft: CandidateDraft, task_inputs: dict[str, Any]) -> dict[str, float]:
    env: dict[str, float] = {}
    for k, v in (task_inputs.get("given") or {}).items():
        if isinstance(v, dict) and isinstance(v.get("value"), (int, float)):
            env[k] = float(v["value"])
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            env[k] = float(v)
    for c in draft.claims:
        if c.value is not None and c.variable not in env:
            env[c.variable] = c.value
    for k, v in draft.design_variables.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            env[k] = float(v)
    return env


def build_conflict_certificate(
    round_index: int,
    report: VerificationReport,
    *,
    required_variables: list[str] | None = None,
    present_variables: set[str] | None = None,
) -> ConflictCertificate:
    """Builds a minimal, targeted `ConflictCertificate` naming exact broken steps & variables."""
    failed_predicates = [f.predicate_id for f in report.conflicts]
    violated_steps = report.violated_steps or ["GENERAL"]
    dep_vars = sorted({
        f.predicate_id.split("_")[-1] if f.predicate_id.startswith("FORMULA_") else f.message.split("`")[1]
        for f in report.conflicts
        if "`" in f.message or f.predicate_id.startswith("FORMULA_")
    })
    bullet_lines = [
        f"- [{f.predicate_id} | Step {f.step_id} | {f.law_category}] Expected `{f.expected}`, observed `{f.observed}`: {f.message}"
        for f in report.conflicts[:8]
    ]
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
