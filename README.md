# Checkable PLE Agent Harness (`v6.0.0`)

**Checkable Engineering Verification, Coupled Sensitivity Guidance & Staged Rollback for Physical-Engineering Reasoning**

[![Demo Video](demo_assets/ple_agent_harness_thumbnail.png)](https://youtu.be/tJ2by_zWlbk)

**YouTube Demo Walkthrough (`v6.0.0`):** https://youtu.be/tJ2by_zWlbk ([Local MP4](demo_assets/ple_agent_harness_demo.mp4))

## Honest Scope & Official Dataset Boundary (Verified Fail-Closed)
- **Official PLE 29-Task Dev Set (`google/physical-engineerings-last-exam`, pinned commit `b3857a3fea39a695e18f845d4a88f29442e96e75`)**: **0 / 29 tasks evaluated (`HTTP 401 Unauthorized`)** on this host because the Hugging Face gated dataset requires user agreement + `HF_TOKEN` (`token_source="missing"`). Running `scripts/eval_official_ple_dev.py --check-only` fails closed with exit code `2` (`FAIL_CLOSED_AUTH_REQUIRED`, `official_mean_reward: null`) and never fabricates official scores. Unattested local `--tasks-dir` runs emit `"provenance": "LOCAL_TASKS_UNATTESTED"` and `official_dev_tasks_evaluated: 0`.
- **Public Physical-Engineering Verification Suite (`benchmarks/public_engineering_suite.json`, `n=16` tasks across Structural, Civil, Electrical, and Mechanical)**: All live paired ablation metrics below (`0.9251` composite score, `15/16` solved, `0` regressions) were measured live on this local 16-task suite using `gpt-4o-mini` (`temperature=0.0`, shared forked Call 1).
- **Execution Isolation Boundary**: For zero-Docker environments (e.g. Kaggle/CI), [`scripts/eval_official_ple_dev.py`](scripts/eval_official_ple_dev.py) provides `LocalTaskSession`, which isolates `tests/` and `Dockerfile` at every depth, rejects symlinks BEFORE `.resolve()`, enforces contained artifact exports with SHA-256 manifests, streams stdout/stderr capped at `512 KiB`, terminates process groups on cancellation/timeout, and strips credential prefixes (`HF_`, `OPENAI_`, `GEMINI_`, `MODEL_API_KEY`, `KAGGLE_`, etc.) from child bash shells, **but runs unsandboxed on the host** (not OS-containerized). Full untrusted task isolation and official grading use Docker + Harbor via [`serve.py`](serve.py) and [`submission.yaml`](submission.yaml).

---

## Key Empirical Results (Live `gpt-4o-mini` Forked Call-1 Paired Ablation)
`Checker v0.7.0` · `max_calls = 4` · `source_digest_16 = 351da0fced72e79c` · `suite_sha256_16 = 9e085390c1be062e` · Strictly re-verified across all `108` attempt records (`0` mismatches):

| Arm (`n = 16` local tasks) | Solved (`G=1`) | Repaired | Broken (Regressed) | Mean PLE Score | Calls | Total Tokens | Suite Cost (USD) |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Direct Answer (`1 call`)** | `9 / 16` (`56.3%`) | `0` | `0` | `0.6574` | `16` | `33,315` | `$0.0106` |
| **Blind Retry (`<=4 calls`)** | `10 / 16` (`62.5%`) | `2` | `1` | `0.7204` | `64` | `302,806` | `$0.0890` |
| **Checkable Harness V6 (`<=4 calls`)** | **`15 / 16` (`93.8%`)** | **`6`** | **`0`** | **`0.9251`** | **`28`** | **`76,951`** | **`$0.0215`** |

- **Score Lift**: `+0.2677` over Direct Answer (`0.6574 -> 0.9251`), `+0.2047` over Blind Retry (`0.7204 -> 0.9251`), and `+31.3 pp` higher solve rate than Blind Retry (`93.8%` vs `62.5%`).
- **Zero Regressions vs. Blind-Retry Thrashing**: `0` broken tasks (`Blind Retry` broke `struct-wind-diaphragm-shear`), while `Checkable Harness` solved **15/16 (93.8%)** (`4/4` Structural, `4/4` Civil, `4/4` Electrical, `3/4` Mechanical; `mech-mep-routing-no-clash` remained `0.3000` on the live `gpt-4o-mini` run).
- **Efficiency**: **`-75.8%` USD cost** (`$0.0215` vs `$0.0890`, **4.1× cheaper**) and **`-74.6%` tokens** (`76,951` vs `302,806`) compared to Blind Retry.
- **Official Dev Baseline Context**: Across the 29 official dev tasks in [`benchmarks/official_ple_dev_reference.json`](benchmarks/official_ple_dev_reference.json), `google-cloud/claude-opus-5-5` achieves `mean_reward = 0.491242` (`4` zero-reward tasks, `23` partial `0 < r < 1.0`, `2` full-score `1.0` tasks).
- **Deterministic Fault Injection (`results/ablation_fault_injection.json`)**: Direct `4/16` (`0.4612`), Blind Retry `4/16` (`0.4386`, `4` broken), Checkable Harness `16/16` (`0.9919`, `12` repaired, `0` broken); budget-2 rollback isolation blocked `4/4` corrupted patches (`checkable_no_rollback` accepted `4` corrupted patches / `3` hard-pass drops vs `0`/`0` in `Checkable Harness`).

![Architecture](docs/figures/fig1_architecture.png)
![Score vs Cost Frontier](docs/figures/fig2_score_vs_cost.png)
![Paired Ablation Breakdown](docs/figures/fig3_failure_ablation.png)

---

## Architecture Highlights (`v6.0.0`)
1. **Zero-Docker Official HF Dev Runner & Kaggle Notebook**:
   - [`ple_checkable/dataset_connector.py`](ple_checkable/dataset_connector.py): Discovers tokens (`HF_TOKEN` env -> `../.secrets/hf.env` -> `~/.cache/huggingface/token`), probes pinned revision `b3857a3fea39a695e18f845d4a88f29442e96e75`, strips bearer credentials on cross-host HTTP redirects (`_SafeHFRedirectHandler`), validates HTTPS Hugging Face origins on paginated links, atomically swaps symlink-checked Hub staging downloads, and resolves `google-cloud/gemini-4-neon` (or `MODEL_PROXY_URL` / `GEMINI_API_KEY` / `OPENAI_API_KEY`).
   - [`scripts/eval_official_ple_dev.py`](scripts/eval_official_ple_dev.py): Validates task IDs strictly against the 29-task official manifest (rejecting unknown IDs), handles `task.toml`/symlinks safely per task, enforces symlink-checked contained deliverable exports & complete manifest deliverable matching before classifying `verified_local`, distinguishes `"OFFICIAL_PLE_DEV_EVAL"` vs `"LOCAL_TASKS_UNATTESTED"`, and separates `requested`, `downloaded`, `attempted`, `internally_verified`, and `officially_graded=0`.
   - [`notebooks/ple_stage1_kaggle_eval.ipynb`](notebooks/ple_stage1_kaggle_eval.ipynb): Ready-to-run Kaggle Stage 1 notebook strictly pinned to detached `v6.0.0` with optional SHA verification (`PLE_EXPECTED_SHA`), halts fail-closed if `--check-only` fails, and runs end-to-end dev tasks cleanly.
2. **Physics, Dimensional & 3D Geometry Trust Boundary (`ple_checkable/units.py`, `ple_checkable/verifier.py`, `CHECKER_VERSION = 0.7.0`)**:
   - Unified `[M, L, T, I, Theta]` unit engine distinguishing `degC`/`degF` vs `deltaC`/`deltaF`, `psig` vs `psia`, and case-sensitive SI prefixes (`mW` vs `MW`, `mΩ` vs `MΩ`).
   - Enforces syntax-invariant common-unit conversions across additive `expression_equality` laws (`F = X` and `F = X + 0`, rejecting `kip == ft`), flags duplicate conflicting claims, non-finite candidate values, and cross-channel contradictions (`CONSISTENCY_*`), preserves untouched multi-unit incumbent pairs across `merge_candidate_patch`, aligns `build_task_prompt` with `extract_task_inputs` (`conservation_laws` + `known_constants`), and validates finite non-negative `clearance_m` and same-system volumetric non-overlap in 3D AABB escape hints.
3. **Staged Container Snapshot/Rollback & Strict Replay (`ple_checkable/ple_container_adapter.py`, `scripts/replay_saved_ablation.py`)**:
   - Replaces Python `assert` with explicit `RuntimeError` guards inside embedded container scripts so `-O` never skips checks; confines read-only `list_files`; rejects symlinks and empty JSON deliverables; preserves backup dirs if recovery fails; recovers cleanly on handled mid-repair loop exceptions; and restores committed `best_state.feedback` after rollback.
4. **Mobbin-Calibrated Diagnostic Workbench (`workbench/`)**:
   - Interactive `Ablation Overview`, `Trajectory Replay` (arm-synchronized interactive `Attempt-by-Attempt Residual Convergence` SVG, empty-state handling, unavailable parent/child diff notices, adaptive precision formatting), `Physics Verifier Lab` (request sequence guard & stale-result detection banner), and `Dataset & Stage 1` (inline host-sandbox warning, manifest empty states, `aria-pressed` / `aria-current` semantics).

---

## Reproducing Tests, Replay & Workbench

```bash
# 1. Unit & protocol test suite (59 tests) + truth boundary scan
.venv/bin/pytest -v
.venv/bin/python scripts/verify_truth.py

# 2. Strict cryptographic verification over all 108 saved attempts & source digests
.venv/bin/python scripts/replay_saved_ablation.py --strict

# 3. Fail-closed official HF dataset check (exits 2 cleanly if HF_TOKEN missing)
.venv/bin/python scripts/eval_official_ple_dev.py --check-only

# 4. Zero-Docker live run on the 29 official PLE Dev tasks (after accepting HF dataset terms)
HF_TOKEN="<your_hf_token>" GEMINI_API_KEY="<your_key>" \
  .venv/bin/python scripts/eval_official_ple_dev.py --out results/official_ple_dev_eval.json

# 5. Launch local Diagnostic Workbench UI
npm --prefix workbench run build
.venv/bin/python scripts/workbench_server.py --host 127.0.0.1 --port 8791
```

## Documentation & Audit Trail
- [`docs/STAGE1_WRITEUP.md`](docs/STAGE1_WRITEUP.md) — Stage 1 technical report, full 16-task breakdown, and Kaggle/Harbor submission protocol.
- [`docs/CROSS_MODEL_REVIEW.md`](docs/CROSS_MODEL_REVIEW.md) — GPT-6.2 Astra × Gemini multi-round adversarial review scores, `resp_...` audit IDs, and remediations.
- [`DESIGN_SPEC.md`](DESIGN_SPEC.md) — Mobbin benchmarking matrix, typography/contrast system, and responsive `0px`-overflow verification gates.
- [`CHANGELOG.md`](CHANGELOG.md) — Release history from `v1.0.0` to `v6.0.0`.
