"""Generates Stage 1 SVG figures from verified ablation output JSON."""

from __future__ import annotations

import argparse
import json
import pathlib

from ple_checkable.chart_export import write_all_figures


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate Stage 1 Writeup SVG figures.")
    parser.add_argument(
        "--report",
        type=pathlib.Path,
        default=pathlib.Path("results/ablation_live_gpt4o_mini.json"),
    )
    parser.add_argument(
        "--out-dir",
        type=pathlib.Path,
        default=pathlib.Path("docs/figures"),
    )
    args = parser.parse_args()
    data = json.loads(args.report.read_text(encoding="utf-8"))
    paths = write_all_figures(data, args.out_dir)
    for p in paths:
        print("Wrote", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
