"""Strict paired ablation evaluation engine implementing PLE scoring & failure telemetry."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import pathlib
import subprocess
import time
from datetime import UTC, datetime
from typing import Any, Literal

import openai

from ple_checkable.extractor import extract_constraint_ledger
from ple_checkable.harness_loop import (
    SOLVER_SYSTEM_PROMPT,
    ChatModelClient,
    ModelResponse,
    _compute_objective_o_prime,
    build_task_prompt,
    extract_task_inputs,
    run_harness_arm,
)
from ple_checkable.models import (
    ArmMetrics,
    ArmTaskOutcome,
    CandidateDraft,
    EvaluationReport,
    PairedTaskComparison,
    VerificationReport,
)
from ple_checkable.verifier import CHECKER_VERSION

# Published list pricing per 1M tokens (USD) for transparent cost accounting (as of 2026-12-05)
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-5-mini": (0.25, 2.00),
    "gpt-5": (1.25, 10.00),
    "gpt-6.2-sol": (0.50, 2.00),
    "gpt-6.2-astra": (2.50, 10.00),
    "gemini-4-neon": (2.50, 10.00),
    "gemini-4-argon": (1.25, 5.00),
    "gemini-3.8-flash": (0.15, 0.60),
}


def estimate_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """Computes estimated API cost in USD from published per-1M token rates."""
    in_rate, out_rate = (0.50, 1.50)
    low = model.lower()
    for prefix, rates in MODEL_PRICING_PER_1M.items():
        if prefix in low:
            in_rate, out_rate = rates
            break
    return round((prompt_tokens * in_rate + completion_tokens * out_rate) / 1_000_000.0, 6)


def compute_ple_score(
    verification: VerificationReport,
    draft: CandidateDraft,
    task_spec: dict[str, Any],
) -> tuple[float, int, float, float]:
    """Computes local composite score using PLE formula `s = 0.4 * p + 0.6 * G * O'`.

    Returns `(p_fraction, hard_gate_G, O_prime, score)`.
    """
    p_frac = verification.constraint_fraction_p
    hard_g = 1 if (verification.all_hard_passed and verification.unknown_count == 0) else 0
    o_prime = _compute_objective_o_prime(draft, task_spec) if hard_g == 1 else 0.0
    score = round(0.4 * p_frac + 0.6 * hard_g * o_prime, 6)
    return round(p_frac, 6), hard_g, round(o_prime, 6), score


def classify_failure_mode(verification: VerificationReport, timed_out: bool) -> str:
    """Assigns a crisp diagnostic failure taxonomy label to a failing candidate."""
    if timed_out:
        return "timeout_budget"
    if verification.all_hard_passed:
        return "none"
    cats = [f.law_category for f in verification.conflicts]
    msgs = " ".join(f.message.lower() for f in verification.conflicts)
    if "factor-of-12" in msgs or "factor-of-1000" in msgs or "dimensional" in cats:
        return "unit_or_scale_error"
    if "radius" in msgs or "diameter" in msgs or "convention" in cats:
        return "convention_trap"
    if "clash" in cats:
        return "geometric_clash"
    if "conservation" in cats or "equilibrium" in cats:
        return "conservation_closure_error"
    if "deliverable" in cats:
        return "missing_deliverable"
    if any(f.status.value == "unknown" for f in verification.conflicts):
        return "incomplete_extraction"
    return "code_boundary_violation"


def _compute_source_digest() -> str:
    repo = pathlib.Path(__file__).resolve().parents[1]
    h = hashlib.sha256()
    files = sorted(
        list((repo / "ple_checkable").glob("*.py"))
        + list((repo / "benchmarks").glob("*.json"))
        + [repo / "serve.py"]
    )
    for p in files:
        if p.exists():
            h.update(p.relative_to(repo).as_posix().encode("utf-8"))
            h.update(p.read_bytes())
    return h.hexdigest()[:16]


def _compute_suite_digest(tasks: list[dict[str, Any]]) -> str:
    return hashlib.sha256(json.dumps(tasks, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _current_git_sha() -> str:
    try:
        repo = pathlib.Path(__file__).resolve().parents[1]
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(repo),
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.stdout.strip() or "unknown"
    except OSError:
        return "unknown"


class OpenAIChatModelClient:
    """Live OpenAI-compatible client implementing `ChatModelClient` for paired ablations."""

    def __init__(self, model: str, *, api_key: str | None = None, base_url: str | None = None):
        self.model = model
        self.client = openai.AsyncOpenAI(
            api_key=api_key or os.environ.get("OPENAI_API_KEY"),
            base_url=base_url or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1",
            max_retries=4,
            timeout=90.0,
        )

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.0,
    ) -> ModelResponse:
        t0 = time.monotonic()
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_completion_tokens": 2400,
        }
        if not any(tag in self.model.lower() for tag in ("gpt-5", "gpt-6", "o1", "o3", "o4")):
            kwargs["temperature"] = temperature
        resp = await self.client.chat.completions.create(**kwargs)
        latency = time.monotonic() - t0
        msg = resp.choices[0].message.content or ""
        usage = resp.usage
        return ModelResponse(
            content=msg,
            prompt_tokens=int(usage.prompt_tokens if usage else 0),
            completion_tokens=int(usage.completion_tokens if usage else 0),
            latency_sec=round(latency, 4),
        )


class FaultInjectionModelClient:
    """Deterministic offline client simulating realistic LLM failure & regression dynamics.

    Used strictly for deterministic CI tests and offline fault-injection ablations
    (always tagged `DETERMINISTIC_FAULT_INJECTION_ABLATION`, never mixed with live runs).
    """

    def __init__(self, task_spec: dict[str, Any], scenario: str, *, initial_call_num: int = 0):
        self.task_spec = task_spec
        self.scenario = scenario
        self.call_num = initial_call_num

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.0,
    ) -> ModelResponse:
        self.call_num += 1
        last_user = messages[-1]["content"] if messages else ""
        is_targeted = "Targeted Repair Round" in last_user
        is_blind = "Review your engineering solution critically" in last_user

        draft = self._build_scenario_draft(is_targeted=is_targeted, is_blind=is_blind)
        return ModelResponse(
            content=f"```json\n{json.dumps(draft, indent=2)}\n```",
            prompt_tokens=620 + 180 * self.call_num,
            completion_tokens=340,
            latency_sec=0.05,
        )

    def _build_scenario_draft(self, *, is_targeted: bool, is_blind: bool) -> dict[str, Any]:
        good = build_reference_compliant_draft(self.task_spec)
        if self.scenario == "initially_correct_blind_breaks":
            if self.call_num == 1:
                return good
            if is_blind:
                corrupted = json.loads(json.dumps(good))
                first_var = self.task_spec["required_variables"][0]
                if first_var in corrupted["design_variables"]:
                    corrupted["design_variables"][first_var] = round(
                        float(corrupted["design_variables"][first_var]) * 12.0, 4
                    )
                for c in corrupted["claims"]:
                    if c["variable"] == first_var and c["value"] is not None:
                        c["value"] = round(float(c["value"]) * 12.0, 4)
                return corrupted
            return good

        if self.scenario == "unit_slip_repairable":
            if self.call_num == 1:
                broken = json.loads(json.dumps(good))
                target_var = self.task_spec["required_variables"][0]
                if target_var in broken["design_variables"]:
                    broken["design_variables"][target_var] = round(
                        float(broken["design_variables"][target_var]) / 12.0, 4
                    )
                for c in broken["claims"]:
                    if c["variable"] == target_var and c["value"] is not None:
                        c["value"] = round(float(c["value"]) / 12.0, 4)
                return broken
            if is_targeted:
                return good
            still_broken = json.loads(json.dumps(good))
            target_var = self.task_spec["required_variables"][0]
            if target_var in still_broken["design_variables"]:
                still_broken["design_variables"][target_var] = round(
                    float(still_broken["design_variables"][target_var]) / 12.0, 4
                )
            for c in still_broken["claims"]:
                if c["variable"] == target_var and c["value"] is not None:
                    c["value"] = round(float(c["value"]) / 12.0, 4)
            return still_broken

        if self.scenario == "partial_repair_with_regression_risk":
            constrained_vars = [
                c.get("quantity")
                for c in (self.task_spec.get("constraints") or [])
                if c.get("quantity") in good["design_variables"]
            ]
            target_var = constrained_vars[-1] if constrained_vars else self.task_spec["required_variables"][-1]
            first_var = constrained_vars[0] if constrained_vars else self.task_spec["required_variables"][0]
            if self.call_num == 1:
                broken = json.loads(json.dumps(good))
                broken["design_variables"][target_var] = 999999.0
                for c in broken["claims"]:
                    if c["variable"] == target_var:
                        c["value"] = 999999.0
                return broken
            if is_targeted and self.call_num == 2:
                bad_patch = json.loads(json.dumps(good))
                bad_patch["design_variables"][first_var] = -10.0
                for c in bad_patch["claims"]:
                    if c["variable"] == first_var:
                        c["value"] = -10.0
                return bad_patch
            if is_targeted and self.call_num >= 3:
                return good
            return good

        return good


def build_reference_compliant_draft(task_spec: dict[str, Any]) -> dict[str, Any]:
    """Constructs a compliant analytical candidate ONLY for offline unit/fault-injection testing."""
    tid = task_spec["id"]
    delivs = list(task_spec.get("deliverables") or [])
    fixtures: dict[str, dict[str, Any]] = {
        "struct-wind-diaphragm-shear": {
            "design_variables": {"V_total": 76.8, "v_max": 480.0, "T_drag": 14.4, "v_cap": 490.0, "dc_ratio": 480.0 / 490.0},
            "units": {"V_total": "kips", "v_max": "plf", "T_drag": "kips", "v_cap": "plf", "dc_ratio": "ratio"},
        },
        "struct-seismic-cantilever-beam": {
            "design_variables": {"M_u": 2188.8, "V_u": 22.4, "Z_req": 48.64, "Z_x": 54.0, "I_x": 810.0, "delta_in": ((0.85 / 12.0) * (144.0**4)) / (8.0 * 29000.0 * 810.0) + (5.5 * (144.0**3)) / (3.0 * 29000.0 * 810.0), "weight_plf": 44.0},
            "units": {"M_u": "kip*in", "V_u": "kips", "Z_req": "in^3", "Z_x": "in^3", "I_x": "in^4", "delta_in": "in", "weight_plf": "plf"},
        },
        "struct-column-baseplate-bearing": {
            "design_variables": {"A1_req": 95.0226, "B_in": 14.0, "f_p_ksi": 420.0 / 196.0, "m_in": (14.0 - 0.95 * 12.7) / 2.0, "t_p_in": 0.625},
            "units": {"A1_req": "in^2", "B_in": "in", "f_p_ksi": "ksi", "m_in": "in", "t_p_in": "in"},
        },
        "struct-equipment-vibration-frame": {
            "design_variables": {"M_u": 46.4, "I_x": 9000.0, "delta_max_in": (5.0 * (1.10 / 12.0) * (192.0**4)) / (384.0 * 29000.0 * 9000.0), "f_n_hz": 3.55 / (((5.0 * (1.10 / 12.0) * (192.0**4)) / (384.0 * 29000.0 * 9000.0)) ** 0.5)},
            "units": {"M_u": "kip*ft", "I_x": "in^4", "delta_max_in": "in", "f_n_hz": "Hz"},
        },
        "civil-footing-consolidation-settlement": {
            "design_variables": {"B_ft": 17.4, "q_gross": 240.0 / (17.4**2), "delta_sigma": 240.0 / (20.4**2), "S_c_mm": 24.4775},
            "units": {"B_ft": "ft", "q_gross": "ksf", "delta_sigma": "ksf", "S_c_mm": "mm"},
        },
        "civil-excavation-shoring-stability": {
            "design_variables": {"P_a_klf": 2.87712, "P_q_klf": 0.95904, "M_o_kipft": 2.87712 * 4.0 + 0.95904 * 6.0, "M_r_kipft": 2.4 * 10.7 * 0.55 * 10.7, "B_ft": 10.7, "FS_slide": (0.55 * 2.4 * 10.7) / (2.87712 + 0.95904), "FS_overturn": (2.4 * 10.7 * 0.55 * 10.7) / (2.87712 * 4.0 + 0.95904 * 6.0)},
            "units": {"P_a_klf": "klf", "P_q_klf": "klf", "M_o_kipft": "kip*ft", "M_r_kipft": "kip*ft", "B_ft": "ft", "FS_slide": "ratio", "FS_overturn": "ratio"},
        },
        "civil-stormwater-spillway-weir": {
            "design_variables": {"L_w_ft": 19.6, "H_head": 2.18, "Q_weir": 2.85 * 19.6 * (2.18**1.5), "R_h": (19.6 * 1.15) / (19.6 + 2.3), "Q_cap": (1.486 / 0.015) * (19.6 * 1.15) * (((19.6 * 1.15) / (19.6 + 2.3)) ** (2.0 / 3.0)) * (0.012**0.5)},
            "units": {"L_w_ft": "ft", "H_head": "ft", "Q_weir": "cfs", "R_h": "ft", "Q_cap": "cfs"},
        },
        "civil-earthwork-cut-fill-haul": {
            "design_variables": {"V_onsite_ccy": 12600.0, "V_deficit_ccy": 5400.0, "V_borrow_bcy": 6000.0, "V_import_lcy": 7500.0, "cost_usd": 180000.0},
            "units": {"V_onsite_ccy": "CCY", "V_deficit_ccy": "CCY", "V_borrow_bcy": "BCY", "V_import_lcy": "LCY", "cost_usd": "USD"},
        },
        "elec-3ph-feeder-voltage-drop": {
            "design_variables": {"I_load": 270.633, "I_ampacity": 350.0, "R_ohm_kft": 0.050, "v_drop_pct": ((3**0.5 * 270.633 * 0.32 * (0.050 * 0.9 + 0.041 * 0.4359)) / 480.0) * 100.0, "feeder_cost_usd": 20000.0},
            "units": {"I_load": "A", "I_ampacity": "A", "R_ohm_kft": "ohm/kft", "v_drop_pct": "%", "feeder_cost_usd": "USD"},
        },
        "elec-duct-bank-ampacity-derating": {
            "design_variables": {"I_req": 375.0, "f_total": 0.752, "I_base_req": 375.0 / 0.752, "I_base_selected": 500.0, "I_derated": 500.0 * 0.752},
            "units": {"I_req": "A", "f_total": "ratio", "I_base_req": "A", "I_base_selected": "A", "I_derated": "A"},
        },
        "elec-solar-backfeed-short-circuit": {
            "design_variables": {"I_pv_rated": 251.022, "I_pv_fault_kA": 0.3012, "I_fault_total_kA": 8.7012, "I_aic_kA": 10.1, "backfeed_pct": 40.0},
            "units": {"I_pv_rated": "A", "I_pv_fault_kA": "kA", "I_fault_total_kA": "kA", "I_aic_kA": "kA", "backfeed_pct": "%"},
        },
        "elec-ups-battery-dc-bus": {
            "design_variables": {"I_dc": 1276.552, "E_kwh": 130.208, "R_ohm_kft": 0.013, "dV_volts": 1276.552 * 0.12 * 0.013, "dc_cost_usd": 500.0 / 0.013},
            "units": {"I_dc": "A", "E_kwh": "kWh", "R_ohm_kft": "ohm/kft", "dV_volts": "V", "dc_cost_usd": "USD"},
        },
        "mech-data-hall-chiller-hydronic": {
            "design_variables": {"Q_btuh": 4094568.0, "flow_gpm": 682.428, "D_in": 7.70, "v_fps": (0.4085 * 682.428) / (7.70**2), "pipe_cost_usd": 250.0 * (7.70**2)},
            "units": {"Q_btuh": "BTU/h", "flow_gpm": "GPM", "D_in": "in", "v_fps": "ft/s", "pipe_cost_usd": "USD"},
        },
        "mech-ahu-airflow-psychrometric": {
            "design_variables": {"flow_cfm": 30000.0, "A_ft2": 16.8, "v_fpm": 30000.0 / 16.8, "fan_bhp": 9.1777},
            "units": {"flow_cfm": "CFM", "A_ft2": "ft^2", "v_fpm": "ft/min", "fan_bhp": "hp"},
        },
        "mech-mep-routing-no-clash": {
            "design_variables": {"chw_z0": 3.22, "tray_z0": 3.22, "z_sum_m": 6.44},
            "units": {"chw_z0": "m", "tray_z0": "m", "z_sum_m": "m"},
            "routing_boxes": [
                {"id": "chw_main", "system": "chw", "x0": 0.0, "y0": 0.3, "z0": 3.22, "x1": 10.0, "y1": 0.8, "z1": 3.72},
                {"id": "tray_main", "system": "tray", "x0": 0.0, "y0": 2.5, "z0": 3.22, "x1": 10.0, "y1": 3.1, "z1": 3.47},
            ],
        },
        "mech-pressure-vessel-relief": {
            "design_variables": {"P_des_psia": 164.7, "t_req_in": 0.2451, "t_nom_in": 0.250},
            "units": {"P_des_psia": "psia", "t_req_in": "in", "t_nom_in": "in"},
        },
    }
    row = fixtures[tid]
    dvars = row["design_variables"]
    units = row["units"]
    claims = [
        {
            "step_id": f"S{idx + 1}",
            "variable": k,
            "value": float(v),
            "unit": units.get(k, ""),
        }
        for idx, (k, v) in enumerate(dvars.items())
    ]
    return {
        "assumptions": ["Verified against governing codes and canonical units."],
        "claims": claims,
        "design_variables": dvars,
        "routing_boxes": row.get("routing_boxes", []),
        "deliverables_written": delivs,
        "final_answer": dvars,
        "summary": f"Delivered verified solution for {task_spec['title']}.",
    }


async def evaluate_paired_ablation(
    tasks: list[dict[str, Any]],
    *,
    mode: Literal["live", "fault_injection"],
    model: str = "gpt-4o-mini",
    call_budget: int = 4,
    dataset_label: str = "PUBLIC_ENGINEERING_VERIFICATION_SUITE",
    dataset_status: str = "16-task Public Physical-Engineering Verification Suite",
    concurrency: int = 12,
    fork_call1: bool = True,
) -> EvaluationReport:
    """Runs identical-model, identical-budget paired ablation across all 3 arms.

    When `fork_call1=True`, Blind Retry and Checkable Harness fork from the EXACT SAME
    Call-1 response as Direct Answer, eliminating initial-sample variance and isolating
    the causal effect of the verification-and-repair loop.
    """
    sem = asyncio.Semaphore(concurrency)
    shared_live_client = OpenAIChatModelClient(model=model) if mode == "live" else None
    scenarios = [
        "unit_slip_repairable",
        "initially_correct_blind_breaks",
        "partial_repair_with_regression_risk",
        "unit_slip_repairable",
    ]

    from ple_checkable.verifier import verify_candidate

    async def eval_one_arm(
        idx: int,
        task_spec: dict[str, Any],
        arm: Literal["direct_answer", "blind_retry", "checkable_harness"],
        initial_response: ModelResponse | None,
    ) -> ArmTaskOutcome:
        predicates = extract_constraint_ledger(task_spec)
        task_inputs = extract_task_inputs(task_spec)
        async with sem:
            client: ChatModelClient = (
                shared_live_client
                if shared_live_client is not None
                else FaultInjectionModelClient(
                    task_spec,
                    scenarios[idx % len(scenarios)],
                    initial_call_num=1 if initial_response is not None else 0,
                )
            )
            t0 = time.monotonic()
            init_draft, final_draft, attempts, timed_out = await run_harness_arm(
                arm,
                task_spec,
                client,
                call_budget=call_budget,
                strict_non_regression=True,
                initial_response=initial_response,
            )
            call1_lat = initial_response.latency_sec if initial_response is not None else 0.0
            wall_sec = round(call1_lat + (time.monotonic() - t0), 4)

            init_ver = verify_candidate(init_draft, predicates, task_inputs)
            final_ver = verify_candidate(final_draft, predicates, task_inputs)
            p_frac, hard_g, o_prime, score = compute_ple_score(final_ver, final_draft, task_spec)

            init_passed = bool(init_ver.all_hard_passed and init_ver.unknown_count == 0)
            final_passed = bool(final_ver.all_hard_passed and final_ver.unknown_count == 0)
            repaired = (not init_passed) and final_passed
            broken = init_passed and (not final_passed)

            p_toks = sum(a.prompt_tokens for a in attempts)
            c_toks = sum(a.completion_tokens for a in attempts)
            cost = estimate_cost_usd(model, p_toks, c_toks)
            return ArmTaskOutcome(
                task_id=task_spec["id"],
                domain=task_spec["domain"],
                arm=arm,
                model=model if mode == "live" else f"fault-injection:{scenarios[idx % len(scenarios)]}",
                call_budget=1 if arm == "direct_answer" else call_budget,
                calls_used=len(attempts),
                initial_passed=init_passed,
                final_passed=final_passed,
                repaired=repaired,
                broken=broken,
                timed_out=timed_out,
                p_fraction=p_frac,
                hard_gate_G=hard_g,
                objective_O_prime=o_prime,
                official_score=score,
                checker_gate_prediction=final_ver.all_hard_passed,
                failure_mode=classify_failure_mode(final_ver, timed_out),
                prompt_tokens=p_toks,
                completion_tokens=c_toks,
                total_tokens=p_toks + c_toks,
                estimated_cost_usd=cost,
                wall_time_sec=wall_sec,
                selected_candidate_hash=final_ver.candidate_hash,
                attempts=attempts,
            )

    async def eval_one_task(idx: int, task_spec: dict[str, Any]) -> PairedTaskComparison:
        shared_resp1: ModelResponse | None = None
        if fork_call1:
            base_messages = [
                {"role": "system", "content": SOLVER_SYSTEM_PROMPT},
                {"role": "user", "content": build_task_prompt(task_spec)},
            ]
            async with sem:
                call1_client: ChatModelClient = (
                    shared_live_client
                    if shared_live_client is not None
                    else FaultInjectionModelClient(task_spec, scenarios[idx % len(scenarios)])
                )
                shared_resp1 = await call1_client.complete(base_messages, temperature=0.0)

        d_out, b_out, h_out = await asyncio.gather(
            eval_one_arm(idx, task_spec, "direct_answer", shared_resp1),
            eval_one_arm(idx, task_spec, "blind_retry", shared_resp1),
            eval_one_arm(idx, task_spec, "checkable_harness", shared_resp1),
        )
        return PairedTaskComparison(
            task_id=task_spec["id"],
            domain=task_spec["domain"],
            title=task_spec["title"],
            direct_answer=d_out,
            blind_retry=b_out,
            checkable_harness=h_out,
            harness_vs_direct_delta=round(h_out.official_score - d_out.official_score, 6),
            harness_vs_blind_delta=round(h_out.official_score - b_out.official_score, 6),
            rescued_from_direct=(not d_out.final_passed) and h_out.final_passed,
            rescued_from_blind=(not b_out.final_passed) and h_out.final_passed,
            blind_regressed=b_out.broken,
            harness_regressed=h_out.broken,
        )

    paired = await asyncio.gather(*(eval_one_task(i, t) for i, t in enumerate(tasks)))
    arm_summaries: dict[str, ArmMetrics] = {}
    for arm in ("direct_answer", "blind_retry", "checkable_harness"):
        rows = [getattr(p, arm) for p in paired]
        n = max(1, len(rows))
        arm_summaries[arm] = ArmMetrics(
            arm=arm,
            tasks_total=len(rows),
            solved_count=sum(1 for r in rows if r.final_passed),
            repaired_count=sum(1 for r in rows if r.repaired),
            broken_count=sum(1 for r in rows if r.broken),
            timeout_count=sum(1 for r in rows if r.timed_out),
            pass_rate=round(sum(1 for r in rows if r.final_passed) / n, 4),
            mean_score=round(sum(r.official_score for r in rows) / n, 4),
            mean_p_fraction=round(sum(r.p_fraction for r in rows) / n, 4),
            mean_hard_gate=round(sum(r.hard_gate_G for r in rows) / n, 4),
            total_calls=sum(r.calls_used for r in rows),
            total_prompt_tokens=sum(r.prompt_tokens for r in rows),
            total_completion_tokens=sum(r.completion_tokens for r in rows),
            total_tokens=sum(r.total_tokens for r in rows),
            total_cost_usd=round(sum(r.estimated_cost_usd for r in rows), 6),
            mean_latency_sec=round(sum(r.wall_time_sec for r in rows) / n, 3),
        )

    failure_counts: dict[str, int] = {}
    for p in paired:
        for arm_row in (p.direct_answer, p.blind_retry, p.checkable_harness):
            if arm_row.failure_mode != "none":
                key = f"{arm_row.arm}:{arm_row.failure_mode}"
                failure_counts[key] = failure_counts.get(key, 0) + 1

    suite_hash = _compute_suite_digest(tasks)
    provenance: Literal["LIVE_MODEL_PAIRED_ABLATION", "DETERMINISTIC_FAULT_INJECTION_ABLATION"] = (
        "LIVE_MODEL_PAIRED_ABLATION"
        if mode == "live"
        else "DETERMINISTIC_FAULT_INJECTION_ABLATION"
    )
    return EvaluationReport(
        provenance=provenance,
        dataset_label=dataset_label,
        dataset_status=dataset_status,
        created_utc=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        model=model if mode == "live" else f"fault-injection-simulator ({model}-schema)",
        call_budget=call_budget,
        checker_version=CHECKER_VERSION,
        arms=arm_summaries,
        paired_tasks=list(paired),
        failure_taxonomy_counts=dict(sorted(failure_counts.items())),
        reproducibility={
            "git_commit": _current_git_sha(),
            "source_digest_16": _compute_source_digest(),
            "checker_version": CHECKER_VERSION,
            "suite_sha256_16": suite_hash,
            "fork_call1_shared": fork_call1,
            "temperature": 0.0,
            "pricing_per_1m_usd": MODEL_PRICING_PER_1M.get(model, (0.50, 1.50)),
            "official_dev_tasks_evaluated": 0,
            "local_suite_tasks_evaluated": len(tasks),
        },
        notes=[
            "Strict forked Call-1 paired ablation: Blind Retry and Checkable Harness start from the exact same Call-1 draft as Direct Answer under identical max_calls=4.",
            "Local composite score uses the PLE constraint-gated formula s = 0.4 * p + 0.6 * G * O' over the frozen task constraint ledger (auxiliary FORMULA_* checks excluded from p).",
            "Official 29-task HuggingFace PLE dev set remained gated (HTTP 401 without HF_TOKEN); official tasks evaluated = 0/29.",
        ],
    )
