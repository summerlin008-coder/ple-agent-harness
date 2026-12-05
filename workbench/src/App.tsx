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
      const [ablRes, refRes, dsRes] = await Promise.all([
        fetch("/api/ablation"),
        fetch("/api/official-ref"),
        fetch("/api/dataset-status"),
      ]);
      if (!ablRes.ok) throw new Error(`/api/ablation HTTP ${ablRes.status}`);
      const ablData = await ablRes.json();
      const loadedReports: Record<string, EvaluationReport> = ablData.reports || {};
      setReports(loadedReports);
      const keys = Object.keys(loadedReports);
      const preferred =
        keys.find((k) => k.includes("live")) || keys[0] || "";
      setActiveReportKey(preferred);
      const firstReport = preferred ? loadedReports[preferred] : undefined;
      if (firstReport?.paired_tasks?.length) {
        setSelectedTaskId(firstReport.paired_tasks[0].task_id);
      }
      setSuiteTasks(ablData.suite?.tasks || []);
      if (refRes.ok) setOfficialRef(await refRes.json());
      if (dsRes.ok) setDatasetStatus(await dsRes.json());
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
    return (
      activeReport.paired_tasks.find((t) => t.task_id === selectedTaskId) ||
      activeReport.paired_tasks[0]
    );
  }, [activeReport, selectedTaskId]);

  const selectedAttempt = selectedTask?.checkable_harness.attempts?.slice(-1)[0];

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
            <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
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
              <span style={{ color: "#526071" }}>
                Model: <strong style={{ color: "#0f172a" }}>{activeReport.model}</strong> | Budget:{" "}
                <strong className="tabular">{activeReport.call_budget}</strong> calls | Run UTC:{" "}
                <span className="mono">{activeReport.created_utc}</span>
              </span>
            </div>
            <span className="badge badge-sim">
              Official HF Dev Set: {datasetStatus?.official_dev_set_accessible_now ? "Connected" : "Gated HTTP 401 (Requires HF_TOKEN)"}
            </span>
          </div>
        )}

        {loading && !activeReport ? (
          <div className="panel">
            <div className="panel-body">Loading paired ablation telemetry...</div>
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
                            return (
                              <tr
                                key={t.task_id}
                                className={`clickable-row ${isSelected ? "selected-row" : ""}`}
                                onClick={() => setSelectedTaskId(t.task_id)}
                              >
                                <td className="mono">{t.task_id}</td>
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
                                      <span className="badge badge-live">Repaired</span>
                                    )}
                                    {t.blind_regressed && (
                                      <span className="badge badge-fail">Blind Regressed</span>
                                    )}
                                    {t.checkable_harness.final_passed && !t.checkable_harness.repaired && (
                                      <span className="badge badge-info">1-Pass Verified</span>
                                    )}
                                    {!t.checkable_harness.final_passed && (
                                      <span className="badge badge-sim">{t.checkable_harness.failure_mode}</span>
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
                  onSelectTask={setSelectedTaskId}
                />
              )}

              {tab === "verifier" && <VerifierLab suiteTasks={suiteTasks} />}

              {tab === "dataset" && (
                <DatasetStage1View datasetStatus={datasetStatus} officialRef={officialRef} />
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
                          <div style={{ fontSize: 11, color: "#526071" }}>Harness Score s</div>
                          <div style={{ fontSize: 18, fontWeight: 700, color: "#0b57d0" }}>
                            {selectedTask.checkable_harness.official_score.toFixed(4)}
                          </div>
                        </div>
                        <div>
                          <div style={{ fontSize: 11, color: "#526071" }}>Hard Gate / p</div>
                          <div style={{ fontSize: 18, fontWeight: 700 }}>
                            G={selectedTask.checkable_harness.hard_gate_G} ({selectedTask.checkable_harness.p_fraction.toFixed(2)})
                          </div>
                        </div>
                      </div>

                      <div>
                        <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>
                          Final Attempt Predicates ({selectedTask.checkable_harness.calls_used} calls)
                        </div>
                        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                          {(selectedAttempt?.verification?.findings || []).map((f) => (
                            <div
                              key={f.predicate_id}
                              style={{
                                border: "1px solid #dce2ea",
                                borderRadius: 6,
                                padding: "7px 9px",
                                fontSize: 12,
                              }}
                            >
                              <div style={{ display: "flex", justifyContent: "space-between", gap: 6 }}>
                                <span className="mono" style={{ fontWeight: 600 }}>{f.predicate_id}</span>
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
                              </div>
                              <div style={{ fontSize: 11.5, color: "#526071", marginTop: 3 }} className="mono">
                                exp: {f.expected} | obs: {f.observed}
                              </div>
                            </div>
                          ))}
                        </div>
                      </div>

                      <button
                        type="button"
                        className="btn btn-primary"
                        onClick={() => setTab("replay")}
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
