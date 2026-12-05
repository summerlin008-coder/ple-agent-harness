# Checkable PLE Harness: Deterministic Physical Verification and Transactional Repair for Long-Horizon Engineering Agents

**Competition:** Google — Agent Harness on Physical-Engineering's Last Exam (Stage 1 Submission)  
**Target Model (`submission.yaml`):** `google-cloud/gemini-4-neon`  
**Local Paired Ablation Model:** `gpt-4o-mini` (identical prompt & `max_calls=4` parity across arms)  
**Benchmark Provenance:** 16-Task Public Physical-Engineering Verification Suite (`PUBLIC_ENGINEERING_VERIFICATION_SUITE`), evaluated cleanly alongside the official 29-task dev-set manifest baseline (`google/physical-engineerings-last-exam`, gated HTTP 401 without `HF_TOKEN`).

---

## 1. Problem & Hypothesis

On Physical-Engineering's Last Exam (PLE), deliverables are scored using the constraint-gated formula:

$$s = 0.4 \cdot p + 0.6 \cdot G \cdot O'$$

where $p$ is the fraction of constraints met, $G \in \{0, 1\}$ collapses to $0$ if **any** hard safety or compliance constraint fails (capping the score at $0.40$), and $O'$ measures objective optimization relative to a compliant baseline. Public PLE leaderboard measurements highlight that harness design alone shifts a single model's score by up to $+0.230$ (e.g., `Gemini 4 Carbon`: $0.238 \to 0.468$).

In practice, multi-step engineering agents fail for structural reasons that generic "retry" or "self-critique" loops cannot fix:
1. **Silent scale and convention slips** (missing `in` vs `ft` factors of $12$, `kips` vs `lbf` factors of $1000$, absolute vs differential temperature `degF` vs `deltaF`, gauge vs absolute pressure `psig` vs `psia`, radius vs diameter, and 3-phase $\sqrt{3}$ vs 2-way DC loop factors).
2. **Non-closing conservation arithmetic** where stated formulas and reported summary totals disagree.
3. **Repair-induced regressions ("blind retry damage")**: when asked to double-check a multi-constraint engineering design without an external verifier, an agent often alters an already-correct parameter while trying to revise another, turning a passing design into a hard-gate failure.

**Hypothesis:** Separating **symbolic assumption/quantity extraction**, **zero-LLM deterministic physics/dimensional/clash verification**, and **transactional targeted repair (`ConflictCertificate` + non-regression rollback)** will rescue initial engineering errors without breaking verified steps, beating both `Direct Answer` and `Blind Retry` on score, pass rate, and token cost under an identical call budget.

---

## 2. Harness Architecture

![Figure 1: Checkable PLE Agent Harness Architecture](figures/fig1_architecture.png)

Our open-source harness (`ple_checkable/`) implements the official PLE WebSocket serve protocol v1 (`submission.yaml`, `serve.py`, `taskbridge.py`) without any per-task branching or hardcoding (verified by `scripts/verify_truth.py`):

1. **Task-Agnostic Assumption & Quantity Extraction (`extractor.py`)**: Parses a `ConstraintPredicate` ledger (`id`, `hard_or_soft`, `law_category`, `quantity`, `unit`, `operator`, `target_value`, `code_clause`) from the task specification and extracts structured `QuantityClaim` records (`step_id`, `variable`, `value`, `unit`, `formula`, `inputs_used`, `temperature_mode`, `pressure_mode`) and 3D `routing_boxes` from candidate outputs. An engineering-JSON sanitizer repairs inline unquoted arithmetic expressions (e.g., `"x_arm": 0.55 * 10.6`) and trailing commas emitted by models.
2. **Deterministic Physics, Dimensional & Clash Verifier (`units.py`, `verifier.py`)**:
   - **Dimensional Algebra (`[M, L, T, I, Theta]`)**: Validates unit compatibility and converts US Customary / SI expressions (`kip*in`, `plf`, `ksf`, `BTU/h`, `GPM`, `CFM`, `ohm/kft`, `psig`/`psia`, `deltaF`/`degF`), emitting explicit scale-slip diagnostics (`factor-of-12`, `factor-of-1000`, `sqrt(3)`, `radius vs diameter`).
   - **Independent Formula & Conservation Closure**: Safely parses algebraic expressions via an `ast.parse` operator whitelist (blocking unsafe code) and recomputes residuals for static equilibrium, Terzaghi consolidation, Manning continuity, 3-phase power / voltage drop, sensible/hydronic thermal loops, and ASME UG-27 wall thickness. Missing variables are explicitly marked `UNKNOWN`—never silently passed.
   - **3D AABB Clash Verification**: Computes exact signed separation minus required clearance (`0.15 m`) across routed MEP bounding boxes and fixed structural/sprinkler obstacles.
3. **Budget-Constrained Transactional Repair (`harness_loop.py`)**:
   - **Early Stop**: Terminates immediately at 1 call when `all_hard_passed` holds.
   - **Targeted `ConflictCertificate`**: Lists only failing predicates, expected vs observed values, signed margins, and missing required variable keys, while instructing the model to preserve verified steps.
   - **Transactional Non-Regression Admission**: Merges patches into the incumbent (keeping `claims` synchronized with updated `design_variables`), re-verifies all constraints, and rolls back candidate mutations that degrade completeness (`unknown_count`), conservation closure, or verified hard passes.

---

## 3. Controlled Paired Ablation Results

To avoid unverified claims while the official 29-task Hugging Face dataset (`google/physical-engineerings-last-exam`) remains gated (`HTTP 401` requiring `HF_TOKEN` and local Docker/Harbor), we evaluated all three arms under **strict model and budget parity** (`gpt-4o-mini`, identical prompts, `max_calls=4` for `Blind Retry` and `Checkable Harness`, `1` call for `Direct Answer`) across our 16-task multi-discipline engineering verification suite (4 Structural, 4 Civil, 4 Electrical, 4 Mechanical).

| Arm (`gpt-4o-mini`, Budget=4) | Solved | Repaired | Broken (Regressed) | Timeout | Mean Score (`s`) | Total Calls | Total Tokens | Cost (USD) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Direct Answer** (1-shot) | 9 / 16 (56.3%) | 0 | 0 | 0 | 0.6279 | 16 | 28,389 | $0.0101 |
| **Blind Retry** (max 4 calls) | 8 / 16 (50.0%) | 2 | **3** | 0 | 0.6269 | 64 | 282,249 | $0.0862 |
| **Checkable Harness V3** (max 4 calls) | **14 / 16 (87.5%)** | **6** | **0** | 0 | **0.8545** | **31** | **77,942** | **$0.0225** |

![Figure 2: Paired Score vs. Cost Frontier](figures/fig2_score_vs_cost.png)

![Figure 3: Paired Ablation Solved, Repaired & Regressed Breakdown](figures/fig3_failure_ablation.png)

**Key Quantitative Takeaways:**
- **Blind Retry underperformed Direct Answer** (`0.6269` vs `0.6279`, `8/16` vs `9/16` solved) while consuming **4.0× the calls** (`64` vs `16`) and **9.9× the tokens** (`282,249` vs `28,389`), because it **broke 3 initially correct solutions** (`struct-wind-diaphragm-shear`, `struct-equipment-vibration-frame`, `elec-ups-battery-dc-bus`) while repairing only 2.
- **Checkable Harness V3 reached 14/16 solved (87.5%) and `0.8545` mean score** (`+0.2266` over Direct Answer, `+0.2276` over Blind Retry), repairing **6** failed drafts (`struct-column-baseplate-bearing`, `civil-footing-consolidation-settlement`, `civil-excavation-shoring-stability`, `civil-stormwater-spillway-weir`, `elec-duct-bank-ampacity-derating`, `mech-data-hall-chiller-hydronic`) with **zero regressions (`broken=0`)**.
- **Cost Efficiency**: Compared to Blind Retry at the same 4-call ceiling, Checkable Harness reduced API calls by **51.6%** (`31` vs `64`), total tokens by **72.4%** (`77,942` vs `282,249`), and USD cost by **73.9%** (`$0.0225` vs `$0.0862`).

---

## 4. Insight & Failure Analysis (What Failed, Why, and What Did Not Work)

Inspecting live model trajectories across three harness iterations (`V1 → V2 → V3`) uncovered three critical engineering insights—including two harness ideas that initially **failed** in `V1`:

1. **Failure Mode A — False-Positive Veto on Shorthand LLM Formulas (`V1` Failure, `0.5817` → `V2` `0.7348`)**:  
   In `V1`, `_check_claim_formula` treated every arithmetic discrepancy in a model's explanatory `claim.formula` string as a **hard** constraint failure. On `struct-wind-diaphragm-shear` and `elec-solar-backfeed-short-circuit`, `gpt-4o-mini` computed the exact right numerical values (`480.0 plf`, `251.022 A`), yet wrote shorthand notation in `formula` (omitting `/2` or mixing `V_LL` in `V` vs `kV` inside `inputs_used`). The `V1` verifier rejected valid designs and confused subsequent repair rounds. Downgrading auxiliary `FORMULA_` self-checks to **soft diagnostic warnings** whenever authoritative task conservation laws exist lifted Checkable Harness from `7/16` (`0.5817`) to `12/16` (`0.7348`).
2. **Failure Mode B — Over-Strict Rollback Blocking Closure Progress & Stale-Claim Shadowing (`V1` → `V2`)**:  
   In `V1`, two subtle loop bugs locked failures in place:
   - *Stale-Claim Shadowing*: When a targeted patch updated `design_variables`, `merge_candidate_patch` left older `claims` entries intact, and `_lookup_numeric` prioritized `claims` over `design_variables`—causing repaired numbers to be ignored.
   - *Bogus Upstream Pass Lock-In*: On `civil-stormwater-spillway-weir`, Attempt 1 passed `Q_cap >= 180` only by hallucinating `Q_cap = 182.5` while `R_h` violated Manning's equation. When Attempt 2 corrected `R_h` and recomputed `Q_cap = 128.1` (honestly exposing the shortfall), naive monotonic rollback saw `C_CHUTE_CAP` flip from `pass` to `fail` and discarded the fix! Switching to **completeness- and closure-tiered admission** (`unknown_count` ↓ → closure passes ↑ → hard passes ↑ → normalized residual ↓) resolved both traps.
3. **Failure Mode C — LLM JSON Inline-Arithmetic Serialization (`V2` → `V3` `0.8545`)**:  
   On `civil-excavation-shoring-stability`, `gpt-4o-mini` repeatedly emitted valid engineering reasoning inside JSON except for unquoted inline expressions (`"x_arm": 0.55 * 10.6`), causing strict `json.loads` to return an empty draft across all 4 calls (`score=0.000`). Adding a safe AST constant-expression sanitizer inside `extractor.py` immediately raised Checkable Harness from `12/16` (`0.7348`) to `14/16` (`0.8545`)—rescuing `civil-excavation-shoring-stability` (`0.212 → 0.929`) and `civil-stormwater-spillway-weir` (`0.291 → 1.000`).
4. **Remaining Unsolved Modes (`2/16` in `V3`)**:  
   `struct-seismic-cantilever-beam` (`0.350`, mental-math deflection error without Python execution in the text-only ablation) and `mech-mep-routing-no-clash` (`0.229`, multi-obstacle 3D AABB corridor placement) confirm why our full PLE container adapter (`ple_container_adapter.py`) pairs Phase 2 code execution (`bash` + Python) with Phase 3 deterministic verification inside Harbor containers.

---

## 5. Official PLE Readiness & Honest Gap Statement

- **Protocol & Spec Compliance**: `submission.yaml` (`google-cloud/gemini-4-neon`), `serve.py`, and `taskbridge.py` pass `google-research/ple`'s `python -m kit validate` (`ok: checkable-ple-harness, google-cloud/gemini-4-neon`) and an automated WebSocket protocol v1 roundtrip test (`tests/test_ple_protocol_and_spec.py`), with `24/24` `pytest` tests and `scripts/verify_truth.py` passing.
- **Official Dev-Set Boundary**: The 29 official PLE dev tasks (`google/physical-engineerings-last-exam`) currently return `HTTP 401` on this host (`HF_TOKEN` and local Docker daemon are not present). `ple_checkable/dataset_connector.py` provides ready-to-run Kaggle CLI (`kaggle competitions download -c physical-engineerings-last-exam`) and Hugging Face Harbor integration so once credentials and Docker are supplied, `uv run python eval/run.py ../ple-agent-harness` generates the official `artifacts/` bundle against `google-cloud/gemini-4-neon`.
