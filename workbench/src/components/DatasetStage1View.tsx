import React from "react";
import type { DatasetAccessStatus, OfficialDevRef } from "../types";

interface Props {
  datasetStatus: DatasetAccessStatus | null;
  officialRef: OfficialDevRef | null;
}

export const DatasetStage1View: React.FC<Props> = ({ datasetStatus, officialRef }) => {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      {/* Reproducibility & Honest Evaluation Boundary Card */}
      <div className="panel">
        <div className="panel-header">
          <div>
            <h3 className="panel-title">Reproducibility Ledger &amp; Honest Evaluation Boundary</h3>
            <p className="panel-subtitle">
              Official PLE Dev Tasks Evaluated: 0/29 (
              {datasetStatus?.official_dev_set_accessible_now
                ? "HF connected locally"
                : datasetStatus?.hf_gated_eval_yaml_http_status === 401
                ? "Gated HTTP 401"
                : "Probe unavailable"}
              ) · Local Public Engineering Suite: 16/16
            </p>
          </div>
          <span className="badge badge-info badge-compact">Strict Replay Ready</span>
        </div>
        <div className="panel-body">
          <pre className="code-well" style={{ margin: 0 }}>{`# 1. Run 40+ deterministic unit, container-rollback & anti-hardcoding checks (no API key required)
.venv/bin/pytest -v && .venv/bin/python scripts/verify_truth.py

# 2. Enforce strict candidate/attempt/digest recalculation + verified SVG figure generation
.venv/bin/python scripts/replay_saved_ablation.py --strict`}</pre>
        </div>
      </div>

      {/* Live Kaggle & HuggingFace Dataset Gate Probe */}
      <div className="panel">
        <div className="panel-header">
          <div>
            <h3 className="panel-title">Official Kaggle &amp; HuggingFace PLE Dev-Set Access Status</h3>
            <p className="panel-subtitle">
              Real-time host probe without auth bypass (distinguishing local verification suite from gated 29-task PLE dev set)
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
                  <div><strong>Docker Daemon</strong></div>
                  <div>{datasetStatus.docker_installed ? "Installed" : "Not installed on host"}</div>
                </div>
                <div className="code-well">
                  <div><strong>HF Dataset Probe</strong></div>
                  <div>HTTP {datasetStatus.hf_gated_eval_yaml_http_status ?? "unreachable"} ({datasetStatus.hf_token_configured ? "HF_TOKEN set" : "HF_TOKEN missing"})</div>
                </div>
                <div className="code-well">
                  <div><strong>Kaggle CLI</strong></div>
                  <div>{datasetStatus.kaggle_cli_installed ? "Installed" : "Not installed"} | {datasetStatus.kaggle_auth_configured ? "Auth present" : "No ~/.kaggle/kaggle.json"}</div>
                </div>
              </div>
              <div>
                <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 4 }}>1-Step Human Takeover Command (after accepting HuggingFace dataset terms / Kaggle login)</div>
                <pre className="code-well" style={{ margin: 0 }}>{datasetStatus.human_takeover_command.replace(/`/g, "")}</pre>
              </div>
            </div>
          ) : (
            <div style={{ color: "#526071" }}>Loading dataset connector probe...</div>
          )}
        </div>
      </div>

      {/* Official Submission Template Baseline (29 Dev Tasks) */}
      <div className="panel">
        <div className="panel-header">
          <div>
            <h3 className="panel-title">Official PLE 29-Task Dev Set &amp; Pi-Opus Reference Manifest</h3>
            <p className="panel-subtitle">
              Verbatim from official physical-engineerings-last-exam/submission-template (artifacts/manifest.json)
            </p>
          </div>
          {officialRef && (
            <span className="badge badge-info tabular">
              {officialRef.reference_model_api} mean={officialRef.mean_reward.toFixed(4)}
            </span>
          )}
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Task ID</th>
                <th>Discipline</th>
                <th>Grading Mode</th>
                <th>Time Limit</th>
                <th>Pi + Opus 5.5 Reward</th>
              </tr>
            </thead>
            <tbody>
              {(officialRef?.tasks || []).map((t) => (
                <tr key={t.id}>
                  <td className="mono">{t.id}</td>
                  <td>{t.domain}</td>
                  <td><span className="badge badge-neutral">{t.grading}</span></td>
                  <td className="tabular">{t.time_limit_min} min</td>
                  <td className="mono" style={{ fontWeight: 600 }}>
                    {t.pi_opus_reference_reward !== null ? t.pi_opus_reference_reward.toFixed(4) : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
