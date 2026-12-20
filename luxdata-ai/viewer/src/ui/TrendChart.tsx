import { useMemo } from "react";
import type { TagHistory } from "../model/live";

/**
 * A tag's recent history, with its alarm limits drawn in.
 *
 * PRD S1 step 4 asks for a trend chart on the selected asset. Hand-rolled SVG
 * rather than a charting library: the whole requirement is one series and up to
 * four horizontal lines, and a dependency for that would be larger than the
 * feature.
 *
 * The limits are the point. A line wandering between 20.1 and 20.3 means
 * nothing on its own; the same line with `hi` drawn at 20.8 says how much room
 * is left, which is the question somebody is actually asking.
 */
const W = 300;
const H = 64;
const PAD = 2;

export function TrendChart({ history }: { history: TagHistory | null }) {
  const view = useMemo(() => {
    if (!history || history.points.length < 2) return null;
    const { points, tag } = history;

    const values = points.map((p) => p.v);
    const limits = [
      tag.thresholds.loLo,
      tag.thresholds.lo,
      tag.thresholds.hi,
      tag.thresholds.hiHi,
    ].filter((v): v is number => v !== null && v !== undefined);

    // Include the limits in the vertical range, otherwise a healthy value sits
    // mid-chart with no indication of how far away the limit is.
    const lo = Math.min(...values, ...limits);
    const hi = Math.max(...values, ...limits);
    const span = hi - lo || 1;
    const pad = span * 0.08;
    const top = hi + pad;
    const bottom = lo - pad;

    const t0 = points[0].t;
    const t1 = points[points.length - 1].t;
    const dt = t1 - t0 || 1;

    const x = (t: number) => PAD + ((t - t0) / dt) * (W - PAD * 2);
    const y = (v: number) => PAD + ((top - v) / (top - bottom)) * (H - PAD * 2);

    return {
      tag,
      path: points.map((p) => `${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`).join(" "),
      lines: (
        [
          ["hiHi", tag.thresholds.hiHi, "#ef4444"],
          ["hi", tag.thresholds.hi, "#fbbf24"],
          ["lo", tag.thresholds.lo, "#fbbf24"],
          ["loLo", tag.thresholds.loLo, "#ef4444"],
        ] as const
      )
        .filter(([, v]) => v !== null && v !== undefined)
        .map(([key, v, colour]) => ({ key, y: y(v as number), colour })),
      spanSec: Math.round(dt),
      latest: points[points.length - 1].v,
    };
  }, [history]);

  if (!history) return null;
  if (!view) {
    return (
      <p className="note compact">
        아직 추세를 그릴 만큼 이력이 쌓이지 않았습니다.
      </p>
    );
  }

  const { tag } = view;
  return (
    <div className="trend">
      <div className="trend-head">
        <span>{tag.label}</span>
        <span className="dim">
          {view.latest.toFixed(2)} {tag.unit} · 최근 {Math.round(view.spanSec / 60)}분
        </span>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} className="trend-svg" preserveAspectRatio="none">
        {view.lines.map((line) => (
          <line
            key={line.key}
            x1={0}
            x2={W}
            y1={line.y}
            y2={line.y}
            stroke={line.colour}
            strokeWidth={0.8}
            strokeDasharray="4 3"
            opacity={0.65}
          />
        ))}
        <polyline
          points={view.path}
          fill="none"
          stroke="#60a5fa"
          strokeWidth={1.4}
          strokeLinejoin="round"
          strokeLinecap="round"
        />
      </svg>
    </div>
  );
}
