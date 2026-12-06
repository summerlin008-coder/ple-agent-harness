export interface VerificationFinding {
  predicate_id: string;
  step_id: string;
  law_category: string;
  hard_or_soft: "hard" | "soft";
  status: "pass" | "fail" | "unknown";
  expected: string;
  observed: string;
  unit: string;
  signed_margin: number | null;
  normalized_residual: number;
  message: string;
  is_auxiliary?: boolean;
  dependent_variables?: string[];
}

export interface ConflictCertificate {
  round_index: number;
  failed_predicates: string[];
  violated_steps: string[];
  preserved_steps: string[];
  dependent_variables: string[];
  findings: VerificationFinding[];
  repair_instruction: string;
}

export interface VerificationReport {
  candidate_hash: string;
  all_hard_passed: boolean;
  hard_passed: number;
  hard_total: number;
  soft_passed: number;
  soft_total: number;
  unknown_count: number;
  total_normalized_residual: number;
  constraint_fraction_p: number;
  hard_gate_G: number;
  findings: VerificationFinding[];
  conflicts: VerificationFinding[];
  preserved_steps: string[];
  violated_steps: string[];
}

export interface RoutingBox {
  id?: string;
  system?: string;
  x0: number;
  y0: number;
  z0: number;
  x1: number;
  y1: number;
  z1: number;
}

export interface CandidateSnapshot {
  claims?: Array<{ step_id: string; variable: string; value: number | null; unit: string }>;
  design_variables?: Record<string, unknown>;
  routing_boxes?: RoutingBox[];
  deliverables_written?: string[];
}

export interface AttemptRecord {
  attempt_index: number;
  parent_hash: string | null;
  candidate_hash: string;
  target_constraint_ids: string[];
  patch_fields: string[];
  hard_passed_before: number;
  hard_passed_after: number;
  parent_residual?: number | null;
  candidate_residual?: number | null;
  parent_worst_margin?: number | null;
  candidate_worst_margin?: number | null;
  newly_failed_ids: string[];
  repaired_ids: string[];
  accepted: boolean;
  rollback_reason: string | null;
  prompt_tokens: number;
  completion_tokens: number;
  latency_sec: number;
  certificate: ConflictCertificate | null;
  verification: VerificationReport | null;
  candidate?: CandidateSnapshot | null;
}

export interface ArmTaskOutcome {
  task_id: string;
  domain: "structural" | "civil" | "electrical" | "mechanical";
  arm: "direct_answer" | "blind_retry" | "checkable_harness";
  model: string;
  call_budget: number;
  calls_used: number;
  initial_passed: boolean;
  final_passed: boolean;
  repaired: boolean;
  broken: boolean;
  timed_out: boolean;
  p_fraction: number;
  hard_gate_G: number;
  objective_O_prime: number;
  official_score: number;
  checker_gate_prediction: boolean;
  failure_mode: string;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  estimated_cost_usd: number;
  wall_time_sec: number;
  selected_candidate_hash: string;
  attempts: AttemptRecord[];
}

export interface PairedTaskComparison {
  task_id: string;
  domain: "structural" | "civil" | "electrical" | "mechanical";
  title: string;
  direct_answer: ArmTaskOutcome;
  blind_retry: ArmTaskOutcome;
  checkable_harness: ArmTaskOutcome;
  harness_vs_direct_delta: number;
  harness_vs_blind_delta: number;
  rescued_from_direct: boolean;
  rescued_from_blind: boolean;
  blind_regressed: boolean;
  harness_regressed: boolean;
}

export interface ArmMetrics {
  arm: "direct_answer" | "blind_retry" | "checkable_harness";
  tasks_total: number;
  solved_count: number;
  repaired_count: number;
  broken_count: number;
  timeout_count: number;
  pass_rate: number;
  mean_score: number;
  mean_p_fraction: number;
  mean_hard_gate: number;
  total_calls: number;
  total_prompt_tokens: number;
  total_completion_tokens: number;
  total_tokens: number;
  total_cost_usd: number;
  mean_latency_sec: number;
}

export interface EvaluationReport {
  provenance: "LIVE_MODEL_PAIRED_ABLATION" | "DETERMINISTIC_FAULT_INJECTION_ABLATION" | "OFFICIAL_PLE_DEV_SET";
  dataset_label: string;
  dataset_status: string;
  created_utc: string;
  model: string;
  call_budget: number;
  checker_version: string;
  arms: Record<string, ArmMetrics>;
  paired_tasks: PairedTaskComparison[];
  failure_taxonomy_counts: Record<string, number>;
  reproducibility?: Record<string, unknown>;
  notes: string[];
}

export interface SuiteTask {
  id: string;
  domain: "structural" | "civil" | "electrical" | "mechanical";
  title: string;
  prompt: string;
  given: Record<string, number>;
  required_variables: string[];
  deliverables: string[];
  obstacles?: Array<Record<string, number | string>>;
  constraints: Array<{
    id: string;
    quantity: string;
    unit: string;
    operator: string;
    target_value: unknown;
    code_clause?: string;
    description?: string;
  }>;
}

export interface OfficialDevRef {
  provenance: string;
  source_repo: string;
  dev_set_repo: string;
  tasks_revision: string;
  reference_harness: string;
  reference_model_api: string;
  reference_commit: string;
  task_count: number;
  mean_reward: number;
  tasks: Array<{
    id: string;
    title: string;
    domain: string;
    grading: string;
    time_limit_min: number;
    pi_opus_reference_reward: number | null;
    pi_opus_ended: string | null;
  }>;
}

export interface DatasetAccessStatus {
  competition_slug: string;
  kaggle_url: string;
  hf_dataset_repo: string;
  hf_dataset_url: string;
  docker_installed: boolean;
  kaggle_cli_installed: boolean;
  kaggle_auth_configured: boolean;
  hf_cli_installed: boolean;
  hf_token_configured: boolean;
  hf_token_source?: string;
  hf_gated_eval_yaml_http_status: number | null;
  hf_probe_error?: string;
  official_dev_set_accessible_now: boolean;
  zero_docker_evaluator?: string;
  kaggle_notebook?: string;
  model_endpoint?: {
    model_api: string;
    model_name: string;
    provider: string;
    api_key_configured: boolean;
  };
  official_dev_eval?: {
    gate_status: string;
    official_dev_tasks_evaluated: number;
    official_dev_tasks_total: number;
  } | null;
  human_takeover_command: string;
}
