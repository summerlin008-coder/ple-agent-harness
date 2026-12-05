"""Tests for transactional verification-and-repair loop & strict non-regression."""

import json

import pytest

from ple_checkable.dataset_connector import load_public_verification_suite
from ple_checkable.eval_engine import FaultInjectionModelClient, build_reference_compliant_draft
from ple_checkable.harness_loop import ModelResponse, run_harness_arm


@pytest.mark.asyncio
async def test_checkable_harness_stops_early_when_initial_draft_passes():
    suite = load_public_verification_suite()
    task = suite["tasks"][0]

    class CleanClient:
        def __init__(self):
            self.calls = 0

        async def complete(self, messages, *, temperature=0.0):
            self.calls += 1
            return ModelResponse(
                content=f"```json\n{json.dumps(build_reference_compliant_draft(task))}\n```",
                prompt_tokens=100,
                completion_tokens=50,
            )

    client = CleanClient()
    _, final_draft, attempts, timed_out = await run_harness_arm(
        "checkable_harness", task, client, call_budget=4
    )
    assert client.calls == 1
    assert len(attempts) == 1
    assert not timed_out
    assert final_draft.design_variables["V_total"] == 76.8


@pytest.mark.asyncio
async def test_checkable_harness_repairs_unit_slip_and_rolls_back_bad_patch():
    suite = load_public_verification_suite()
    task = suite["tasks"][1]
    client = FaultInjectionModelClient(task, "partial_repair_with_regression_risk")

    _, final_draft, attempts, _ = await run_harness_arm(
        "checkable_harness", task, client, call_budget=4, strict_non_regression=True
    )
    # Attempt 1 fails last var; Attempt 2 introduces a regression -> rolled back; Attempt 3 succeeds!
    assert len(attempts) == 3
    assert attempts[1].accepted is False
    assert "Rollback" in (attempts[1].rollback_reason or "")
    assert attempts[2].accepted is True
    assert attempts[2].verification is not None and attempts[2].verification.all_hard_passed
    assert final_draft.design_variables["M_u"] == 2188.8


@pytest.mark.asyncio
async def test_blind_retry_can_break_an_initially_correct_solution():
    suite = load_public_verification_suite()
    task = suite["tasks"][0]
    client = FaultInjectionModelClient(task, "initially_correct_blind_breaks")

    _, final_draft, attempts, _ = await run_harness_arm(
        "blind_retry", task, client, call_budget=4
    )
    assert len(attempts) == 4
    assert attempts[0].verification is not None and attempts[0].verification.all_hard_passed
    assert attempts[-1].verification is not None and not attempts[-1].verification.all_hard_passed
    assert final_draft.design_variables["V_total"] != 76.8


def test_merge_candidate_patch_syncs_stale_claims():
    from ple_checkable.extractor import extract_candidate_draft
    from ple_checkable.harness_loop import merge_candidate_patch

    incumbent = extract_candidate_draft(
        {
            "claims": [{"step_id": "S1", "variable": "v_fps", "value": 7.5, "unit": "ft/s"}],
            "design_variables": {"v_fps": 7.5, "D_in": 7.65},
        }
    )
    patch = extract_candidate_draft({"design_variables": {"v_fps": 4.7635}})
    merged = merge_candidate_patch(incumbent, patch)
    assert merged.design_variables["v_fps"] == 4.7635
    assert merged.claims[0].value == 4.7635

