# Checkable PLE Harness: Deterministic Physical Verification and Transactional Repair for Long-Horizon Engineering Agents

**Competition:** Google — Agent Harness on Physical-Engineering's Last Exam (Stage 1 Submission)  
**Repository & Release Tag:** `https://github.com/summerlin008-coder/ple-agent-harness` (`v5.0.0`, evolved from `v4.0.0` commit `e92b5b1`)  
**Target Model (`submission.yaml`):** `google-cloud/gemini-4-neon` (`CHECKER_VERSION = 0.6.0`)  
**Local Paired Ablation Model:** `gpt-4o-mini` (`temperature=0.0`, forked identical Call-1, `max_calls=4`, `source_digest_16 = 70025328b1ff37f4`)  
**Evaluation Boundary Statement:** **Official PLE Dev Tasks Evaluated: `0 / 29`** (`google/physical-engineerings-last-exam` requires Hugging Face `HF_TOKEN` login + Docker/Harbor, returning `HTTP 401` on this host). **Local Public Engineering Verification Suite Evaluated: `16 / 16`** (`suite_sha256_16 = 9e085390c1be062e`), reported cleanly alongside the verbatim 29-task official `submission-template` manifest baseline (`mean_reward = 0.4912` by `claude-opus-5-5`).

---

## 1. Problem & Hypothesis

On Physical-Engineering's Last Exam (PLE), deliverables are scored using the constraint-gated composite formula:

$$s = 0.4 \cdot p + 0.6 \cdot G \cdot O'$$

where $p$ is the fraction of evaluated constraints met, $G \in \{0, 1\}$ collapses to $0$ if **any** hard safety, equilibrium, or compliance constraint fails (capping $s \le 0.40$), and $O'$ measures objective optimization relative to a compliant baseline. Public PLE portal snapshots (e.g., `Gemini 4 Carbon`: `0.238 -> 0.468`, $+0.230$ on the 56-task hidden set under a distinct harness) motivate why harness architecture materially affects long-horizon engineering reliability—though portal snapshots are cited solely as competition motivation, not an experimental control.

Inspecting engineering agent trajectories reveals three concrete failure mechanisms:
1. **Silent unit, datum, and convention slips** (`in` vs `ft` factors of $12$, `kips` vs `lbf` factors of $1000$, milliwatt `mW` vs megawatt `MW` case slips, absolute vs differential temperature `degF` vs `deltaF`, gauge vs absolute pressure `psig` vs `psia`, radius vs diameter, and 3-phase $\sqrt{3}$ factors).
2. **Non-closing conservation & spatial geometry errors** where stated design values violate static equilibrium, thermal/hydronic balance, or 3D AABB clearance rules.
3. **Blind-retry regressions**: asking a model to "review from scratch" without a deterministic verifier frequently breaks previously valid calculations while burning up to $4\times$ API calls and $\sim 10\times$ tokens.

**Hypothesis (Scoped):** Under an identical Call-1 draft and matched `max_calls = 4` ceiling, separating **task-agnostic constraint extraction**, **zero-LLM deterministic verification over a frozen task ledger with immutable givens**, and **dependency-aware `ConflictCertificate` repair with non-regression rollback** will rescue initial engineering errors without introducing regressions ($broken = 0$), beating both `Direct Answer` and `Blind Retry` on local solve rate and composite score at substantially lower token cost than `Blind Retry` (trading extra repair turns over 1-shot `Direct Answer` strictly on failing drafts).

---

## 2. Harness Architecture (`V5`, Checker `v0.6.0`)

![Figure 1: Checkable PLE Agent Harness Architecture](figures/fig1_architecture.png)

Our open-source harness (`ple_checkable/`) implements the official PLE WebSocket serve protocol v1 (`submission.yaml`, `serve.py`, `taskbridge.py`). All production core files (`serve.py`, `ple_checkable/extractor.py`, `verifier.py`, `harness_loop.py`, `ple_container_adapter.py`, `units.py`) are task-ID agnostic and verified automatically by `scripts/verify_truth.py`. *(Note: `eval_engine.py::build_reference_compliant_draft` holds task-keyed reference drafts solely for offline fault-injection CI tests and is never invoked in live or container evaluation paths.)*

1. **Task-Agnostic Extraction & JSON Sanitization (`extractor.py`)**: Extracts the frozen `ConstraintPredicate` ledger (`id`, `hard_or_soft`, `law_category`, `quantity`, `unit`, `operator`, `target_value`, `code_clause`) and repairs model-emitted unquoted inline JSON arithmetic (including parenthesized expressions such as `"FS_slide": (0.55 * 2.4 * 10.7) / (2.87712 + 0.95904)`), symbolic expressions inside `inputs_used` (e.g., `"x_arm": 0.55 * "B_ft"`), and trailing commas cleanly before falling back.
2. **Trust-Boundary Hardened Verifier (`units.py`, `verifier.py`)**:
   - **Unified Value/Unit Resolver, Immutable Givens & Frozen Ledger**: A single canonical resolver (`resolve_quantity_in_unit`) enforces unit conversions across `given`, `design_variables` (`_unit` sibling or matching `claim.unit`), `claims`, and `final_answer` (rejecting unitless scalars on `dimensional` predicates). Task-supplied `given`/`known_constants` reject mutations `> 1e-4` (`IMMUTABLE_GIVEN_*`) without altering the frozen task-ledger denominator $p$, while auxiliary `FORMULA_*` checks stay `is_auxiliary=True` (outside $p$ and $G$).
   - **Case-Sensitive `[M, L, T, I, Theta]` Algebra & Datum Guards**: Distinguishes `mW` ($10^{-3}$ W) from `MW` ($10^6$ W) and `mΩ` from `MΩ`, preserves delta/datum metadata in compound parsing, enforces full-token balanced parentheses, rejects mixed `degF`/`deltaC` conversions unless `temperature_mode="delta"` (including `"absolute"`), guards `psig`/`psia` and `BCY`/`CCY`/`LCY` material states, and emits scale-slip hints (`factor-of-12`, `factor-of-1000`, `sqrt(3)`, `radius vs diameter`).
   - **Sound Conservation Closure & Continuous 3D AABB Residual**: Validates non-empty law schemas (`static_equilibrium` with empty/missing `terms` fails closed rather than returning `sum([]) == 0`), normalizes mixed units across equilibrium terms (e.g., `+1 kip` + `-1 lbf` fails; `+1 kip` + `-1000 lbf` passes), expands AST symbol dependency graphs (`expand_coupled_variables`), validates finite positive-extent obstacles & boxes, and scores clash clearance continuously (`len(clashes) + sum_deficit / max(clearance, 0.1)` without step jumps at pair boundaries).
3. **Transactional Repair & Container Adapter (`harness_loop.py`, `ple_container_adapter.py`)**:
   - **Context-Restored Rollback**: Unrelated hard-gate regressions and non-improving proposals roll back to the accepted parent hash (`parent_residual` vs `candidate_residual`), restoring accepted conversation history (`accepted_messages`) cleanly.
   - **Staged Atomic Container Transactions**: Phase 1 & Phase 3 enforce strict read-only tools (`list_files`, `read_file` with structured OOXML `.xlsx`/`.docx`/`.zip` XML extraction—blocking `bash`), Phase 1 handles unfenced JSON + schema validation without silent operator coercion, on-disk deliverable checks validate non-symlink paths *before* `.resolve()`, check `.json`/`.py`/`.pdf`/`.ifc`/OOXML formats AND verify numeric `.json` deliverable agreement against candidate summaries, Phase 3 fails closed (`clean_verdict == "PASS"`), and workspace restores extract into an isolated `stage_dir` *before* swapping live files while refusing to advance summary state on snapshot failures (`STRICT_NON_REGRESSION` checked by predicate identity).

---

## 3. Controlled Forked Call-1 Paired Ablation Results

To avoid unverified claims while `google/physical-engineerings-last-exam` remains gated (`HTTP 401`), we evaluated all three arms on our **16-task target-disclosed Public Physical-Engineering Verification Suite** (`4` Structural, `4` Civil, `4` Electrical, `4` Mechanical) using **forked identical Call-1 sampling** (`gpt-4o-mini`, `temperature=0.0`, `max_calls=4` for `Blind Retry` and `Checkable Harness V5`, pricing basis `2026-12-05` at `$0.15/$0.60` per 1M input/output tokens; note that this local suite differs in model and prose-extraction complexity from the official `google-cloud/gemini-4-neon` container target):

| Arm (`gpt-4o-mini`, Forked Call-1, Budget=4) | Solved (`G=1`) | Repaired | Broken | Mean $p$ | Mean $G$ | Mean $O'$ | Composite Score ($s$) | Calls | Tokens | Cost (USD) | Mean Latency |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **Direct Answer** (1-shot baseline) | 8 / 16 (50.0%) | 0 | 0 | 0.8577 | 0.5000 | 0.5000 | 0.6431 | 16 | 29,105 | $0.0101 | 8.42 s |
| **Blind Retry** (`<= 4` calls) | 10 / 16 (62.5%) | 4 | **2** | 0.8290 | 0.6250 | 0.6247 | 0.7064 | 64 | 287,808 | $0.0875 | 66.41 s |
| **Checkable Harness V5** (`<= 4` calls) | **14 / 16 (87.5%)** | **6** | **0** | **0.9766** | **0.8750** | **0.8750** | **0.9156** | **32** | **84,908** | **$0.0244** | **17.46 s** |

- **Paired Effect & Uncertainty (`n = 16` local tasks)**: Checkable Harness V5 achieved **mean paired delta `+0.2725` (`SD = 0.3643`, `SE = 0.0911`)** over Direct Answer (`6` rescued from initial failures, `0` regressed) and **`+0.2092` (`SD = 0.3602`, `SE = 0.0900`)** over Blind Retry (`4` solves absent in Blind Retry: `2` rescued over initial Blind failures on `civil-footing-consolidation-settlement` and `civil-excavation-shoring-stability`, plus `2` preserved from Blind Retry regressions on `struct-wind-diaphragm-shear` and `struct-equipment-vibration-frame`).
- **Cost, Token & Latency Accounting**: Compared to Blind Retry at the identical 4-call ceiling (policy-level comparison encompassing early stop, certificate guidance, partial-patch merge, and rollback), Checkable Harness reduced API calls by **50.0%** (`32` vs `64`), tokens by **70.5%** (`84,908` vs `287,808`), USD cost by **72.1%** (`$0.0244` vs `$0.0875`), and end-to-end wall latency by **73.7%** (`17.46 s` vs `66.41 s`, including shared Call-1 time on all arms), while investing `2.9x` Direct Answer tokens specifically on initial failures (`8` tasks) to rescue `6` of them.

![Figure 2: Paired Score vs. Cost Frontier (Local 16-Task Suite)](figures/fig2_score_vs_cost.svg)

![Figure 3: Paired Ablation Solved, Repaired & Regressed Breakdown (Local 16-Task Suite)](figures/fig3_failure_ablation.svg)

### Per-Task Paired Breakdown (`results/ablation_live_gpt4o_mini.json`)

| Task ID | Discipline | Direct ($s$) | Blind Retry ($s$) | Harness V5 ($s$) | $\Delta$ vs Direct | $\Delta$ vs Blind | V5 Calls |
|---|---|---:|---:|---:|---:|---:|---:|
| `struct-wind-diaphragm-shear` | structural | 1.000 | 0.222 | **1.000** | +0.000 | +0.778 | 1 |
| `struct-seismic-cantilever-beam` | structural | 0.350 | 0.250 | **0.350** | +0.000 | +0.100 | 4 |
| `struct-column-baseplate-bearing` | structural | 0.229 | 1.000 | **1.000** | +0.771 | +0.000 | 2 |
| `struct-equipment-vibration-frame` | structural | 1.000 | 0.133 | **1.000** | +0.000 | +0.867 | 1 |
| `civil-footing-consolidation-settlement` | civil | 0.267 | 0.200 | **1.000** | +0.733 | +0.800 | 3 |
| `civil-excavation-shoring-stability` | civil | 0.280 | 0.200 | **1.000** | +0.720 | +0.800 | 3 |
| `civil-stormwater-spillway-weir` | civil | 0.286 | 1.000 | **1.000** | +0.714 | +0.000 | 3 |
| `civil-earthwork-cut-fill-haul` | civil | 1.000 | 1.000 | **1.000** | +0.000 | +0.000 | 1 |
| `elec-3ph-feeder-voltage-drop` | electrical | 1.000 | 1.000 | **1.000** | +0.000 | +0.000 | 1 |
| `elec-duct-bank-ampacity-derating` | electrical | 1.000 | 1.000 | **1.000** | +0.000 | +0.000 | 1 |
| `elec-solar-backfeed-short-circuit` | electrical | 1.000 | 1.000 | **1.000** | +0.000 | +0.000 | 1 |
| `elec-ups-battery-dc-bus` | electrical | 1.000 | 0.997 | **1.000** | +0.000 | +0.003 | 1 |
| `mech-data-hall-chiller-hydronic` | mechanical | 0.350 | 1.000 | **1.000** | +0.650 | +0.000 | 2 |
| `mech-ahu-airflow-psychrometric` | mechanical | 0.229 | 1.000 | **1.000** | +0.771 | +0.000 | 3 |
| `mech-mep-routing-no-clash` | mechanical | 0.300 | 0.300 | **0.300** | +0.000 | +0.000 | 4 |
| `mech-pressure-vessel-relief` | mechanical | 1.000 | 1.000 | **1.000** | +0.000 | +0.000 | 1 |

---

## 4. Evolution, Component Isolation & Honest Failure Modes

1. **Cross-Version Trajectory (`V1 -> V2 -> V3/V4 -> V5`)**:
   - `V1` (`0.5817`, `7/16`): Auxiliary `FORMULA_` self-checks vetoed shorthand formulas, and stale `claims` values shadowed `design_variables` patches.
   - `V2` (`0.7348`, `12/16`): Downgraded `FORMULA_` to soft diagnostics and synced `claims` with patched `design_variables`.
   - `V3/V4` (`0.8545`, `14/16`): Added safe AST inline-arithmetic sanitizer (rescuing `civil-excavation-shoring-stability` from `0.000` in V1) and fixed inner-container table overflow.
   - `V5` (`0.9156`, `14/16`, **Forked Call-1**, **Checker `v0.6.0`**): Fixed all Round 1–3 `GPT-6.2 Astra` trust, container, and extractor defects—unified `resolve_quantity_in_unit`, immutable `given` pinning (`1e-4`), frozen task-ledger `p` denominator, case-sensitive `mW`/`MW`/`mΩ`/`MΩ`, non-empty `static_equilibrium` mixed-unit closure, AST `expand_coupled_variables` dependency graph, continuous clash residual (`sum_deficit / max(clearance, 0.1)`), mixed-expression JSON quoting (`"x_arm": 0.55 * "B_ft"`), staged atomic container swap, and non-symlink JSON-summary deliverable validation.
- **Component, Rollback & Sanitizer Recalculation (`scripts/replay_saved_ablation.py`, Strict Gate)**:
  - **Enforcing Internal Recalculation from Saved Payloads**: Running `replay_saved_ablation.py` (without external API calls) enforces matching `source_digest_16` (`70025328b1ff37f4`), `suite_sha256_16` (`9e085390c1be062e`), and `checker_version` (`0.6.0`), verifies shared Call-1 hashes across all 3 arms, reconstructs and re-scores all `48` endpoints (`112` attempt payloads) with the current deterministic checker (`verification_mismatches = []`), and exits nonzero on any hash, payload, or digest drift. *(Note: this certifies internal consistency under our own deterministic checker rather than an external grader oracle.)*
  - **Simulated Rollback Isolation (4 scripted fault-injection cases, `budget=2`, `partial_repair_with_regression_risk`)**: `checkable_no_rollback` accepted `3` corrupt patches introducing newly failed hard constraints (`2` cases with drops in `hard_passed` predicate count); `checkable_harness` with strict rollback accepted `0` (`0` regressions). In the live `V5` run, `3` live rollback events fired cleanly (`struct-seismic-cantilever-beam` Attempts 3–4; `mech-mep-routing-no-clash` Attempt 4).
  - **Sanitizer Replay**: Raw LLM JSON containing `"FS_slide": (0.55 * 2.4 * 10.7) / (2.87712 + 0.95904)` fails `json.loads` (`strict_json_parsed=false`), whereas `extract_candidate_draft` deterministically recovers all `8` design variables (`x_arm=5.885`).
3. **Remaining Unsolved Modes (`2 / 16` in `V5`) & Negative Results**:
   - `struct-seismic-cantilever-beam` (`0.350`): Without a Python execution tool in the text-only local loop, `gpt-4o-mini` corrected `delta_in` on Attempt 2 (`0.350`), then attempted to revert `delta_in = 0.4` without scaling `I_x >= 1033 in^4` (blocked by rollback on Attempts 3–4).
   - `mech-mep-routing-no-clash` (`0.300`): Without programmatic geometry search in text-only mode, `gpt-4o-mini` incrementally lowered clash residuals across Attempts 1–3 before Attempt 4 stalled at `3.333` (cleanly rolled back). Both remaining failures directly explain why our container adapter (`ple_container_adapter.py`) gives Phase 2 `bash` + Python execution inside Harbor containers.

---

## 5. Reproducibility & Official PLE Readiness

### Offline Credential-Free Reproduction (Exact Tables & Figures)
```bash
git clone https://github.com/summerlin008-coder/ple-agent-harness.git
cd ple-agent-harness && git checkout v5.0.0
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"

# 1. Verify all 40 deterministic unit, trust-boundary, container-snapshot, strict-replay, and WebSocket v1 tests
.venv/bin/pytest -v
.venv/bin/python scripts/verify_truth.py

# 2. Enforce strict recalculation of all attempts, findings, Call-1 parity, digests & SVG figures
.venv/bin/python scripts/replay_saved_ablation.py --strict
```

### Live Paired Ablation & Official Container Evaluation
```bash
# Re-run live paired ablation (requires OPENAI_API_KEY in .env)
.venv/bin/python scripts/run_ablation.py --mode live --model gpt-4o-mini --max-calls 4 --env-file .env --out results/ablation_live_gpt4o_mini.json

# Official 29-task PLE dev evaluation (requires accepting HF dataset terms + Docker + Harbor)
export HF_TOKEN=<your-hf-token>
uv run python -m kit validate ../ple-agent-harness
uv run python eval/run.py ../ple-agent-harness
```

- **Reproducibility Pin**: Inside `results/ablation_live_gpt4o_mini.json`, `reproducibility.git_commit` records `e92b5b1` (the `v4.0.0` HEAD active during execution prior to tagging `v5.0.0`), while `reproducibility.source_digest_16 = 70025328b1ff37f4` cryptographically pins the exact `V5` `ple_checkable/*.py`, `benchmarks/*.json`, and `serve.py` bytes at tag `v5.0.0` (verified unaltered under `--strict` by `scripts/replay_saved_ablation.py`).
- **Verified Evidence Scope**: `40/40` `pytest` tests passing (including `taskbridge` WebSocket protocol v1 roundtrip, fail-closed Phase 1/3 container checks, scripted Phase 2 `write_file` + staging atomic rollback, symlink/JSON contradiction probes, and negative strict-replay tests), `scripts/verify_truth.py` passing, `kit validate` compliant `submission.yaml` (`google-cloud/gemini-4-neon`), `48/48` endpoints (`112/112` attempts) recalculated with `0` mismatches, `16/16` local public engineering suite evaluated (`14/16` solved, `0.9156` mean score, `0` regressions), and **`0/29` official gated PLE dev tasks evaluated on this host** (`HTTP 401` / no Docker daemon).
