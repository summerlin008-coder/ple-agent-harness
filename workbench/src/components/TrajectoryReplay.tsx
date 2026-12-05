import React, { useState } from "react";
import type { AttemptRecord, EvaluationReport, PairedTaskComparison } from "../types";

interface Props {
  report: EvaluationReport;
  selectedTask: PairedTaskComparison | undefined;
  onSelectTask: (taskId: string) => void;
}

export const TrajectoryReplay: React.FC<Props> = ({ report, selectedTask, onSelectTask }) => {
  const [selectedArm, setSelectedArm] = useState<"checkable_harness" | "blind_retry" | "direct_answer">(
    "checkable_harness"
  );

  const task = selectedTask ?? report.paired_tasks[0];
  if (!task) {
    return (
      <div className="panel">
        <div className="panel-body">No trajectory tasks available.</div>
      </div>
    );
  }

  const outcome = task[selectedArm];
  const attempts: AttemptRecord[] = outcome.attempts || [];

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div className="panel">
        <div className="panel-header" style={{ flexWrap: "wrap" }}>
          <div>
            <h3 className="panel-title">Interactive Trajectory Replay</h3>
            <p className="panel-subtitle">
              Inspect attempt-by-attempt candidate hashes, ConflictCertificates, and rollback decisions
            </p>
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
            <select
              className="select-pill"
              value={task.task_id}
              onChange={(e) => onSelectTask(e.target.value)}
            >
              {report.paired_tasks.map((t) => (
                <option key={t.task_id} value={t.task_id}>
                  [{t.domain}] {t.task_id}
                </option>
              ))}
            </select>
            <div className="filter-bar">
              {(
                [
                  ["checkable_harness", "Checkable Harness"],
                  ["blind_retry", "Blind Retry"],
                  ["direct_answer", "Direct Answer"],
                ] as const
              ).map(([armKey, label]) => (
                <button
                  key={armKey}
                  type="button"
                  className={`chip ${selectedArm === armKey ? "active" : ""}`}
                  onClick={() => setSelectedArm(armKey)}
                >
                  {label} ({task[armKey].official_score.toFixed(3)})
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 12, fontSize: 12.5, alignItems: "center" }}>
            <span className={`badge ${outcome.final_passed ? "badge-live" : "badge-fail"}`}>
              {outcome.final_passed ? "HARD GATE PASS (G=1)" : "HARD GATE FAIL (G=0)"}
            </span>
            {outcome.repaired && <span className="badge badge-info">Repaired from initial failure</span>}
            {outcome.broken && <span className="badge badge-fail">Regressed (broke working draft)</span>}
            <span className="tabular" style={{ color: "#526071" }}>
              Score: <strong>{outcome.official_score.toFixed(4)}</strong> | Calls: <strong>{outcome.calls_used}/{outcome.call_budget}</strong> |
              Tokens: <strong>{outcome.total_tokens.toLocaleString()}</strong> | Cost: <strong>${outcome.estimated_cost_usd.toFixed(5)}</strong>
            </span>
          </div>

          {attempts.map((att) => {
            const ver = att.verification;
            const passed = ver?.all_hard_passed ?? false;
            return (
              <div
                key={att.attempt_index}
                style={{
                  border: "1px solid #dce2ea",
                  borderRadius: 8,
                  background: att.accepted ? "#ffffff" : "#fffaf0",
                  padding: 14,
                }}
              >
                <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", gap: 8, marginBottom: 8 }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <strong>Attempt {att.attempt_index}</strong>
                    <span className="mono badge badge-neutral">hash:{att.candidate_hash}</span>
                    {att.parent_hash && (
                      <span className="mono" style={{ fontSize: 11.5, color: "#526071" }}>
                        parent:{att.parent_hash}
                      </span>
                    )}
                    <span className={`badge ${passed ? "badge-live" : "badge-fail"}`}>
                      {ver ? `${ver.hard_passed}/${ver.hard_total} hard` : "unverified"}
                    </span>
                    {!att.accepted && (
                      <span className="badge badge-sim">ROLLED BACK</span>
                    )}
                  </div>
                  <div className="tabular" style={{ fontSize: 12, color: "#526071" }}>
                    in={att.prompt_tokens} out={att.completion_tokens} | {att.latency_sec.toFixed(2)}s
                  </div>
                </div>

                {att.rollback_reason && (
                  <div
                    style={{
                      background: "#fef7e0",
                      border: "1px solid #f5d67b",
                      borderRadius: 6,
                      padding: "7px 10px",
                      fontSize: 12,
                      color: "#7c4700",
                      marginBottom: 8,
                    }}
                  >
                    {att.rollback_reason}
                  </div>
                )}

                {att.certificate && (
                  <div style={{ marginBottom: 10 }}>
                    <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 4, color: "#0b57d0" }}>
                      ConflictCertificate Issued Before Attempt {att.attempt_index}
                    </div>
                    <pre className="code-well" style={{ margin: 0 }}>
                      {att.certificate.repair_instruction.replace(/`/g, "")}
                    </pre>
                  </div>
                )}

                {ver && (
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>Predicate</th>
                          <th>Step</th>
                          <th>Category</th>
                          <th>Status</th>
                          <th>Expected</th>
                          <th>Observed</th>
                          <th>Margin</th>
                        </tr>
                      </thead>
                      <tbody>
                        {ver.findings.map((f) => (
                          <tr key={`${att.attempt_index}-${f.predicate_id}`}>
                            <td className="mono">{f.predicate_id}</td>
                            <td className="mono">{f.step_id}</td>
                            <td>{f.law_category}</td>
                            <td>
                              <span
                                className={`badge ${
                                  f.status === "pass"
                                    ? "badge-live"
                                    : f.status === "unknown"
                                    ? "badge-sim"
                                    : "badge-fail"
                                }`}
                              >
                                {f.status}
                              </span>
                            </td>
                            <td className="mono">{f.expected}</td>
                            <td className="mono">{f.observed}</td>
                            <td className="mono">
                              {f.signed_margin !== null ? f.signed_margin.toFixed(4) : "—"}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};
