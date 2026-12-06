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
    # Forked Call-1 guarantee: all 3 arms start from identical Attempt-1 candidate hash
    for pt in report.paired_tasks:
        h_d = pt.direct_answer.attempts[0].candidate_hash
        h_b = pt.blind_retry.attempts[0].candidate_hash
        h_h = pt.checkable_harness.attempts[0].candidate_hash
        assert h_d == h_b == h_h


def test_replay_gate_rejects_tampered_hash_missing_payload_and_digest_drift(tmp_path):
    import json
    from scripts.replay_saved_ablation import main as replay_main, replay_saved_live_report

    live_src = "results/ablation_live_gpt4o_mini.json"
    data = json.loads(open(live_src, encoding="utf-8").read())

    # 1. Tamper selected_candidate_hash -> strict replay fails and main() returns 1
    p_hash = tmp_path / "bad_hash.json"
    bad1 = json.loads(json.dumps(data))
    bad1["paired_tasks"][0]["checkable_harness"]["selected_candidate_hash"] = "deadbeef0000"
    p_hash.write_text(json.dumps(bad1), encoding="utf-8")
    res1 = replay_saved_live_report(p_hash, strict=True, allow_stale_digest=True)
    assert res1["verification_mismatches"]
    assert replay_main(["--report", str(p_hash), "--allow-stale-digest"]) == 1

    # 2. Delete candidate payload -> strict replay fails and main() returns 1
    p_pay = tmp_path / "missing_payload.json"
    bad2 = json.loads(json.dumps(data))
    bad2["paired_tasks"][0]["checkable_harness"]["attempts"][0]["candidate"] = None
    p_pay.write_text(json.dumps(bad2), encoding="utf-8")
    res2 = replay_saved_live_report(p_pay, strict=True, allow_stale_digest=True)
    assert any("missing candidate payload" in m for m in res2["verification_mismatches"])
    assert replay_main(["--report", str(p_pay), "--allow-stale-digest"]) == 1

    # 3. Digest drift under --strict mode -> fails nonzero and writes 0 figures
    p_dig = tmp_path / "bad_digest.json"
    bad3 = json.loads(json.dumps(data))
    bad3["reproducibility"]["source_digest_16"] = "0000000000000000"
    p_dig.write_text(json.dumps(bad3), encoding="utf-8")
    no_write_dir = tmp_path / "figs_should_remain_empty"
    no_write_dir.mkdir()
    assert replay_main(["--strict", "--report", str(p_dig), "--fig-dir", str(no_write_dir)]) == 1
    assert list(no_write_dir.iterdir()) == []

    # 4. Duplicate task row, tampered parent_hash, or altered attempt finding status must fail --strict
    multi_task = next(
        (i for i, pt in enumerate(data["paired_tasks"]) if len(pt["checkable_harness"]["attempts"]) > 1),
        None,
    )
    if multi_task is not None:
        bad_parent = json.loads(json.dumps(data))
        bad_parent["paired_tasks"][multi_task]["checkable_harness"]["attempts"][1]["parent_hash"] = "wrongparent"
        p_par = tmp_path / "bad_parent.json"
        p_par.write_text(json.dumps(bad_parent), encoding="utf-8")
        assert replay_main(["--strict", "--report", str(p_par), "--allow-stale-digest", "--fig-dir", str(no_write_dir)]) == 1

    bad_finding = json.loads(json.dumps(data))
    f0 = bad_finding["paired_tasks"][0]["checkable_harness"]["attempts"][0]["verification"]["findings"][0]
    f0["status"] = "unknown" if f0["status"] == "pass" else "pass"
    p_find = tmp_path / "bad_finding.json"
    p_find.write_text(json.dumps(bad_finding), encoding="utf-8")
    assert replay_main(["--strict", "--report", str(p_find), "--allow-stale-digest", "--fig-dir", str(no_write_dir)]) == 1

    bad_dup = json.loads(json.dumps(data))
    bad_dup["paired_tasks"][-1] = json.loads(json.dumps(bad_dup["paired_tasks"][0]))
    p_dup = tmp_path / "bad_dup.json"
    p_dup.write_text(json.dumps(bad_dup), encoding="utf-8")
    assert replay_main(["--strict", "--report", str(p_dup), "--allow-stale-digest", "--fig-dir", str(no_write_dir)]) == 1
    assert list(no_write_dir.iterdir()) == []
