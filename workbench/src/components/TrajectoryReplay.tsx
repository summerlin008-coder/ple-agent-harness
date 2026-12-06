import React, { useMemo, useState } from "react";
import type { AttemptRecord, EvaluationReport, PairedTaskComparison, SuiteTask } from "../types";
import { CorridorElevationSvg } from "./CorridorElevationSvg";

interface Props {
  report: EvaluationReport;
  selectedTask: PairedTaskComparison | undefined;
  suiteTasks?: SuiteTask[];
  onSelectTask: (taskId: string) => void;
}

function formatNumericValue(val: unknown): string {
  if (val === undefined || val === null) return "—";
  if (typeof val !== "number" || !Number.isFinite(val)) return String(val);
  if (Number.isInteger(val)) return String(val);
  const abs = Math.abs(val);
  if (abs >= 1e5 || (abs > 0 && abs < 1e-4)) {
    return val.toExponential(4);
  }
  return String(Number(val.toFixed(6)));
}

function formatPairValues(a: unknown, b: unknown): [string, string] {
  const sa = formatNumericValue(a);
  const sb = formatNumericValue(b);
  if (sa === sb && typeof a === "number" && typeof b === "number" && Number.isFinite(a) && Number.isFinite(b) && a !== b) {
    for (const digits of [8, 10, 12, 15]) {
      const pa = Number(a.toPrecision(digits)).toString();
      const pb = Number(b.toPrecision(digits)).toString();
      if (pa !== pb) return [pa, pb];
    }
    return [a.toExponential(6), b.toExponential(6)];
  }
  return [sa, sb];
}

function valuesDiffer(a: unknown, b: unknown): boolean {
  if (typeof a === "number" && typeof b === "number") {
    if (!Number.isFinite(a) || !Number.isFinite(b)) return String(a) !== String(b);
    return Math.abs(a - b) > 1e-9 * Math.max(1.0, Math.abs(a), Math.abs(b));
  }
  return a !== b;
}

function buildDesignVarDiff(
  attempts: AttemptRecord[],
  att: AttemptRecord
): { resolvedParent: boolean; reason?: string; diffs: Array<{ key: string; prev: string; next: string }> } {
  if (att.attempt_index <= 1) {
    return { resolvedParent: true, diffs: [] };
  }
  if (!att.candidate?.design_variables) {
    return { resolvedParent: false, reason: "Candidate design_variables unavailable", diffs: [] };
  }
  if (!att.parent_hash) {
    return { resolvedParent: false, reason: "Parent hash missing", diffs: [] };
  }
  const parentAtt = attempts.find((a) => a.candidate_hash === att.parent_hash);
  if (!parentAtt || !parentAtt.candidate || !parentAtt.candidate.design_variables) {
    return { resolvedParent: false, reason: `Parent candidate payload unavailable (${att.parent_hash})`, diffs: [] };
  }
  const prevVars = parentAtt.candidate.design_variables;
  const nextVars = att.candidate.design_variables;
  const keys = Array.from(new Set([...Object.keys(prevVars), ...Object.keys(nextVars)]));
  const diffs: Array<{ key: string; prev: string; next: string }> = [];
  for (const k of keys) {
    const pv = prevVars[k];
    const nv = nextVars[k];
    if (valuesDiffer(pv, nv)) {
      const [prevFmt, nextFmt] = formatPairValues(pv, nv);
      diffs.push({
        key: k,
        prev: prevFmt,
        next: nextFmt,
      });
    }
  }
  return { resolvedParent: true, diffs };
}

export const TrajectoryReplay: React.FC<Props> = ({
  report,
  selectedTask,
  suiteTasks = [],
  onSelectTask,
}) => {
  const [selectedArm, setSelectedArm] = useState<"checkable_harness" | "blind_retry" | "direct_answer">(
    "checkable_harness"
  );
  const [predicateScope, setPredicateScope] = useState<"compact" | "all">("compact");
  const [focusedAttempt, setFocusedAttempt] = useState<number | "all">("all");

  const task = selectedTask ?? report.paired_tasks[0];
  const maxAttempts = task
    ? Math.max(
        1,
        task.checkable_harness.attempts.length,
        task.blind_retry.attempts.length,
        task.direct_answer.attempts.length
      )
    : 1;

  // Hook always executes before conditional return (React Rules of Hooks)
  const convergenceSvg = useMemo(() => {
    if (!task) return null;
    const hAtts = task.checkable_harness.attempts || [];
    const bAtts = task.blind_retry.attempts || [];
    const dAtts = task.direct_answer.attempts || [];
    const hKnown = hAtts.filter((a) => a.verification !== null && a.verification !== undefined);
    const bKnown = bAtts.filter((a) => a.verification !== null && a.verification !== undefined);
    const dKnown = dAtts.filter((a) => a.verification !== null && a.verification !== undefined);
    const activeKnown =
      selectedArm === "checkable_harness"
        ? hKnown
        : selectedArm === "blind_retry"
        ? bKnown
        : dKnown;

    // Build retained incumbent trajectory (shows rollback retention clearly)
    const incumbentTrace: Array<{ attempt_index: number; residual: number }> = [];
    let curIncRes: number | null = null;
    for (const a of hAtts) {
      if (a.accepted && a.verification) {
        curIncRes = a.verification.total_normalized_residual;
      }
      if (curIncRes !== null) {
        incumbentTrace.push({ attempt_index: a.attempt_index, residual: curIncRes });
      }
    }

    const allRes = [
      ...hKnown.map((a) => a.verification!.total_normalized_residual),
      ...bKnown.map((a) => a.verification!.total_normalized_residual),
      ...dKnown.map((a) => a.verification!.total_normalized_residual),
    ];
    const maxRes = Math.max(1.0, ...allRes);
    const w = 680;
    const h = 156;
    const padL = 50;
    const padR = 24;
    const padT = 22;
    const padB = 30;
    const pw = w - padL - padR;
    const ph = h - padT - padB;
    const xOf = (idx: number) =>
      maxAttempts <= 1 ? padL + pw * 0.5 : padL + ((idx - 1) / (maxAttempts - 1)) * pw;
    const yOf = (res: number) => padT + (1 - Math.min(1, Math.max(0, res / maxRes))) * ph;

    const toPts = (list: AttemptRecord[]) =>
      list
        .map((a) => `${xOf(a.attempt_index).toFixed(1)},${yOf(a.verification!.total_normalized_residual).toFixed(1)}`)
        .join(" ");

    const incPts = incumbentTrace
      .map((p) => `${xOf(p.attempt_index).toFixed(1)},${yOf(p.residual).toFixed(1)}`)
      .join(" ");

    return (
      <div style={{ border: "1px solid #dce2ea", borderRadius: 8, background: "#f8fafc", padding: "10px 12px" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap", marginBottom: 6 }}>
          <span style={{ fontSize: 12, fontWeight: 600, color: "#0f172a" }}>
            Attempt-by-Attempt Residual Convergence (Interactive: {selectedArm.replace("_", " ")})
          </span>
          <div style={{ display: "flex", gap: 10, alignItems: "center", fontSize: 11, color: "#526071", flexWrap: "wrap" }}>
            <span style={{ color: "#0b57d0", fontWeight: 600 }}>● Checkable Proposal</span>
            <span style={{ color: "#137333", fontWeight: 600 }}>-- Retained Incumbent</span>
            <span style={{ color: "#b06000", fontWeight: 600 }}>● Blind Retry</span>
            <span>✕ Rolled Back</span>
          </div>
        </div>
        <svg viewBox={`0 0 ${w} ${h}`} style={{ width: "100%", height: "auto", display: "block" }}>
          <rect x={padL} y={padT} width={pw} height={ph} fill="#ffffff" stroke="#dce2ea" strokeWidth={1} />
          {[0, 0.5, 1].map((frac) => {
            const val = maxRes * frac;
            const y = yOf(val);
            return (
              <g key={frac}>
                <line x1={padL} y1={y} x2={w - padR} y2={y} stroke="#f1f5f9" strokeWidth={1} />
                <text x={padL - 6} y={y + 3} textAnchor="end" fontSize={9.5} fill="#526071" className="tabular">
                  {val >= 10 ? val.toFixed(0) : val.toFixed(1)}
                </text>
              </g>
            );
          })}
          <line x1={padL} y1={yOf(0)} x2={w - padR} y2={yOf(0)} stroke="#137333" strokeOpacity={0.35} strokeDasharray="3 3" />
          <text
            x={w - padR - 8}
            y={yOf(0) - 6}
            textAnchor="end"
            fontSize={9}
            fontWeight={600}
            fill="#137333"
            stroke="#ffffff"
            strokeWidth={3}
            paintOrder="stroke"
          >
            0.00 Residual (G=1 when all hard gates pass)
          </text>
          {bKnown.length > 1 && (
            <polyline fill="none" stroke="#b06000" strokeOpacity={selectedArm === "blind_retry" ? 1 : 0.45} strokeDasharray="4 3" strokeWidth={1.6} points={toPts(bKnown)} />
          )}
          {incumbentTrace.length > 1 && (
            <polyline fill="none" stroke="#137333" strokeDasharray="5 3" strokeWidth={1.6} points={incPts} />
          )}
          {hKnown.length > 1 && (
            <polyline fill="none" stroke="#0b57d0" strokeOpacity={selectedArm === "checkable_harness" ? 1 : 0.4} strokeWidth={2.0} points={toPts(hKnown)} />
          )}
          {selectedArm !== "blind_retry" &&
            bKnown.map((a) => (
              <circle
                key={`b-ref-${a.attempt_index}`}
                cx={xOf(a.attempt_index)}
                cy={yOf(a.verification!.total_normalized_residual)}
                r={3.5}
                fill="#b06000"
                fillOpacity={0.55}
                stroke="#ffffff"
                strokeWidth={1}
              />
            ))}
          {selectedArm !== "checkable_harness" &&
            hKnown.map((a) => (
              <circle
                key={`h-ref-${a.attempt_index}`}
                cx={xOf(a.attempt_index)}
                cy={yOf(a.verification!.total_normalized_residual)}
                r={3.5}
                fill="#0b57d0"
                fillOpacity={0.45}
                stroke="#ffffff"
                strokeWidth={1}
              />
            ))}
          {activeKnown.map((a) => {
            const cx = xOf(a.attempt_index);
            const cy = yOf(a.verification!.total_normalized_residual);
            const active = focusedAttempt === a.attempt_index;
            const gPass = Boolean(a.verification?.all_hard_passed);
            const baseFill =
              selectedArm === "blind_retry"
                ? "#b06000"
                : selectedArm === "direct_answer"
                ? "#64748b"
                : a.accepted
                ? gPass
                  ? "#137333"
                  : "#0b57d0"
                : "#fef7e0";
            return (
              <g
                key={`active-${selectedArm}-${a.attempt_index}`}
                role="button"
                tabIndex={0}
                aria-pressed={active}
                aria-label={`Focus Attempt ${a.attempt_index} in ${selectedArm} (${a.accepted ? "accepted" : "rolled back"}, ${gPass ? "hard gate pass" : "hard gate fail"})`}
                style={{ cursor: "pointer" }}
                onClick={() =>
                  setFocusedAttempt((cur) => (cur === a.attempt_index ? "all" : a.attempt_index))
                }
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    setFocusedAttempt((cur) => (cur === a.attempt_index ? "all" : a.attempt_index));
                  }
                }}
              >
                <circle
                  cx={cx}
                  cy={cy}
                  r={active ? 8 : 6}
                  fill={baseFill}
                  stroke={a.accepted || selectedArm !== "checkable_harness" ? "#ffffff" : "#c5221f"}
                  strokeWidth={2}
                />
                {selectedArm === "checkable_harness" && !a.accepted && (
                  <text x={cx} y={cy + 3.5} textAnchor="middle" fontSize={9} fontWeight={700} fill="#c5221f">
                    ✕
                  </text>
                )}
              </g>
            );
          })}
          {Array.from({ length: maxAttempts }, (_, i) => i + 1).map((idx) => (
            <text
              key={`ax-${idx}`}
              x={xOf(idx)}
              y={h - 8}
              textAnchor="middle"
              fontSize={10}
              fontWeight={focusedAttempt === idx ? 700 : 500}
              fill={focusedAttempt === idx ? "#0b57d0" : "#526071"}
              className="tabular"
            >
              Attempt {idx}
            </text>
          ))}
        </svg>
      </div>
    );
  }, [task, maxAttempts, focusedAttempt, selectedArm]);

  if (!task) {
    return (
      <div className="panel">
        <div className="panel-body">No trajectory tasks available.</div>
      </div>
    );
  }

  const outcome = task[selectedArm];
  const attempts: AttemptRecord[] = outcome.attempts || [];
  const suiteSpec = suiteTasks.find((s) => s.id === task.task_id);
  const displayAttempts =
    focusedAttempt === "all"
      ? attempts
      : attempts.filter((a) => a.attempt_index === focusedAttempt);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div className="panel">
        <div className="panel-header" style={{ flexWrap: "wrap" }}>
          <div>
            <h3 className="panel-title">Interactive Trajectory Replay</h3>
            <p className="panel-subtitle">
              Inspect attempt-by-attempt candidate hashes, parameter diffs, ConflictCertificates, and rollback decisions
            </p>
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
            <select
              className="select-pill"
              aria-label="Select trajectory task"
              value={task.task_id}
              onChange={(e) => {
                setFocusedAttempt("all");
                onSelectTask(e.target.value);
              }}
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
                  aria-pressed={selectedArm === armKey}
                  className={`chip ${selectedArm === armKey ? "active" : ""}`}
                  onClick={() => {
                    setFocusedAttempt("all");
                    setSelectedArm(armKey);
                  }}
                >
                  {label} ({task[armKey].official_score.toFixed(3)})
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 12, fontSize: 12.5, alignItems: "center", justifyContent: "space-between" }}>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "center" }}>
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
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
              <div className="filter-bar" role="group" aria-label="Attempt stepper filter">
                <button
                  type="button"
                  aria-pressed={focusedAttempt === "all"}
                  className={`chip ${focusedAttempt === "all" ? "active" : ""}`}
                  onClick={() => setFocusedAttempt("all")}
                >
                  All ({attempts.length})
                </button>
                {attempts.map((a) => (
                  <button
                    key={a.attempt_index}
                    type="button"
                    aria-pressed={focusedAttempt === a.attempt_index}
                    className={`chip ${focusedAttempt === a.attempt_index ? "active" : ""}`}
                    onClick={() => setFocusedAttempt(a.attempt_index)}
                  >
                    #{a.attempt_index} {a.accepted ? "✓" : "✕"}
                  </button>
                ))}
              </div>
              <div className="filter-bar" role="group" aria-label="Predicate display mode">
                <button
                  type="button"
                  aria-pressed={predicateScope === "compact"}
                  className={`chip ${predicateScope === "compact" ? "active" : ""}`}
                  onClick={() => setPredicateScope("compact")}
                >
                  Non-Passing Only
                </button>
                <button
                  type="button"
                  aria-pressed={predicateScope === "all"}
                  className={`chip ${predicateScope === "all" ? "active" : ""}`}
                  onClick={() => setPredicateScope("all")}
                >
                  All Predicates
                </button>
              </div>
            </div>
          </div>

          {convergenceSvg}

          {attempts.length === 0 && (
            <div style={{ border: "1px solid #dce2ea", borderRadius: 8, padding: 14, background: "#f8fafc", fontSize: 12.5, color: "#526071" }}>
              No proposal attempt records were captured under {selectedArm} for this task.
            </div>
          )}

          {attempts.length > 0 && displayAttempts.length === 0 && focusedAttempt !== "all" && (
            <div style={{ border: "1px solid #dce2ea", borderRadius: 8, padding: 14, background: "#f8fafc", display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
              <span style={{ fontSize: 12.5, color: "#526071" }}>
                Attempt #{focusedAttempt} does not exist under {selectedArm}.
              </span>
              <button type="button" className="chip active" onClick={() => setFocusedAttempt("all")}>
                Show All Attempts
              </button>
            </div>
          )}

          {displayAttempts.map((att) => {
            const ver = att.verification;
            const passed = ver?.all_hard_passed ?? false;
            const compactMode = predicateScope === "compact";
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
            const diffResult = buildDesignVarDiff(attempts, att);
            const boxes = att.candidate?.routing_boxes || [];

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

                {att.attempt_index > 1 && (!diffResult.resolvedParent || diffResult.diffs.length > 0) && (
                  <div style={{ marginBottom: 10, border: "1px solid #dce2ea", borderRadius: 6, padding: "8px 10px", background: "#f8fafc" }}>
                    <div style={{ fontSize: 11.5, fontWeight: 600, color: "#0f172a", marginBottom: 4 }}>
                      {diffResult.resolvedParent
                        ? `Design Variable Patch Delta vs Parent (${att.parent_hash})`
                        : diffResult.reason || `Parent snapshot unavailable (${att.parent_hash || "none"})`}
                    </div>
                    {diffResult.resolvedParent && (
                      <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                        {diffResult.diffs.map((d) => (
                          <span key={d.key} className="badge badge-neutral mono" style={{ fontSize: 11 }}>
                            {d.key}: {d.prev} {"->"} {d.next}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {(boxes.length > 0 || (suiteSpec?.obstacles && suiteSpec.obstacles.length > 0)) && (
                  <div style={{ marginBottom: 10 }}>
                    <CorridorElevationSvg
                      obstacles={suiteSpec?.obstacles || []}
                      routingBoxes={boxes}
                      clearanceM={Number(suiteSpec?.given?.clearance_m ?? 0.15)}
                      title={`Attempt ${att.attempt_index} 3D AABB Corridor Elevation`}
                    />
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
                  <>
                    {compactMode && (
                      <div style={{ fontSize: 11.5, color: "#526071", marginBottom: 6 }}>
                        Showing {visibleFindings.length} non-passing predicates of {ver.findings.length} total (switch to All Predicates to inspect passing checks).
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
                          {visibleFindings.length === 0 ? (
                            <tr>
                              <td colSpan={7} style={{ textAlign: "center", color: "#526071", padding: 12 }}>
                                {ver.findings.length === 0
                                  ? "No predicate findings recorded for this attempt."
                                  : `No non-passing predicates in this attempt (${ver.findings.length} passing — switch to All Predicates to inspect).`}
                              </td>
                            </tr>
                          ) : visibleFindings.map((f) => (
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
