"""Tests for deterministic physics, formula AST, conservation, clash, and unknown checks."""

import pytest

from ple_checkable.models import CandidateDraft, ConstraintPredicate, HardGateStatus, QuantityClaim
from ple_checkable.verifier import (
    build_conflict_certificate,
    safe_eval_formula,
    verify_candidate,
)


def test_safe_eval_rejects_arbitrary_code():
    assert safe_eval_formula("2 * sqrt(9) + a", {"a": 4.0}) == 10.0
    assert safe_eval_formula("phi * f_c_prime", {"phi": 0.65, "f_c_prime": 4.0}) == 2.6
    with pytest.raises(ValueError):
        safe_eval_formula("f_c' * (", {})
    with pytest.raises(ValueError):
        safe_eval_formula("__import__('os').system('echo hi')", {})


def test_verifier_catches_formula_unit_slip_and_generates_certificate():
    draft = CandidateDraft(
        claims=[
            QuantityClaim(
                step_id="S1",
                variable="M_u",
                value=182.4,  # Forgot * 12 ft->in conversion!
                unit="kip*in",
                formula="((w_u * L^2 / 2) + P_u * L) * 12",
                inputs_used={"w_u": 1.2, "L": 12.0, "P_u": 8.0},
            ),
            QuantityClaim(step_id="S2", variable="V_u", value=22.4, unit="kips"),
        ],
        design_variables={"M_u": 182.4, "V_u": 22.4},
    )
    preds = [
        ConstraintPredicate(
            id="C_MU",
            source_span="prompt",
            quantity="M_u",
            unit="kip*in",
            operator="within_rel_tol",
            target_value=2188.8,
            tolerance=0.015,
        ),
        ConstraintPredicate(
            id="C_VU",
            source_span="prompt",
            quantity="V_u",
            unit="kips",
            operator="within_rel_tol",
            target_value=22.4,
            tolerance=0.015,
        ),
    ]
    report = verify_candidate(draft, preds)
    assert not report.all_hard_passed
    assert report.hard_gate_G == 0
    assert "S1" in report.violated_steps
    assert "S2" in report.preserved_steps

    cert = build_conflict_certificate(1, report)
    assert "C_MU" in cert.failed_predicates
    assert "factor-of-12" in cert.repair_instruction
    assert "Preserve verified steps (S2)" in cert.repair_instruction


def test_verifier_marks_missing_variables_unknown_never_pass():
    draft = CandidateDraft(claims=[], design_variables={})
    preds = [
        ConstraintPredicate(
            id="C_REQ",
            source_span="prompt",
            quantity="FS_slide",
            unit="ratio",
            operator=">=",
            target_value=1.5,
        )
    ]
    report = verify_candidate(draft, preds)
    assert not report.all_hard_passed
    assert report.unknown_count == 1
    assert report.findings[0].status == HardGateStatus.UNKNOWN


def test_verifier_detects_3d_aabb_clash_and_passes_clean_clearance():
    pred = ConstraintPredicate(
        id="C_CLASH",
        source_span="corridor",
        law_category="clash",
        quantity="routing_boxes",
        unit="m",
        operator="no_clash",
        target_value={"clearance_m": 0.15},
    )
    task_inputs = {
        "obstacles": [{"id": "girder_1", "x0": 0, "y0": 1.4, "z0": 3.5, "x1": 10, "y1": 2.2, "z1": 4.2}]
    }
    clashing = CandidateDraft(
        routing_boxes=[
            {"id": "chw", "system": "chw", "x0": 0, "y0": 1.6, "z0": 3.2, "x1": 10, "y1": 2.0, "z1": 3.6}
        ]
    )
    rep_fail = verify_candidate(clashing, [pred], task_inputs)
    assert not rep_fail.all_hard_passed
    assert rep_fail.findings[0].status == HardGateStatus.FAIL

    clear = CandidateDraft(
        routing_boxes=[
            {"id": "chw", "system": "chw", "x0": 0, "y0": 0.2, "z0": 3.1, "x1": 10, "y1": 0.7, "z1": 3.6}
        ]
    )
    rep_ok = verify_candidate(clear, [pred], task_inputs)
    assert rep_ok.all_hard_passed
    assert rep_ok.findings[0].signed_margin is not None and rep_ok.findings[0].signed_margin > 0.5


def test_verifier_checks_static_equilibrium_law():
    task_inputs = {
        "conservation_laws": [
            {
                "id": "EQ_FY",
                "kind": "static_equilibrium",
                "label": "Vertical force balance",
                "terms": ["R_A", "R_B", "-P_down"],
                "unit": "kips",
                "rel_tol": 0.01,
            }
        ]
    }
    bad = CandidateDraft(design_variables={"R_A": 10.0, "R_B": 10.0, "P_down": 25.0})
    good = CandidateDraft(design_variables={"R_A": 12.5, "R_B": 12.5, "P_down": 25.0})
    assert not verify_candidate(bad, [], task_inputs).all_hard_passed
    assert verify_candidate(good, [], task_inputs).all_hard_passed


def test_immutable_given_cannot_be_overwritten_by_candidate():
    task_inputs = {
        "given": {"P_down": 25.0},
        "conservation_laws": [
            {
                "id": "EQ_FY",
                "kind": "static_equilibrium",
                "label": "Vertical balance",
                "terms": ["R_A", "R_B", "-P_down"],
                "unit": "kips",
                "rel_tol": 0.01,
            }
        ],
    }
    cheating = CandidateDraft(design_variables={"R_A": 10.0, "R_B": 10.0, "P_down": 20.0})
    rep = verify_candidate(cheating, [], task_inputs)
    assert not rep.all_hard_passed
    assert any(f.predicate_id == "IMMUTABLE_GIVEN_P_down" and f.status == HardGateStatus.FAIL for f in rep.findings)
    assert any(f.predicate_id == "EQ_FY" and f.status == HardGateStatus.FAIL for f in rep.findings)


def test_score_invariance_to_auxiliary_formula_commentary():
    preds = [
        ConstraintPredicate(id="C1", source_span="spec", quantity="v_max", unit="plf", operator="<=", target_value=500.0)
    ]
    plain = CandidateDraft(design_variables={"v_max": 480.0})
    noisy = CandidateDraft(
        claims=[
            QuantityClaim(
                step_id="S1",
                variable="v_max",
                value=480.0,
                unit="plf",
                formula="V_total / B_y",  # Shorthand formula discrepancy
                inputs_used={"V_total": 76.8, "B_y": 80.0},
            )
        ],
        design_variables={"v_max": 480.0},
    )
    rep_plain = verify_candidate(plain, preds, {"conservation_laws": [{"id": "L1", "kind": "expression_equality", "lhs": "v_max", "rhs": "480.0", "unit": "plf"}]})
    rep_noisy = verify_candidate(noisy, preds, {"conservation_laws": [{"id": "L1", "kind": "expression_equality", "lhs": "v_max", "rhs": "480.0", "unit": "plf"}]})
    assert rep_plain.constraint_fraction_p == rep_noisy.constraint_fraction_p == 1.0
    assert rep_plain.hard_gate_G == rep_noisy.hard_gate_G == 1


def test_coupled_step_attribution_and_continuous_aabb_residual():
    # Coupled conservation law must attribute to LHS step and unfreeze coupled variables
    preds = [ConstraintPredicate(id="C_DEFL", source_span="spec", quantity="delta_in", unit="in", operator="<=", target_value=0.4)]
    ti = {
        "conservation_laws": [
            {"id": "LAW_DELTA", "kind": "expression_equality", "lhs": "delta_in", "rhs": "100.0 / I_x", "unit": "in", "rel_tol": 0.02}
        ]
    }
    draft = CandidateDraft(
        claims=[
            QuantityClaim(step_id="S1", variable="M_u", value=100.0, unit="kip*in"),
            QuantityClaim(step_id="S4", variable="I_x", value=100.0, unit="in^4"),
            QuantityClaim(step_id="S5", variable="delta_in", value=0.4, unit="in"),
        ],
        design_variables={"M_u": 100.0, "I_x": 100.0, "delta_in": 0.4},
    )
    rep = verify_candidate(draft, preds, ti)
    law_f = next(f for f in rep.findings if f.predicate_id == "LAW_DELTA")
    assert law_f.step_id == "S5"
    assert "S4" not in rep.preserved_steps  # I_x is coupled to failing LAW_DELTA
    cert = build_conflict_certificate(1, rep, task_inputs=ti)
    assert "LAW_DELTA: delta_in == 100.0 / I_x" in cert.repair_instruction

    # Continuous AABB residual must reward clearance deficit improvement (0.35m -> 0.15m)
    clash_pred = ConstraintPredicate(
        id="C_CLASH",
        source_span="corridor",
        law_category="clash",
        quantity="routing_boxes",
        unit="m",
        operator="no_clash",
        target_value={"clearance_m": 0.15, "required_systems": ["chw", "tray"], "min_boxes": 2},
    )
    obs = {"obstacles": [{"id": "sprink", "x0": 0, "y0": 0, "z0": 2.85, "x1": 10, "y1": 4, "z1": 3.05}]}
    worse = CandidateDraft(
        routing_boxes=[
            {"id": "chw", "system": "chw", "x0": 0, "y0": 0.3, "z0": 2.7, "x1": 10, "y1": 0.8, "z1": 3.2},
            {"id": "tray", "system": "tray", "x0": 0, "y0": 2.5, "z0": 3.22, "x1": 10, "y1": 3.1, "z1": 3.47},
        ]
    )
    better = CandidateDraft(
        routing_boxes=[
            {"id": "chw", "system": "chw", "x0": 0, "y0": 0.3, "z0": 3.05, "x1": 10, "y1": 0.8, "z1": 3.55},
            {"id": "tray", "system": "tray", "x0": 0, "y0": 2.5, "z0": 3.22, "x1": 10, "y1": 3.1, "z1": 3.47},
        ]
    )
    r_worse = verify_candidate(worse, [clash_pred], obs)
    r_better = verify_candidate(better, [clash_pred], obs)
    assert r_better.total_normalized_residual < r_worse.total_normalized_residual

    # Malformed inverted AABB box must fail hard
    malformed = CandidateDraft(routing_boxes=[{"id": "chw", "system": "chw", "x0": 10, "y0": 0, "z0": 3, "x1": 0, "y1": 1, "z1": 4}])
    r_bad = verify_candidate(malformed, [clash_pred], obs)
    assert not r_bad.all_hard_passed
    assert r_bad.findings[0].status == HardGateStatus.FAIL


def test_frozen_denominator_ignores_omitted_soft_and_tampered_givens_keep_fixed_p():
    preds = [
        ConstraintPredicate(id="C_HARD", source_span="s", hard_or_soft="hard", quantity="x", unit="ft", operator=">=", target_value=10.0),
        ConstraintPredicate(id="C_SOFT", source_span="s", hard_or_soft="soft", quantity="y", unit="ft", operator="<=", target_value=5.0),
    ]
    # Omitting soft variable y leaves it UNKNOWN, which must stay in p's denominator (p = 0.5, NOT 1.0!)
    omitted_soft = CandidateDraft(design_variables={"x": 12.0})
    failing_soft = CandidateDraft(design_variables={"x": 12.0, "y": 8.0})
    rep_omitted = verify_candidate(omitted_soft, preds)
    rep_failing = verify_candidate(failing_soft, preds)
    assert rep_omitted.constraint_fraction_p == 0.5
    assert rep_failing.constraint_fraction_p == 0.5

    # Tampering with immutable given fails G=0 while keeping frozen task-ledger p denominator fixed
    tampered = CandidateDraft(design_variables={"x": 12.0, "y": 4.0, "load_kips": 1.0})
    rep_tamp = verify_candidate(tampered, preds, {"given": {"load_kips": 10.0}})
    assert rep_tamp.hard_gate_G == 0
    assert rep_tamp.constraint_fraction_p == 1.0  # Fixed denominator over C_HARD + C_SOFT


def test_mixed_unit_equilibrium_empty_law_and_resolver_edge_cases():
    # 1. Mixed-unit static equilibrium: +1 kip + (-1 lbf) MUST FAIL, +1 kip + (-1000 lbf) MUST PASS
    eq_ti = {
        "conservation_laws": [
            {"id": "LAW_EQ", "kind": "static_equilibrium", "terms": ["R_a", "P_load"], "unit": "kips", "rel_tol": 0.01}
        ]
    }
    unbalanced = CandidateDraft(
        claims=[
            QuantityClaim(step_id="S1", variable="R_a", value=1.0, unit="kips"),
            QuantityClaim(step_id="S2", variable="P_load", value=-1.0, unit="lbf"),
        ],
        design_variables={"R_a": 1.0, "P_load": -1.0},  # omits _unit, must honor claim.unit ("lbf")
    )
    balanced = CandidateDraft(
        claims=[
            QuantityClaim(step_id="S1", variable="R_a", value=1.0, unit="kips"),
            QuantityClaim(step_id="S2", variable="P_load", value=-1000.0, unit="lbf"),
        ],
        design_variables={"R_a": 1.0, "P_load": -1000.0},
    )
    rep_unbal = verify_candidate(unbalanced, [], eq_ti)
    rep_bal = verify_candidate(balanced, [], eq_ti)
    assert rep_unbal.hard_gate_G == 0 and rep_unbal.findings[0].status == HardGateStatus.FAIL
    assert rep_bal.hard_gate_G == 1 and rep_bal.findings[0].status == HardGateStatus.PASS

    # 2. Empty static_equilibrium terms MUST FAIL (never vacuous sum([]) == 0 pass!)
    empty_eq = {"conservation_laws": [{"id": "LAW_EMPTY", "kind": "static_equilibrium", "terms": [], "unit": "kips"}]}
    rep_empty = verify_candidate(balanced, [], empty_eq)
    assert rep_empty.hard_gate_G == 0 and rep_empty.findings[0].status == HardGateStatus.FAIL

    # 3. Given restated in equivalent units passes; 1% drift fails immutable check
    preds = [ConstraintPredicate(id="C_SPAN", source_span="s", law_category="dimensional", quantity="L", unit="ft", operator=">=", target_value=10.0)]
    ti_given = {"given": {"L": {"value": 10.0, "unit": "ft"}}}
    equiv = CandidateDraft(design_variables={"L": 120.0, "L_unit": "in"})
    drift_1pct = CandidateDraft(design_variables={"L": 10.1, "L_unit": "ft"})
    assert verify_candidate(equiv, preds, ti_given).hard_gate_G == 1
    assert verify_candidate(drift_1pct, preds, ti_given).hard_gate_G == 0

    # 4. final_answer bare scalar without explicit unit cannot pass dimensional predicate
    fa_no_unit = CandidateDraft(final_answer={"L": 12.0})
    rep_fa = verify_candidate(fa_no_unit, preds)
    assert rep_fa.hard_gate_G == 0 and rep_fa.findings[0].status == HardGateStatus.FAIL

    # 5. Continuous AABB clash residual has no +1.0 jump across pair-count transitions
    clash_pred = ConstraintPredicate(
        id="C_CL",
        source_span="c",
        law_category="clash",
        quantity="routing_boxes",
        unit="m",
        operator="no_clash",
        target_value={"clearance_m": 0.15, "min_boxes": 1},
    )
    obs = {"obstacles": [{"id": "beam", "x0": 0, "y0": 0, "z0": 0, "x1": 10, "y1": 1, "z1": 1}]}
    barely_violating = CandidateDraft(routing_boxes=[{"id": "p", "system": "chw", "x0": 0, "y0": 0, "z0": 1.14, "x1": 10, "y1": 1, "z1": 2.0}])
    rep_bare = verify_candidate(barely_violating, [clash_pred], obs)
    assert 0.0 < rep_bare.total_normalized_residual < 0.2  # 0.01 / 0.15 = 0.066667 without discontinuous +1.0 step

    # 6. Expression equality `F = X` in kips with F=1 kip and X=1 ft MUST fail dimensional check
    dim_eq = {"conservation_laws": [{"id": "LAW_FX", "kind": "expression_equality", "lhs": "F", "rhs": "X", "unit": "kips"}]}
    mismatched_fx = CandidateDraft(
        claims=[
            QuantityClaim(step_id="S1", variable="F", value=1.0, unit="kips"),
            QuantityClaim(step_id="S2", variable="X", value=1.0, unit="ft"),
        ],
        design_variables={"F": 1.0, "X": 1.0},
    )
    rep_fx = verify_candidate(mismatched_fx, [], dim_eq)
    assert rep_fx.hard_gate_G == 0 and rep_fx.findings[0].status == HardGateStatus.FAIL

    # 7. Static equilibrium operand_units CANNOT bypass common balance unit eq_unit
    op_eq = {
        "conservation_laws": [
            {
                "id": "LAW_OP",
                "kind": "static_equilibrium",
                "terms": ["R_a", "P_load"],
                "unit": "kips",
                "operand_units": {"R_a": "kips", "P_load": "lbf"},
                "rel_tol": 0.01,
            }
        ]
    }
    rep_op_fail = verify_candidate(CandidateDraft(design_variables={"R_a": 1.0, "P_load": -1.0}), [], op_eq)
    rep_op_pass = verify_candidate(CandidateDraft(design_variables={"R_a": 1.0, "P_load": -1000.0}), [], op_eq)
    assert rep_op_fail.hard_gate_G == 0 and rep_op_fail.findings[0].status == HardGateStatus.FAIL
    assert rep_op_pass.hard_gate_G == 1 and rep_op_pass.findings[0].status == HardGateStatus.PASS

    # 8. Structured or scalar final_answer restatement mutating immutable given MUST FAIL
    fa_tamp = CandidateDraft(design_variables={"L": 10.0, "L_unit": "ft"}, final_answer={"L": {"value": 5.0, "unit": "ft"}})
    rep_fa_tamp = verify_candidate(fa_tamp, preds, ti_given)
    assert rep_fa_tamp.hard_gate_G == 0 and any(f.predicate_id == "IMMUTABLE_GIVEN_L" for f in rep_fa_tamp.findings)


def test_coupled_sensitivity_and_aabb_escape_hints_in_conflict_certificate():
    # 1. Task-agnostic coupled sensitivity hint (e.g. y = 320 / x with y <= 0.4 -> x >= 800)
    preds = [
        ConstraintPredicate(
            id="C_MAX_Y",
            source_span="prompt",
            quantity="y_val",
            unit="in",
            operator="<=",
            target_value=0.4,
            tolerance=0.005,
        )
    ]
    ti = {
        "conservation_laws": [
            {
                "id": "LAW_Y",
                "kind": "expression_equality",
                "lhs": "y_val",
                "rhs": "320.0 / x_stiff",
                "unit": "in",
                "rel_tol": 0.02,
            }
        ]
    }
    bad_draft = CandidateDraft(design_variables={"x_stiff": 100.0, "y_val": 0.4})
    rep = verify_candidate(bad_draft, preds, ti)
    assert not rep.all_hard_passed
    cert = build_conflict_certificate(1, rep, task_inputs=ti, predicates=preds, draft=bad_draft)
    assert "Coupled sensitivity [LAW_Y -> C_MAX_Y]" in cert.repair_instruction
    assert "increase `x_stiff`" in cert.repair_instruction
    assert "804" in cert.repair_instruction

    # 2. Task-agnostic 3D AABB escape interval guidance
    clash_pred = ConstraintPredicate(
        id="C_CLASH",
        source_span="corridor",
        law_category="clash",
        quantity="routing_boxes",
        unit="m",
        operator="no_clash",
        target_value={"clearance_m": 0.15},
    )
    clash_ti = {
        "given": {"corridor_z_min": 2.6, "corridor_z_max": 4.2, "corridor_y_min": 0.0, "corridor_y_max": 4.0},
        "obstacles": [
            {"id": "obs_span", "x0": 0.0, "y0": 0.0, "z0": 2.85, "x1": 10.0, "y1": 4.0, "z1": 3.05}
        ],
    }
    bad_route = CandidateDraft(
        routing_boxes=[
            {"id": "pipe_1", "system": "chw", "x0": 0.0, "y0": 0.5, "z0": 2.8, "x1": 10.0, "y1": 1.0, "z1": 3.3}
        ]
    )
    rep_clash = verify_candidate(bad_route, [clash_pred], clash_ti)
    assert not rep_clash.all_hard_passed
    cert_clash = build_conflict_certificate(
        1, rep_clash, task_inputs=clash_ti, predicates=[clash_pred], draft=bad_route
    )
    assert "3D AABB Single-Axis Placement Hints" in cert_clash.repair_instruction
    assert "z0 >= 3.20" in cert_clash.repair_instruction

    # 3. Exact decimal IEEE-754 boundary AABB clearance (3.50 - 3.35 == 0.15m) MUST PASS cleanly
    exact_clear = CandidateDraft(
        routing_boxes=[
            {"id": "pipe_1", "system": "chw", "x0": 0.0, "y0": 0.5, "z0": 3.10, "x1": 10.0, "y1": 1.0, "z1": 3.35}
        ]
    )
    girder_obs = {"obstacles": [{"id": "girder_1", "x0": 0.0, "y0": 0.4, "z0": 3.50, "x1": 10.0, "y1": 1.2, "z1": 4.20}]}
    rep_exact = verify_candidate(exact_clear, [clash_pred], girder_obs)
    assert rep_exact.all_hard_passed and rep_exact.findings[0].signed_margin == 0.0


def test_directory_deliverable_predicate_matching():
    pred = ConstraintPredicate(
        id="DELIV_1",
        source_span="deliverables[0]",
        law_category="deliverable",
        quantity="deliverable:/app/output/",
        unit="",
        operator="present",
        target_value="/app/output/",
    )
    ok_draft = CandidateDraft(deliverables_written=["/app/output/report.md"])
    miss_draft = CandidateDraft(deliverables_written=["/app/other/report.md"])
    assert verify_candidate(ok_draft, [pred]).all_hard_passed
    assert not verify_candidate(miss_draft, [pred]).all_hard_passed


def test_verifier_round2_ast_additive_units_strict_ineq_and_negative_sensitivity():
    from ple_checkable.verifier import _is_pure_additive_expr, _solve_monotonic_bound

    # 1. Pure additive AST detector catches parenthesized sums and skips multiplicative expressions
    assert _is_pure_additive_expr("(a + b) - c") is True
    assert _is_pure_additive_expr("a * b + c") is False

    # Mixed-unit operand inside parenthesized expression_equality must fail dimensional check
    mixed_law_inputs = {
        "given": {"F_ext": {"value": 10.0, "unit": "kN"}},
        "conservation_laws": [
            {
                "id": "LAW_ADD",
                "kind": "expression_equality",
                "lhs": "F_total",
                "rhs": "(F_ext + F_dead)",
                "unit": "kN",
                "rel_tol": 0.02,
            }
        ],
    }
    # Compatible SI prefix conversion (5000 N -> 5 kN) inside parenthesized sum must PASS
    ok_mixed_draft = CandidateDraft(
        claims=[
            QuantityClaim(step_id="S1", variable="F_dead", value=5000.0, unit="N"),
            QuantityClaim(step_id="S2", variable="F_total", value=15.0, unit="kN"),
        ]
    )
    assert verify_candidate(ok_mixed_draft, [], mixed_law_inputs).all_hard_passed

    # Dimensional mismatch ('m' vs 'kN') inside parenthesized additive law MUST fail closed
    bad_dim_draft = CandidateDraft(
        claims=[
            QuantityClaim(step_id="S1", variable="F_dead", value=5.0, unit="m"),
            QuantityClaim(step_id="S2", variable="F_total", value=15.0, unit="kN"),
        ]
    )
    rep_mixed = verify_candidate(bad_dim_draft, [], mixed_law_inputs)
    assert not rep_mixed.all_hard_passed
    assert rep_mixed.findings[0].law_category == "dimensional"

    # 2. Malformed runtime formulas (% 0 and wrong arity) yield UNKNOWN without unhandled exceptions
    bad_preds = [
        ConstraintPredicate(
            id="P_MOD0", source_span="s1", law_category="code_limit", quantity="x", unit="", operator="==", target_value="10 % 0"
        ),
        ConstraintPredicate(
            id="P_ARITY", source_span="s2", law_category="code_limit", quantity="x", unit="", operator="==", target_value="sin(1, 2)"
        ),
    ]
    rep_err = verify_candidate(CandidateDraft(design_variables={"x": 1.0}), bad_preds, {})
    assert not rep_err.all_hard_passed
    assert rep_err.unknown_count == 2

    # 3. Strict < and > at exact equality fail with nonzero normalized_residual >= 1e-4
    strict_preds = [
        ConstraintPredicate(
            id="P_LT", source_span="s1", law_category="boundary", quantity="v1", unit="", operator="<", target_value=10.0
        ),
        ConstraintPredicate(
            id="P_GT", source_span="s2", law_category="boundary", quantity="v2", unit="", operator=">", target_value=0.0
        ),
    ]
    rep_strict = verify_candidate(CandidateDraft(design_variables={"v1": 10.0, "v2": 0.0}), strict_preds, {})
    assert not rep_strict.all_hard_passed
    assert all(f.normalized_residual >= 1e-4 for f in rep_strict.conflicts)

    # 4. Negative cur sensitivity probe finds correct sign and bracket without sign inversion
    move_dir, thresh = _solve_monotonic_bound("-2 * x", "x", {"x": -10.0}, "<=", 5.0)
    assert move_dir == "increase"
    assert thresh is not None and abs(thresh - (-2.5)) < 1e-3


def test_verifier_round3_additive_pred_units_cross_repr_contradiction_and_bad_clearance():
    # 1. Additive law `F = X` in kip MUST reject X resolved via pred_units as 1 ft (never 1 == 1 false PASS!)
    preds = [
        ConstraintPredicate(id="P_F", source_span="s1", law_category="boundary", quantity="F", unit="kip", operator=">=", target_value=0.5),
        ConstraintPredicate(id="P_X", source_span="s2", law_category="boundary", quantity="X", unit="ft", operator=">=", target_value=0.5),
    ]
    ti = {
        "conservation_laws": [
            {"id": "LAW_FX", "kind": "expression_equality", "lhs": "F", "rhs": "X", "unit": "kip", "rel_tol": 0.02}
        ]
    }
    bad_dim_draft = CandidateDraft(design_variables={"F": 1.0, "X": 1.0})
    rep_bad = verify_candidate(bad_dim_draft, preds, ti)
    assert not rep_bad.all_hard_passed
    assert any(f.predicate_id == "LAW_FX" and f.law_category == "dimensional" for f in rep_bad.conflicts)

    # Compatible equivalent scale (`X = 1000 lbf` vs `F = 1 kip`) passes additive equality!
    preds_lbf = [
        ConstraintPredicate(id="P_F", source_span="s1", law_category="boundary", quantity="F", unit="kip", operator=">=", target_value=0.5),
        ConstraintPredicate(id="P_X", source_span="s2", law_category="boundary", quantity="X", unit="lbf", operator=">=", target_value=500.0),
    ]
    ok_scale_draft = CandidateDraft(design_variables={"F": 1.0, "X": 1000.0})
    assert verify_candidate(ok_scale_draft, preds_lbf, ti).all_hard_passed

    # 2. Cross-representation contradiction (`design_variables` says x=10, `final_answer` says x=99) fails closed!
    p_x = [ConstraintPredicate(id="P_X", source_span="s1", law_category="boundary", quantity="x", unit="m", operator="<=", target_value=20.0)]
    contradictory = CandidateDraft(design_variables={"x": 10.0}, final_answer={"x": 99.0})
    rep_con = verify_candidate(contradictory, p_x, {})
    assert not rep_con.all_hard_passed
    assert rep_con.hard_gate_G == 0
    assert any(f.predicate_id == "CONSISTENCY_x" for f in rep_con.conflicts)

    # Consistent unit-converted representations (`claims`: 10 kN, `final_answer`: 10000 N) PASS!
    consistent_draft = CandidateDraft(
        claims=[QuantityClaim(step_id="S1", variable="x", value=10.0, unit="kN")],
        final_answer={"x": {"value": 10000.0, "unit": "N"}},
    )
    p_kn = [ConstraintPredicate(id="P_X", source_span="s1", law_category="boundary", quantity="x", unit="kN", operator="<=", target_value=20.0)]
    assert verify_candidate(consistent_draft, p_kn, {}).all_hard_passed

    # 3. Non-finite / negative AABB clearance_m fails closed (UNKNOWN), never passing trivially
    bad_clash_pred = ConstraintPredicate(
        id="C_CLASH", source_span="s", law_category="clash", quantity="routing_boxes", unit="m", operator="no_clash", target_value={"clearance_m": float("nan")}
    )
    rep_nan = verify_candidate(
        CandidateDraft(routing_boxes=[{"id": "b1", "x0": 0, "y0": 0, "z0": 0, "x1": 1, "y1": 1, "z1": 1}]),
        [bad_clash_pred],
        {},
    )
    assert not rep_nan.all_hard_passed
    assert rep_nan.unknown_count == 1

    # 4. Syntax-invariant additive zero: `F = X + 0` MUST enforce identical dimensional check as `F = X`
    ti_add0 = {
        "conservation_laws": [
            {"id": "LAW_FX0", "kind": "expression_equality", "lhs": "F", "rhs": "X + 0", "unit": "kip", "rel_tol": 0.02}
        ]
    }
    rep_add0 = verify_candidate(bad_dim_draft, preds, ti_add0)
    assert not rep_add0.all_hard_passed
    assert any(f.predicate_id == "LAW_FX0" and f.law_category == "dimensional" for f in rep_add0.conflicts)

    # 5. Duplicate contradicting claims & non-finite sample values MUST fail closed via CONSISTENCY_*
    dup_claims = CandidateDraft(
        claims=[
            QuantityClaim(step_id="S1", variable="x", value=99.0, unit="m"),
            QuantityClaim(step_id="S2", variable="x", value=10.0, unit="m"),
        ]
    )
    rep_dup = verify_candidate(dup_claims, p_x, {})
    assert not rep_dup.all_hard_passed and any(f.predicate_id == "CONSISTENCY_x" for f in rep_dup.conflicts)

    nan_draft = CandidateDraft(
        claims=[QuantityClaim(step_id="S1", variable="x", value=10.0, unit="m")],
        design_variables={"x": float("nan")},
    )
    rep_nan_val = verify_candidate(nan_draft, p_x, {})
    assert not rep_nan_val.all_hard_passed and any(f.predicate_id == "CONSISTENCY_x" for f in rep_nan_val.conflicts)


def test_verifier_round4_origin_ledger_scaled_unity_kwargs_and_all_channel_bounds():
    # 1. Task predicate starting with CONSISTENCY_/IMMUTABLE_GIVEN_ stays in hard ledger & gates G=0
    prefixed_pred = ConstraintPredicate(
        id="CONSISTENCY_CUSTOM_TASK_CHECK",
        source_span="s1",
        law_category="boundary",
        quantity="z",
        unit="m",
        operator="<=",
        target_value=5.0,
    )
    rep_pref = verify_candidate(CandidateDraft(design_variables={"z": 9.0}), [prefixed_pred], {})
    assert not rep_pref.all_hard_passed and rep_pref.hard_gate_G == 0 and rep_pref.hard_total == 1

    # 2. `F = 1 * X` enforces common-unit conversion just like `F = X`
    preds = [
        ConstraintPredicate(id="P_F", source_span="s1", law_category="boundary", quantity="F", unit="kip", operator=">=", target_value=0.5),
        ConstraintPredicate(id="P_X", source_span="s2", law_category="boundary", quantity="X", unit="ft", operator=">=", target_value=0.5),
    ]
    ti_mul1 = {"conservation_laws": [{"id": "LAW_1X", "kind": "expression_equality", "lhs": "F", "rhs": "1 * X", "unit": "kip"}]}
    rep_mul1 = verify_candidate(CandidateDraft(design_variables={"F": 1.0, "X": 1.0}), preds, ti_mul1)
    assert not rep_mul1.all_hard_passed and rep_mul1.findings[-1].law_category == "dimensional" or any(
        f.law_category == "dimensional" for f in rep_mul1.conflicts
    )

    # 3. Keyword args in formula call fail closed
    kw_pred = ConstraintPredicate(
        id="P_KW", source_span="s", law_category="code_limit", quantity="x", unit="", operator="==", target_value="abs(-1, foo=2)"
    )
    rep_kw = verify_candidate(CandidateDraft(design_variables={"x": 1.0}), [kw_pred], {})
    assert not rep_kw.all_hard_passed and rep_kw.unknown_count == 1

    # 4. Cross-channel boundary violation: 99.9 in design_variables vs 100.1 in final_answer cannot pass `< 100`
    p_lt100 = ConstraintPredicate(
        id="P_LT100", source_span="s1", law_category="boundary", quantity="v", unit="kN", operator="<", target_value=100.0
    )
    split_draft = CandidateDraft(design_variables={"v": 99.9}, final_answer={"v": {"value": 100.1, "unit": "kN"}})
    rep_split = verify_candidate(split_draft, [p_lt100], {})
    assert not rep_split.all_hard_passed and rep_split.hard_gate_G == 0

    # 5. Compound static_equilibrium product dimensions: F (kip) * d_sec (s) != kip*ft!
    ti_eq_dim = {
        "conservation_laws": [
            {
                "id": "LAW_EQ_MOMENT",
                "kind": "static_equilibrium",
                "terms": ["M_react", "-F_kip * arm_wrong"],
                "unit": "kip*ft",
                "operand_units": {"M_react": "kip*ft", "F_kip": "kip", "arm_wrong": "s"},
            }
        ]
    }
    rep_eq_dim = verify_candidate(
        CandidateDraft(design_variables={"M_react": 10.0, "F_kip": 2.0, "arm_wrong": 5.0}),
        [],
        ti_eq_dim,
    )
    assert not rep_eq_dim.all_hard_passed and rep_eq_dim.findings[0].law_category == "dimensional"

    # Compound magnitude scaling: 1 kip * 12 in = 1 kip*ft, NOT 12 kip*ft!
    ti_eq_mag = {
        "conservation_laws": [
            {
                "id": "LAW_EQ_IN_FT",
                "kind": "static_equilibrium",
                "terms": ["M_react", "-F_kip * arm_in"],
                "unit": "kip*ft",
                "operand_units": {"M_react": "kip*ft", "F_kip": "kip", "arm_in": "in"},
            }
        ]
    }
    assert not verify_candidate(
        CandidateDraft(design_variables={"M_react": 12.0, "F_kip": 1.0, "arm_in": 12.0}), [], ti_eq_mag
    ).all_hard_passed
    assert verify_candidate(
        CandidateDraft(design_variables={"M_react": 1.0, "F_kip": 1.0, "arm_in": 12.0}), [], ti_eq_mag
    ).all_hard_passed

    # Scalar multiplier inside compound product (`2 * F_kip * arm_in` = 2 kip*ft, NOT 24 kip*ft)
    ti_eq_scaled_coeff = {
        "conservation_laws": [
            {
                "id": "LAW_EQ_2FL",
                "kind": "static_equilibrium",
                "terms": ["M_react", "-2 * F_kip * arm_in"],
                "unit": "kip*ft",
                "operand_units": {"M_react": "kip*ft", "F_kip": "kip", "arm_in": "in"},
            }
        ]
    }
    assert not verify_candidate(
        CandidateDraft(design_variables={"M_react": 24.0, "F_kip": 1.0, "arm_in": 12.0}), [], ti_eq_scaled_coeff
    ).all_hard_passed
    assert verify_candidate(
        CandidateDraft(design_variables={"M_react": 2.0, "F_kip": 1.0, "arm_in": 12.0}), [], ti_eq_scaled_coeff
    ).all_hard_passed
