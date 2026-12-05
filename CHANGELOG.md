# Changelog

## v4.0.0 — Inner-Container Zero-Overflow Fix & Trajectory Replay Visual Audit
- Root-caused and eliminated the `53px` inner `.table-wrap` clipping seen at `1280×720` / `1280×800` in `Trajectory Replay` (`Margin` column) and tightened right-rail `Verification Inspector` badge wrapping:
  - Added responsive `.workspace-grid` rail narrowing (`340px` at `<=1360px`), `.rail-col` `min-width: 0; overflow: hidden`, and `.rail-predicate-head` / `.rail-predicate-id` / `.rail-predicate-meta` wrapping rules (`styles.css`, `App.tsx`).
  - Added fixed-layout `.findings-table` percentage column budgets, compact `soft warn` badge parity across `TrajectoryReplay.tsx`, `VerifierLab.tsx`, and `App.tsx`, and a default `Failing & Soft` vs `All Predicates` filter toggle on multi-attempt trajectories (`TrajectoryReplay.tsx`).
- Added a strict Playwright inner-container overflow audit (`v4_audit.mjs`) verifying **0px** `.table-wrap` / `.rail-col` / `.panel` / child-bound overflow across `1280×720`, `1280×800`, and `1440×900` in both `Failing & Soft` and `All Predicates` modes (`390×844` mobile `scrollW === 390` with intentional inner horizontal table scroll).
- Fixed `record_demo.mjs` bottom padding (`84px`) and `[data-attempt="3"]` scroll targeting, re-recorded `demo_assets/ple_agent_harness_demo.mp4`, and verified all 6 extracted frames cleanly.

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
