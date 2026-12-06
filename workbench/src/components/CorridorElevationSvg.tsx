import React from "react";
import type { RoutingBox } from "../types";

interface Props {
  obstacles: Array<Record<string, number | string>>;
  routingBoxes: RoutingBox[];
  clearanceM?: number;
  title?: string;
}

function aabbSignedGap(a: RoutingBox, b: RoutingBox, clearance: number): number {
  const dx = Math.max(a.x0 - b.x1, b.x0 - a.x1, 0);
  const dy = Math.max(a.y0 - b.y1, b.y0 - a.y1, 0);
  const dz = Math.max(a.z0 - b.z1, b.z0 - a.z1, 0);
  const sep = Math.sqrt(dx * dx + dy * dy + dz * dz);
  if (dx === 0 && dy === 0 && dz === 0) {
    const ox = Math.min(a.x1, b.x1) - Math.max(a.x0, b.x0);
    const oy = Math.min(a.y1, b.y1) - Math.max(a.y0, b.y0);
    const oz = Math.min(a.z1, b.z1) - Math.max(a.z0, b.z0);
    return -Math.min(ox, oy, oz) - clearance;
  }
  return sep - clearance;
}

function toBox(raw: Record<string, number | string>, idx: number): RoutingBox | null {
  const coords = ["x0", "y0", "z0", "x1", "y1", "z1"] as const;
  for (const c of coords) {
    const v = Number(raw[c]);
    if (!Number.isFinite(v)) return null;
  }
  return {
    id: String(raw.id || raw.system || `obs_${idx}`),
    system: String(raw.system || ""),
    x0: Number(raw.x0),
    y0: Number(raw.y0),
    z0: Number(raw.z0),
    x1: Number(raw.x1),
    y1: Number(raw.y1),
    z1: Number(raw.z1),
  };
}

export const CorridorElevationSvg: React.FC<Props> = ({
  obstacles,
  routingBoxes,
  clearanceM = 0.15,
  title = "Corridor Y-Z Cross-Section (3D AABB Clearance)",
}) => {
  const obsBoxes = obstacles.map(toBox).filter((b): b is RoutingBox => b !== null);
  const validRoutes = routingBoxes.filter(
    (b) =>
      Number.isFinite(b.x0) &&
      Number.isFinite(b.y0) &&
      Number.isFinite(b.z0) &&
      Number.isFinite(b.x1) &&
      Number.isFinite(b.y1) &&
      Number.isFinite(b.z1) &&
      b.x1 > b.x0 &&
      b.y1 > b.y0 &&
      b.z1 > b.z0
  );

  const all = [...obsBoxes, ...validRoutes];
  if (all.length === 0) return null;

  const yMin = Math.min(0, ...all.map((b) => b.y0));
  const yMax = Math.max(4.0, ...all.map((b) => b.y1));
  const zMin = Math.min(2.6, ...all.map((b) => b.z0));
  const zMax = Math.max(4.2, ...all.map((b) => b.z1));

  const w = 560;
  const h = 216;
  const padL = 46;
  const padR = 18;
  const padT = 24;
  const padB = 34;
  const pw = w - padL - padR;
  const ph = h - padT - padB;

  const xOfY = (y: number) => padL + ((y - yMin) / Math.max(0.1, yMax - yMin)) * pw;
  const yOfZ = (z: number) => padT + (1 - (z - zMin) / Math.max(0.1, zMax - zMin)) * ph;

  const routeStatuses = validRoutes.map((rb, idx) => {
    let minGap = Infinity;
    for (const ob of obsBoxes) {
      minGap = Math.min(minGap, aabbSignedGap(rb, ob, clearanceM));
    }
    validRoutes.forEach((other, j) => {
      if (idx === j) return;
      if (rb.system && rb.system === other.system) return;
      minGap = Math.min(minGap, aabbSignedGap(rb, other, clearanceM));
    });
    return { box: rb, minGap, clash: minGap < 0 };
  });

  const yTicks = [yMin, (yMin + yMax) * 0.25, (yMin + yMax) * 0.5, (yMin + yMax) * 0.75, yMax];
  const zTicks = [zMin, (zMin + zMax) * 0.5, zMax];

  return (
    <div style={{ border: "1px solid #dce2ea", borderRadius: 6, background: "#f8fafc", padding: "8px 10px" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginBottom: 6, flexWrap: "wrap" }}>
        <span style={{ fontSize: 11.5, fontWeight: 600, color: "#0f172a" }}>{title}</span>
        <span className="tabular" style={{ fontSize: 11, color: "#526071" }}>
          Required clearance: {clearanceM.toFixed(2)} m · Dashed halo = clearance zone
        </span>
      </div>
      <svg viewBox={`0 0 ${w} ${h}`} style={{ width: "100%", height: "auto", display: "block" }}>
        <rect x={padL} y={padT} width={pw} height={ph} fill="#ffffff" stroke="#cbd5e1" strokeWidth={1} />
        {yTicks.map((yt) => (
          <g key={`y-${yt}`}>
            <line x1={xOfY(yt)} y1={padT} x2={xOfY(yt)} y2={h - padB} stroke="#f1f5f9" strokeWidth={1} />
            <text x={xOfY(yt)} y={h - padB + 14} textAnchor="middle" fontSize={9.5} fill="#526071" className="tabular">
              y={yt.toFixed(1)}m
            </text>
          </g>
        ))}
        {zTicks.map((zt) => (
          <g key={`z-${zt}`}>
            <line x1={padL} y1={yOfZ(zt)} x2={w - padR} y2={yOfZ(zt)} stroke="#f1f5f9" strokeWidth={1} />
            <text x={padL - 6} y={yOfZ(zt) + 3} textAnchor="end" fontSize={9.5} fill="#526071" className="tabular">
              {zt.toFixed(1)}m
            </text>
          </g>
        ))}

        {/* Fixed obstacles */}
        {obsBoxes.map((ob) => {
          const rx = xOfY(ob.y0);
          const ry = yOfZ(ob.z1);
          const rw = Math.max(4, xOfY(ob.y1) - xOfY(ob.y0));
          const rh = Math.max(4, yOfZ(ob.z0) - yOfZ(ob.z1));
          return (
            <g key={`obs-${ob.id}`}>
              <rect x={rx} y={ry} width={rw} height={rh} fill="#fef3c7" stroke="#b06000" strokeWidth={1.2} />
              <text
                x={rx + rw / 2}
                y={ry + rh / 2 + 3}
                textAnchor="middle"
                fontSize={9.5}
                fontWeight={600}
                fill="#7c4700"
                stroke="#fef3c7"
                strokeWidth={3}
                paintOrder="stroke"
              >
                {ob.id} (z={ob.z0.toFixed(2)}..{ob.z1.toFixed(2)})
              </text>
            </g>
          );
        })}

        {/* Routed candidate boxes + clearance envelopes */}
        {routeStatuses.map(({ box, clash, minGap }, idx) => {
          const rx = xOfY(box.y0);
          const ry = yOfZ(box.z1);
          const rw = Math.max(6, xOfY(box.y1) - xOfY(box.y0));
          const rh = Math.max(6, yOfZ(box.z0) - yOfZ(box.z1));
          const hx = xOfY(box.y0 - clearanceM);
          const hy = yOfZ(box.z1 + clearanceM);
          const hw = Math.max(6, xOfY(box.y1 + clearanceM) - hx);
          const hh = Math.max(6, yOfZ(box.z0 - clearanceM) - hy);
          const strokeCol = clash ? "#c5221f" : "#137333";
          const fillCol = clash ? "#fce8e6" : "#e6f4ea";
          const cx = rx + rw / 2;
          const nearLeft = cx < padL + 64;
          const nearRight = cx > w - padR - 64;
          const labelAnchor = nearLeft ? "start" : nearRight ? "end" : "middle";
          const labelX = nearLeft ? Math.max(padL + 4, rx) : nearRight ? Math.min(w - padR - 4, rx + rw) : cx;
          const labelY = Math.max(padT + 12, ry - 4);
          return (
            <g key={`route-${box.id || idx}`}>
              <rect
                x={Math.max(padL, hx)}
                y={Math.max(padT, hy)}
                width={Math.min(pw, hw)}
                height={Math.min(ph, hh)}
                fill="none"
                stroke={strokeCol}
                strokeDasharray="3 2"
                strokeOpacity={0.6}
                strokeWidth={1}
              />
              <rect x={rx} y={ry} width={rw} height={rh} fill={fillCol} fillOpacity={0.9} stroke={strokeCol} strokeWidth={1.6} />
              <text
                x={labelX}
                y={labelY}
                textAnchor={labelAnchor}
                fontSize={9.5}
                fontWeight={700}
                fill={strokeCol}
                stroke="#ffffff"
                strokeWidth={3.5}
                paintOrder="stroke"
              >
                {box.id || box.system || `route_${idx}`} ({clash ? `clash ${minGap.toFixed(2)}m` : `+${minGap.toFixed(2)}m`})
              </text>
            </g>
          );
        })}

        <text x={w / 2} y={h - 4} textAnchor="middle" fontSize={10} fill="#526071">
          Corridor Width Y (m) — Elevation Z (m)
        </text>
      </svg>
    </div>
  );
};
