import React, { useEffect, useMemo, useState } from "react";
import { DatasetStage1View } from "./components/DatasetStage1View";
import { ScoreCostChart } from "./components/ScoreCostChart";
import { TrajectoryReplay } from "./components/TrajectoryReplay";
import { VerifierLab } from "./components/VerifierLab";
import type {
  DatasetAccessStatus,
  EvaluationReport,
  OfficialDevRef,
  PairedTaskComparison,
  SuiteTask,
} from "./types";

type TabId = "ablation" | "replay" | "verifier" | "dataset";

export const App: React.FC = () => {
  const [tab, setTab] = useState<TabId>("ablation");
  const [reports, setReports] = useState<Record<string, EvaluationReport>>({});
  const [activeReportKey, setActiveReportKey] = useState<string>("");
  const [suiteTasks, setSuiteTasks] = useState<SuiteTask[]>([]);
  const [officialRef, setOfficialRef] = useState<OfficialDevRef | null>(null);
  const [datasetStatus, setDatasetStatus] = useState<DatasetAccessStatus | null>(null);
  const [selectedTaskId, setSelectedTaskId] = useState<string>("");
  const [domainFilter, setDomainFilter] = useState<string>("all");
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(true);

  const loadAll = async () => {
    setLoading(true);
    setFetchError(null);
    try {
      const [ablSettled, refSettled, dsSettled] = await Promise.allSettled([
        fetch("/api/ablation"),
        fetch("/api/official-ref"),
        fetch("/api/dataset-status"),
      ]);
      if (ablSettled.status !== "fulfilled") {
        throw new Error(`Unable to fetch /api/ablation: ${String(ablSettled.reason)}`);
      }
      const ablRes = ablSettled.value;
      if (!ablRes.ok) throw new Error(`/api/ablation HTTP ${ablRes.status}`);
      const ablData = await ablRes.json();
      const loadedReports: Record<string, EvaluationReport> = ablData.reports || {};
      setReports(loadedReports);
      const keys = Object.keys(loadedReports);
      const preferred = keys.find((k) => k.includes("live")) || keys[0] || "";
      setActiveReportKey(preferred);
      const firstReport = preferred ? loadedReports[preferred] : undefined;
      if (firstReport?.paired_tasks?.length) {
        setSelectedTaskId(firstReport.paired_tasks[0].task_id);
      }
      setSuiteTasks(ablData.suite?.tasks || []);

      if (refSettled.status === "fulfilled" && refSettled.value.ok) {
        try {
          setOfficialRef(await refSettled.value.json());
        } catch {
          setOfficialRef(null);
        }
      }
      if (dsSettled.status === "fulfilled" && dsSettled.value.ok) {
        try {
          setDatasetStatus(await dsSettled.value.json());
        } catch {
          setDatasetStatus(null);
        }
      }
    } catch (err) {
      setFetchError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadAll();
  }, []);

  const activeReport: EvaluationReport | undefined = reports[activeReportKey];

  const filteredTasks: PairedTaskComparison[] = useMemo(() => {
    if (!activeReport) return [];
    if (domainFilter === "all") return activeReport.paired_tasks;
    return activeReport.paired_tasks.filter((t) => t.domain === domainFilter);
  }, [activeReport, domainFilter]);

  const selectedTask: PairedTaskComparison | undefined = useMemo(() => {
    if (!activeReport) return undefined;
    if (tab === "ablation") {
      return filteredTasks.find((t) => t.task_id === selectedTaskId) || filteredTasks[0];
    }
    return activeReport.paired_tasks.find((t) => t.task_id === selectedTaskId) || activeReport.paired_tasks[0];
  }, [activeReport, filteredTasks, selectedTaskId, tab]);

  const selectedAttemptMatch = useMemo(() => {
    const atts = selectedTask?.checkable_harness.attempts || [];
    const targetHash = selectedTask?.checkable_harness.selected_candidate_hash;
    if (!atts.length) return { attempt: undefined, mismatch: Boolean(selectedTask && targetHash) };
    const exact = atts.find((a) => a.accepted && a.candidate_hash === targetHash);
    if (exact) return { attempt: exact, mismatch: false };
    return { attempt: undefined, mismatch: true };
  }, [selectedTask]);
  const selectedAttempt = selectedAttemptMatch.attempt;
  const telemetryMismatch = selectedAttemptMatch.mismatch;
  const allFindings = selectedAttempt?.verification?.findings || [];
  const hardLedgerFindings = useMemo(() => {
    const rank = (s: string) => (s === "fail" ? 0 : s === "unknown" ? 1 : 2);
    return allFindings
      .filter((f) => !f.is_auxiliary && !f.predicate_id.startsWith("FORMULA_"))
      .slice()
      .sort((a, b) => {
        const hardA = a.hard_or_soft === "hard" ? 0 : 1;
        const hardB = b.hard_or_soft === "hard" ? 0 : 1;
        if (hardA !== hardB) return hardA - hardB;
        return rank(a.status) - rank(b.status);
      });
  }, [allFindings]);
  const auxFindings = useMemo(
    () => allFindings.filter((f) => f.is_auxiliary || f.predicate_id.startsWith("FORMULA_")),
    [allFindings]
  );

  return (
    <div>
      <header className="topbar">
        <div className="brand-group">
          <svg
            className="brand-mark"
            viewBox="0 0 30 30"
            fill="none"
            aria-hidden="true"
          >
            <circle cx="13" cy="15" r="10.5" stroke="currentColor" strokeWidth="2" />
            <path d="M2.5 15h21" stroke="currentColor" strokeWidth="2" />
            <path d="M22.5 9.5 27.5 15l-5 5.5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <span className="brand-title">Checkable PLE Harness Workbench</span>
        </div>

        <nav className="nav-tabs" aria-label="Workbench views">
          {(
            [
              ["ablation", "Ablation Overview"],
              ["replay", "Trajectory Replay"],
              ["verifier", "Physics Verifier Lab"],
              ["dataset", "Dataset & Stage 1"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              aria-current={tab === id ? "page" : undefined}
              className={`nav-tab ${tab === id ? "active" : ""}`}
              onClick={() => setTab(id)}
            >
              {label}
            </button>
          ))}
        </nav>

        <div className="topbar-right">
          {Object.keys(reports).length > 0 && (
            <select
              className="select-pill"
              aria-label="Select evaluation run"
              value={activeReportKey}
              onChange={(e) => setActiveReportKey(e.target.value)}
            >
              {Object.entries(reports).map(([k, r]) => (
                <option key={k} value={k}>
                  {r.provenance === "LIVE_MODEL_PAIRED_ABLATION"
                    ? `LIVE: ${r.model}`
                    : `FAULT INJECTION: ${r.model.split(" ")[0]}`}
                </option>
              ))}
            </select>
          )}
        </div>
      </header>

      <main className="shell">
        {fetchError && (
          <div className="provenance-strip" style={{ borderColor: "#c5221f", background: "#fce8e6" }}>
            <span style={{ color: "#c5221f", fontWeight: 600 }}>
              Failed to load real evaluation artifacts: {fetchError}
            </span>
            <button type="button" className="btn" onClick={() => void loadAll()}>
              Retry Connection
            </button>
          </div>
        )}

        {activeReport && (
          <div className="provenance-strip">
            <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", minWidth: 0 }}>
              <span
                className={`badge ${
                  activeReport.provenance === "LIVE_MODEL_PAIRED_ABLATION"
                    ? "badge-live"
                    : "badge-sim"
                }`}
              >
                {activeReport.provenance}
              </span>
              <span className="badge badge-neutral">{activeReport.dataset_label}</span>
              <span style={{ color: "#526071", fontSize: 12 }}>
                Model: <strong style={{ color: "#0f172a" }}>{activeReport.model}</strong> · Budget:{" "}
                <strong className="tabular">{activeReport.call_budget}</strong> · Run:{" "}
                <span className="mono">{activeReport.created_utc}</span>
              </span>
            </div>
            <span className="badge badge-sim badge-compact">
              HF Dev:{" "}
              {datasetStatus?.official_dev_set_accessible_now
                ? "Connected (29 Ready)"
                : datasetStatus?.hf_gated_eval_yaml_http_status === 401
                ? "Gated 401 (Needs HF_TOKEN)"
                : datasetStatus
                ? `Unavailable (${datasetStatus.hf_gated_eval_yaml_http_status ?? "offline"})`
                : "Probe Unavailable"}
            </span>
          </div>
        )}

        {loading && !activeReport ? (
          <div className="panel">
            <div className="panel-body">Loading paired ablation telemetry...</div>
          </div>
        ) : !loading && !activeReport && (tab === "ablation" || tab === "replay") ? (
          <div className="panel">
            <div className="panel-body" style={{ color: "#526071", display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
              <span>
                {fetchError
                  ? `Unable to load paired ablation telemetry (${fetchError}).`
                  : "No paired ablation reports available under results/. Run .venv/bin/python scripts/run_ablation.py."}
              </span>
              <button type="button" className="btn" onClick={() => void loadAll()}>
                Reload Reports
              </button>
            </div>
          </div>
        ) : (
          <div className="workspace-grid">
            <section className="main-col">
              {tab === "ablation" && activeReport && (
                <>
                  {/* 3-Arm Summary Strip */}
                  <div className="panel">
                    <div className="kpi-grid">
                      {(
                        [
                          ["direct_answer", "Direct Answer (1-Shot Baseline)"],
                          ["blind_retry", `Blind Retry (Max ${activeReport.call_budget} Calls)`],
                          ["checkable_harness", `Checkable Harness (Max ${activeReport.call_budget} Calls)`],
                        ] as const
                      ).map(([armKey, title]) => {
                        const m = activeReport.arms[armKey];
                        if (!m) return null;
                        return (
                          <div key={armKey} className="kpi-cell">
                            <div className="kpi-arm-label">{title}</div>
                            <div className="kpi-score-row">
                              <span
                                className="kpi-score tabular"
                                style={{ color: armKey === "checkable_harness" ? "#0b57d0" : "#0f172a" }}
                              >
                                {m.mean_score.toFixed(4)}
                              </span>
                              <span className="badge badge-neutral tabular">
                                {m.solved_count}/{m.tasks_total} solved ({(m.pass_rate * 100).toFixed(1)}%)
                              </span>
                            </div>
                            <div className="kpi-meta tabular">
                              <span>Repaired: <strong style={{ color: "#137333" }}>{m.repaired_count}</strong></span>
                              <span>Broken: <strong style={{ color: m.broken_count > 0 ? "#c5221f" : "#0f172a" }}>{m.broken_count}</strong></span>
                              <span>Timeouts: <strong>{m.timeout_count}</strong></span>
                              <span>Calls: <strong>{m.total_calls}</strong></span>
                              <span>Tokens: <strong>{m.total_tokens.toLocaleString()}</strong></span>
                              <span>Cost: <strong>${m.total_cost_usd.toFixed(4)}</strong></span>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>

                  {/* Focal Charts */}
                  <ScoreCostChart report={activeReport} />

                  {/* Paired Task Comparison Matrix */}
                  <div className="panel">
                    <div className="panel-header" style={{ flexWrap: "wrap" }}>
                      <div>
                        <h3 className="panel-title">Paired Per-Task Ablation Matrix</h3>
                        <p className="panel-subtitle">Click any row to inspect signed constraint margins and repair certificates</p>
                      </div>
                      <div className="filter-bar">
                        {["all", "structural", "civil", "electrical", "mechanical"].map((d) => (
                          <button
                            key={d}
                            type="button"
                            aria-pressed={domainFilter === d}
                            className={`chip ${domainFilter === d ? "active" : ""}`}
                            onClick={() => setDomainFilter(d)}
                          >
                            {d === "all" ? "All Disciplines" : d}
                          </button>
                        ))}
                      </div>
                    </div>

                    <div className="table-wrap">
                      <table>
                        <thead>
                          <tr>
                            <th>Task</th>
                            <th>Domain</th>
                            <th>Direct</th>
                            <th>Blind Retry</th>
                            <th>Checkable Harness</th>
                            <th>Delta vs Blind</th>
                            <th>Outcome Tag</th>
                          </tr>
                        </thead>
                        <tbody>
                          {filteredTasks.map((t) => {
                            const isSelected = t.task_id === selectedTask?.task_id;
                            const lowObjPassed =
                              t.checkable_harness.final_passed &&
                              t.checkable_harness.objective_O_prime < 0.05;
                            return (
                              <tr
                                key={t.task_id}
                                className={`clickable-row ${isSelected ? "selected-row" : ""}`}
                                onClick={() => setSelectedTaskId(t.task_id)}
                              >
                                <td className="mono">
                                  <button
                                    type="button"
                                    aria-pressed={isSelected}
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      setSelectedTaskId(t.task_id);
                                    }}
                                    style={{
                                      background: "none",
                                      border: "none",
                                      padding: 0,
                                      font: "inherit",
                                      color: isSelected ? "#0b57d0" : "inherit",
                                      fontWeight: isSelected ? 700 : 500,
                                      cursor: "pointer",
                                      textAlign: "left",
                                    }}
                                  >
                                    {t.task_id}
                                  </button>
                                </td>
                                <td style={{ textTransform: "capitalize" }}>{t.domain}</td>
                                <td className="tabular">{t.direct_answer.official_score.toFixed(3)}</td>
                                <td className="tabular">{t.blind_retry.official_score.toFixed(3)}</td>
                                <td className="tabular" style={{ fontWeight: 700, color: "#0b57d0" }}>
                                  {t.checkable_harness.official_score.toFixed(3)}
                                </td>
                                <td
                                  className="tabular"
                                  style={{
                                    fontWeight: 600,
                                    color:
                                      t.harness_vs_blind_delta > 0.001
                                        ? "#137333"
                                        : t.harness_vs_blind_delta < -0.001
                                        ? "#c5221f"
                                        : "#526071",
                                  }}
                                >
                                  {t.harness_vs_blind_delta >= 0 ? "+" : ""}
                                  {t.harness_vs_blind_delta.toFixed(3)}
                                </td>
                                <td>
                                  <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
                                    {t.checkable_harness.repaired && (
                                      <span className="badge badge-live">PASS · Repaired</span>
                                    )}
                                    {t.blind_regressed && (
                                      <span className="badge badge-fail">Blind Regressed</span>
                                    )}
                                    {t.checkable_harness.final_passed &&
                                      !t.checkable_harness.repaired &&
                                      !lowObjPassed && (
                                        <span className="badge badge-info">
                                          {t.checkable_harness.calls_used === 1
                                            ? "PASS · 1-Shot"
                                            : `PASS · ${t.checkable_harness.calls_used} calls`}
                                        </span>
                                      )}
                                    {lowObjPassed && (
                                      <span
                                        className="badge badge-sim"
                                        title="Hard gates passed (G=1), but candidate picked a naive objective (O' < 0.05)."
                                      >
                                        G=1 · O&#39;={t.checkable_harness.objective_O_prime.toFixed(2)}
                                      </span>
                                    )}
                                    {!t.checkable_harness.final_passed && (
                                      <span className="badge badge-sim">
                                        FAIL · {t.checkable_harness.failure_mode}
                                      </span>
                                    )}
                                  </div>
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </>
              )}

              {tab === "replay" && activeReport && (
                <TrajectoryReplay
                  report={activeReport}
                  selectedTask={selectedTask}
                  suiteTasks={suiteTasks}
                  onSelectTask={setSelectedTaskId}
                />
              )}

              {tab === "verifier" && <VerifierLab suiteTasks={suiteTasks} />}

              {tab === "dataset" && (
                <DatasetStage1View
                  datasetStatus={datasetStatus}
                  officialRef={officialRef}
                  suiteCount={suiteTasks.length}
                  hasLoadedReports={Object.keys(reports).length > 0}
                />
              )}
            </section>

            {/* Right Sticky Inspector Rail (360px) */}
            <aside className="rail-col">
              <div className="panel">
                <div className="panel-header">
                  <div>
                    <h3 className="panel-title">Verification Inspector</h3>
                    <p className="panel-subtitle">Selected task constraint ledger &amp; repair state</p>
                  </div>
                </div>
                <div className="panel-body">
                  {selectedTask ? (
                    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                      <div>
                        <div className="mono" style={{ fontSize: 12.5, fontWeight: 700 }}>
                          {selectedTask.task_id}
                        </div>
                        <div style={{ fontSize: 12, color: "#526071", marginTop: 2 }}>
                          {selectedTask.title}
                        </div>
                      </div>

                      <div
                        style={{
                          display: "grid",
                          gridTemplateColumns: "1fr 1fr",
                          gap: 8,
                          background: "#f7f8fa",
                          border: "1px solid #dce2ea",
                          borderRadius: 6,
                          padding: 10,
                        }}
                        className="tabular"
                      >
                        <div>
                          <div style={{ fontSize: 11, color: "#526071" }}>Local Score s</div>
                          <div style={{ fontSize: 18, fontWeight: 700, color: "#0b57d0" }}>
                            {selectedTask.checkable_harness.official_score.toFixed(4)}
                          </div>
                        </div>
                        <div>
                          <div style={{ fontSize: 11, color: "#526071" }}>G / p / O&#39;</div>
                          <div style={{ fontSize: 15, fontWeight: 700 }}>
                            G={selectedTask.checkable_harness.hard_gate_G} · p={selectedTask.checkable_harness.p_fraction.toFixed(2)} · O&#39;={selectedTask.checkable_harness.objective_O_prime.toFixed(2)}
                          </div>
                        </div>
                      </div>

                      {selectedTask.checkable_harness.hard_gate_G === 1 &&
                        selectedTask.checkable_harness.objective_O_prime < 0.05 && (
                          <div
                            style={{
                              background: "#fef7e0",
                              border: "1px solid #f5d67b",
                              borderRadius: 6,
                              padding: "7px 9px",
                              fontSize: 11.5,
                              color: "#7c4700",
                            }}
                          >
                            All hard constraints pass (G=1), but recorded optimization objective O&#39;={selectedTask.checkable_harness.objective_O_prime.toFixed(2)} reflects a baseline solution; score reflects s = 0.4p + 0.6G·O&#39;.
                          </div>
                        )}

                      {selectedAttempt?.verification && (
                        <div>
                          <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "#526071", marginBottom: 4 }} className="tabular">
                            <span>Hard Ledger Pass Ratio</span>
                            <strong>
                              {selectedAttempt.verification.hard_passed}/{selectedAttempt.verification.hard_total} hard
                            </strong>
                          </div>
                          <div style={{ height: 6, background: "#eff2f6", borderRadius: 999, overflow: "hidden", border: "1px solid #dce2ea" }}>
                            <div
                              style={{
                                height: "100%",
                                width: `${
                                  selectedAttempt.verification.hard_total > 0
                                    ? (selectedAttempt.verification.hard_passed / selectedAttempt.verification.hard_total) * 100
                                    : 0
                                }%`,
                                background: selectedAttempt.verification.all_hard_passed ? "#137333" : "#0b57d0",
                              }}
                            />
                          </div>
                        </div>
                      )}

                      <div>
                        <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>
                          Checkable Harness Incumbent Ledger (Attempt {selectedAttempt?.attempt_index ?? "—"} of {selectedTask.checkable_harness.calls_used} calls)
                        </div>
                        {telemetryMismatch && (
                          <div
                            style={{
                              background: "#fce8e6",
                              border: "1px solid #f2b8b5",
                              borderRadius: 6,
                              padding: "8px 10px",
                              fontSize: 11.5,
                              color: "#c5221f",
                              marginBottom: 8,
                            }}
                          >
                            Telemetry inconsistency: retained candidate hash{" "}
                            <span className="mono">{selectedTask.checkable_harness.selected_candidate_hash}</span> was not found among accepted attempts.
                          </div>
                        )}
                        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                          {hardLedgerFindings.map((f) => (
                            <div
                              key={f.predicate_id}
                              style={{
                                border: "1px solid #dce2ea",
                                borderRadius: 6,
                                padding: "7px 9px",
                                fontSize: 12,
                              }}
                            >
                              <div className="rail-predicate-head">
                                <span className="mono rail-predicate-id">{f.predicate_id}</span>
                                <span
                                  className={`badge ${
                                    f.status === "pass"
                                      ? "badge-live"
                                      : f.hard_or_soft === "soft" || f.status === "unknown"
                                      ? "badge-sim"
                                      : "badge-fail"
                                  }`}
                                >
                                  {f.hard_or_soft === "soft" && f.status !== "pass" ? "soft warn" : f.status.toUpperCase()}
                                </span>
                              </div>
                              <div className="mono rail-predicate-meta">
                                exp: {f.expected.replace(/`/g, "")} | obs: {f.observed.replace(/`/g, "")}
                              </div>
                            </div>
                          ))}

                          {auxFindings.length > 0 && (
                            <>
                              <div className="inspector-section-label">
                                Auxiliary Formula Diagnostics ({auxFindings.length}, outside p)
                              </div>
                              {auxFindings.map((f) => (
                                <div
                                  key={f.predicate_id}
                                  style={{
                                    border: "1px dashed #dce2ea",
                                    borderRadius: 6,
                                    padding: "6px 8px",
                                    fontSize: 11.5,
                                    background: "#f8fafc",
                                  }}
                                >
                                  <div className="rail-predicate-head">
                                    <span className="mono rail-predicate-id">{f.predicate_id}</span>
                                    <span
                                      className={`badge ${
                                        f.status === "pass" ? "badge-live" : "badge-sim"
                                      }`}
                                    >
                                      {f.status === "pass" ? "PASS" : "SOFT WARN"}
                                    </span>
                                  </div>
                                  <div className="mono rail-predicate-meta">
                                    exp: {f.expected.replace(/`/g, "")} | obs: {f.observed.replace(/`/g, "")}
                                  </div>
                                </div>
                              ))}
                            </>
                          )}
                        </div>
                      </div>

                      <button
                        type="button"
                        className="btn btn-primary"
                        onClick={() => {
                          setSelectedTaskId(selectedTask.task_id);
                          setTab("replay");
                        }}
                      >
                        Open Full Attempt Replay
                      </button>
                    </div>
                  ) : (
                    <div style={{ color: "#526071", fontSize: 12.5 }}>
                      Select a task from the matrix to inspect its deterministic verification findings.
                    </div>
                  )}
                </div>
              </div>

              {/* Official Reference Anchor */}
              {officialRef && (
                <div className="panel">
                  <div className="panel-header">
                    <h3 className="panel-title">Official PLE Context</h3>
                    <span className="badge badge-neutral">85 Tasks</span>
                  </div>
                  <div className="panel-body" style={{ fontSize: 12, color: "#526071", display: "flex", flexDirection: "column", gap: 6 }}>
                    <div>
                      Submission Target: <span className="mono" style={{ color: "#0f172a" }}>google-cloud/gemini-4-neon</span>
                    </div>
                    <div className="tabular">
                      Official Template ({officialRef.reference_model_api}):{" "}
                      <strong style={{ color: "#0f172a" }}>{officialRef.mean_reward.toFixed(4)}</strong> on 29 public dev tasks
                    </div>
                    <div>
                      Kaggle Deadline: <strong style={{ color: "#0f172a" }}>2027-01-05 23:59 UTC</strong> ($400k pool)
                    </div>
                    {activeReport && (
                      <div className="mono" style={{ fontSize: 11, borderTop: "1px solid #dce2ea", paddingTop: 6, marginTop: 2 }}>
                        Checker v{activeReport.checker_version} · Local suite: {activeReport.paired_tasks.length}/{suiteTasks.length || 16} · Official evaluated:{" "}
                        {datasetStatus?.official_dev_eval
                          ? `${datasetStatus.official_dev_eval.official_dev_tasks_evaluated}/${officialRef.task_count}`
                          : `unknown/${officialRef.task_count}`}
                      </div>
                    )}
                  </div>
                </div>
              )}
            </aside>
          </div>
        )}
      </main>
    </div>
  );
};
