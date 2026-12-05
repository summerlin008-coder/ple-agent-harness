# Changelog

## v3.0.0 — JSON Inline-Arithmetic Sanitizer, Stage 1 Figures & Pass A-C Workbench Polish
- Added safe AST constant sanitizer in `ple_checkable/extractor.py` to repair LLM-emitted inline arithmetic (`"x_arm": 0.55 * 10.6`) and trailing commas; added `final_answer -> design_variables` fallback.
- Upgraded `V3` live `gpt-4o-mini` 16-task paired ablation to **14/16 solved (87.5%)**, **0.8545 mean score**, **6 repaired**, **0 broken**, **$0.0225 cost** (-73.9% vs Blind Retry).
- Fixed non-overlapping SVG callouts in `ScoreCostChart.tsx` and `chart_export.py`, styled `soft` diagnostic findings distinctly as amber `soft warn`, and made mobile `390×844` navigation wrap cleanly (`scrollWidth === 390`).

## v2.0.0 — Formula Diagnostic Precedence, Claim-Sync & Closure-Tiered Rollback
- Discovered and fixed three real `V1` live-run harness flaws: downgraded auxiliary `FORMULA_` mismatches to soft diagnostics when authoritative task conservation laws exist, synced `claims` with patched `design_variables` in `merge_candidate_patch`, and upgraded rollback admission to prioritize `unknown_count` reduction and conservation closure before enforcing strict non-regression.
- Live `gpt-4o-mini` Checkable Harness score rose from `0.5817` (`7/16`) in `V1` to `0.7348` (`12/16`) in `V2`.
- Fixed mobile `390px` badge overflow and moved `VerifierLab` findings table to full width.

## v1.0.0 — Checkable Harness Core, Official PLE Protocol Bridge & Baseline Workbench
- Built `ple_checkable` (`units.py`, `extractor.py`, `verifier.py`, `harness_loop.py`, `ple_container_adapter.py`, `eval_engine.py`, `dataset_connector.py`).
- Integrated official Apache-2.0 `taskbridge.py` + `serve.py` + `submission.yaml` (`google-cloud/gemini-4-neon`), passing `google-research/ple` `kit validate`.
- Authored 16-task Public Physical-Engineering Verification Suite, `pytest` suite, `verify_truth.py`, and React + Vite Diagnostic & Ablation Workbench (`DESIGN_SPEC.md`).
