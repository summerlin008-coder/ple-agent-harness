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
