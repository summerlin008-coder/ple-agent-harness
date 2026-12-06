"""Offline deterministic replay & enforcing candidate recalculation gate (zero API keys required)."""

from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import sys
from typing import Any

from ple_checkable.chart_export import write_all_figures
from ple_checkable.dataset_connector import load_public_verification_suite
from ple_checkable.eval_engine import (
    _compute_source_digest,
    _compute_suite_digest,
    FaultInjectionModelClient,
    compute_ple_score,
    estimate_cost_usd,
)
from ple_checkable.extractor import extract_candidate_draft, extract_constraint_ledger
from ple_checkable.harness_loop import extract_task_inputs, run_harness_arm
from ple_checkable.models import CandidateDraft
from ple_checkable.verifier import CHECKER_VERSION, hash_candidate, verify_candidate

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


async def run_component_ablation() -> dict[str, Any]:
    """Isolates Certificate, Transactional Rollback, and Blind Retry under identical forked Call-1."""
    suite = load_public_verification_suite()
    tasks = suite["tasks"]
    scenarios = [
        "unit_slip_repairable",
        "initially_correct_blind_breaks",
        "partial_repair_with_regression_risk",
        "unit_slip_repairable",
    ]
    arms = ("direct_answer", "blind_retry", "checkable_no_rollback", "checkable_harness")
    totals: dict[str, dict[str, Any]] = {
        a: {"solved": 0, "repaired": 0, "broken": 0, "score_sum": 0.0, "calls": 0, "tokens": 0}
        for a in arms
    }

    for idx, task in enumerate(tasks):
        scen = scenarios[idx % len(scenarios)]
        preds = extract_constraint_ledger(task)
        ti = extract_task_inputs(task)
        seed_client = FaultInjectionModelClient(task, scen)
        resp1 = await seed_client.complete([{"role": "user", "content": "Call 1"}])

        for arm in arms:
            c = FaultInjectionModelClient(task, scen, initial_call_num=1)
            init_d, final_d, attempts, _ = await run_harness_arm(
                arm,
                task,
                c,
                call_budget=4,
                strict_non_regression=(arm == "checkable_harness"),
                initial_response=resp1,
                use_certificates=(arm in ("checkable_no_rollback", "checkable_harness")),
            )
            init_v = verify_candidate(init_d, preds, ti)
            fin_v = verify_candidate(final_d, preds, ti)
            _, _, _, score = compute_ple_score(fin_v, final_d, task)
            ip = bool(init_v.all_hard_passed and init_v.unknown_count == 0)
            fp = bool(fin_v.all_hard_passed and fin_v.unknown_count == 0)
            t = totals[arm]
            t["solved"] += int(fp)
            t["repaired"] += int((not ip) and fp)
            t["broken"] += int(ip and (not fp))
            t["score_sum"] += score
            t["calls"] += len(attempts)
            t["tokens"] += sum(a.prompt_tokens + a.completion_tokens for a in attempts)

    n = max(1, len(tasks))
    return {
        arm: {
            "tasks_total": len(tasks),
            "solved_count": v["solved"],
            "repaired_count": v["repaired"],
            "broken_count": v["broken"],
            "mean_score": round(v["score_sum"] / n, 4),
            "total_calls": v["calls"],
            "total_tokens": v["tokens"],
        }
        for arm, v in totals.items()
    }


def replay_saved_live_report(
    report_path: pathlib.Path,
    *,
    strict: bool = True,
    allow_stale_digest: bool = False,
) -> dict[str, Any]:
    """Enforces independent deterministic recalculation of ALL attempt payloads, Call-1 parity, and digests."""
    if not report_path.exists():
        return {
            "error": f"missing_report:{report_path}",
            "verification_mismatches": [f"missing report file: {report_path}"],
        }

    data = json.loads(report_path.read_text(encoding="utf-8"))
    suite = load_public_verification_suite()
    task_map = {t["id"]: t for t in suite["tasks"]}

    recomputed_arms: dict[str, dict[str, Any]] = {}
    verified_endpoints = 0
    verified_attempts = 0
    mismatches: list[str] = []

    repro = data.get("reproducibility") or {}
    expected_src = _compute_source_digest()
    expected_suite = _compute_suite_digest(suite["tasks"])
    if strict and not allow_stale_digest:
        if repro.get("source_digest_16") != expected_src:
            mismatches.append(
                f"source_digest_16 mismatch: report={repro.get('source_digest_16')} != current={expected_src}"
            )
        if repro.get("suite_sha256_16") != expected_suite:
            mismatches.append(
                f"suite_sha256_16 mismatch: report={repro.get('suite_sha256_16')} != current={expected_suite}"
            )
        if repro.get("checker_version") != CHECKER_VERSION:
            mismatches.append(
                f"checker_version mismatch: report={repro.get('checker_version')} != current={CHECKER_VERSION}"
            )

    rows = data.get("paired_tasks") or []
    row_ids = [str(pt.get("task_id") or "") for pt in rows]
    if strict and (len(rows) != len(task_map) or len(set(row_ids)) != len(task_map) or set(row_ids) != set(task_map.keys())):
        mismatches.append(
            f"task coverage mismatch: {len(rows)} rows, {len(set(row_ids))} unique IDs vs {len(task_map)} suite tasks"
        )

    # Verify identical Call-1 hashes across all three arms per task
    for pt in rows:
        tid = pt.get("task_id", "")
        if tid not in task_map:
            mismatches.append(f"unknown task_id {tid!r}")
            continue
        call1_hashes: dict[str, str] = {}
        for arm_name in ("direct_answer", "blind_retry", "checkable_harness"):
            atts = (pt.get(arm_name) or {}).get("attempts") or []
            if not atts:
                mismatches.append(f"{tid}/{arm_name}: empty attempts list")
                continue
            call1_hashes[arm_name] = str(atts[0].get("candidate_hash") or "")
        if len(set(call1_hashes.values())) != 1 or "" in call1_hashes.values():
            mismatches.append(f"{tid}: Call-1 hash parity failed across arms: {call1_hashes}")

    verified_row_metrics: dict[str, dict[str, Any]] = {
        str(pt.get("task_id") or ""): {"domain": pt.get("domain", "")} for pt in rows if pt.get("task_id") in task_map
    }

    for arm_name in ("direct_answer", "blind_retry", "checkable_harness"):
        solved = repaired = broken = calls = p_toks = c_toks = 0
        score_sum = cost_sum = 0.0

        for pt in rows:
            tid = pt.get("task_id", "")
            if tid not in task_map:
                continue
            task_spec = task_map[tid]
            preds = extract_constraint_ledger(task_spec)
            ti = extract_task_inputs(task_spec)
            outcome = pt[arm_name]
            atts = outcome.get("attempts") or []
            if not atts:
                mismatches.append(f"{tid}/{arm_name}: missing attempts")
                continue

            if int(outcome.get("calls_used", -1)) != len(atts):
                mismatches.append(f"{tid}/{arm_name}: calls_used {outcome.get('calls_used')} != len(attempts) {len(atts)}")

            current_incumbent_hash: str | None = None
            for att_pos, att in enumerate(atts, start=1):
                cand_payload = att.get("candidate")
                if not cand_payload:
                    mismatches.append(f"{tid}/{arm_name} attempt {att.get('attempt_index')}: missing candidate payload")
                    continue
                cand_d = CandidateDraft.model_validate(cand_payload)
                actual_hash = hash_candidate(cand_d)
                if actual_hash != att.get("candidate_hash"):
                    mismatches.append(
                        f"{tid}/{arm_name} attempt {att.get('attempt_index')}: hash {actual_hash} != {att.get('candidate_hash')}"
                    )
                if att_pos > 1 and current_incumbent_hash and att.get("parent_hash") != current_incumbent_hash:
                    mismatches.append(
                        f"{tid}/{arm_name} attempt {att.get('attempt_index')}: parent_hash {att.get('parent_hash')} != {current_incumbent_hash}"
                    )
                av = verify_candidate(cand_d, preds, ti)
                stored_v = att.get("verification") or {}
                stored_statuses = [f.get("status") for f in (stored_v.get("findings") or [])]
                actual_statuses = [f.status.value for f in av.findings]
                if (
                    av.hard_passed != stored_v.get("hard_passed")
                    or av.hard_total != stored_v.get("hard_total")
                    or av.soft_passed != stored_v.get("soft_passed")
                    or av.soft_total != stored_v.get("soft_total")
                    or av.unknown_count != stored_v.get("unknown_count")
                    or av.all_hard_passed != stored_v.get("all_hard_passed")
                    or av.hard_gate_G != stored_v.get("hard_gate_G")
                    or abs(av.constraint_fraction_p - float(stored_v.get("constraint_fraction_p", -1.0))) > 1e-4
                    or abs(av.total_normalized_residual - float(stored_v.get("total_normalized_residual", -1.0))) > 1e-4
                    or actual_statuses != stored_statuses
                ):
                    mismatches.append(
                        f"{tid}/{arm_name} attempt {att.get('attempt_index')}: stored verification report diverged from recomputation"
                    )
                if att.get("accepted"):
                    current_incumbent_hash = actual_hash
                verified_attempts += 1

            if current_incumbent_hash != outcome.get("selected_candidate_hash"):
                mismatches.append(
                    f"{tid}/{arm_name}: final accepted incumbent {current_incumbent_hash!r} != selected_candidate_hash {outcome.get('selected_candidate_hash')!r}"
                )

            init_att = atts[0]
            sel_att = next(
                (a for a in reversed(atts) if a.get("accepted") and a.get("candidate_hash") == outcome.get("selected_candidate_hash")),
                None,
            )
            if sel_att is None:
                mismatches.append(
                    f"{tid}/{arm_name}: selected_candidate_hash {outcome.get('selected_candidate_hash')!r} missing among accepted attempts"
                )
                continue
            if not init_att.get("candidate") or not sel_att.get("candidate"):
                mismatches.append(f"{tid}/{arm_name}: endpoint candidate payload missing")
                continue

            init_d = CandidateDraft.model_validate(init_att["candidate"])
            sel_d = CandidateDraft.model_validate(sel_att["candidate"])
            iv = verify_candidate(init_d, preds, ti)
            sv = verify_candidate(sel_d, preds, ti)
            p_f, g_f, o_f, sc = compute_ple_score(sv, sel_d, task_spec)
            if abs(sc - float(outcome["official_score"])) > 1e-4:
                mismatches.append(f"{tid}/{arm_name}: score {sc} != {outcome['official_score']}")
            if abs(p_f - float(outcome["p_fraction"])) > 1e-4 or g_f != int(outcome["hard_gate_G"]):
                mismatches.append(
                    f"{tid}/{arm_name}: p/G ({p_f}, {g_f}) != ({outcome['p_fraction']}, {outcome['hard_gate_G']})"
                )
            ip = bool(iv.all_hard_passed and iv.unknown_count == 0)
            fp = bool(sv.all_hard_passed and sv.unknown_count == 0)
            if fp != bool(outcome["final_passed"]):
                mismatches.append(f"{tid}/{arm_name}: final_passed {fp} != {outcome['final_passed']}")
            verified_endpoints += 1
            verified_row_metrics[tid][arm_name] = {"score": sc, "calls": len(atts)}

            solved += int(fp)
            repaired += int((not ip) and fp)
            broken += int(ip and (not fp))
            score_sum += sc
            calls += len(atts)
            ap = sum(int(a.get("prompt_tokens", 0)) for a in atts)
            ac = sum(int(a.get("completion_tokens", 0)) for a in atts)
            p_toks += ap
            c_toks += ac
            cost_sum += estimate_cost_usd(str(data.get("model", "gpt-4o-mini")), ap, ac)

        n = max(1, len(rows))
        recomputed = {
            "solved_count": solved,
            "tasks_total": len(rows),
            "repaired_count": repaired,
            "broken_count": broken,
            "mean_score": round(score_sum / n, 4),
            "total_calls": calls,
            "total_tokens": p_toks + c_toks,
            "total_cost_usd": round(cost_sum, 6),
        }
        stored = data.get("arms", {}).get(arm_name, {})
        for k in ("solved_count", "repaired_count", "broken_count", "mean_score", "total_calls", "total_tokens"):
            if stored and abs(float(recomputed[k]) - float(stored[k])) > 1e-4:
                mismatches.append(f"arm {arm_name}.{k}: recomputed {recomputed[k]} != stored {stored[k]}")
        recomputed_arms[arm_name] = recomputed

    return {
        "provenance": data.get("provenance"),
        "model": data.get("model"),
        "checker_version_current": CHECKER_VERSION,
        "expected_source_digest_16": expected_src,
        "expected_suite_sha256_16": expected_suite,
        "reproducibility": repro,
        "independently_reverified_endpoints": verified_endpoints,
        "independently_reverified_attempts": verified_attempts,
        "verification_mismatches": mismatches,
        "recomputed_arms": recomputed_arms,
        "verified_row_metrics": verified_row_metrics,
    }


def check_sanitizer_invariance_unit_replay() -> dict[str, Any]:
    """Demonstrates exact JSON inline-arithmetic sanitizer effect on a saved V1 failure sample."""
    raw_v1_sample = """```json
{
  "claims": [
    {"step_id": "S1", "variable": "P_a_klf", "value": 2.87712, "unit": "klf"},
    {"step_id": "S2", "variable": "P_q_klf", "value": 0.95904, "unit": "klf"},
    {"step_id": "S3", "variable": "M_o_kipft", "value": 17.2627, "unit": "kip*ft"},
    {"step_id": "S4", "variable": "B_ft", "value": 10.7, "unit": "ft"},
    {"step_id": "S5", "variable": "M_r_kipft", "value": 2.4 * 10.7 * 0.55 * 10.7, "unit": "kip*ft"},
    {"step_id": "S6", "variable": "FS_slide", "value": (0.55 * 2.4 * 10.7) / (2.87712 + 0.95904), "unit": "ratio"},
    {"step_id": "S7", "variable": "FS_overturn", "value": 8.76, "unit": "ratio"}
  ],
  "design_variables": {"B_ft": 10.7, "x_arm": 0.55 * 10.7,},
  "deliverables_written": ["output/shoring_verify.json"]
}
```"""
    try:
        json.loads(raw_v1_sample.split("```json")[1].split("```")[0])
        strict_json_ok = True
    except json.JSONDecodeError:
        strict_json_ok = False
    sanitized_draft = extract_candidate_draft(raw_v1_sample)
    return {
        "strict_json_parsed": strict_json_ok,
        "sanitized_design_var_count": len(sanitized_draft.design_variables),
        "sanitized_x_arm": sanitized_draft.design_variables.get("x_arm"),
    }


def build_checked_markdown_summary(verified_rows: dict[str, dict[str, Any]]) -> str:
    """Renders verified per-task markdown table strictly from recomputed attempt metrics."""
    lines = [
        "| Task ID | Discipline | Direct (s) | Blind Retry (s) | Harness V5 (s) | Delta vs Direct | Delta vs Blind | V5 Calls |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for tid, row in verified_rows.items():
        if not all(k in row for k in ("direct_answer", "blind_retry", "checkable_harness")):
            continue
        d = float(row["direct_answer"]["score"])
        b = float(row["blind_retry"]["score"])
        h = float(row["checkable_harness"]["score"])
        calls = int(row["checkable_harness"]["calls"])
        lines.append(
            f"| `{tid}` | {row['domain']} | {d:.3f} | {b:.3f} | {h:.3f} | {h - d:+.3f} | {h - b:+.3f} | {calls} |"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Strict independent recalculation & replay gate.")
    parser.add_argument(
        "--report",
        default=str(REPO_ROOT / "results" / "ablation_live_gpt4o_mini.json"),
        help="Path to saved ablation report JSON.",
    )
    parser.add_argument(
        "--fig-dir",
        default=str(REPO_ROOT / "docs" / "figures"),
        help="Output directory for verified SVG figures (only written when strict gate passes).",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        default=True,
        help="Fail non-zero and skip figure writes on any mismatch (default behavior).",
    )
    parser.add_argument(
        "--non-strict",
        action="store_true",
        help="Diagnostic mode only: do not exit non-zero on mismatches.",
    )
    parser.add_argument(
        "--allow-stale-digest",
        action="store_true",
        help="Permit digest/checker version difference when inspecting historical snapshots.",
    )
    parser.add_argument(
        "--print-markdown-table",
        action="store_true",
        help="Also output the verified Stage 1 Markdown per-task table.",
    )
    args = parser.parse_args(argv)
    strict = not args.non_strict

    comp = asyncio.run(run_component_ablation())
    suite = load_public_verification_suite()
    tight_results = {}
    for arm in ("checkable_no_rollback", "checkable_harness"):
        corrupted_accepted = 0
        hard_count_drops = 0
        for t in suite["tasks"][:4]:
            preds = extract_constraint_ledger(t)
            ti = extract_task_inputs(t)
            c = FaultInjectionModelClient(t, "partial_repair_with_regression_risk")
            init_d, fin_d, atts, _ = asyncio.run(
                run_harness_arm(
                    arm, t, c, call_budget=2, strict_non_regression=(arm == "checkable_harness")
                )
            )
            iv = verify_candidate(init_d, preds, ti)
            fv = verify_candidate(fin_d, preds, ti)
            if len(atts) > 1 and atts[1].accepted and atts[1].newly_failed_ids:
                corrupted_accepted += 1
            if fv.hard_passed < iv.hard_passed:
                hard_count_drops += 1
        tight_results[arm] = {
            "corrupted_proposals_accepted": corrupted_accepted,
            "hard_pass_count_drops": hard_count_drops,
        }

    sanitizer = check_sanitizer_invariance_unit_replay()
    live_path = pathlib.Path(args.report)
    summary = replay_saved_live_report(
        live_path, strict=strict, allow_stale_digest=args.allow_stale_digest
    )

    gate_failures: list[str] = list(summary.get("verification_mismatches") or [])
    if tight_results["checkable_harness"]["corrupted_proposals_accepted"] != 0:
        gate_failures.append("checkable_harness accepted a corrupted proposal in rollback isolation")
    if tight_results["checkable_harness"]["hard_pass_count_drops"] != 0:
        gate_failures.append("checkable_harness suffered hard_passed count drop in rollback isolation")
    if tight_results["checkable_no_rollback"]["corrupted_proposals_accepted"] == 0:
        gate_failures.append("rollback isolation failed to trigger any regression on checkable_no_rollback")
    if sanitizer.get("strict_json_parsed") is not False or int(sanitizer.get("sanitized_design_var_count", 0)) < 8:
        gate_failures.append("sanitizer_replay did not match expected strict_json=False & 8 recovered vars")

    # Never publish figures or verified markdown if ANY strict gate check failed!
    if (not strict or len(gate_failures) == 0) and live_path.exists() and not summary.get("error"):
        data = json.loads(live_path.read_text(encoding="utf-8"))
        checked_data = {**data, "arms": summary.get("recomputed_arms", data.get("arms", {}))}
        write_all_figures(checked_data, pathlib.Path(args.fig_dir))
        if args.print_markdown_table:
            print(build_checked_markdown_summary(summary.get("verified_row_metrics") or {}))

    summary_out = {k: v for k, v in summary.items() if k != "verified_row_metrics"}
    out = {
        "component_ablation_fault_injection": comp,
        "rollback_isolation_budget2": tight_results,
        "sanitizer_replay": sanitizer,
        "saved_live_report_verification": summary_out,
        "gate_passed": len(gate_failures) == 0,
        "gate_failures": gate_failures,
    }
    print(json.dumps(out, indent=2))
    return 1 if (strict and gate_failures) else 0


if __name__ == "__main__":
    raise SystemExit(main())
