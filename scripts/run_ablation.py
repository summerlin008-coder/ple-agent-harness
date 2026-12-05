"""CLI runner for strict paired ablations (live OpenAI model or offline fault injection)."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import pathlib

from ple_checkable.dataset_connector import load_public_verification_suite, probe_dataset_access
from ple_checkable.eval_engine import evaluate_paired_ablation


def _load_env_file(path: pathlib.Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Run PLE Checkable Harness paired ablation benchmark.")
    parser.add_argument("--mode", choices=["live", "fault_injection"], default="fault_injection")
    parser.add_argument("--model", default="gpt-4o-mini")
    parser.add_argument("--max-calls", type=int, default=4)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--limit", type=int, default=0, help="Optional limit on number of tasks.")
    parser.add_argument("--env-file", type=pathlib.Path, default=None)
    parser.add_argument(
        "--out",
        type=pathlib.Path,
        default=pathlib.Path("results/ablation_report.json"),
    )
    args = parser.parse_args()

    if args.env_file:
        _load_env_file(args.env_file)

    suite = load_public_verification_suite()
    tasks = suite["tasks"][: args.limit] if args.limit > 0 else suite["tasks"]
    probe = probe_dataset_access()
    print(f"Dataset status: {suite['provenance']} ({len(tasks)} tasks)")
    print(
        f"Official PLE Dev Set ({probe['hf_dataset_repo']}): "
        f"accessible={probe['official_dev_set_accessible_now']} (HTTP {probe['hf_gated_eval_yaml_http_status']})"
    )

    report = asyncio.run(
        evaluate_paired_ablation(
            tasks,
            mode=args.mode,
            model=args.model,
            call_budget=args.max_calls,
            dataset_label=suite["provenance"],
            dataset_status=f"{len(tasks)}-task {suite['suite_name']} (Official HF dev set gated HTTP {probe['hf_gated_eval_yaml_http_status']})",
            concurrency=args.concurrency,
        )
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report.model_dump(mode="json"), indent=2), encoding="utf-8")
    print(f"Saved report to {args.out}")
    for arm_name, m in report.arms.items():
        print(
            f"  {arm_name:20s} | solved={m.solved_count:2d}/{m.tasks_total:2d} "
            f"| repaired={m.repaired_count:2d} | broken={m.broken_count:2d} "
            f"| timeout={m.timeout_count:2d} | score={m.mean_score:.4f} "
            f"| calls={m.total_calls:3d} | tokens={m.total_tokens:6d} | cost=${m.total_cost_usd:.4f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
