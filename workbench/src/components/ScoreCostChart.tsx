import React, { useRef } from "react";
import type { EvaluationReport, PairedTaskComparison } from "../types";

interface Props {
  report: EvaluationReport;
}

export const ScoreCostChart: React.FC<Props> = ({ report }) => {
  const svgRef = useRef<SVGSVGElement | null>(null);
  const arms = [
    { key: "direct_answer", short: "Direct", color: "#64748b", pos: "bottom" as const },
    { key: "blind_retry", short: "Blind Retry", color: "#b06000", pos: "bottom" as const },
    { key: "checkable_harness", short: "Checkable", color: "#0b57d0", pos: "top" as const },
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
  const h = 264;
  const padL = 52;
  const padR = 32;
  const padT = 34;
  const padB = 44;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;

  const maxCost = Math.max(
    0.005,
    ...metricsList.map((d) => d.m.total_cost_usd * 1.22)
  );
  const xPos = (cost: number) => padL + (cost / maxCost) * plotW;
  const yPos = (score: number) => padT + (1 - Math.max(0, Math.min(1, score))) * plotH;

  const domains = ["structural", "civil", "electrical", "mechanical"] as const;
  const domainBars = domains.map((dom) => {
    const rows = report.paired_tasks.filter((t) => t.domain === dom);
    const mean = (fn: (r: PairedTaskComparison) => number) =>
      rows.length ? rows.reduce((s, r) => s + fn(r), 0) / rows.length : 0;
    return {
      domain: dom,
      count: rows.length,
      direct: mean((r) => r.direct_answer.official_score),
      blind: mean((r) => r.blind_retry.official_score),
      harness: mean((r) => r.checkable_harness.official_score),
    };
  });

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
            <text x={padL} y={14} fontSize={9} fill="#64748b">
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
            <text x={padL + plotW * 0.56 - 6} y={padT + 14} textAnchor="end" fontSize={9.5} fontWeight={600} fill="#137333">
              HIGH ACCURACY / LOW COST
            </text>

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

            {metricsList.map((d, idx) => {
              const cx = xPos(d.m.total_cost_usd);
              const cy = yPos(d.m.mean_score);
              // Deterministic non-overlapping placement per arm
              let anchor: "start" | "middle" | "end" = "start";
              let tx = cx + 10;
              let ty = cy - 14;
              if (d.key === "direct_answer") {
                anchor = "start";
                tx = cx + 12;
                ty = cy + 26;
              } else if (d.key === "checkable_harness") {
                anchor = "start";
                tx = cx + 14;
                ty = cy + 16;
              } else if (d.key === "blind_retry") {
                anchor = "end";
                tx = Math.min(w - padR - 4, cx);
                ty = cy + 28;
              }
              void idx;
              return (
                <g key={d.key}>
                  <line x1={cx} y1={cy} x2={tx} y2={ty + (ty < cy ? 4 : -8)} stroke={d.color} strokeOpacity={0.4} strokeWidth={1} />
                  <circle cx={cx} cy={cy} r={7.5} fill={d.color} stroke="#ffffff" strokeWidth={2} />
                  <text
                    x={tx}
                    y={ty}
                    textAnchor={anchor}
                    fontSize={11}
                    fontWeight={700}
                    fill={d.key === "checkable_harness" ? "#0b57d0" : "#0f172a"}
                    className="tabular"
                  >
                    {d.short} {d.m.mean_score.toFixed(3)} (${d.m.total_cost_usd.toFixed(4)})
                  </text>
                </g>
              );
            })}

            <text x={w / 2} y={h - 6} textAnchor="middle" fontSize={10.5} fill="#526071">
              Total Suite API Cost (USD, {report.paired_tasks.length} tasks)
            </text>
          </svg>
        </div>
      </div>

      {/* Chart 2: Discipline Range Bars */}
      <div className="panel">
        <div className="panel-header">
          <div>
            <h3 className="panel-title">Harness Lift by Engineering Discipline</h3>
            <p className="panel-subtitle">Mean PLE score from Blind Retry / Direct to Checkable Harness</p>
          </div>
          <span className="badge badge-neutral">4 Disciplines</span>
        </div>
        <div className="panel-body">
          <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            {domainBars.map((d) => {
              const minVal = Math.min(d.direct, d.blind, d.harness);
              const maxVal = Math.max(d.direct, d.blind, d.harness);
              const lift = d.harness - d.blind;
              return (
                <div key={d.domain}>
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, marginBottom: 5 }}>
                    <span style={{ fontWeight: 600, textTransform: "capitalize" }}>
                      {d.domain} ({d.count} tasks)
                    </span>
                    <span className="tabular" style={{ color: lift >= 0 ? "#137333" : "#c5221f", fontWeight: 600 }}>
                      {lift >= 0 ? "+" : ""}
                      {lift.toFixed(3)} vs Blind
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
                    <span>Direct {d.direct.toFixed(3)}</span>
                    <span>Blind {d.blind.toFixed(3)}</span>
                    <span style={{ color: "#0b57d0", fontWeight: 600 }}>Harness {d.harness.toFixed(3)}</span>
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
