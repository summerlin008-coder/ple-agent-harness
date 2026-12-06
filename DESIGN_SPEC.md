# Checkable PLE Agent Harness — Design Specification (`DESIGN_SPEC.md`, `v6.0.0`)

## 1. Visual North Star & Mobbin Benchmark Matrix

Before implementing and refining the Checkable PLE Agent Workbench (`workbench/`), live public Mobbin UI patterns across technical observability dashboards, tabular audit inspectors, and developer diagnostic workbenches were captured and inspected into [`docs/screenshots/benchmarks/`](docs/screenshots/benchmarks/).

| Mobbin Pattern Inspected | Screenshot Evidence | Visual Trait Adopted in Checkable PLE Workbench |
|---|---|---|
| Stripe / Linear Light Observability Overview | [`mobbin_dashboard_1.png`](docs/screenshots/benchmarks/mobbin_dashboard_1.png) | Cool `#F7F8FA` canvas, subtle `1px solid #DCE2EA` bordered `#FFFFFF` cards, restrained blue `#0B57D0` focus accent, generous card padding |
| Clean Metric Header & Multi-Series Comparison | [`mobbin_dashboard_2.png`](docs/screenshots/benchmarks/mobbin_dashboard_2.png) | Crisp 3-card comparison strip (`Direct Answer` / `Blind Retry` / `Checkable Harness`) with inline solved-rate pills and secondary cost/token rows |
| High-Density Technical Data Table & Inspector | [`mobbin_data_table_1.png`](docs/screenshots/benchmarks/mobbin_data_table_1.png) | Single-row filterable comparison matrix (`paired-table`), monospace candidate hashes, tabular right-aligned scores/deltas, click-to-inspect selection |
| Split-Pane Constraint & Audit Drawer | [`mobbin_data_table_2.png`](docs/screenshots/benchmarks/mobbin_data_table_2.png) | Persistent `340px` right-rail `Verification Inspector` pinning local `s = 0.4p + 0.6GO'` readout, hard pass ratio bar, and constraint-by-constraint PASS/FAIL ledger |
| Admin / Developer Trace & Parameter Diff Layout | [`mobbin_admin_ui.png`](docs/screenshots/benchmarks/mobbin_admin_ui.png) | Stepped `All / #1 / #2 / #3` attempt pills, parent-vs-proposal residual convergence trace, numeric parameter diff deltas, and monospaced `ConflictCertificate` well |

---

## 2. Aesthetic, Palette & Typography Standards
- **Surface Hierarchy**:
  - Canvas background `#F7F8FA`, primary panels `#FFFFFF` with `10px` radius and `1px solid #DCE2EA` hairline rules, inset code/input wells `#F8FAFC`.
  - **Strict semantic encoding**:
    - `#0B57D0` (`--accent`): Checkable Harness primary metrics, active tabs, selected rows.
    - `#B06000` (`--warn`): Blind Retry baseline & regression warning markers (`G=0` / broken drafts).
    - `#137333` (`--ok`): Verified hard-gate pass (`G=1`), positive deltas, retained incumbent baseline.
    - `#C5221F` (`--fail`): Hard constraint violations, rolled-back proposals (`✕`), Clash deficits.
- **Typography & Tabular Discipline**:
  - Sans-serif stack (`Inter`, `-apple-system`, `Segoe UI`), Monospace (`JetBrains Mono`, `SF Mono`, `ui-monospace`) for candidate hashes, variable keys, units, and `ConflictCertificate` instructions.
  - All numerical scores, margins, residuals, token counts, and USD costs enforce `font-variant-numeric: tabular-nums`.
- **Contrast**: Body `#0F172A` on `#FFFFFF` (`17.7:1`, WCAG AAA); secondary captions `#526071` on `#FFFFFF` (`> 6.2:1`, WCAG AA+).

---

## 3. Information Architecture & Interactive Surfaces
- **Top Sticky Chrome (`52px` desktop height)**: Brand emblem + segmented 4-tab view switcher (`Ablation Overview`, `Trajectory Replay`, `Physics Verifier Lab`, `Dataset & Stage 1`) + dataset/run selector (`LIVE: gpt-4o-mini` / `Fault Injection`).
- **Two-Column Desktop Shell (`minmax(0, 1fr) 340px`)**: `min-width: 0` strictly enforced on `.main-col` and `.rail-col` to prevent intrinsic flex/table blowout at `1280×720`.
- **Core Views**:
  1. `Ablation Overview` ([`App.tsx`](workbench/src/App.tsx), [`ScoreCostChart.tsx`](workbench/src/components/ScoreCostChart.tsx)): Isolated `/api/ablation` loading (`Promise.allSettled`), 3-arm KPI strip, keyboard-focusable & click-pinnable `Score vs. Suite Cost Frontier` SVG (`pinnedArm` separate from `hoveredArm`) with provenance-stamped `Export SVG`, `Harness Lift by Engineering Discipline` dumbbell toggles (`Score s` / `Solve Rate` in `pp`), and domain-filterable `Paired Per-Task Ablation Matrix` with accessible task selection buttons.
  2. `Trajectory Replay` ([`TrajectoryReplay.tsx`](workbench/src/components/TrajectoryReplay.tsx), [`CorridorElevationSvg.tsx`](workbench/src/components/CorridorElevationSvg.tsx)): Task & arm switcher (`Checkable Harness` / `Blind Retry` / `Direct Answer` with `aria-pressed`), arm-synchronized interactive `Attempt-by-Attempt Residual Convergence` SVG (retained incumbent dotted line, Blind Retry comparison curve, `✕` rollback markers, click/keyboard node focus), parent-availability-aware numeric `Design Variable Patch Delta vs Parent`, `Parent vs Rejected Proposal` bar, 3D MEP corridor elevation preview on clash tasks, hard-first predicate sorting with strict `Non-Passing Only` empty-state filtering, and emitted `ConflictCertificate`.
  3. `Physics Verifier Lab` ([`VerifierLab.tsx`](workbench/src/components/VerifierLab.tsx), [`CorridorElevationSvg.tsx`](workbench/src/components/CorridorElevationSvg.tsx)): Real-time interactive JSON sandbox calling `/api/verify` against the live Python `ple_checkable.verifier` engine with 4 presets, sequence-guarded superseded-response suppression (`verifiedSnapshot` stale banner whenever inputs change), persistent `role="status"` verification announcements, live 3D AABB elevation visualization with obstacle label halos, and `Generated ConflictCertificate (Diagnostic Preview)`.
  4. `Dataset & Stage 1` ([`DatasetStage1View.tsx`](workbench/src/components/DatasetStage1View.tsx)): Honest Hugging Face gate readout (`HTTP 401`, `0/29` evaluated), `google-cloud/gemini-4-neon` endpoint probe, inline unsandboxed `LocalTaskSession` host execution notice, zero-Docker runner & Kaggle Stage 1 notebook commands (`scripts/eval_official_ple_dev.py`, `notebooks/ple_stage1_kaggle_eval.ipynb`), 29-task official baseline reference table (`google-cloud/claude-opus-5-5`, `mean_reward = 0.491242`, dynamically loaded), and copyable single-step takeover commands.
- **Persistent Right Rail** (implemented in [`App.tsx`](workbench/src/App.tsx)): Live-synchronized selection within active discipline filter, local `s = 0.4p + 0.6GO'` readout, dynamic `O'` diagnostic notice, `G · p · O'` breakdown, hard pass progress meter, exact hash check against selected attempt, and scrollable constraint ledger cards.

---

## 4. Locked Results & Verification Gates
- **Locked Benchmark Reference (`results/ablation_live_gpt4o_mini.json`, `source_digest_16 = 351da0fced72e79c`)**: `Checkable Harness V6` **`15 / 16` (`93.8%`, `0.9251`, `$0.0215`, `0` broken)** vs `Blind Retry` `10 / 16` (`62.5%`, `0.7204`, `$0.0890`, `1` broken) and `Direct Answer` `9 / 16` (`56.3%`, `0.6574`, `$0.0106`).
- **DOM & Container Overflow (`inspect_ui.mjs`)**: Verified across live `npm --prefix workbench run build` using Playwright DOM measurements (`docOverflow = 0px`, `innerClips = []`, `0` console/page/HTTP errors across `1280×720` and `1440×900`; `scrollWidth === 390` at `390×844` mobile) and visual screenshot inspection of [`fig2_score_vs_cost.png`](docs/figures/fig2_score_vs_cost.png) and live Workbench views.
