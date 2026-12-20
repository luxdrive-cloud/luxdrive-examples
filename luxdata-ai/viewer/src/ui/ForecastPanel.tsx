import { useState } from "react";
import type { ForecastSnapshot } from "../model/live";
import { PanelTabs, type AnalysisTab } from "./PanelTabs";

interface Props {
  forecast: ForecastSnapshot | null;
  onSelect: (elementId: number) => void;
  tab: AnalysisTab;
  onTab: (tab: AnalysisTab) => void;
}

function mins(seconds: number): string {
  if (seconds < 90) return `${Math.round(seconds)}초`;
  return `${(seconds / 60).toFixed(1)}분`;
}

/**
 * S2's last mile: the deadline.
 *
 * Everything else answers "what is affected". This answers "by when", which is
 * what PRD S2 is actually for. The two halves have different standing and the
 * panel keeps them apart: a projection is extrapolated from measured trend, a
 * ride-through rests on an assumed thermal mass, and the badge says which.
 */
export function ForecastPanel({ forecast, onSelect, tab, onTab }: Props) {
  const [showAssumptions, setShowAssumptions] = useState(false);

  if (!forecast) {
    return (
      <aside className="panel forecast">
        <div className="panel-head"><PanelTabs active={tab} onChange={onTab} /></div>
        <p className="note">백엔드에서 예측을 받아오지 못했습니다.</p>
      </aside>
    );
  }

  const urgent = forecast.rideThrough.filter((r) => r.verdict.code !== "covered");

  return (
    <aside className="panel forecast">
      <div className="panel-head">
        <PanelTabs active={tab} onChange={onTab} />
        <span className="dim small">S2 · 도달 시각 / 공급 여유</span>
      </div>

      {forecast.projections.length > 0 ? (
        <>
          <h4 className="warn-head">한계 도달 예상 {forecast.projections.length}건</h4>
          <ul className="asset-links">
            {forecast.projections.slice(0, 5).map((p) => (
              <li key={p.tagId}>
                <button
                  className="link"
                  onClick={() => p.elementId !== null && onSelect(p.elementId)}
                >
                  {p.assetTag}
                </button>
                <span className="dim">
                  {p.label} {p.value}
                  {p.unit} → {p.limit} · <strong>{mins(p.etaSec)}</strong>
                </span>
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p className="note compact">
          한계로 향하는 추세가 없습니다. (주기적으로 오르내리는 값은 추세로 보지
          않습니다.)
        </p>
      )}

      <h4>공급 여유 (ride-through)</h4>
      {urgent.length > 0 ? (
        <ul className="asset-links">
          {urgent.slice(0, 5).map((r) => (
            <li key={r.assetUid}>
              <button
                className="link"
                onClick={() => r.elementId !== null && onSelect(r.elementId)}
              >
                {r.assetTag}
              </button>
              <span className={r.verdict.code === "tight" ? "bad" : "dim"}>
                {r.holdSec !== null ? mins(r.holdSec) : "—"} · {r.verdict.text}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="note compact">
          공급원 {forecast.rideThrough.length}대 모두 예비기 기동 시간 안에 복구
          가능합니다
          {forecast.rideThrough.length > 0 &&
            ` (최단 여유 ${mins(
              Math.min(
                ...forecast.rideThrough
                  .map((r) => r.holdSec)
                  .filter((v): v is number => v !== null),
              ),
            )})`}
          .
        </p>
      )}

      <button className="link" onClick={() => setShowAssumptions((v) => !v)}>
        {showAssumptions
          ? "가정값 접기"
          : `가정값 ${forecast.assumptions.length}건 보기 (D-4)`}
      </button>
      {showAssumptions && (
        <ul className="tally unsupported">
          {forecast.assumptions.map((a) => (
            <li key={a.key}>
              <span>
                {a.label} <strong>{a.value}</strong> {a.unit}
              </span>
              <span className="dim">{a.basis}</span>
            </li>
          ))}
        </ul>
      )}

      <p className="note">{forecast.note}</p>
    </aside>
  );
}
