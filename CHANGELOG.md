# Changelog

## v5.0.0 — Trust-Boundary Hardening, Forked Call-1 Parity, Staged Container Rollback & Mobbin Calibration
- **Verifier Trust Boundary & Unit Safety (`ple_checkable/units.py`, `ple_checkable/verifier.py`, `CHECKER_VERSION = 0.6.0`)**:
  - Added single canonical `resolve_quantity_in_unit` shared across givens, conservation laws, predicates, and objectives; rejected missing explicit units on `dimensional` `final_answer`/claim/design entries and tightened immutable given tolerance to `1e-4` while keeping the task-ledger `p` denominator frozen and auxiliary `FORMULA_*` checks outside `p`/`G`.
  - Fixed case-sensitive SI prefix parsing (`mW`/`MW`, `mΩ`/`MΩ`), strict balanced-parenthesis validation, compound convention metadata propagation, `degF`/`deltaC` mixed-convention rejection (`temperature_mode="absolute"` included), schema validation failing closed on empty `static_equilibrium` `terms`, mixed-unit equilibrium conversion (`+1 kip` vs `-1 lbf`), and continuous 3D AABB residuals (`sum_deficit / max(clearance, 0.1)`).
  - Upgraded `extractor.py` to quote symbolic unquoted `inputs_used` expressions (`"x_arm": 0.55 * "B_ft"`) alongside parenthesized AST constant arithmetic and trailing commas.
- **Forked Call-1 Parity, Staged Atomic Container Rollback (`ple_checkable/harness_loop.py`, `ple_checkable/eval_engine.py`, `ple_checkable/ple_container_adapter.py`)**:
  - Forked `Direct Answer`, `Blind Retry`, and `Checkable Harness` from the exact same Call-1 sample (`8/16` solved at Call 1); `Checkable Harness V5` reached **14/16 solved (87.5%)**, **0.9156 composite score** (`+0.2725` vs Direct `0.6431`, `+0.2092` vs Blind `0.7064`), **6 repaired**, **0 broken**, and **-72.1% USD cost** vs Blind Retry (`$0.0244` vs `$0.0875`) while Blind Retry regressed 2 tasks.
  - Restored accepted context (`accepted_messages`) on rollback, added coupled downstream closure admission (`expand_coupled_variables`), and bounded objective polish when `G=1` and `O' < 0.25`.
  - Hardened `ple_container_adapter.py` with read-only Phase 1/3 tools (`list_files`, structured OOXML `read_file`), unfenced JSON parsing, symlink rejection *before* `.resolve()`, JSON-deliverable vs summary numeric cross-checking, fail-closed Phase 3 verdicts, staging-dir atomic `tar` restore (preserving live workspace on corrupt archives), snapshot-failure aborting, and identity-based `STRICT_NON_REGRESSION`.
- **Mobbin Calibration, Workbench Polish & Enforcing Replay (`DESIGN_SPEC.md`, `docs/STAGE1_WRITEUP.md`, `docs/CROSS_MODEL_REVIEW.md`)**:
  - Captured live public Mobbin dashboard/admin/data benchmarks into `docs/screenshots/benchmarks/` and added the Mobbin Comparison Matrix to `DESIGN_SPEC.md`.
  - Added `Parent vs Rejected Proposal` residual bar, strict exact-hash inspector validation, hard-first predicate sorting, `G=1 · O'=0` callout, provenance-stamped SVG export, keyboard row focus, and honest probe availability fallback.
  - Expanded test suite to `40` passing `pytest` tests and hardened `scripts/replay_saved_ablation.py` into a strict enforcing gate over all `112` attempt payloads, Call-1 parity, and cryptographic source/suite digests (`919b4873fa682879`).

## v4.0.0 — Inner-Container Zero-Overflow Fix & Trajectory Replay Visual Audit
- Root-caused and eliminated the `53px` inner `.table-wrap` clipping seen at `1280×720` / `1280×800` in `Trajectory Replay` (`Margin` column) and tightened right-rail `Verification Inspector` badge wrapping.
- Added strict Playwright inner-container overflow audit verifying **0px** desktop overflow across `1280×720`, `1280×800`, and `1440×900` (`390×844` mobile `scrollW === 390`).

## v3.0.0 — JSON Inline-Arithmetic Sanitizer, Stage 1 Figures & Pass A-C Workbench Polish
- Added safe AST constant sanitizer in `ple_checkable/extractor.py` to repair LLM-emitted inline arithmetic (`"x_arm": 0.55 * 10.6`) and trailing commas; upgraded `V3` live `gpt-4o-mini` to `14/16` (`0.8545`).

## v2.0.0 — Formula Diagnostic Precedence, Claim-Sync & Closure-Tiered Rollback
- Downgraded auxiliary `FORMULA_` mismatches to soft diagnostics when task conservation laws exist, synced `claims` with patched `design_variables`, and upgraded rollback admission (`0.5817` -> `0.7348`).

## v1.0.0 — Checkable Harness Core, Official PLE Protocol Bridge & Baseline Workbench
- Built `ple_checkable`, integrated official Apache-2.0 `taskbridge.py` + `serve.py` + `submission.yaml` (`google-cloud/gemini-4-neon`), authored 16-task Public Physical-Engineering Verification Suite, and built React + Vite Workbench.
