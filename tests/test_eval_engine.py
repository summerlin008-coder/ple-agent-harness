"""Tests for PLE scoring math and paired ablation evaluation engine."""

import pytest

from ple_checkable.dataset_connector import load_public_verification_suite
from ple_checkable.eval_engine import compute_ple_score, evaluate_paired_ablation
from ple_checkable.extractor import extract_candidate_draft, extract_constraint_ledger
from ple_checkable.verifier import verify_candidate


def test_official_ple_score_hard_gate_caps_at_0_4():
    suite = load_public_verification_suite()
    task = suite["tasks"][0]
    preds = extract_constraint_ledger(task)
    # Break one hard constraint (dc_ratio > 1.0) even with great objective
    bad_draft = extract_candidate_draft(
        {
            "design_variables": {"V_total": 76.8, "v_max": 480.0, "T_drag": 14.4, "v_cap": 400.0, "dc_ratio": 1.2},
            "deliverables_written": task["deliverables"],
        }
    )
    ver = verify_candidate(bad_draft, preds, {"conservation_laws": task["conservation_laws"]})
    p, g, o_prime, score = compute_ple_score(ver, bad_draft, task)
    assert g == 0
    assert o_prime == 0.0
    assert score <= 0.4
    assert p < 1.0


@pytest.mark.asyncio
async def test_paired_ablation_fault_injection_shows_repairs_and_zero_harness_regressions():
    suite = load_public_verification_suite()
    report = await evaluate_paired_ablation(
        suite["tasks"],
        mode="fault_injection",
        model="gpt-4o-mini",
        call_budget=4,
    )
    assert report.provenance == "DETERMINISTIC_FAULT_INJECTION_ABLATION"
    d = report.arms["direct_answer"]
    b = report.arms["blind_retry"]
    h = report.arms["checkable_harness"]
    assert h.tasks_total == 16
    assert h.solved_count == 16
    assert h.broken_count == 0
    assert h.repaired_count > 0
    assert b.broken_count > 0
    assert h.mean_score > b.mean_score
    assert h.mean_score > d.mean_score
