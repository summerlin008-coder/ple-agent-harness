import React, { useMemo, useState } from "react";
import type { DatasetAccessStatus, OfficialDevRef } from "../types";

interface Props {
  datasetStatus: DatasetAccessStatus | null;
  officialRef: OfficialDevRef | null;
  suiteCount?: number;
  hasLoadedReports?: boolean;
}

export const DatasetStage1View: React.FC<Props> = ({
  datasetStatus,
  officialRef,
  suiteCount = 0,
  hasLoadedReports = false,
}) => {
  const [domainFilter, setDomainFilter] = useState<string>("all");
  const [query, setQuery] = useState<string>("");

  const filteredManifest = useMemo(() => {
    const tasks = officialRef?.tasks || [];
    return tasks.filter((t) => {
      const domOk =
        domainFilter === "all" ||
        t.domain.toLowerCase().includes(domainFilter);
      const q = query.trim().toLowerCase();
      const qOk =
        !q ||
        t.id.toLowerCase().includes(q) ||
        t.title.toLowerCase().includes(q) ||
        t.grading.toLowerCase().includes(q);
      return domOk && qOk;
    });
  }, [officialRef, domainFilter, query]);

  const evalCount = datasetStatus?.official_dev_eval
    ? datasetStatus.official_dev_eval.official_dev_tasks_evaluated
    : null;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      {/* Reproducibility & Honest Evaluation Boundary Card */}
      <div className="panel">
        <div className="panel-header">
          <div>
            <h3 className="panel-title">Zero-Docker Hugging Face Evaluator &amp; Kaggle Stage 1 Readiness</h3>
            <p className="panel-subtitle">
              Official PLE Dev Tasks Evaluated: {evalCount !== null ? `${evalCount}/29` : "Unknown / Probe Unavailable"} (
              {datasetStatus?.official_dev_set_accessible_now
                ? "HF connected locally"
                : datasetStatus?.hf_gated_eval_yaml_http_status === 401
                ? "Gated HTTP 401 — Fail-Closed"
                : "Probe unavailable"}
              ) · Local Public Engineering Suite: {suiteCount > 0 ? `${suiteCount}/${suiteCount} Loaded` : "Saved Release Reference"}
            </p>
          </div>
          <span className="badge badge-info badge-compact">
            {hasLoadedReports ? "Saved Report Telemetry Loaded" : "CLI Replay Available"}
          </span>
        </div>
        <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <div
            style={{
              background: "#fef7e0",
              border: "1px solid #f5d67b",
              borderRadius: 6,
              padding: "8px 10px",
              fontSize: 12,
              color: "#7c4700",
            }}
          >
            <strong>Execution Isolation Notice:</strong> Zero-Docker <code>LocalTaskSession</code> strips credential prefixes from child shells but runs bash commands <strong>unsandboxed on the host</strong>. Use Docker + Harbor (<code>eval/run.py</code>) for container isolation.
          </div>
          <pre className="code-well" style={{ margin: 0, padding: "8px 10px" }}>{`# 1. Fail-closed Hugging Face & google-cloud/gemini-4-neon readiness probe
.venv/bin/python scripts/eval_official_ple_dev.py --check-only

# 2. Zero-Docker live download & execution of all 29 Official Dev Tasks (once HF_TOKEN is set)
HF_TOKEN=<token> .venv/bin/python scripts/eval_official_ple_dev.py --out results/official_ple_dev_eval.json
# Or execute end-to-end inside Kaggle with notebooks/ple_stage1_kaggle_eval.ipynb

# 3. Deterministic verification & strict attempt/digest replay (no API keys required)
.venv/bin/pytest -v && .venv/bin/python scripts/verify_truth.py && .venv/bin/python scripts/replay_saved_ablation.py --strict`}</pre>
        </div>
      </div>

      {/* Live Kaggle & HuggingFace Dataset Gate Probe */}
      <div className="panel">
        <div className="panel-header">
          <div style={{ flex: "1 1 260px", minWidth: 0 }}>
            <h3 className="panel-title">Official Kaggle &amp; HuggingFace PLE Dev-Set Access Status</h3>
            <p className="panel-subtitle">
              Checks HF_TOKEN env, .secrets/hf.env, and ~/.cache/huggingface/token without auth bypass
            </p>
          </div>
          <span className={`badge ${datasetStatus?.official_dev_set_accessible_now ? "badge-live" : "badge-sim"}`}>
            {datasetStatus?.official_dev_set_accessible_now
              ? "HF DATASET ACCESSIBLE"
              : datasetStatus?.hf_gated_eval_yaml_http_status === 401
              ? "GATED AUTH REQUIRED (HTTP 401)"
              : datasetStatus
              ? `HF GATE STATUS (${datasetStatus.hf_gated_eval_yaml_http_status ?? "UNAVAILABLE"})`
              : "PROBE UNAVAILABLE"}
          </span>
        </div>
        <div className="panel-body">
          {datasetStatus ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))", gap: 10 }}>
                <div className="code-well">
                  <div><strong>HF Token &amp; Gate Probe</strong></div>
                  <div>HTTP {datasetStatus.hf_gated_eval_yaml_http_status ?? "unreachable"} · source: {datasetStatus.hf_token_source || (datasetStatus.hf_token_configured ? "configured" : "missing")}</div>
                </div>
                <div className="code-well">
                  <div><strong>Target Model Endpoint</strong></div>
                  <div>{datasetStatus.model_endpoint?.model_api || "google-cloud/gemini-4-neon"} ({datasetStatus.model_endpoint?.provider || "unconfigured"})</div>
                </div>
                <div className="code-well">
                  <div><strong>Zero-Docker &amp; Kaggle Kit</strong></div>
                  <div>{datasetStatus.zero_docker_evaluator || "scripts/eval_official_ple_dev.py"} · Docker: {datasetStatus.docker_installed ? "Installed" : "Optional"}</div>
                </div>
              </div>
              <div>
                <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 4 }}>1-Step Human Takeover Command (after accepting HuggingFace dataset terms / Kaggle Secrets)</div>
                <pre className="code-well" style={{ margin: 0 }}>{datasetStatus.human_takeover_command.replace(/`/g, "")}</pre>
              </div>
            </div>
          ) : (
            <div style={{ color: "#526071" }}>
              Dataset connector probe unavailable or unreachable. Run <code>.venv/bin/python scripts/eval_official_ple_dev.py --check-only</code> locally to inspect live access.
            </div>
          )}
        </div>
      </div>

      {/* Official Submission Template Baseline (29 Dev Tasks) */}
      <div className="panel">
        <div className="panel-header" style={{ flexWrap: "wrap" }}>
          <div>
            <h3 className="panel-title">Official PLE 29-Task Dev Set &amp; Pi-Opus Reference Manifest</h3>
            <p className="panel-subtitle">
              Verbatim from official physical-engineerings-last-exam/submission-template ({filteredManifest.length} of {officialRef?.task_count ?? 29} shown)
            </p>
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
            <input
              type="search"
              className="select-pill"
              placeholder="Filter task ID or grading..."
              aria-label="Filter official 29 tasks"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              style={{ minWidth: 180 }}
            />
            {officialRef && (
              <span className="badge badge-info tabular">
                {officialRef.reference_model_api} mean={officialRef.mean_reward.toFixed(4)}
              </span>
            )}
          </div>
        </div>
        <div style={{ padding: "8px 16px", borderBottom: "1px solid #dce2ea", background: "#f8fafc" }}>
          <div className="filter-bar">
            {[
              ["all", "All (29)"],
              ["structural", "Structural (4)"],
              ["civil", "Civil (9)"],
              ["electrical", "Electrical (9)"],
              ["mechanical", "Mechanical (7)"],
            ].map(([k, lbl]) => (
              <button
                key={k}
                type="button"
                aria-pressed={domainFilter === k}
                className={`chip ${domainFilter === k ? "active" : ""}`}
                onClick={() => setDomainFilter(k)}
              >
                {lbl}
              </button>
            ))}
          </div>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Task ID</th>
                <th>Discipline</th>
                <th>Grading Mode</th>
                <th>Time Limit</th>
                <th>{officialRef?.reference_model_api || "Reference Model"} Reward</th>
              </tr>
            </thead>
            <tbody>
              {filteredManifest.length === 0 ? (
                <tr>
                  <td colSpan={5} style={{ textAlign: "center", color: "#526071", padding: 16 }}>
                    {officialRef && officialRef.tasks.length > 0
                      ? "No official dev tasks match the active discipline/search filter."
                      : "Official 29-task baseline manifest unavailable."}
                  </td>
                </tr>
              ) : (
                filteredManifest.map((t) => (
                  <tr key={t.id}>
                    <td className="mono">{t.id}</td>
                    <td>{t.domain}</td>
                    <td><span className="badge badge-neutral">{t.grading}</span></td>
                    <td className="tabular">{t.time_limit_min} min</td>
                    <td className="mono" style={{ fontWeight: 600 }}>
                      {t.pi_opus_reference_reward !== null ? t.pi_opus_reference_reward.toFixed(4) : "—"}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
