# Checkable PLE Harness

Open-source **Checkable Agent Harness** (`v5.0.0`, Checker `v0.6.0`) for **Google — Agent Harness on Physical-Engineering's Last Exam (PLE)** (Kaggle Featured Hackathon, Google Cloud AI Research × Mercor).

Implements task-agnostic constraint extraction, immutable task-given pinning, case-sensitive `[M, L, T, I, Theta]` dimensional algebra, coupled conservation & continuous 3D AABB clash verification, and context-restored transactional `ConflictCertificate` repair—fully compatible with the official PLE WebSocket serve protocol v1 (`submission.yaml`, `serve.py`, `taskbridge.py`).

## Workbench Showcase

![Ablation Overview](docs/screenshots/workbench_ablation_overview.png)
![Trajectory Replay](docs/screenshots/workbench_trajectory_replay.png)
![Physics Verifier Lab](docs/screenshots/workbench_verifier_lab.png)
![Dataset & Stage 1 Status](docs/screenshots/workbench_dataset_stage1.png)

## How It Works (Architecture)

1. **Assumption & Quantity Extraction (`ple_checkable/extractor.py`)**: Builds a frozen `ConstraintPredicate` ledger from prompt requirements and extracts structured `QuantityClaim` + `design_variables` + `routing_boxes` payloads from model outputs (including safe AST sanitization of inline JSON arithmetic and parenthesized expressions).
2. **Trust-Boundary Deterministic Verifier (`ple_checkable/units.py`, `ple_checkable/verifier.py`)**:
   - Pins immutable task `given` parameters against candidate tampering (`IMMUTABLE_GIVEN_*` hard gates) and keeps auxiliary `FORMULA_*` self-checks outside the scored constraint fraction $p$ (guaranteeing score invariance to commentary).
   - Enforces case-sensitive SI prefixes (`mW` vs `MW`, `MPa` vs `mPa`), strict unit syntax, `degF` vs `deltaC` thermal-mode checks, `psig`/`psia` pressure datums, and earthwork `BCY`/`CCY`/`LCY` material states.
   - Expands coupled conservation dependency graphs via AST symbol analysis (`expand_coupled_variables`) and evaluates continuous 3D AABB clearance deficits (`len(clashes) + sum_deficit / max(clearance, 0.1)`).
3. **Context-Restored Transactional Repair (`ple_checkable/harness_loop.py`, `ple_checkable/ple_container_adapter.py`)**:
   - Stops early on first-pass compliance (`all_hard_passed`) and generates dependency-aware `ConflictCertificate`s without freezing coupled design steps.
   - Restores accepted conversation context on rollback, rejects unrelated regressions, and inside PLE containers enforces read-only Phase 1/3 tools (`list_files`, `read_file`), `shlex.quote` + JSON/ZIP format probes, fail-closed checker verdicts, and `tar` workspace snapshot/rollback.

## Verified Paired Ablation Results (`V5`)

**Evaluation Scope:** **Official PLE Dev Tasks Evaluated: `0 / 29`** (`HTTP 401` gated without `HF_TOKEN` & Docker). **Local Public Suite Evaluated: `16 / 16`** (`PUBLIC_ENGINEERING_VERIFICATION_SUITE`, 4 tasks each in Structural, Civil, Electrical, Mechanical).

### Live Model Forked Call-1 Paired Ablation (`gpt-4o-mini`, `temperature=0.0`, Budget = 4 Calls)

| Arm | Solved (`G=1`) | Repaired | Broken | Mean $p$ | Mean $O'$ | Composite Score ($s$) | Calls | Tokens | Cost (USD) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Direct Answer (1-shot) | 8 / 16 (50.0%) | 0 | 0 | 0.8577 | 0.5000 | 0.6431 | 16 | 29,105 | $0.0101 |
| Blind Retry (`<= 4` calls) | 10 / 16 (62.5%) | 4 | **2** | 0.8290 | 0.6247 | 0.7064 | 64 | 287,808 | $0.0875 |
| **Checkable Harness V5 (`<= 4` calls)** | **14 / 16 (87.5%)** | **6** | **0** | **0.9766** | **0.8750** | **0.9156** | **32** | **84,908** | **$0.0244** |

### Deterministic Fault-Injection Ablation (`DETERMINISTIC_FAULT_INJECTION_ABLATION`)

| Arm | Solved | Repaired | Broken | Timeout | Mean Score ($s$) | Calls | Tokens | Cost (USD) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Direct Answer (1 call) | 5 / 16 (31.2%) | 0 | 0 | 0 | 0.4987 | 16 | 18,240 | $0.0052 |
| Blind Retry (`<= 4` calls) | 4 / 16 (25.0%) | 3 | 4 | 0 | 0.4386 | 64 | 90,240 | $0.0233 |
| **Checkable Harness V5 (`<= 4` calls)** | **16 / 16 (100.0%)** | **11** | **0** | 0 | **0.9919** | **30** | **37,260** | **$0.0102** |

## Quick Start & Offline Reproduction

```bash
# 1. Run deterministic tests (40 tests) & anti-hardcoding/provenance guard
.venv/bin/pytest -v
.venv/bin/python scripts/verify_truth.py

# 2. Enforce strict recalculation of all 112 attempts, component isolation & SVG figures (no API key required)
.venv/bin/python scripts/replay_saved_ablation.py

# 3. Run live OpenAI paired ablation
.venv/bin/python scripts/run_ablation.py --mode live --model gpt-4o-mini --max-calls 4 --env-file .env --out results/ablation_live_gpt4o_mini.json

# 4. Launch the Diagnostic & Ablation Workbench
npm --prefix workbench run build
.venv/bin/python scripts/workbench_server.py --host 127.0.0.1 --port 8789

# 5. Official PLE dev-set evaluation (after accepting HF terms + installing Docker/Harbor)
export HF_TOKEN=<your-hf-token>
uv run python -m kit validate ../ple-agent-harness
uv run python eval/run.py ../ple-agent-harness
```

## Repository Layout

- `submission.yaml`, `serve.py`, `taskbridge.py`, `requirements.txt` — Official PLE competition container entry (`google-cloud/gemini-4-neon`).
- `ple_checkable/` — Core verification-and-repair harness, unit algebra, container adapter, dataset connector, paired ablation engine, and chart generator.
- `benchmarks/` — 16-task Public Physical-Engineering Verification Suite and official 29-task PLE template manifest baseline (`mean_reward=0.4912`).
- `workbench/` & `scripts/workbench_server.py` — Interactive Diagnostic & Ablation Workbench (`DESIGN_SPEC.md`).
- `docs/STAGE1_WRITEUP.md`, `docs/CROSS_MODEL_REVIEW.md`, `docs/MEDIA_STUDIO_SPEC.md` — Stage 1 Writeup, `GPT-6.2 Astra × Gemini 4 Neon` adversarial reviews, and demo production spec.
- `tests/` — 40 deterministic `pytest` unit, trust-boundary, container-staging-rollback, strict-replay, and WebSocket protocol v1 tests.

## Attribution & License

Licensed under [Apache 2.0](LICENSE). Built for the Google Cloud AI Research × Mercor Physical-Engineering's Last Exam Hackathon; `taskbridge.py` is derived from the official Apache-2.0 `google-research/ple` competition kit.
