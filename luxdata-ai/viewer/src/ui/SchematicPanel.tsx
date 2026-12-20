import { useMemo } from "react";
import { PanelTabs, type AnalysisTab } from "./PanelTabs";
import { buildSchematic, type SchematicNode } from "../model/schematic";
import type { AssetGraph } from "../model/graph";
import type { ViewerBundle } from "../model/types";

interface Props {
  bundle: ViewerBundle | null;
  graph: AssetGraph | null;
  selected: number | null;
  alarmState: Record<string, "P1" | "P2" | "P3">;
  onSelect: (elementId: number) => void;
  tab: AnalysisTab;
  onTab: (tab: AnalysisTab) => void;
}

const W = 332;
const ROW = 46;
const PAD = 16;
const R = 7;

const ALARM_COLOUR: Record<string, string> = {
  P1: "#ef4444",
  P2: "#f59e0b",
  P3: "#facc15",
};

/**
 * The circuit the selected asset sits on, drawn as a single line diagram.
 *
 * Laid out by rank - hops from the supply source - so it reads top to bottom
 * from the machine that makes the supply. When nothing in the circuit is a
 * designated source the ranks are all null and everything lands in one row,
 * which is the honest drawing: with no source there is no upstream.
 */
export function SchematicPanel({
  bundle,
  graph,
  selected,
  alarmState,
  onSelect,
  tab,
  onTab,
}: Props) {
  const schematic = useMemo(() => {
    if (!bundle || !graph || selected === null) return null;
    return buildSchematic(selected, graph, bundle.assets);
  }, [bundle, graph, selected]);

  const layout = useMemo(() => {
    if (!schematic) return null;
    const byRank = new Map<number, SchematicNode[]>();
    for (const node of schematic.nodes) {
      const rank = node.rank ?? 0;
      if (!byRank.has(rank)) byRank.set(rank, []);
      byRank.get(rank)!.push(node);
    }
    const ranks = [...byRank.keys()].sort((a, b) => a - b);
    const position = new Map<number, { x: number; y: number }>();
    ranks.forEach((rank, row) => {
      const peers = byRank.get(rank)!;
      peers.forEach((node, index) => {
        const slot = (index + 1) / (peers.length + 1);
        position.set(node.elementId, {
          x: PAD + slot * (W - PAD * 2),
          y: PAD + row * ROW,
        });
      });
    });
    return { position, height: PAD * 2 + Math.max(0, ranks.length - 1) * ROW };
  }, [schematic]);

  if (selected === null) {
    return (
      <aside className="panel schematic">
        <div className="panel-head"><PanelTabs active={tab} onChange={onTab} /></div>
        <p className="note">
          3D에서 설비를 선택하면 그 설비가 속한 회로를 계통도로 펼칩니다.
        </p>
      </aside>
    );
  }

  if (!schematic || !layout) {
    return (
      <aside className="panel schematic">
        <div className="panel-head"><PanelTabs active={tab} onChange={onTab} /></div>
        <p className="note">
          이 자산이 속한 회로에 계통도로 그릴 설비가 없습니다. 배관·덕트만 있는
          구간이거나 커넥터가 결선되지 않은 요소입니다.
        </p>
      </aside>
    );
  }

  return (
    <aside className="panel schematic">
      <div className="panel-head">
        <PanelTabs active={tab} onChange={onTab} />
        <span className="dim small">
          {schematic.systemLabel ?? schematic.system ?? "미매핑"} · 설비{" "}
          {schematic.totalEquipment} / 자산 {schematic.circuitSize}
        </span>
      </div>

      <svg
        className="schematic-svg"
        viewBox={`0 0 ${W} ${layout.height}`}
        style={{ height: layout.height }}
      >
        {schematic.edges.map(([a, b]) => {
          const from = layout.position.get(a);
          const to = layout.position.get(b);
          if (!from || !to) return null;
          return (
            <line
              key={`${a}-${b}`}
              x1={from.x}
              y1={from.y}
              x2={to.x}
              y2={to.y}
              stroke="#3f4654"
              strokeWidth={1.3}
            />
          );
        })}

        {schematic.nodes.map((node) => {
          const at = layout.position.get(node.elementId);
          if (!at) return null;
          const alarm = ALARM_COLOUR[alarmState[String(node.elementId)]];
          const isJunction = node.role === "junction";
          const isSelected = node.elementId === selected;
          return (
            <g
              key={node.elementId}
              className={isJunction ? "node junction" : "node"}
              onClick={() => !isJunction && onSelect(node.elementId)}
            >
              <title>
                {isJunction
                  ? "헤더 / 분기 — 여러 설비가 한 배관 구간을 공유합니다"
                  : `${node.tag ?? node.elementId} · ${node.roleLabel ?? node.role ?? ""}`}
              </title>
              {isJunction ? (
                <rect
                  x={at.x - 5}
                  y={at.y - 3}
                  width={10}
                  height={6}
                  rx={2}
                  fill="#3f4654"
                />
              ) : (
                <circle
                  cx={at.x}
                  cy={at.y}
                  r={node.isSource ? R + 2 : R}
                  fill={alarm ?? (node.isSource ? "#2dd4bf" : "#1b2130")}
                  stroke={isSelected ? "#ffffff" : "#4b5563"}
                  strokeWidth={isSelected ? 2 : 1}
                />
              )}
              {!isJunction && (
                <text x={at.x} y={at.y + R + 11} textAnchor="middle" className="node-label">
                  {node.tag ?? node.elementId}
                </text>
              )}
            </g>
          );
        })}
      </svg>

      {schematic.truncated && (
        <p className="warn compact">
          설비 {schematic.totalEquipment}개 중 앞의 것만 표시했습니다. 전체를 그리면
          읽을 수 없는 그림이 됩니다.
        </p>
      )}

      <p className="note">
        배관·덕트는 선으로 접었습니다 — 엘보 마흔 개를 지나는 연결도 한 줄입니다.
        여러 설비가 한 구간을 공유하면 <strong>헤더</strong>(네모)로 그립니다.
        위에서 아래로 공급원에서 멀어지는 순서이며, 공급원이 지정되지 않은 계통은
        한 줄로 놓입니다.
      </p>
    </aside>
  );
}
