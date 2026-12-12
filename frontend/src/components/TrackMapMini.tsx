import { MapPin } from "lucide-react";
import { useMemo } from "react";
import type { TrackMapData } from "../types/api";

interface TrackMapMiniProps {
  trackMap: TrackMapData;
  distPct: number[];
  cursorIdx: number | null;
  pinIdx: number | null;
  selectedCornerNum: number | null;
  onHoverIdx: (idx: number | null) => void;
  onSelectIdx: (idx: number) => void;
  onSelectCorner: (cornerNum: number | null, startPct?: number, endPct?: number) => void;
}

export function TrackMapMini({
  trackMap,
  distPct,
  cursorIdx,
  pinIdx,
  selectedCornerNum,
  onHoverIdx,
  onSelectIdx,
  onSelectCorner,
}: TrackMapMiniProps) {
  const pathD = useMemo(() => {
    if (!trackMap.x.length) return "";
    const parts = trackMap.x.map((xv, i) => {
      const xSvg = (xv * 100).toFixed(2);
      const ySvg = (trackMap.y[i] * 100).toFixed(2);
      return `${i === 0 ? "M" : "L"}${xSvg},${ySvg}`;
    });
    return `${parts.join(" ")} Z`;
  }, [trackMap]);

  const mapPointForTraceIdx = (traceIdx: number | null) => {
    if (traceIdx == null || !distPct.length || !trackMap.x.length) return null;
    const targetPct = distPct[Math.max(0, Math.min(distPct.length - 1, traceIdx))];
    const mapIdx = Math.max(
      0,
      Math.min(trackMap.x.length - 1, Math.round((targetPct / 100) * (trackMap.x.length - 1)))
    );
    return {
      x: trackMap.x[mapIdx] * 100,
      y: trackMap.y[mapIdx] * 100,
      pct: targetPct,
    };
  };

  const cursorPt = mapPointForTraceIdx(cursorIdx);
  const pinPt = mapPointForTraceIdx(pinIdx);
  const sfPt =
    trackMap.x.length > 0
      ? { x: trackMap.x[0] * 100, y: trackMap.y[0] * 100 }
      : null;

  const findNearestTraceIdx = (svgX: number, svgY: number): number => {
    let bestMapIdx = 0;
    let bestDist = Infinity;
    for (let i = 0; i < trackMap.x.length; i++) {
      const dx = trackMap.x[i] * 100 - svgX;
      const dy = trackMap.y[i] * 100 - svgY;
      const d2 = dx * dx + dy * dy;
      if (d2 < bestDist) {
        bestDist = d2;
        bestMapIdx = i;
      }
    }
    const pct = trackMap.dist_pct[bestMapIdx] ?? 0;
    return Math.max(0, Math.min(distPct.length - 1, Math.round((pct / 100) * (distPct.length - 1))));
  };

  const handlePointer = (e: React.MouseEvent<SVGSVGElement>, isClick: boolean) => {
    const rect = e.currentTarget.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const sx = ((e.clientX - rect.left) / rect.width) * 100;
    const sy = ((e.clientY - rect.top) / rect.height) * 100;
    const traceIdx = findNearestTraceIdx(sx, sy);
    if (isClick) onSelectIdx(traceIdx);
    else onHoverIdx(traceIdx);
  };

  return (
    <div className="wb-track-map">
      <div className="wb-track-map-head">
        <span className="kpi-label" style={{ display: "inline-flex", alignItems: "center", gap: "4px" }}>
          <MapPin size={11} /> Track Map
        </span>
        <span style={{ fontSize: "0.66rem", color: "var(--text-soft)" }}>
          {trackMap.source === "gps" ? "GPS" : "Heading"}
        </span>
      </div>

      <svg
        viewBox="0 0 100 100"
        className="wb-track-svg"
        role="img"
        aria-label="2D Track Map synced to telemetry cursor"
        onMouseMove={(e) => handlePointer(e, false)}
        onMouseLeave={() => onHoverIdx(null)}
        onClick={(e) => handlePointer(e, true)}
      >
        {/* Outer track glow / road */}
        <path
          d={pathD}
          fill="none"
          stroke="var(--border-strong)"
          strokeWidth={4.2}
          strokeLinejoin="round"
          strokeLinecap="round"
        />
        <path
          d={pathD}
          fill="none"
          stroke="var(--text-muted)"
          strokeWidth={1.6}
          strokeLinejoin="round"
          strokeLinecap="round"
        />

        {/* Start/Finish Marker */}
        {sfPt && (
          <circle
            cx={sfPt.x}
            cy={sfPt.y}
            r={2.5}
            fill="var(--bg-canvas)"
            stroke="var(--accent-primary)"
            strokeWidth={1.3}
          />
        )}

        {/* Clickable Corner Anchors */}
        {trackMap.corners.map((c) => {
          const isSel = selectedCornerNum === c.corner_number;
          return (
            <g
              key={c.corner_number}
              style={{ cursor: "pointer" }}
              onClick={(e) => {
                e.stopPropagation();
                onSelectCorner(
                  isSel ? null : c.corner_number,
                  c.start_pct,
                  c.end_pct
                );
              }}
            >
              <circle
                cx={c.x * 100}
                cy={c.y * 100}
                r={isSel ? 4.4 : 3.2}
                fill={isSel ? "var(--accent-primary)" : "var(--bg-panel)"}
                stroke={isSel ? "var(--bg-canvas)" : "var(--border-strong)"}
                strokeWidth={0.9}
              />
              <text
                x={c.x * 100}
                y={c.y * 100 + 1.2}
                textAnchor="middle"
                fontSize="3.4"
                fontWeight="700"
                fill={isSel ? "var(--accent-primary-text)" : "var(--text-primary)"}
              >
                {c.short_label.replace(/^T/, "")}
              </text>
            </g>
          );
        })}

        {/* Pinned Ruler Marker */}
        {pinPt && (
          <circle
            cx={pinPt.x}
            cy={pinPt.y}
            r={3.5}
            fill="none"
            stroke="#EF4444"
            strokeWidth={1.4}
          />
        )}

        {/* Live Synced Crosshair Dot */}
        {cursorPt && (
          <>
            <circle
              cx={cursorPt.x}
              cy={cursorPt.y}
              r={4.8}
              fill="var(--accent-primary)"
              opacity={0.28}
            />
            <circle
              cx={cursorPt.x}
              cy={cursorPt.y}
              r={2.5}
              fill="var(--accent-primary)"
              stroke="var(--bg-canvas)"
              strokeWidth={1}
            />
          </>
        )}
      </svg>
    </div>
  );
}
