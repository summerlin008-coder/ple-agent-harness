# Stage 1 Writeup — Checkable PLE Agent Harness (`v6.0.0`)

**Track**: Google Physical-Engineering's Last Exam (`google/physical-engineerings-last-exam`, Deadline `2027-01-05`)  
**Target Competition Model**: `google-cloud/gemini-4-neon` (`submission.yaml`, WebSocket Serve Protocol v1 via `taskbridge.py`)  
**Verifier Engine**: `ple_checkable` (`CHECKER_VERSION = 0.7.0`) · **Suite Digest**: `9e085390c1be062e` · **Source Digest**: `351da0fced72e79c`

---

## 1. Executive Summary & Honest Evaluation Scope

Physical-engineering tasks fail catastrophically under standard unverified agent loops because the official PLE score is hard-gated:

$$s = 0.4 \cdot p + 0.6 \cdot G \cdot O'$$

Any single violated hard constraint (a factor-of-12 `ft/in` slip, wrong `psig`/`psia` or `deltaT`/`absT` thermal convention, broken equilibrium closure, or 3D MEP clash) forces $G = 0$, capping item score at $0.40$. Worse, blind iterative retries without deterministic verification frequently hallucinate fixes on one check while silently regressing previously passing equations.

The **Checkable PLE Agent Harness (`v6.0.0`)** compiles each task into an immutable constraint ledger, runs a zero-LLM deterministic physics/dimensional/geometry verifier (`ple_checkable.verifier`), synthesizes dependency-aware `ConflictCertificate` patches with AST sensitivity bounds and 3D AABB escape hints, and gates every proposal through a strict non-regression rollback layer.

### Honest Dataset & Isolation Boundaries (Verified Fail-Closed)
1. **Official 29-Task HF Dev Set (`google/physical-engineerings-last-exam`, commit `b3857a3fea39a695e18f845d4a88f29442e96e75`)**: **0 / 29 tasks evaluated (`HTTP 401 Unauthorized`)** on this workspace host because `HF_TOKEN` is absent (`token_source="missing"`). `scripts/eval_official_ple_dev.py --check-only` exits `2` (`FAIL_CLOSED_AUTH_REQUIRED`, `officially_graded_count: 0`, `official_mean_reward: null`) and never fabricates official 29/29 scores. Unattested local `--tasks-dir` runs report `"provenance": "LOCAL_TASKS_UNATTESTED"`, `official_source_attested: false`, and `official_dev_tasks_evaluated: 0`.
2. **Public Physical-Engineering Verification Suite (`benchmarks/public_engineering_suite.json`, `n=16` tasks)**: All live paired ablation benchmarks reported below were executed live on `gpt-4o-mini` (`temperature=0.0`, shared forked Call 1, `max_calls=4`) over this 16-task Structural/Civil/Electrical/Mechanical suite and cryptographically re-verified across every saved attempt payload (`108` attempts, `0` mismatches).
3. **Zero-Docker vs. Harbor Container Security Boundary**: For zero-Docker environments (Kaggle notebooks / CI), [`scripts/eval_official_ple_dev.py`](../scripts/eval_official_ple_dev.py) provides `LocalTaskSession`, which excludes `tests/` and `Dockerfile` at every nesting depth, rejects symlinks BEFORE `.resolve()`, validates complete Tree file inventories on download, enforces exclusive run artifact directories & SHA-256 manifests (`verified_local` strictly requires `verified_passed is True`), streams subprocess output capped at `512 KiB`, terminates process groups on cancellation/timeout, and strips secret env prefixes (`HF_`, `OPENAI_`, `GEMINI_`, `MODEL_API_KEY`, `KAGGLE_`) from child shells — while explicitly documenting that child bash processes run **unsandboxed on the host**. Production untrusted isolation and official grading run inside Docker + Harbor (`google-research/ple` `eval/run.py`) via [`submission.yaml`](../submission.yaml) and [`serve.py`](../serve.py).

---

## 2. Three-Phase Checkable Architecture

![Checkable PLE Agent Harness V6 Architecture](figures/fig1_architecture.png)

1. **Phase 1 — Read-Only Constraint & Ledger Extraction (`ple_checkable/extractor.py`, `ple_container_adapter.py`)**:
   - Inspects task instructions and workspace files strictly read-only (`list_files` confined inside `session.workdir` with explicit non-assert checks, OOXML-aware `read_file` for `.xlsx`/`.docx`/`.zip`).
   - Freezes the task predicate ledger (`p` denominator fixed cleanly), distinguishes hard vs. soft checks, isolates auxiliary model self-checks (`FORMULA_*`) outside `p`/`G`, and rejects empty constraint ledgers fail-closed.
   - AST-based inline arithmetic sanitizer (`sanitize_json_inline_arithmetic`) repairs LLM-emitted expressions inside JSON (`"x_arm": 0.55 * 10.6`) and unquoted symbols (`"x_arm": 0.55 * "B_ft"`) safely before parsing.
2. **Phase 2 & 3 — Deterministic Verifier (`ple_checkable/verifier.py`, `units.py`, `CHECKER_VERSION = 0.7.0`)**:
   - **Canonical Dimension Engine (`units.py`)**: Exact `[M, L, T, I, Theta]` tuples with case-sensitive SI prefixes (`mW`/`MW`, `mΩ`/`MΩ`), strict balanced parentheses, absolute-vs-delta temperature trapping (`degF`/`deltaC`, `temperature_mode="absolute"`), and gauge-vs-absolute pressure guards (`psig`/`psia`).
   - **Shared Resolver, Cross-Representation Consistency & Additive AST Coherence (`resolve_quantity_in_unit`, `_check_cross_representation_consistency`, `_is_pure_additive_expr`)**: Forces all operands of pure additive `expression_equality` laws (`F = X`, `F = X + 0`, `z = a + b`) to convert cleanly into common law units (`kip == ft` fails closed as `dimensional` error), flags duplicate conflicting claims, non-finite candidate values, and cross-channel contradictions via `CONSISTENCY_*`, enforces immutable givens (`rel_err <= 1e-4`), checks `static_equilibrium` with non-empty `terms`, guards `ast.Mod`/overflow/wrong-arity calls and non-finite/negative `clearance_m` without crashes, and assigns nonzero normalized residuals (`>= 1e-4`) on strict `<`/`>` equalities.
   - **3D AABB Geometry & Coupled Hints**: Computes continuous IEEE-754-safe (`< -1e-9`) AABB clearance deficits, validates single-axis escape candidates against all obstacles, peer routes (including same-system volumetric non-overlap), and corridor domain bounds (`_compute_aabb_escape_hints`), and computes symmetric finite-difference sensitivity bounds (`_solve_monotonic_bound`) cleanly across negative/zero values.
3. **Staged Container Snapshot/Rollback & Targeted `ConflictCertificate`**:
   - Missing variables yield `UNKNOWN` (never `PASS`), preventing vacuous passes.
   - [`harness_loop.py`](../ple_checkable/harness_loop.py) aligns `build_task_prompt` with `extract_task_inputs` (`conservation_laws` + `known_constants`), preserves untouched multi-unit incumbent pairs & claims-only fixes across `merge_candidate_patch`, tracks concise `rejected_notes`, restores `accepted_messages` on rollback, and permits coupled downstream discovery (`expand_coupled_variables`).
   - [`ple_container_adapter.py`](../ple_checkable/ple_container_adapter.py) checks deliverables on-disk without `-O`-strippable `assert`s, preserves backup directories on recovery failure (`_restore_workspace`), rolls back dirty workspaces cleanly on handled mid-repair exceptions, and restores `best_state.feedback` (never rejected-round feedback) after rollbacks.

---

## 3. Live `gpt-4o-mini` Paired Ablation Results (`results/ablation_live_gpt4o_mini.json`)

All three arms fork from the identical Call-1 response per task (`fork_call1_shared = true`, `temperature = 0.0`, `max_calls = 4`, `n = 16` tasks). Strictly verified by `scripts/replay_saved_ablation.py --strict` across `48` arm endpoints and `108` attempt records (`0` mismatches).

| Arm (`n = 16` tasks) | Solved (`G=1`) | Repaired | Broken | Mean Score | Mean `p` | Calls | Total Tokens | Cost (USD) | Mean Latency |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **Direct Answer (`1 call`)** | `9 / 16` (`56.3%`) | `0` | `0` | `0.6574` | `0.8935` | `16` | `33,315` | `$0.0106` | `8.33s` |
| **Blind Retry (`<=4 calls`)** | `10 / 16` (`62.5%`) | `2` | `1` | `0.7204` | `0.8635` | `64` | `302,806` | `$0.0890` | `59.33s` |
| **Checkable Harness V6 (`<=4 calls`)** | **`15 / 16` (`93.8%`)** | **`6`** | **`0`** | **`0.9251`** | **`0.9844`** | **`28`** | **`76,951`** | **`$0.0215`** | **`14.54s`** |

- **Composite Lift**: **`+0.2677`** over Direct Answer (`0.6574 -> 0.9251`), **`+0.2047`** over Blind Retry (`0.7204 -> 0.9251`), and **`+31.3 pp`** solve rate vs Blind Retry (`93.8%` vs `62.5%`).
- **Discipline Performance**: **15 / 16 (`93.8%`)** solved across Structural (`4/4` solved, `0.875` vs Blind `0.604` / Direct `0.509`), Civil (`4/4` solved, `1.000` vs Blind `0.452` / Direct `0.458`), Electrical (`4/4` solved, `1.000`), and Mechanical (`3/4` solved, `0.825` vs Blind `0.825` / Direct `0.662` [exact `0.6625` displayed 3-dp]).
- **Cost & Regression Safety**: **`-75.8%` USD cost** (`$0.0215` vs `$0.0890`, **4.1× cheaper**) and **`-74.6%` tokens** vs Blind Retry, while eliminating **100%** of retry regressions (`0` broken vs `1` broken under Blind Retry).

![Score vs Cost Frontier](figures/fig2_score_vs_cost.png)
![Paired Ablation Breakdown](figures/fig3_failure_ablation.png)

### Complete 16-Task Paired Comparison Table

| Task ID | Domain | Direct (`G`, calls) | Blind (`G`, calls) | Checkable V6 (`G`, calls) | Outcome Note |
|---|---|---:|---:|---:|---|
| `struct-wind-diaphragm-shear` | Structural | `0.4000` (`G=1`, `1`) | `0.2667` (`G=0`, `4`) | **`0.5017`** (`G=1`, `2`) | Blind Regressed (`brk=True`); Harness kept `G=1` & lifted `O'` |
| `struct-seismic-cantilever-beam` | Structural | `0.3500` (`G=0`, `1`) | `0.1500` (`G=0`, `4`) | **`1.0000`** (`G=1`, `2`) | Repaired coupled `I_x` deflection closure |
| `struct-column-baseplate-bearing` | Structural | `0.2857` (`G=0`, `1`) | `1.0000` (`G=1`, `4`) | **`1.0000`** (`G=1`, `2`) | Repaired in 2 calls vs 4 |
| `struct-equipment-vibration-frame` | Structural | `1.0000` (`G=1`, `1`) | `1.0000` (`G=1`, `4`) | **`1.0000`** (`G=1`, `1`) | Early-stop verified 1-shot |
| `civil-footing-consolidation-settlement` | Civil | `0.2667` (`G=0`, `1`) | `0.2667` (`G=0`, `4`) | **`1.0000`** (`G=1`, `2`) | Repaired footing bearing & `O'` in 2 calls |
| `civil-excavation-shoring-stability` | Civil | `0.2800` (`G=0`, `1`) | `0.2000` (`G=0`, `4`) | **`1.0000`** (`G=1`, `3`) | Repaired shoring embedment equilibrium |
| `civil-stormwater-spillway-weir` | Civil | `0.2857` (`G=0`, `1`) | `0.3429` (`G=0`, `4`) | **`1.0000`** (`G=1`, `3`) | Repaired weir head/tailwater closure |
| `civil-earthwork-cut-fill-haul` | Civil | `1.0000` (`G=1`, `1`) | `1.0000` (`G=1`, `4`) | **`1.0000`** (`G=1`, `1`) | Early-stop verified 1-shot |
| `elec-3ph-feeder-voltage-drop` | Electrical | `1.0000` (`G=1`, `1`) | `1.0000` (`G=1`, `4`) | **`1.0000`** (`G=1`, `1`) | Early-stop verified 1-shot |
| `elec-duct-bank-ampacity-derating` | Electrical | `1.0000` (`G=1`, `1`) | `1.0000` (`G=1`, `4`) | **`1.0000`** (`G=1`, `1`) | Early-stop verified 1-shot |
| `elec-solar-backfeed-short-circuit` | Electrical | `1.0000` (`G=1`, `1`) | `1.0000` (`G=1`, `4`) | **`1.0000`** (`G=1`, `1`) | Early-stop verified 1-shot |
| `elec-ups-battery-dc-bus` | Electrical | `1.0000` (`G=1`, `1`) | `1.0000` (`G=1`, `4`) | **`1.0000`** (`G=1`, `1`) | Early-stop verified 1-shot |
| `mech-data-hall-chiller-hydronic` | Mechanical | `0.3500` (`G=0`, `1`) | `1.0000` (`G=1`, `4`) | **`1.0000`** (`G=1`, `2`) | Repaired hydronic cooling balance in 2 calls |
| `mech-ahu-airflow-psychrometric` | Mechanical | `1.0000` (`G=1`, `1`) | `1.0000` (`G=1`, `4`) | **`1.0000`** (`G=1`, `1`) | Early-stop verified 1-shot |
| `mech-mep-routing-no-clash` | Mechanical | `0.3000` (`G=0`, `1`) | `0.3000` (`G=0`, `4`) | `0.3000` (`G=0`, `4`) | Unresolved `geometric_clash` on live run (rolled back bad drafts) |
| `mech-pressure-vessel-relief` | Mechanical | `1.0000` (`G=1`, `1`) | `1.0000` (`G=1`, `4`) | **`1.0000`** (`G=1`, `1`) | Early-stop verified 1-shot |

### Deterministic Fault-Injection & Rollback Isolation (`results/ablation_fault_injection.json`)
- `Direct Answer`: `4/16` (`0.4612`, `16` calls, `18,240` tokens)
- `Blind Retry`: `4/16` (`0.4386`, `4` repaired, **`4` broken**, `64` calls, `90,240` tokens)
- `Checkable No Rollback` (budget-2 isolation): accepted **`4` corrupted patches** causing **`3` hard-pass count drops**.
- `Checkable Harness`: **`16/16` (`0.9919`)**, `12` repaired, **`0` broken**, `32` calls, `40,080` tokens, **`0` corrupted patches accepted**, **`0` hard-pass drops**.

---

## 4. Official 29-Task PLE Dev Execution Readiness (`v6.0.0`)

[`benchmarks/official_ple_dev_reference.json`](../benchmarks/official_ple_dev_reference.json) catalogs the 29 official `google/physical-engineerings-last-exam` public dev tasks (`4` zero-reward `0.0` tasks, `23` partial-score `0 < r < 1.0` tasks, `2` full-score `1.0` tasks under `google-cloud/claude-opus-5-5`, stored six-decimal `mean_reward = 0.491242`).
- **Zero-Docker CLI Execution** (once `HF_TOKEN` is configured after accepting dataset terms on Hugging Face):
  ```bash
  HF_TOKEN="<hf_token>" GEMINI_API_KEY="<key>" \
    .venv/bin/python scripts/eval_official_ple_dev.py --out results/official_ple_dev_eval.json
  ```
- **Kaggle Stage 1 Notebook**: [`notebooks/ple_stage1_kaggle_eval.ipynb`](../notebooks/ple_stage1_kaggle_eval.ipynb) pins detached tag `v6.0.0` strictly, loads Kaggle Secrets cleanly, halts fail-closed on missing prerequisites, runs official tasks via `LocalTaskSession`, and exports deliverables + SHA-256 checksums.
- **Official Harbor Container Grading**:
  ```bash
  uv run python eval/run.py ../ple-agent-harness
  ```
  using [`submission.yaml`](../submission.yaml) (`model_api: google-cloud/gemini-4-neon`) and [`serve.py`](../serve.py).
