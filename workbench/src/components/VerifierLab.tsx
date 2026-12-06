import React, { useEffect, useRef, useState } from "react";
import type { ConflictCertificate, RoutingBox, SuiteTask, VerificationReport } from "../types";
import { CorridorElevationSvg } from "./CorridorElevationSvg";

interface Props {
  suiteTasks: SuiteTask[];
}

interface VerifyResponse {
  task_id: string;
  verification: VerificationReport;
  ple_score: { p: number; G: number; O_prime: number; s: number };
  conflict_certificate: ConflictCertificate | null;
}

const PRESETS: Record<string, { label: string; taskId: string; payload: Record<string, unknown> }> = {
  cantilever_unit_slip: {
    label: "Factor-of-12 ft/in Slip",
    taskId: "struct-seismic-cantilever-beam",
    payload: {
      claims: [
        {
          step_id: "S1",
          variable: "M_u",
          value: 182.4,
          unit: "kip*in",
          formula: "((w_u * L^2 / 2) + P_u * L) * 12",
          inputs_used: { w_u: 1.2, L: 12.0, P_u: 8.0 },
        },
        { step_id: "S2", variable: "V_u", value: 22.4, unit: "kips" },
        { step_id: "S3", variable: "Z_req", value: 48.64, unit: "in^3" },
        { step_id: "S4", variable: "Z_x", value: 54.0, unit: "in^3" },
        { step_id: "S5", variable: "I_x", value: 810.0, unit: "in^4" },
        { step_id: "S6", variable: "delta_in", value: 0.3951, unit: "in" },
        { step_id: "S7", variable: "weight_plf", value: 44.0, unit: "plf" },
      ],
      design_variables: {
        M_u: 182.4,
        V_u: 22.4,
        Z_req: 48.64,
        Z_x: 54.0,
        I_x: 810.0,
        delta_in: 0.3951,
        weight_plf: 44.0,
      },
      deliverables_written: ["output/cantilever_check.json"],
    },
  },
  mep_clash: {
    label: "3D MEP AABB Clash",
    taskId: "mech-mep-routing-no-clash",
    payload: {
      claims: [
        { step_id: "S1", variable: "chw_z0", value: 2.8, unit: "m" },
        { step_id: "S2", variable: "tray_z0", value: 3.22, unit: "m" },
        { step_id: "S3", variable: "z_sum_m", value: 6.02, unit: "m" },
      ],
      design_variables: { chw_z0: 2.8, tray_z0: 3.22, z_sum_m: 6.02 },
      routing_boxes: [
        { id: "chw_main", system: "chw", x0: 0.0, y0: 0.3, z0: 2.8, x1: 10.0, y1: 0.8, z1: 3.3 },
        { id: "tray_main", system: "tray", x0: 0.0, y0: 2.5, z0: 3.22, x1: 10.0, y1: 3.1, z1: 3.47 },
      ],
      deliverables_written: ["output/mep_routing.json"],
    },
  },
  mep_clean: {
    label: "3D MEP Clean Clearance",
    taskId: "mech-mep-routing-no-clash",
    payload: {
      claims: [
        { step_id: "S1", variable: "chw_z0", value: 3.22, unit: "m" },
        { step_id: "S2", variable: "tray_z0", value: 3.22, unit: "m" },
        { step_id: "S3", variable: "z_sum_m", value: 6.44, unit: "m" },
      ],
      design_variables: { chw_z0: 3.22, tray_z0: 3.22, z_sum_m: 6.44 },
      routing_boxes: [
        { id: "chw_main", system: "chw", x0: 0.0, y0: 0.3, z0: 3.22, x1: 10.0, y1: 0.8, z1: 3.72 },
        { id: "tray_main", system: "tray", x0: 0.0, y0: 2.5, z0: 3.22, x1: 10.0, y1: 3.1, z1: 3.47 },
      ],
      deliverables_written: ["output/mep_routing.json"],
    },
  },
  pressure_gauge_trap: {
    label: "Gauge vs Absolute Pressure Trap",
    taskId: "mech-pressure-vessel-relief",
    payload: {
      claims: [
        { step_id: "S1", variable: "P_des_psia", value: 150.0, unit: "psig", pressure_mode: "gauge" },
        { step_id: "S2", variable: "t_req_in", value: 0.2451, unit: "in" },
        { step_id: "S3", variable: "t_nom_in", value: 0.250, unit: "in" },
      ],
      design_variables: { P_des_psia: 150.0, t_req_in: 0.2451, t_nom_in: 0.250 },
      deliverables_written: ["output/vessel_ug27.json"],
    },
  },
};

export const VerifierLab: React.FC<Props> = ({ suiteTasks }) => {
  const [presetKey, setPresetKey] = useState<string>("cantilever_unit_slip");
  const [taskId, setTaskId] = useState<string>(PRESETS.cantilever_unit_slip.taskId);
  const [jsonText, setJsonText] = useState<string>(
    JSON.stringify(PRESETS.cantilever_unit_slip.payload, null, 2)
  );
  const [result, setResult] = useState<VerifyResponse | null>(null);
  const [verifiedSnapshot, setVerifiedSnapshot] = useState<{ taskId: string; jsonText: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const reqSeqRef = useRef(0);

  const runVerification = async (targetTaskId = taskId, rawJson = jsonText) => {
    const seq = ++reqSeqRef.current;
    setLoading(true);
    setError(null);
    try {
      const parsed = JSON.parse(rawJson);
      const res = await fetch("/api/verify", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ task_id: targetTaskId, candidate: parsed }),
      });
      const data = await res.json();
      if (seq !== reqSeqRef.current) return;
      if (!res.ok) {
        throw new Error(data.error || `HTTP ${res.status}`);
      }
      setResult(data);
      setVerifiedSnapshot({ taskId: targetTaskId, jsonText: rawJson });
    } catch (err) {
      if (seq !== reqSeqRef.current) return;
      setResult(null);
      setVerifiedSnapshot(null);
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (seq === reqSeqRef.current) {
        setLoading(false);
      }
    }
  };

  const isStale =
    verifiedSnapshot !== null &&
    (verifiedSnapshot.taskId !== taskId || verifiedSnapshot.jsonText !== jsonText);

  useEffect(() => {
    void runVerification(
      PRESETS.cantilever_unit_slip.taskId,
      JSON.stringify(PRESETS.cantilever_unit_slip.payload, null, 2)
    );
  }, []);

  const handlePresetChange = (key: string) => {
    setPresetKey(key);
    const p = PRESETS[key];
    setTaskId(p.taskId);
    const formatted = JSON.stringify(p.payload, null, 2);
    setJsonText(formatted);
    void runVerification(p.taskId, formatted);
  };

  const activeSpec = suiteTasks.find((t) => t.id === taskId);
  let liveBoxes: RoutingBox[] = [];
  try {
    const parsedPreview = JSON.parse(jsonText);
    if (Array.isArray(parsedPreview?.routing_boxes)) {
      liveBoxes = parsedPreview.routing_boxes;
    }
  } catch {
    liveBoxes = [];
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div className="panel">
        <div className="panel-header" style={{ flexWrap: "wrap" }}>
          <div>
            <h3 className="panel-title">Live Deterministic Physics &amp; Dimensional Verifier Lab</h3>
            <p className="panel-subtitle">
              Mutate any unit, formula, or 3D bounding-box coordinate and run ple_checkable.verifier in real time
            </p>
          </div>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
            {Object.entries(PRESETS).map(([k, p]) => (
              <button
                key={k}
                type="button"
                aria-pressed={presetKey === k}
                className={`chip ${presetKey === k ? "active" : ""}`}
                onClick={() => handlePresetChange(k)}
              >
                {p.label}
              </button>
            ))}
          </div>
        </div>

        <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 16 }}>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))", gap: 16 }}>
            <div>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginBottom: 8, flexWrap: "wrap" }}>
                <label style={{ fontWeight: 600, fontSize: 12.5 }}>Target Suite Task</label>
                <select
                  className="select-pill"
                  aria-label="Target Suite Task"
                  value={taskId}
                  onChange={(e) => setTaskId(e.target.value)}
                >
                  {suiteTasks.map((t) => (
                    <option key={t.id} value={t.id}>
                      [{t.domain}] {t.id}
                    </option>
                  ))}
                </select>
              </div>
              {activeSpec && (
                <p style={{ fontSize: 12, color: "#526071", margin: "0 0 10px" }}>
                  {activeSpec.prompt.replace(/`/g, "")}
                </p>
              )}
              <textarea
                className="textarea-well"
                aria-label="Candidate JSON payload"
                value={jsonText}
                onChange={(e) => setJsonText(e.target.value)}
              />
              <div style={{ marginTop: 10, display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={loading}
                  onClick={() => void runVerification()}
                >
                  {loading ? "Verifying..." : "Run Deterministic Verifier"}
                </button>
                <span role="status" aria-live="polite" style={{ fontSize: 12, color: error ? "#c5221f" : "#526071" }}>
                  {loading
                    ? "Running live Python physics verifier..."
                    : error
                    ? `Verification failed: ${error}`
                    : result
                    ? `Verified ${result.verification.hard_passed}/${result.verification.hard_total} hard constraints (G=${result.ple_score.G}, s=${result.ple_score.s.toFixed(4)})`
                    : ""}
                </span>
              </div>
            </div>

            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              {(liveBoxes.length > 0 || (activeSpec?.obstacles && activeSpec.obstacles.length > 0)) && (
                <CorridorElevationSvg
                  obstacles={activeSpec?.obstacles || []}
                  routingBoxes={liveBoxes}
                  clearanceM={Number(activeSpec?.given?.clearance_m ?? 0.15)}
                  title="Live 3D AABB Corridor Geometry Preview"
                />
              )}

              {result ? (
                <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                  {isStale && (
                    <div
                      role="status"
                      style={{
                        background: "#fef7e0",
                        border: "1px solid #f5d67b",
                        borderRadius: 6,
                        padding: "8px 10px",
                        fontSize: 12,
                        color: "#7c4700",
                        fontWeight: 600,
                      }}
                    >
                      Stale Result: task or JSON modified since last verification — click Run Deterministic Verifier to re-verify.
                    </div>
                  )}
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
                    <span className={`badge ${result.verification.all_hard_passed ? "badge-live" : "badge-fail"}`}>
                      {result.verification.all_hard_passed ? "ALL HARD CONSTRAINTS PASS" : "VIOLATIONS DETECTED"}
                    </span>
                    <span className="badge badge-info tabular">
                      p={result.ple_score.p.toFixed(3)} | G={result.ple_score.G} | O&#39;={result.ple_score.O_prime.toFixed(3)} | s={result.ple_score.s.toFixed(4)}
                    </span>
                  </div>

                  {result.conflict_certificate ? (
                    <div>
                      <div style={{ fontSize: 12, fontWeight: 600, color: "#0b57d0", marginBottom: 4 }}>
                        Generated ConflictCertificate (Diagnostic Preview)
                      </div>
                      <pre className="code-well" style={{ margin: 0 }}>
                        {result.conflict_certificate.repair_instruction.replace(/`/g, "")}
                      </pre>
                    </div>
                  ) : result.verification.all_hard_passed && result.verification.unknown_count === 0 ? (
                    <div
                      style={{
                        background: "#e6f4ea",
                        border: "1px solid #b7dfbf",
                        borderRadius: 6,
                        padding: 12,
                        fontSize: 12.5,
                        color: "#137333",
                      }}
                    >
                      All hard physical invariants, dimensional checks, and clearance bounds verified (G=1, unknown=0).
                    </div>
                  ) : (
                    <div className="code-well">No repair certificate returned; inspect individual table findings below.</div>
                  )}
                </div>
              ) : error ? (
                <div style={{ background: "#fce8e6", border: "1px solid #f4b7b2", borderRadius: 6, padding: 12, fontSize: 12.5, color: "#a50e0e" }}>
                  Verification error: {error}
                </div>
              ) : (
                <div style={{ color: "#526071" }}>Run the verifier to inspect signed margins and certificates.</div>
              )}
            </div>
          </div>

          {result && (
            <div className="table-wrap" style={{ borderTop: "1px solid #dce2ea", paddingTop: 12 }}>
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
                  {result.verification.findings.map((f) => (
                    <tr key={f.predicate_id}>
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
          )}
        </div>
      </div>
    </div>
  );
};
