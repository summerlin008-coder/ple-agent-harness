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
