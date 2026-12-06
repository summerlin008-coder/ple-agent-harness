import React, { useRef, useState } from "react";
import type { EvaluationReport, PairedTaskComparison } from "../types";

interface Props {
  report: EvaluationReport;
}

export const ScoreCostChart: React.FC<Props> = ({ report }) => {
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [hoveredArm, setHoveredArm] = useState<string | null>(null);
  const [pinnedArm, setPinnedArm] = useState<string | null>(null);
  const [disciplineView, setDisciplineView] = useState<"score" | "solved">("score");
  const inspectedArm = pinnedArm || hoveredArm;

  const arms = [
    { key: "direct_answer", short: "Direct", color: "#64748b" },
    { key: "blind_retry", short: "Blind Retry", color: "#b06000" },
    { key: "checkable_harness", short: "Checkable", color: "#0b57d0" },
  ];

  const handleExportSvg = () => {
    const svg = svgRef.current;
    if (!svg) return;
    const xml = new XMLSerializer().serializeToString(svg);
    const comment = `<!-- Provenance: ${report.provenance} | Model: ${report.model} | Checker: ${report.checker_version} | Created: ${report.created_utc} -->\n`;
    const blob = new Blob([comment + xml], { type: "image/svg+xml;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `ple_frontier_${report.provenance.toLowerCase()}.svg`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const metricsList = arms
    .map((a) => ({ ...a, m: report.arms[a.key] }))
    .filter((item) => Boolean(item.m));

  const w = 680;
  const h = 276;
  const padL = 52;
  const padR = 32;
  const padT = 36;
  const padB = 46;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;

  const maxCost = Math.max(
    0.005,
    ...metricsList.map((d) => d.m.total_cost_usd * 1.24)
  );
  const xPos = (cost: number) => padL + (cost / maxCost) * plotW;
  const yPos = (score: number) => padT + (1 - Math.max(0, Math.min(1, score))) * plotH;

  const domains = ["structural", "civil", "electrical", "mechanical"] as const;
  const domainBars = domains.map((dom) => {
    const rows = report.paired_tasks.filter((t) => t.domain === dom);
    const mean = (fn: (r: PairedTaskComparison) => number) =>
      rows.length ? rows.reduce((s, r) => s + fn(r), 0) / rows.length : 0;
    const solvedRate = (fn: (r: PairedTaskComparison) => boolean) =>
      rows.length ? rows.filter(fn).length / rows.length : 0;
    return {
      domain: dom,
      count: rows.length,
      direct: disciplineView === "score" ? mean((r) => r.direct_answer.official_score) : solvedRate((r) => r.direct_answer.final_passed),
      blind: disciplineView === "score" ? mean((r) => r.blind_retry.official_score) : solvedRate((r) => r.blind_retry.final_passed),
      harness: disciplineView === "score" ? mean((r) => r.checkable_harness.official_score) : solvedRate((r) => r.checkable_harness.final_passed),
      harnessSolved: rows.filter((r) => r.checkable_harness.final_passed).length,
      blindSolved: rows.filter((r) => r.blind_retry.final_passed).length,
    };
  });

  const harnessArm = report.arms.checkable_harness;
  const blindArm = report.arms.blind_retry;
  const scoreLiftVsBlind = harnessArm && blindArm ? harnessArm.mean_score - blindArm.mean_score : 0;
  const costDeltaPct =
    harnessArm && blindArm && blindArm.total_cost_usd > 0
      ? ((harnessArm.total_cost_usd - blindArm.total_cost_usd) / blindArm.total_cost_usd) * 100
      : null;

  return (
    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))", gap: 16 }}>
      {/* Chart 1: Score vs Total Cost Frontier */}
      <div className="panel">
        <div className="panel-header">
          <div>
            <h3 className="panel-title">Score vs. Suite Cost Frontier</h3>
            <p className="panel-subtitle">Local PLE formula s = 0.4p + 0.6GO&#39; (upper-left is optimal)</p>
          </div>
          <div style={{ display: "flex", gap: 6, alignItems: "center", flexShrink: 0 }}>
            <span className="badge badge-info badge-compact tabular">n={report.paired_tasks.length} tasks</span>
            <button type="button" className="chip" onClick={handleExportSvg} title="Download provenance-stamped SVG">
              Export SVG
            </button>
          </div>
        </div>
        <div className="panel-body">
          <svg ref={svgRef} viewBox={`0 0 ${w} ${h}`} style={{ width: "100%", height: "auto", display: "block" }}>
            <text x={padL} y={14} fontSize={9.5} fill="#526071">
              Provenance: {report.provenance} · Model: {report.model} · Checker v{report.checker_version}
            </text>
            <rect
              x={padL}
              y={padT}
              width={plotW * 0.56}
              height={plotH * 0.46}
              fill="#e6f4ea"
              fillOpacity={0.45}
            />
            <text x={padL + plotW * 0.56 - 8} y={padT + 14} textAnchor="end" fontSize={9.5} fontWeight={700} fill="#137333">
              HIGH ACCURACY / LOW COST
            </text>
            {harnessArm && blindArm && (
              <text x={w - padR - 4} y={padT + 14} textAnchor="end" fontSize={10} fontWeight={700} fill="#0b57d0" className="tabular">
                {scoreLiftVsBlind >= 0 ? "+" : ""}{scoreLiftVsBlind.toFixed(3)} score · {costDeltaPct !== null ? `${costDeltaPct.toFixed(1)}%` : "N/A"} cost vs Blind
              </text>
            )}

            {[0, 0.25, 0.5, 0.75, 1.0].map((tick) => {
              const y = yPos(tick);
              return (
                <g key={tick}>
                  <line x1={padL} y1={y} x2={w - padR} y2={y} stroke="#e2e8f0" strokeWidth={1} />
                  <text
                    x={padL - 8}
                    y={y + 4}
                    textAnchor="end"
                    fontSize={10.5}
                    fill="#526071"
                    className="tabular"
                  >
                    {tick.toFixed(2)}
                  </text>
                </g>
              );
            })}

            <line x1={padL} y1={padT} x2={padL} y2={h - padB} stroke="#94a3b8" strokeWidth={1} />
            <line x1={padL} y1={h - padB} x2={w - padR} y2={h - padB} stroke="#94a3b8" strokeWidth={1} />

            {[0, 0.25, 0.5, 0.75, 1.0].map((frac) => {
              const costVal = maxCost * frac;
              const x = padL + frac * plotW;
              return (
                <g key={frac}>
                  <line x1={x} y1={padT} x2={x} y2={h - padB} stroke="#f1f5f9" strokeWidth={1} />
                  <text
                    x={x}
                    y={h - padB + 16}
                    textAnchor="middle"
                    fontSize={10}
                    fill="#526071"
                    className="tabular"
                  >
                    ${costVal.toFixed(4)}
                  </text>
                </g>
              );
            })}

            {metricsList.length === 3 && (
              <polyline
                fill="none"
                stroke="#cbd5e1"
                strokeDasharray="4 3"
                strokeWidth={1.5}
                points={metricsList.map((d) => `${xPos(d.m.total_cost_usd)},${yPos(d.m.mean_score)}`).join(" ")}
              />
            )}

            {metricsList.map((d) => {
              const cx = xPos(d.m.total_cost_usd);
              const cy = yPos(d.m.mean_score);
              let anchor: "start" | "middle" | "end" = "start";
              let tx = cx + 12;
              let ty = cy - 12;
              if (d.key === "direct_answer") {
                anchor = "start";
                tx = cx + 12;
                ty = cy + 28;
              } else if (d.key === "checkable_harness") {
                anchor = "start";
                tx = cx + 14;
                ty = Math.max(cy + 16, padT + 34);
              } else if (d.key === "blind_retry") {
                anchor = "end";
                tx = Math.min(w - padR - 4, cx - 10);
                ty = cy + 20;
              }
              const isActive = inspectedArm === d.key;
              const isPinned = pinnedArm === d.key;
              return (
                <g
                  key={d.key}
                  role="button"
                  tabIndex={0}
                  aria-pressed={isPinned}
                  aria-label={`${d.short}: score ${d.m.mean_score.toFixed(3)}, cost $${d.m.total_cost_usd.toFixed(4)}, ${d.m.total_calls} calls`}
                  style={{ cursor: "pointer" }}
                  onMouseEnter={() => setHoveredArm(d.key)}
                  onMouseLeave={() => setHoveredArm((cur) => (cur === d.key ? null : cur))}
                  onFocus={() => setHoveredArm(d.key)}
                  onBlur={() => setHoveredArm((cur) => (cur === d.key ? null : cur))}
                  onClick={() => setPinnedArm((cur) => (cur === d.key ? null : d.key))}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      setPinnedArm((cur) => (cur === d.key ? null : d.key));
                    }
                  }}
                >
                  <line x1={cx} y1={cy} x2={tx} y2={ty + (ty < cy ? 4 : -8)} stroke={d.color} strokeOpacity={0.45} strokeWidth={1.1} />
                  <circle cx={cx} cy={cy} r={isActive ? 9.5 : 7.5} fill={d.color} stroke="#ffffff" strokeWidth={2.2} />
                  <text
                    x={tx}
                    y={ty}
                    textAnchor={anchor}
                    fontSize={11}
                    fontWeight={700}
                    fill={d.key === "checkable_harness" ? "#0b57d0" : "#0f172a"}
                    stroke="#ffffff"
                    strokeWidth={4}
                    paintOrder="stroke"
                    className="tabular"
                  >
                    {d.short} {d.m.mean_score.toFixed(3)} (${d.m.total_cost_usd.toFixed(4)})
                  </text>
                </g>
              );
            })}

            <text x={w / 2} y={h - 6} textAnchor="middle" fontSize={10.5} fill="#526071">
              {inspectedArm && report.arms[inspectedArm]
                ? `${inspectedArm}: ${report.arms[inspectedArm].solved_count}/${report.arms[inspectedArm].tasks_total} solved · ${report.arms[inspectedArm].total_calls} calls · ${report.arms[inspectedArm].total_tokens.toLocaleString()} tokens`
                : `Total Suite API Cost (USD, ${report.paired_tasks.length} tasks) — hover, focus, or click to pin details`}
            </text>
          </svg>
        </div>
      </div>

      {/* Chart 2: Discipline Range Bars */}
      <div className="panel">
        <div className="panel-header">
          <div>
            <h3 className="panel-title">Harness Lift by Engineering Discipline</h3>
            <p className="panel-subtitle">
              {disciplineView === "score"
                ? "Mean PLE score from Blind Retry / Direct to Checkable Harness"
                : "Hard-gate pass rate (G=1) across Structural, Civil, Electrical, Mechanical"}
            </p>
          </div>
          <div className="filter-bar">
            <button
              type="button"
              aria-pressed={disciplineView === "score"}
              className={`chip ${disciplineView === "score" ? "active" : ""}`}
              onClick={() => setDisciplineView("score")}
            >
              Score s
            </button>
            <button
              type="button"
              aria-pressed={disciplineView === "solved"}
              className={`chip ${disciplineView === "solved" ? "active" : ""}`}
              onClick={() => setDisciplineView("solved")}
            >
              Solve Rate
            </button>
          </div>
        </div>
        <div className="panel-body">
          <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            {domainBars.map((d) => {
              if (d.count === 0) {
                return (
                  <div key={d.domain} style={{ display: "flex", justifyContent: "space-between", fontSize: 12, color: "#526071" }}>
                    <span style={{ fontWeight: 600, textTransform: "capitalize" }}>{d.domain}</span>
                    <span>No tasks in report</span>
                  </div>
                );
              }
              const minVal = Math.min(d.direct, d.blind, d.harness);
              const maxVal = Math.max(d.direct, d.blind, d.harness);
              const lift = d.harness - d.blind;
              return (
                <div key={d.domain}>
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, marginBottom: 5 }}>
                    <span style={{ fontWeight: 600, textTransform: "capitalize" }}>
                      {d.domain} ({d.harnessSolved}/{d.count} solved)
                    </span>
                    <span className="tabular" style={{ color: lift >= 0 ? "#137333" : "#c5221f", fontWeight: 600 }}>
                      {lift >= 0 ? "+" : ""}
                      {disciplineView === "score" ? lift.toFixed(3) : `${(lift * 100).toFixed(1)} pp`} vs Blind
                    </span>
                  </div>
                  <div
                    style={{
                      position: "relative",
                      height: 16,
                      background: "#eff2f6",
                      borderRadius: 4,
                      border: "1px solid #dce2ea",
                    }}
                  >
                    <div
                      style={{
                        position: "absolute",
                        top: 5,
                        height: 4,
                        left: `${minVal * 100}%`,
                        width: `${Math.max(1, (maxVal - minVal) * 100)}%`,
                        background: "#0b57d0",
                        borderRadius: 2,
                      }}
                    />
                    <div
                      title={`Direct: ${d.direct.toFixed(3)}`}
                      style={{
                        position: "absolute",
                        top: 2,
                        left: `calc(${d.direct * 100}% - 5px)`,
                        width: 10,
                        height: 10,
                        borderRadius: "50%",
                        background: "#64748b",
                        border: "1.5px solid #fff",
                      }}
                    />
                    <div
                      title={`Blind Retry: ${d.blind.toFixed(3)}`}
                      style={{
                        position: "absolute",
                        top: 2,
                        left: `calc(${d.blind * 100}% - 5px)`,
                        width: 10,
                        height: 10,
                        borderRadius: "50%",
                        background: "#b06000",
                        border: "1.5px solid #fff",
                      }}
                    />
                    <div
                      title={`Checkable Harness: ${d.harness.toFixed(3)}`}
                      style={{
                        position: "absolute",
                        top: 1,
                        left: `calc(${d.harness * 100}% - 6px)`,
                        width: 12,
                        height: 12,
                        borderRadius: "50%",
                        background: "#0b57d0",
                        border: "2px solid #fff",
                      }}
                    />
                  </div>
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "#526071", marginTop: 3 }} className="tabular">
                    <span>Direct {disciplineView === "score" ? d.direct.toFixed(3) : `${(d.direct * 100).toFixed(0)}%`}</span>
                    <span>Blind {disciplineView === "score" ? d.blind.toFixed(3) : `${(d.blind * 100).toFixed(0)}%`}</span>
                    <span style={{ color: "#0b57d0", fontWeight: 600 }}>
                      Harness {disciplineView === "score" ? d.harness.toFixed(3) : `${(d.harness * 100).toFixed(0)}%`}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 14, marginTop: 14, paddingTop: 10, borderTop: "1px solid #dce2ea", fontSize: 11.5, color: "#526071" }}>
            <span>● Direct Answer</span>
            <span style={{ color: "#b06000" }}>● Blind Retry</span>
            <span style={{ color: "#0b57d0", fontWeight: 600 }}>● Checkable Harness</span>
          </div>
        </div>
      </div>
    </div>
  );
};
