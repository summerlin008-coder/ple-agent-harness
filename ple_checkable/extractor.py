"""Task-agnostic Assumption & Physical-Quantity Extractor for engineering drafts."""

from __future__ import annotations

import ast
import json
import operator
import re
from typing import Any

from ple_checkable.models import CandidateDraft, ConstraintPredicate, QuantityClaim

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)
_ARITH_VALUE_RE = re.compile(
    r'(:\s*)([()0-9.+\-*/\s]+?)(\s*[,}\]])'
)
_TRAILING_COMMA_RE = re.compile(r",(\s*[}\]])")


def _safe_const_eval(expr: str) -> float | None:
    ops = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
    unary = {ast.UAdd: operator.pos, ast.USub: operator.neg}

    def _ev(node: ast.AST) -> float:
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and type(node.op) in unary:
            return float(unary[type(node.op)](_ev(node.operand)))
        if isinstance(node, ast.BinOp) and type(node.op) in ops:
            r = _ev(node.right)
            if isinstance(node.op, ast.Div) and r == 0:
                raise ZeroDivisionError
            return float(ops[type(node.op)](_ev(node.left), r))
        raise ValueError("unsupported")

    try:
        return _ev(ast.parse(expr.strip(), mode="eval").body)
    except (SyntaxError, ValueError, ZeroDivisionError):
        return None


def _quote_unquoted_expr_values(raw: str) -> str:
    """Quotes unquoted symbolic value expressions (e.g. `\"x\": 0.55 * \"B_ft\"`) so json.loads succeeds."""
    pattern = re.compile(
        r'((?:^|[{,\n]\s*)"[^"\n]+"\s*:)\s*(?![{\["\s]|(?:true|false|null|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*(?:,|}|\]))([^\n{}\[\]]+?)(\s*(?:,|}|\]))'
    )

    def _quote(m: re.Match[str]) -> str:
        val_txt = m.group(2).strip()
        num = _safe_const_eval(val_txt)
        if num is not None:
            return f"{m.group(1)} {num:.8g}{m.group(3)}"
        return f"{m.group(1)} {json.dumps(val_txt)}{m.group(3)}"

    return pattern.sub(_quote, raw)


def _sanitize_json_like(raw: str) -> str:
    """Repairs common LLM JSON slips: inline arithmetic expressions, symbolic unquoted exprs, and trailing commas."""
    def _repl(m: re.Match[str]) -> str:
        expr = m.group(2).strip()
        if not any(op in expr for op in ("*", "/", "+", "-")):
            return m.group(0)
        # Skip plain negative/positive numbers without an infix arithmetic operator
        if re.fullmatch(r"[-+]?\d+(?:\.\d+)?", expr):
            return m.group(0)
        val = _safe_const_eval(expr)
        if val is None:
            return m.group(0)
        return f"{m.group(1)}{val:.8g}{m.group(3)}"

    cleaned = _ARITH_VALUE_RE.sub(_repl, raw)
    cleaned = _TRAILING_COMMA_RE.sub(r"\1", cleaned)
    try:
        json.loads(cleaned)
        return cleaned
    except json.JSONDecodeError:
        return _TRAILING_COMMA_RE.sub(r"\1", _quote_unquoted_expr_values(cleaned))


def extract_constraint_ledger(task_spec: dict[str, Any]) -> list[ConstraintPredicate]:
    """Builds a structured `ConstraintPredicate` ledger from a task specification.

    Operates purely on declared task constraints, deliverable specifications, and
    governing parameters—never branching on `task_id` or expected answers.
    """
    predicates: list[ConstraintPredicate] = []
    raw_constraints = task_spec.get("constraints") or []
    for idx, item in enumerate(raw_constraints):
        predicates.append(
            ConstraintPredicate(
                id=str(item.get("id") or f"C{idx + 1}"),
                source_span=str(item.get("source_span") or item.get("description") or "task_spec"),
                hard_or_soft=item.get("hard_or_soft", "hard"),
                law_category=item.get("law_category", "code_limit"),
                quantity=str(item["quantity"]),
                unit=str(item.get("unit", "")),
                operator=item.get("operator", "<="),
                target_value=item.get("target_value"),
                tolerance=float(item.get("tolerance", 1e-3)),
                code_clause=str(item.get("code_clause", "")),
                description=str(item.get("description", "")),
            )
        )

    for d_idx, path in enumerate(task_spec.get("deliverables") or []):
        predicates.append(
            ConstraintPredicate(
                id=f"DELIV_{d_idx + 1}",
                source_span=f"deliverables[{d_idx}]",
                hard_or_soft="hard",
                law_category="deliverable",
                quantity=f"deliverable:{path}",
                unit="",
                operator="present",
                target_value=str(path),
                description=f"Required deliverable artifact exists and is non-empty: {path}",
            )
        )
    return predicates


def extract_candidate_draft(raw_response: str | dict[str, Any]) -> CandidateDraft:
    """Extracts a structured `CandidateDraft` with physical claims & assumptions.

    Supports both direct dictionary payloads and LLM responses containing fenced
    or raw JSON blocks, plus fallback regex scraping for Markdown calculations.
    """
    if isinstance(raw_response, dict):
        return _draft_from_dict(raw_response, raw_text=json.dumps(raw_response))

    text = str(raw_response or "").strip()
    parsed = _try_parse_json_payload(text)
    if parsed is not None:
        return _draft_from_dict(parsed, raw_text=text)

    # Fallback: extract `VAR = VALUE UNIT` lines from prose/markdown
    claims: list[QuantityClaim] = []
    design_vars: dict[str, Any] = {}
    pattern = re.compile(
        r'"?(?P<var>[A-Za-z][A-Za-z0-9_]{1,31})"?\s*[:=]\s*'
        r'(?P<val>[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*'
        r'(?P<unit>[A-Za-z°ΔΩ%$/^*0-9_-]{0,20})'
    )
    for idx, match in enumerate(pattern.finditer(text)):
        var = match.group("var")
        val = float(match.group("val"))
        unit = match.group("unit").strip(".,;)")
        design_vars[var] = val
        claims.append(
            QuantityClaim(
                step_id=f"S{idx + 1}",
                variable=var,
                value=val,
                unit=unit,
            )
        )
    return CandidateDraft(
        claims=claims,
        design_variables=design_vars,
        summary=text[:600],
        raw_text=text,
    )


def _try_parse_json_payload(text: str) -> dict[str, Any] | None:
    if not text:
        return None
    candidates: list[str] = [m.group(1) for m in _JSON_BLOCK_RE.finditer(text)]
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])

    for cand in candidates:
        for variant in (cand, _sanitize_json_like(cand)):
            try:
                obj = json.loads(variant)
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue
    return None


def _draft_from_dict(data: dict[str, Any], raw_text: str) -> CandidateDraft:
    raw_claims = data.get("claims") or []
    claims: list[QuantityClaim] = []
    for idx, c in enumerate(raw_claims):
        if not isinstance(c, dict):
            continue
        val = c.get("value")
        try:
            num_val = float(val) if val is not None else None
        except (TypeError, ValueError):
            num_val = None
        inputs_raw = c.get("inputs_used") or {}
        inputs_clean: dict[str, float] = {}
        if isinstance(inputs_raw, dict):
            for k, v in inputs_raw.items():
                try:
                    inputs_clean[str(k)] = float(v)
                except (TypeError, ValueError):
                    continue
        claims.append(
            QuantityClaim(
                step_id=str(c.get("step_id") or f"S{idx + 1}"),
                variable=str(c.get("variable") or c.get("quantity") or f"var_{idx + 1}"),
                value=num_val,
                unit=str(c.get("unit") or ""),
                formula=str(c.get("formula") or ""),
                inputs_used=inputs_clean,
                assumptions=[str(a) for a in (c.get("assumptions") or [])],
                code_clause=str(c.get("code_clause") or ""),
                temperature_mode=_norm_mode(c.get("temperature_mode"), {"absolute", "delta"}),
                pressure_mode=_norm_mode(c.get("pressure_mode"), {"gauge", "absolute"}),
                geometry_mode=_norm_mode(c.get("geometry_mode"), {"radius", "diameter"}),
            )
        )

    design_vars = dict(data.get("design_variables") or {})
    final_answer = data.get("final_answer") if isinstance(data.get("final_answer"), dict) else {}
    # Populate missing design_variables from claims or final_answer when unambiguous
    for claim in claims:
        if claim.variable not in design_vars and claim.value is not None:
            design_vars[claim.variable] = claim.value
    for k, v in final_answer.items():
        if k not in design_vars and isinstance(v, (int, float)) and not isinstance(v, bool):
            design_vars[k] = float(v)

    routing_boxes = [b for b in (data.get("routing_boxes") or []) if isinstance(b, dict)]
    deliverables = [str(d) for d in (data.get("deliverables_written") or [])]
    assumptions = [str(a) for a in (data.get("assumptions") or [])]

    return CandidateDraft(
        claims=claims,
        design_variables=design_vars,
        routing_boxes=routing_boxes,
        deliverables_written=deliverables,
        assumptions=assumptions,
        final_answer=final_answer,
        summary=str(data.get("summary") or ""),
        raw_text=raw_text,
    )


def _norm_mode(raw: Any, allowed: set[str]) -> str:
    val = str(raw or "unspecified").strip().lower()
    return val if val in allowed else "unspecified"
