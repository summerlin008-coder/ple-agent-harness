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

    deliv_patch = extract_candidate_draft({"deliverables_written": ["output/report.json"]})
    merged2 = merge_candidate_patch(incumbent, deliv_patch)
    assert "output/report.json" in merged2.deliverables_written


@pytest.mark.asyncio
async def test_rollback_restores_accepted_context_and_tracks_parent_hard_passed():
    suite = load_public_verification_suite()
    task = suite["tasks"][1]
    seen_prompts: list[str] = []

    class RecordingRegressionClient(FaultInjectionModelClient):
        async def complete(self, messages, *, temperature=0.0):
            seen_prompts.append(messages[-1]["content"])
            return await super().complete(messages, temperature=temperature)

    client = RecordingRegressionClient(task, "partial_repair_with_regression_risk")
    _, _, attempts, _ = await run_harness_arm(
        "checkable_harness", task, client, call_budget=4, strict_non_regression=True
    )
    assert len(attempts) == 3
    assert attempts[1].accepted is False
    # Attempt 3 prompt must note rollback to Attempt 1 parent hash and Attempt 3 hard_passed_before must match Attempt 1
    assert attempts[2].hard_passed_before == attempts[0].hard_passed_after
    assert attempts[0].candidate_hash in seen_prompts[2]
    assert "ROLLED BACK" in seen_prompts[2]


@pytest.mark.asyncio
async def test_continuous_aabb_deficit_improvement_is_accepted_not_rolled_back():
    suite = load_public_verification_suite()
    mep_task = next(t for t in suite["tasks"] if t["id"] == "mech-mep-routing-no-clash")

    class ProgressiveRoutingClient:
        def __init__(self):
            self.n = 0

        async def complete(self, messages, *, temperature=0.0):
            self.n += 1
            if self.n == 1:
                # 3 clashes, big penetration
                boxes = [
                    {"id": "chw_main", "system": "chw", "x0": 0, "y0": 0.3, "z0": 2.7, "x1": 10, "y1": 0.8, "z1": 3.2},
                    {"id": "tray_main", "system": "tray", "x0": 0, "y0": 0.5, "z0": 2.8, "x1": 10, "y1": 1.1, "z1": 3.05},
                ]
                z0, z1 = 2.7, 2.8
            elif self.n == 2:
                # Still clashing with sprinkler_1, but smaller penetration (should be ACCEPTED, not rolled back!)
                boxes = [
                    {"id": "chw_main", "system": "chw", "x0": 0, "y0": 0.3, "z0": 3.05, "x1": 10, "y1": 0.8, "z1": 3.55},
                    {"id": "tray_main", "system": "tray", "x0": 0, "y0": 2.5, "z0": 3.10, "x1": 10, "y1": 3.1, "z1": 3.35},
                ]
                z0, z1 = 3.05, 3.10
            else:
                # Clean clash-free above sprinkler (z >= 3.20) and outside girder y=[1.4, 2.2]
                boxes = [
                    {"id": "chw_main", "system": "chw", "x0": 0, "y0": 0.3, "z0": 3.22, "x1": 10, "y1": 0.8, "z1": 3.72},
                    {"id": "tray_main", "system": "tray", "x0": 0, "y0": 2.5, "z0": 3.22, "x1": 10, "y1": 3.1, "z1": 3.47},
                ]
                z0, z1 = 3.22, 3.22
            payload = {
                "design_variables": {"chw_z0": z0, "tray_z0": z1, "z_sum_m": round(z0 + z1, 3)},
                "routing_boxes": boxes,
                "deliverables_written": ["output/mep_routing.json"],
            }
            return ModelResponse(content=f"```json\n{json.dumps(payload)}\n```", prompt_tokens=100, completion_tokens=80)

    _, final_draft, attempts, _ = await run_harness_arm(
        "checkable_harness", mep_task, ProgressiveRoutingClient(), call_budget=4
    )
    assert len(attempts) == 3
    assert attempts[1].accepted is True
    assert attempts[2].accepted is True
    assert attempts[2].verification is not None and attempts[2].verification.all_hard_passed
    assert final_draft.design_variables["z_sum_m"] == 6.44


@pytest.mark.asyncio
async def test_coupled_closure_repair_permits_downstream_revelation_and_fixes_in_round3():
    suite = load_public_verification_suite()
    ahu_task = next(t for t in suite["tasks"] if t["id"] == "mech-ahu-airflow-psychrometric")

    class CoupledAhuClient:
        def __init__(self):
            self.n = 0

        async def complete(self, messages, *, temperature=0.0):
            self.n += 1
            if self.n == 1:
                # Wrong flow_cfm=600, accidental C_BHP pass via fan_bhp=9.1777
                dvars = {"flow_cfm": 600.0, "A_ft2": 36.0, "v_fpm": 16.67, "fan_bhp": 9.1777}
            elif self.n == 2:
                # Fixes flow_cfm=30000 and v_fpm=1800, sets fan_bhp=0.1835 (exposing C_BHP fail!)
                dvars = {"flow_cfm": 30000.0, "A_ft2": 16.67, "v_fpm": 1800.0, "fan_bhp": 0.1835}
            else:
                # Fixes fan_bhp=9.1777 cleanly
                dvars = {"flow_cfm": 30000.0, "A_ft2": 16.67, "v_fpm": 1800.0, "fan_bhp": 9.1777}
            payload = {
                "claims": [{"step_id": f"S{i+1}", "variable": k, "value": v} for i, (k, v) in enumerate(dvars.items())],
                "design_variables": dvars,
                "deliverables_written": ["output/crah_airflow.json"],
            }
            return ModelResponse(content=f"```json\n{json.dumps(payload)}\n```", prompt_tokens=100, completion_tokens=80)

    _, final_draft, attempts, _ = await run_harness_arm(
        "checkable_harness", ahu_task, CoupledAhuClient(), call_budget=4
    )
    assert len(attempts) == 3
    assert attempts[1].accepted is True  # Coupled downstream revelation C_BHP must NOT block LAW_CFM fix!
    assert attempts[2].accepted is True
    assert attempts[2].verification is not None and attempts[2].verification.all_hard_passed
    assert final_draft.design_variables["flow_cfm"] == 30000.0

