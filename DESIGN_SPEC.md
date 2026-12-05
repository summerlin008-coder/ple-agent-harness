# DESIGN_SPEC.md — Checkable PLE Diagnostic & Ablation Workbench

Visual specification calibrated directly from public Mobbin web app dashboard patterns (`bench_mobbin_screens.png`) and the official Physical-Engineering's Last Exam benchmark portal (`bench_ple_leaderboard.png`, `bench_ple_tasks.png`).

## 1. Aesthetic Direction & Anti-Slop Rules
- **Theme**: Engineering Calculation Sheet & Verification Ledger — crisp blueprint paper canvas, 1px technical hairline grids, zero decorative drop-shadows, zero neon/purple/cyan gradients, and `font-variant-numeric: tabular-nums` on every metric, margin, token count, and dollar figure.
- **Explicit Anti-Slop Commitments**:
  - No uniform card grids with thick shadows or floating glassmorphism.
  - No ALL-CAPS eyebrow labels stacked above every heading.
  - No `→` suffixes on buttons or synthetic `01 / 02 / 03` badges on unordered items.
  - No literal backticks in UI copy and no fabricated benchmark rows: every table/chart displays an explicit provenance pill (`LIVE MODEL PAIRED ABLATION`, `DETERMINISTIC FAULT INJECTION`, or `OFFICIAL SUBMISSION TEMPLATE BASELINE`).

## 2. Color Tokens (6 Core Tokens)
- `--bg-canvas`: `#F7F8FA` (drafting vellum light canvas)
- `--bg-surface`: `#FFFFFF` (panel and verification sheet surface)
- `--bg-well`: `#EFF2F6` (input / code / trajectory step well)
- `--border-hairline`: `#DCE2EA` (1px crisp technical rule)
- `--text-primary`: `#0F172A` (slate ink) & `--text-muted`: `#526071`
- `--accent-primary`: `#0B57D0` (engineering blueprint blue — CTAs, active tabs, Harness series)
- `--semantic-pass`: `#137333` (soft tint `#E6F4EA`) / `--semantic-fail`: `#C5221F` (soft tint `#FCE8E6`) / `--semantic-warn`: `#B06000` (soft tint `#FEF7E0`)

## 3. Typography
- **UI Sans**: `"Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`
- **Monospace / Telemetry**: `"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace`
- **Numeric Rule**: Every numerical readout, signed margin, PLE score, token count, and cost figure enforces `font-variant-numeric: tabular-nums`.

## 4. Layout & ASCII Wireframe
- Single-row sticky top header (`<= 54px` height): Brand mark + Provenance Mode badge + 4 clean segment tabs (`Ablation Overview`, `Trajectory Replay`, `Physics Verifier Lab`, `Dataset & Stage 1`).
- Main desktop workspace (`1280px–1440px`) uses `grid-template-columns: minmax(0, 1fr) 360px` (`min-width: 0; overflow: hidden` on main column to prevent table overflow):
  - **Left Primary Stage (`minmax(0, 1fr)`)**: Focal SVG chart (Paired Score-vs-Cost Frontier & Harness Effect Range Bars) + Paired Ablation Matrix / Interactive Step-by-Step Trajectory Diff.
  - **Right Sticky Inspector Rail (`360px`)**: Selected Task / Step Conflict Certificate, Signed Hard-Constraint Margins (`p`, `G`, `O'`, `s`), and Official PLE Dev-Set Gate Status (`HF_TOKEN` / `kaggle competitions download` connector status).
- Mobile (`390×844`): Single stacked column with horizontal-scroll-safe table wrappers and zero overflow (`scrollWidth <= innerWidth`).

```text
+-------------------------------------------------------------------------+
| [Logo] Checkable PLE Harness   [Ablation][Replay][Verifier][Stage 1]   | <= 54px
+-----------------------------------------------+-------------------------+
| PROVENANCE: LIVE MODEL / OFFLINE SUITE        | STICKY INSPECTOR (360px)|
|                                               | Selected Task / Step    |
| [Focal Chart: Score vs Cost & Arm Deltas]     | p = 1.00 | G = 1 | s=...  |
|                                               |                         |
| +-------------------------------------------+ | Conflict Certificate    |
| | Paired Task Matrix (Direct/Blind/Harness) | | - Step S2: Unit mismatch|
| | - Solved / Repaired / Broken / Cost       | | - Margin: -11.4%        |
| +-------------------------------------------+ | - Action: Targeted Fix  |
+-----------------------------------------------+-------------------------+
```
