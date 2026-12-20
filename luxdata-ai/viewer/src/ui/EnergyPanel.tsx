import { useState } from "react";
import type { EnergyAsset, EnergySnapshot } from "../model/live";
import { PanelTabs, type AnalysisTab } from "./PanelTabs";

interface Props {
  energy: EnergySnapshot | null;
  onSelect: (elementId: number) => void;
  tab: AnalysisTab;
  onTab: (tab: AnalysisTab) => void;
}

function hours(seconds: number): string {
  if (seconds < 90) return `${Math.round(seconds)}초`;
  if (seconds < 5400) return `${Math.round(seconds / 60)}분`;
  return `${(seconds / 3600).toFixed(1)}시간`;
}

function kwh(value: number): string {
  return value >= 100 ? value.toFixed(0) : value >= 10 ? value.toFixed(1) : value.toFixed(2);
}

/**
 * S4. Leads with degradation, not with totals.
 *
 * A monthly kWh figure is a report; "this machine is 29% off its own baseline"
 * is the thing somebody acts on, so it goes first and the consumption rollup
 * sits under it.
 */
export function EnergyPanel({ energy, onSelect, tab, onTab }: Props) {
  const [showUnsupported, setShowUnsupported] = useState(false);

  if (!energy) {
    return (
      <aside className="panel energy">
        <div className="panel-head"><PanelTabs active={tab} onChange={onTab} /></div>
        <p className="note">백엔드에서 에너지 집계를 받아오지 못했습니다.</p>
      </aside>
    );
  }

  const systems = Object.entries(energy.bySystem).sort((a, b) => b[1].kw - a[1].kw);
  const peak = systems[0]?.[1].kw ?? 1;

  return (
    <aside className="panel energy">
      <div className="panel-head">
        <PanelTabs active={tab} onChange={onTab} />
        <span className="dim small">{hours(energy.windowSec)} 누적 · {energy.meteredAssets}대 계측</span>
      </div>

      <div className="energy-total">
        <div>
          <strong>{energy.totalKw.toFixed(1)}</strong>
          <span className="dim"> kW</span>
        </div>
        <div>
          <strong>{kwh(energy.totalKwh)}</strong>
          <span className="dim"> kWh</span>
        </div>
      </div>

      {energy.degraded.length > 0 ? (
        <>
          <h4 className="warn-head">효율 저하 {energy.degraded.length}건</h4>
          <ul className="asset-links">
            {energy.degraded.slice(0, 6).map((asset) => (
              <li key={asset.assetTag}>
                <button
                  className="link"
                  onClick={() => asset.elementId !== null && onSelect(asset.elementId)}
                >
                  {asset.assetTag}
                </button>
                <Drift asset={asset} />
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p className="note compact">
          기준선 대비 {energy.baseline.driftPct}% 이상 벗어난 설비가 없습니다.
        </p>
      )}

      <h4>계통별</h4>
      <ul className="energy-bars">
        {systems.map(([id, row]) => (
          <li key={id}>
            <span className="energy-name">{row.systemLabel ?? id}</span>
            <span className="energy-bar">
              <span style={{ width: `${Math.max(2, (row.kw / peak) * 100)}%` }} />
            </span>
            <span className="energy-kw">{row.kw.toFixed(1)} kW</span>
          </li>
        ))}
      </ul>

      <button className="link" onClick={() => setShowUnsupported((v) => !v)}>
        {showUnsupported ? "미지원 항목 접기" : `미지원 항목 ${energy.unsupported.length}건 보기`}
      </button>
      {showUnsupported && (
        <ul className="tally unsupported">
          {energy.unsupported.map((item) => (
            <li key={item.item}>
              <span>{item.item}</span>
              <span className="dim">{item.reason}</span>
            </li>
          ))}
        </ul>
      )}

      <p className="note">
        {energy.baseline.note} 집계는 이 프로세스가 시작된 뒤의 값이며 영속화되지 않습니다.
      </p>
    </aside>
  );
}

function Drift({ asset }: { asset: EnergyAsset }) {
  const metric = asset.metrics.find((m) => m.degraded);
  if (!metric || metric.deviationPct === null) return null;
  const sign = metric.deviationPct > 0 ? "+" : "";
  return (
    <span className="dim">
      {metric.label} {metric.value.toFixed(2)}
      {metric.unit && ` ${metric.unit}`} ({sign}
      {metric.deviationPct}%)
    </span>
  );
}
