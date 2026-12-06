# DESIGN_SPEC.md — Checkable PLE Diagnostic & Ablation Workbench

Visual specification calibrated directly from **public Mobbin web application engineering & analytics benchmarks** (`docs/screenshots/benchmarks/mobbin_*.png`, captured without bypassing login walls) and the official Physical-Engineering's Last Exam domain layout.

## 1. Mobbin Benchmark Comparison Matrix

| Benchmark Screenshot (Public Mobbin) | Reference Patterns Observed | Calibration Applied in Checkable PLE Workbench (`V5`) |
|---|---|---|
| [mobbin_screens_dashboard.png](docs/screenshots/benchmarks/mobbin_screens_dashboard.png) (`mobbin.com/explore/web/screens/dashboard`) | **Plane Dashboards + Plain Insights Reporting**: Light drafting canvas (`#F7F8FA`), crisp `#FFFFFF` 1px bordered panels, single-accent cobalt blue CTA (`View` / active control), tabular KPI readouts (`Queue size`, `Median first response time`), inline chart + right-aligned selector pills. | Top segmented tab pill bar, 3-column paired KPI summary strip, `#0B57D0` primary CTA/Harness series, `font-variant-numeric: tabular-nums` on every score, margin, token, and USD readout. |
| [mobbin_dashboard_gallery.png](docs/screenshots/benchmarks/mobbin_dashboard_gallery.png) (`mobbin.com/explore/web/screens/dashboard`) | **LLM Cost & Quality Traces + Task Analytics**: Dedicated `Spans`, `Latency`, `Total LLM cost`, and `Token count` (prompt vs completion) panels with `Export` / `Filter` controls and tight hairline frames without heavy drop shadows. | `Score vs. Suite Cost Frontier` SVG chart + `Export SVG` with provenance stamp, explicit prompt/completion token & USD accounting per arm, discipline lift range bars, and zero shadow walls. |
| [mobbin_admin_dashboard.png](docs/screenshots/benchmarks/mobbin_admin_dashboard.png) (`mobbin.com/explore/web/screens/admin-dashboard`) | **Okta Overview/Tasks & Confluence Mission Control**: Structured 2-zone hierarchy combining tabular summary blocks with semantic soft-tinted status pills (`OPERATIONAL` green, warning amber, danger red) and dense inspector metadata. | `360px` (`340px` at `<=1360px`) sticky `Verification Inspector` rail prioritizing **Hard Task Constraints & Laws** first, followed by grouped **Auxiliary Formula Diagnostics** (`soft warn`) and `G=1 · O'=0` contextual callouts. |
| [mobbin_web_screens_dashboards.png](docs/screenshots/benchmarks/mobbin_web_screens_dashboards.png) (`mobbin.com/explore/web/screens`) | **Data / Activity Log Ledger**: Full-width hairline tables (`Event`, `Timestamp`, `Actor`, compact status pills) with crisp monospace identifiers and filter toggles (`All` vs `Failing`). | `Paired Per-Task Ablation Matrix` + `Trajectory Replay` ledger (`Failing & Soft` vs `All Predicates` toggle), fixed percentage column widths on desktop, and `Parent vs Rejected Proposal` residual diff bar. |
| [mobbin_web_screens.png](docs/screenshots/benchmarks/mobbin_web_screens.png) (`mobbin.com/explore/web/screens`) | **Account / Admin UI & Action Modals**: Clean light/dark card framing for complex administrative configurations, action confirmation states, and permission-scoped tooling summaries. | `Physics Verifier Lab` split preset/JSON editor + deterministic `ConflictCertificate` inspector and `Dataset & Stage 1` gate status + credential-free replay panel. |

## 2. Aesthetic Direction & Anti-Slop Rules
- **Theme**: Engineering Calculation Sheet & Verification Ledger — crisp blueprint paper canvas, 1px technical hairline grids, zero decorative drop-shadows, zero neon/purple/cyan gradients, and `font-variant-numeric: tabular-nums` on every metric, margin, token count, and dollar figure.
- **Explicit Anti-Slop Commitments**:
  - No uniform card grids with thick shadows or floating glassmorphism.
  - No ALL-CAPS eyebrow labels stacked above every heading.
  - No `→` suffixes on buttons or synthetic `01 / 02 / 03` badges on unordered items.
  - No literal backticks in UI copy and no fabricated benchmark rows: every table/chart displays an explicit provenance pill (`LIVE_MODEL_PAIRED_ABLATION`, `DETERMINISTIC_FAULT_INJECTION_ABLATION`, or `OFFICIAL_SUBMISSION_TEMPLATE_BASELINE`) and honest `Official Dev: 0/29 (Gated HTTP 401)` disclosure.

## 3. Color Tokens (6 Core Tokens)
- `--bg-canvas`: `#F7F8FA` (drafting vellum light canvas)
- `--bg-surface`: `#FFFFFF` (panel and verification sheet surface)
- `--bg-well`: `#EFF2F6` (input / code / trajectory step well)
- `--border-hairline`: `#DCE2EA` (1px crisp technical rule)
- `--text-primary`: `#0F172A` (slate ink) & `--text-muted`: `#526071`
- `--accent-primary`: `#0B57D0` (engineering blueprint blue — CTAs, active tabs, Harness series)
- `--semantic-pass`: `#137333` (soft tint `#E6F4EA`) / `--semantic-fail`: `#C5221F` (soft tint `#FCE8E6`) / `--semantic-warn`: `#B06000` (soft tint `#FEF7E0`)

## 4. Typography & Accessibility
- **UI Sans**: `"Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`
- **Monospace / Telemetry**: `"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace`
- **Numeric Rule**: Every numerical readout, signed margin, PLE score, token count, and cost figure enforces `font-variant-numeric: tabular-nums`.
- **Keyboard & Non-Color Cues**: Every interactive tab, filter chip, button, and matrix table row exposes a `:focus-visible` `2px` outline, keyboard Enter/Space row activation, and explicit text prefixes (`PASS`, `FAIL`, `SOFT WARN`, `UNKNOWN`).

## 5. Multi-Viewport Layout & Zero-Clipping Contract
- Single-row sticky top header (`<= 52px` desktop height): Brand mark + 4 clean segment tabs (`Ablation Overview`, `Trajectory Replay`, `Physics Verifier Lab`, `Dataset & Stage 1`) + Run selector.
- Desktop (`1280×720`, `1280×800`, `1440×900`): `grid-template-columns: minmax(0, 1fr) 360px` (`340px` at `<=1360px`) with `min-width: 0; overflow: hidden` on both `.main-col` and `.rail-col`, and fixed-layout `.findings-table` percentage column budgets so **zero internal table/rail clipping (`0px` overflow)** occurs across all 4 tabs.
- Mobile (`390×844`): Single stacked column, 2×2 segmented tab grid, non-wrapping compact badges (`.badge-compact`), and horizontal-scroll-safe `.table-wrap` wrappers (`documentElement.scrollWidth === 390`).

```text
+-------------------------------------------------------------------------+
| [Logo] Checkable PLE Harness   [Ablation][Replay][Verifier][Stage 1]   | <= 52px
+-----------------------------------------------+-------------------------+
| PROVENANCE: LIVE MODEL / OFFLINE SUITE        | STICKY INSPECTOR (360px)|
|                                               | Selected Task / Step    |
| [Focal Chart: Score vs Cost & Export SVG]     | s | G | p | O'          |
|                                               | Hard Constraints First  |
| +-------------------------------------------+ | Aux Formula Checks      |
| | Paired Task Matrix (Direct/Blind/Harness) | |                         |
| | - Solved / Repaired / Broken / O'=0 tag   | | Official PLE Context    |
| +-------------------------------------------+ | Checker v0.5.0 / 0/29   |
+-----------------------------------------------+-------------------------+
```
