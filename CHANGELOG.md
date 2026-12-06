# Changelog

## v6.0.0 — Zero-Docker Official HF Dev Runner, Kaggle Stage 1 Notebook, Trajectory Convergence & Verifier Hardening
- **Zero-Docker Hugging Face Evaluator & Kaggle Stage 1 Kit (`ple_checkable/dataset_connector.py`, `scripts/eval_official_ple_dev.py`, `notebooks/ple_stage1_kaggle_eval.ipynb`)**:
  - Added HF token discovery precedence (`HF_TOKEN` env -> `.secrets/hf.env` -> `~/.cache/huggingface/token`), pinned revision probing & clean symlink-free Hub downloads (`b3857a3fea39a695e18f845d4a88f29442e96e75`), trusted HTTPS origin enforcement on paginated Hub redirects, unified `resolve_model_endpoint` (`google-cloud/gemini-4-neon` default), and fail-closed `eval_official_ple_dev.py` rejecting unknown task IDs and distinguishing `"OFFICIAL_PLE_DEV_EVAL"` vs `"LOCAL_TASKS_UNATTESTED"`.
  - Built zero-Docker `LocalTaskSession` pruning `tests/` and `.git` at all depths, rejecting symlinks, confining clean artifact exports with SHA-256 hashes, capping stdout/stderr at `512 KiB`, stripping credential prefixes from child shells (disclosing unsandboxed host bash execution), and separating `requested` / `downloaded` / `attempted` / `internally_verified` / `officially_graded=0`.
  - Added end-to-end `notebooks/ple_stage1_kaggle_eval.ipynb` strictly pinned to tag `v6.0.0` (no unpinned fallback), halting fail-closed on missing prerequisites.
- **Round 2 & 3 Verifier, Harness Loop & Container Recovery Hardening (`ple_checkable/verifier.py`, `ple_checkable/harness_loop.py`, `ple_checkable/ple_container_adapter.py`, `CHECKER_VERSION = 0.7.0`)**:
  - Added AST pure-additive detection (`_is_pure_additive_expr`) enforcing common-unit conversion across additive `expression_equality` laws (`kip == ft` fails closed), cross-representation `CONSISTENCY_*` checks across `claims`/`design_variables`/`final_answer`, `ast.Mod`/overflow/wrong-arity guards, nonzero `>= 1e-4` strict `<`/`>` equality residuals, finite non-negative `clearance_m` validation, symmetric negative/zero `_solve_monotonic_bound`, and same-system volumetric non-overlap checks in 3D AABB escape hints.
  - Updated `harness_loop.py` to align `build_task_prompt` with `extract_task_inputs` (`conservation_laws`), preserve claims-only patches across `merge_candidate_patch`, remove optimal target leakage, and track concise `rejected_notes`.
  - Hardened `ple_container_adapter.py` to confine `list_files` inside workdir, enforce trailing `/` directory deliverables (`files[:2000]`), reject empty `{}`/`[]` JSON deliverables, preserve backup directories if recovery fails, roll back dirty workspaces cleanly on mid-repair exceptions, and restore committed `best_state.feedback` after rollbacks.
- **V6 Workbench Observability, Interactive Convergence Replay & Chart Calibration (`workbench/`, `ple_checkable/chart_export.py`)**:
  - Upgraded `TrajectoryReplay` with arm-synchronized interactive `Attempt-by-Attempt Residual Convergence` SVG (`aria-pressed` semantic toggles + explicit empty state), `"Parent candidate payload unavailable"` clarity, adaptive numeric precision diffing, obstacle halos, and crisp `0.00 Residual` placement.
  - Eliminated chart label overlaps in `fig2_score_vs_cost.svg` and `ScoreCostChart.tsx`; verified `0px` desktop overflow across `1280×720` and `1440×900` (`59` passing `pytest` tests, `verify_truth.py`, and `replay_saved_ablation.py --strict` over `108` attempt records with zero mismatches).
  - Locked `V6` live `gpt-4o-mini` paired ablation (`source_digest_16 = 351da0fced72e79c`): **15/16 solved (93.8%)**, **0.9251 composite score** (`+0.2677` vs Direct `0.6574`, `+0.2047` vs Blind Retry `0.7204`), **6 repaired**, **0 broken** (Blind Retry broke `struct-wind-diaphragm-shear`), and **-75.8% USD cost** vs Blind Retry (`$0.0215` vs `$0.0890`).

## v5.0.0 — Trust-Boundary Hardening, Forked Call-1 Parity, Staged Container Rollback & Mobbin Calibration
- **Verifier Trust Boundary & Unit Safety (`ple_checkable/units.py`, `ple_checkable/verifier.py`, `CHECKER_VERSION = 0.6.0`)**:
  - Added single canonical `resolve_quantity_in_unit` shared across givens, conservation laws, predicates, and objectives; rejected missing explicit units on `dimensional` `final_answer`/claim/design entries and tightened immutable given tolerance to `1e-4` while keeping the task-ledger `p` denominator frozen and auxiliary `FORMULA_*` checks outside `p`/`G`.
  - Fixed case-sensitive SI prefix parsing (`mW`/`MW`, `mΩ`/`MΩ`), strict balanced-parenthesis validation, compound convention metadata propagation, `degF`/`deltaC` mixed-convention rejection (`temperature_mode="absolute"` included), schema validation failing closed on empty `static_equilibrium` `terms`, mixed-unit equilibrium conversion (`+1 kip` vs `-1 lbf`), and continuous 3D AABB residuals (`sum_deficit / max(clearance, 0.1)`).
  - Upgraded `extractor.py` to quote symbolic unquoted `inputs_used` expressions (`"x_arm": 0.55 * "B_ft"`) alongside parenthesized AST constant arithmetic and trailing commas.
- **Forked Call-1 Parity, Staged Atomic Container Rollback (`ple_checkable/harness_loop.py`, `ple_checkable/eval_engine.py`, `ple_checkable/ple_container_adapter.py`)**:
  - Forked `Direct Answer`, `Blind Retry`, and `Checkable Harness` from the exact same Call-1 sample (`8/16` solved at Call 1); `Checkable Harness V5` reached **14/16 solved (87.5%)**, **0.9156 composite score** (`+0.2690` vs Direct `0.6467`, `+0.2447` vs Blind `0.6709`), **6 repaired**, **0 broken**, and **-72.1% USD cost** vs Blind Retry (`$0.0244` vs `$0.0874`) while Blind Retry regressed 3 tasks.
  - Restored accepted context (`accepted_messages`) on rollback, added coupled downstream closure admission (`expand_coupled_variables`), and bounded objective polish when `G=1` and `O' < 0.25`.
  - Hardened `ple_container_adapter.py` with read-only Phase 1/3 tools (`list_files`, structured OOXML `read_file`), unfenced JSON parsing, symlink rejection *before* `.resolve()`, JSON-deliverable vs summary numeric cross-checking, fail-closed Phase 3 verdicts, staging-dir atomic `tar` restore (preserving live workspace on corrupt archives), snapshot-failure aborting, and identity-based `STRICT_NON_REGRESSION`.
- **Mobbin Calibration, Workbench Polish & Enforcing Replay (`DESIGN_SPEC.md`, `docs/STAGE1_WRITEUP.md`, `docs/CROSS_MODEL_REVIEW.md`)**:
  - Captured live public Mobbin dashboard/admin/data benchmarks into `docs/screenshots/benchmarks/` and added the Mobbin Comparison Matrix to `DESIGN_SPEC.md`.
  - Added `Parent vs Rejected Proposal` residual bar, strict exact-hash inspector validation, hard-first predicate sorting, `G=1 · O'=0` callout, provenance-stamped SVG export, keyboard row focus, and honest probe availability fallback.
  - Expanded test suite to `40` passing `pytest` tests and hardened `scripts/replay_saved_ablation.py --strict` into an enforcing gate over all `112` attempt payloads, full finding/residual/parent chains, Call-1 parity, and cryptographic source/suite digests (`57b299d3962c7cc3`).

## v4.0.0 — Inner-Container Zero-Overflow Fix & Trajectory Replay Visual Audit
- Root-caused and eliminated the `53px` inner `.table-wrap` clipping seen at `1280×720` / `1280×800` in `Trajectory Replay` (`Margin` column) and tightened right-rail `Verification Inspector` badge wrapping.
- Added strict Playwright inner-container overflow audit verifying **0px** desktop overflow across `1280×720`, `1280×800`, and `1440×900` (`390×844` mobile `scrollW === 390`).

## v3.0.0 — JSON Inline-Arithmetic Sanitizer, Stage 1 Figures & Pass A-C Workbench Polish
- Added safe AST constant sanitizer in `ple_checkable/extractor.py` to repair LLM-emitted inline arithmetic (`"x_arm": 0.55 * 10.6`) and trailing commas; upgraded `V3` live `gpt-4o-mini` to `14/16` (`0.8545`).

## v2.0.0 — Formula Diagnostic Precedence, Claim-Sync & Closure-Tiered Rollback
- Downgraded auxiliary `FORMULA_` mismatches to soft diagnostics when task conservation laws exist, synced `claims` with patched `design_variables`, and upgraded rollback admission (`0.5817` -> `0.7348`).

## v1.0.0 — Checkable Harness Core, Official PLE Protocol Bridge & Baseline Workbench
- Built `ple_checkable`, integrated official Apache-2.0 `taskbridge.py` + `serve.py` + `submission.yaml` (`google-cloud/gemini-4-neon`), authored 16-task Public Physical-Engineering Verification Suite, and built React + Vite Workbench.
