# Checkable PLE Harness

Open-source **Checkable Agent Harness** for **Google — Agent Harness on Physical-Engineering's Last Exam (PLE)** (Kaggle Featured Hackathon, Google Cloud AI Research × Mercor).

Implements deterministic assumption & physical-quantity extraction, `[M, L, T, I, Theta]` dimensional algebra, conservation & 3D AABB clash verification, and transactional `ConflictCertificate` repair with strict non-regression admission—fully compatible with the official PLE WebSocket serve protocol v1 (`submission.yaml`, `serve.py`, `taskbridge.py`).

## Workbench Showcase

![Ablation Overview](docs/screenshots/workbench_ablation_overview.png)
![Trajectory Replay](docs/screenshots/workbench_trajectory_replay.png)
![Physics Verifier Lab](docs/screenshots/workbench_verifier_lab.png)
![Dataset & Stage 1 Status](docs/screenshots/workbench_dataset_stage1.png)

## How It Works (Architecture)

1. **Assumption & Quantity Extraction (`ple_checkable/extractor.py`)**: Builds a task-agnostic `ConstraintPredicate` ledger from prompt requirements and extracts structured `QuantityClaim` + `design_variables` + `routing_boxes` payloads from model outputs (including safe sanitization of LLM inline JSON arithmetic).
2. **Deterministic Physics, Dimensional & Clash Verifier (`ple_checkable/units.py`, `ple_checkable/verifier.py`)**:
   - Checks `[M, L, T, I, Theta]` unit compatibility across US Customary & SI engineering units (`kip*in`, `plf`, `ksf`, `BTU/h`, `GPM`, `CFM`, `ohm/kft`, `deltaF`/`degF`, `psig`/`psia`).
   - Recomputes algebraic formula consistency and physical conservation/equilibrium residuals via a whitelisted AST evaluator (zero `eval()`).
   - Evaluates 3D AABB obstacle & inter-system clearance (`no_clash`).
   - Marks missing variables `UNKNOWN`—never silently passing.
3. **Transactional Bounded Repair Loop (`ple_checkable/harness_loop.py`)**:
   - Stops early on first-pass compliance (`all_hard_passed`).
   - Generates a minimal `ConflictCertificate` naming exact broken predicates, signed margins, and preserved steps.
   - Enforces completeness/closure-aware non-regression rollback so repairs never break verified constraints.

## Verified Paired Ablation Results

Evaluated on the **16-Task Public Physical-Engineering Verification Suite** (`PUBLIC_ENGINEERING_VERIFICATION_SUITE`, 4 tasks each in Structural, Civil, Electrical, Mechanical) under identical model & `max_calls=4` budget parity:

### Live Model Paired Ablation (`gpt-4o-mini`, Budget = 4 Calls)

| Arm | Solved | Repaired | Broken | Timeout | Mean Score (`s`) | Calls | Tokens | Cost (USD) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Direct Answer (1 call) | 9 / 16 (56.3%) | 0 | 0 | 0 | 0.6279 | 16 | 28,389 | $0.0101 |
| Blind Retry (`<=4` calls) | 8 / 16 (50.0%) | 2 | 3 | 0 | 0.6269 | 64 | 282,249 | $0.0862 |
| **Checkable Harness V3 (`<=4` calls)** | **14 / 16 (87.5%)** | **6** | **0** | 0 | **0.8545** | **31** | **77,942** | **$0.0225** |

### Deterministic Fault-Injection Ablation (`DETERMINISTIC_FAULT_INJECTION_ABLATION`)

| Arm | Solved | Repaired | Broken | Timeout | Mean Score (`s`) | Calls | Tokens | Cost (USD) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Direct Answer (1 call) | 5 / 16 (31.2%) | 0 | 0 | 0 | 0.4987 | 16 | 18,240 | $0.0052 |
| Blind Retry (`<=4` calls) | 4 / 16 (25.0%) | 3 | 4 | 0 | 0.4386 | 64 | 90,240 | $0.0233 |
| **Checkable Harness V3 (`<=4` calls)** | **16 / 16 (100.0%)** | **11** | **0** | 0 | **0.9919** | **30** | **37,260** | **$0.0102** |

## Official PLE Competition Usage & Dataset Access

- **Dataset Status**: The official 29-task PLE dev set (`google/physical-engineerings-last-exam`) is gated (`HTTP 401` without `HF_TOKEN`) and requires Docker + Harbor (`harbor==0.20.0`).
- **Official Submission Target**: `submission.yaml` declares `model_api: google-cloud/gemini-4-neon` (verified with `python -m kit validate` from `google-research/ple`).

### Quick Start

```bash
# 1. Run deterministic tests, linter, and truthfulness/anti-hardcoding guard
.venv/bin/pytest -v
.venv/bin/python scripts/verify_truth.py

# 2. Run offline fault-injection paired ablation or live OpenAI paired ablation
.venv/bin/python scripts/run_ablation.py --mode fault_injection --out results/ablation_fault_injection.json
.venv/bin/python scripts/run_ablation.py --mode live --model gpt-4o-mini --max-calls 4 --env-file .env --out results/ablation_live_gpt4o_mini.json

# 3. Launch the local Diagnostic & Ablation Workbench
npm --prefix workbench run build
.venv/bin/python scripts/workbench_server.py --host 127.0.0.1 --port 8787

# 4. Run official PLE dev-set evaluation (after accepting HF terms + installing Docker/Harbor)
export HF_TOKEN=<your-hf-token>
uv run python -m kit check ../ple-agent-harness
uv run python eval/run.py ../ple-agent-harness
# Optional Kaggle download helper:
# kaggle competitions download -c physical-engineerings-last-exam
```

## Repository Layout

- `submission.yaml`, `serve.py`, `taskbridge.py`, `requirements.txt` — Official PLE competition container entry (`google-cloud/gemini-4-neon`).
- `ple_checkable/` — Core verification-and-repair harness, dimensional unit algebra, dataset connector, paired ablation engine, and chart generator.
- `benchmarks/` — 16-task Public Physical-Engineering Verification Suite and official 29-task PLE template manifest baseline (`mean_reward=0.4912`).
- `workbench/` & `scripts/workbench_server.py` — Interactive Diagnostic & Ablation Workbench (`DESIGN_SPEC.md`).
- `docs/STAGE1_WRITEUP.md` & `docs/figures/` — Complete Kaggle Stage 1 Writeup and required figures.
- `tests/` — 24 deterministic `pytest` unit and protocol tests.

## Attribution & License

Licensed under [Apache 2.0](LICENSE). Built for the Google Cloud AI Research × Mercor Physical-Engineering's Last Exam Hackathon; `taskbridge.py` is derived from the official Apache-2.0 `google-research/ple` competition kit.
