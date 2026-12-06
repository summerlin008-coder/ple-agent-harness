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
  const [predicateScope, setPredicateScope] = useState<"compact" | "all">("compact");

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
          <div style={{ display: "flex", flexWrap: "wrap", gap: 12, fontSize: 12.5, alignItems: "center", justifyContent: "space-between" }}>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 12, alignItems: "center" }}>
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
            <div className="filter-bar" role="group" aria-label="Predicate display mode">
              <button
                type="button"
                className={`chip ${predicateScope === "compact" ? "active" : ""}`}
                onClick={() => setPredicateScope("compact")}
              >
                Failing &amp; Soft
              </button>
              <button
                type="button"
                className={`chip ${predicateScope === "all" ? "active" : ""}`}
                onClick={() => setPredicateScope("all")}
              >
                All Predicates
              </button>
            </div>
          </div>

          {attempts.map((att) => {
            const ver = att.verification;
            const passed = ver?.all_hard_passed ?? false;
            const compactMode =
              predicateScope === "compact" && attempts.length > 1 && (ver?.conflicts.length ?? 0) > 0;
            const rawFindings = ver
              ? compactMode
                ? ver.findings.filter((f) => f.status !== "pass")
                : ver.findings
              : [];
            const visibleFindings = rawFindings.slice().sort((a, b) => {
              const auxA = a.is_auxiliary || a.predicate_id.startsWith("FORMULA_") ? 1 : 0;
              const auxB = b.is_auxiliary || b.predicate_id.startsWith("FORMULA_") ? 1 : 0;
              if (auxA !== auxB) return auxA - auxB;
              const hardA = a.hard_or_soft === "hard" ? 0 : 1;
              const hardB = b.hard_or_soft === "hard" ? 0 : 1;
              if (hardA !== hardB) return hardA - hardB;
              const statRank = (s: string) => (s === "fail" ? 0 : s === "unknown" ? 1 : 2);
              return statRank(a.status) - statRank(b.status);
            });
            return (
              <div
                key={att.attempt_index}
                data-attempt={att.attempt_index}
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
                  <>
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
                    {(att.parent_residual != null || att.parent_worst_margin != null) && (
                      <div className="rollback-diff-bar tabular">
                        <span>
                          <strong>Rejected Proposal</strong> ({att.candidate_hash}): residual={att.candidate_residual?.toFixed(3) ?? "—"}
                          {att.candidate_worst_margin != null ? `, worst margin ${att.candidate_worst_margin.toFixed(3)}` : ""}
                        </span>
                        <span>vs</span>
                        <span>
                          <strong>Retained Parent</strong> ({att.parent_hash}): residual={att.parent_residual?.toFixed(3) ?? "—"}
                          {att.parent_worst_margin != null ? `, worst margin ${att.parent_worst_margin.toFixed(3)}` : ""}
                        </span>
                      </div>
                    )}
                  </>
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
                  <>
                    {compactMode && (
                      <div style={{ fontSize: 11.5, color: "#526071", marginBottom: 6 }}>
                        Showing {visibleFindings.length} failing/soft predicates of {ver.findings.length} total (switch to All Predicates to expand passing checks).
                      </div>
                    )}
                    <div className="table-wrap">
                      <table className="findings-table">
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
                          {visibleFindings.map((f) => (
                            <tr key={`${att.attempt_index}-${f.predicate_id}`}>
                              <td className="mono">{f.predicate_id}</td>
                              <td className="mono">{f.step_id}</td>
                              <td>{f.law_category}</td>
                              <td>
                                <span
                                  className={`badge ${
                                    f.status === "pass"
                                      ? "badge-live"
                                      : f.hard_or_soft === "soft" || f.status === "unknown"
                                      ? "badge-sim"
                                      : "badge-fail"
                                  }`}
                                >
                                  {f.hard_or_soft === "soft" && f.status !== "pass" ? "soft warn" : f.status}
                                </span>
                              </td>
                              <td className="mono">{f.expected.replace(/`/g, "")}</td>
                              <td className="mono">{f.observed.replace(/`/g, "")}</td>
                              <td className="mono">
                                {f.signed_margin !== null
                                  ? Math.abs(f.signed_margin) >= 100
                                    ? f.signed_margin.toFixed(1)
                                    : f.signed_margin.toFixed(3)
                                  : "—"}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </>
                )}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};
