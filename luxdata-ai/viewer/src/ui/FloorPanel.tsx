import { useState, type ReactNode } from "react";
import type { GeometrySet, ViewerBundle } from "../model/types";
import type { SceneStats } from "../scene/Model";

/**
 * Working budget for 50 fps (PRD section 1.4). Not a hard limit - a user who
 * wants to see everything slowly is making a legitimate choice - so going over
 * warns rather than blocks.
 */
export const TRIANGLE_BUDGET = 2_000_000;

interface ModelGroup {
  model: string;
  label: string;
  kind: string;
  bands: GeometrySet[];
  complete: GeometrySet[];
}

/**
 * Sets grouped by Revit document, preserving the order the bundle emitted.
 *
 * The importer already sorted them (model, then band top-down), so this only
 * partitions - re-sorting here would be a second ordering rule to keep in step
 * with the first.
 */
function visibleInGroup(group: ModelGroup, visible: Set<string>): number {
  return [...group.bands, ...group.complete].filter((s) => visible.has(s.id)).length;
}

function groupByModel(sets: GeometrySet[]): ModelGroup[] {
  const groups = new Map<string, ModelGroup>();
  for (const set of sets) {
    const key = set.model ?? "";
    let group = groups.get(key);
    if (!group) {
      group = {
        model: key,
        label: set.modelLabel ?? key ?? "형상",
        kind: set.modelKind ?? "mep",
        bands: [],
        complete: [],
      };
      groups.set(key, group);
    }
    (set.isFloor ? group.bands : group.complete).push(set);
  }
  return [...groups.values()];
}

interface Props {
  /** View controls live here: everything that changes what you can see, in one place. */
  children?: ReactNode;
  mode: ViewerBundle["geometryMode"];
  note: string | null;
  sets: GeometrySet[];
  visible: Set<string>;
  mounted: Set<string>;
  loaded: Set<string>;
  stats: SceneStats | null;
  onToggle: (setId: string) => void;
  onOnly: (setId: string) => void;
  /** show this band across every model - the action that means something now */
  onOnlyBand: (band: string) => void;
  /** band the quick action offers; from the bundle, not a hardcoded "1F" */
  defaultBand: string | null;
  onAll: () => void;
  onNone: () => void;
}

export function FloorPanel({
  children,
  mode,
  note,
  sets,
  visible,
  mounted,
  loaded,
  stats,
  onToggle,
  onOnly,
  onOnlyBand,
  defaultBand,
  onAll,
  onNone,
}: Props) {
  const drawn = stats?.drawnTriangles ?? 0;
  const overBudget = drawn > TRIANGLE_BUDGET;

  // Grouped by model, because there are three of them now. The grouping is
  // driven by the sets' own `model` field - the previous two `filter` calls
  // worked only while "is this a floor" had a single answer per name.
  const groups = groupByModel(sets);
  const singleModel = groups.length <= 1;

  // 33 rows do not fit a panel capped at 48% of the stage, and scrolling past
  // two collapsed disciplines to reach the one you want is not a fix. The
  // registry model opens; context models start folded, because the usual
  // reason to touch them is the discipline toggle in the legend, not a
  // per-floor decision.
  const [folded, setFolded] = useState<Set<string>>(
    () => new Set(groups.filter((g) => g.kind !== "mep").map((g) => g.model)),
  );
  const toggleFold = (model: string) =>
    setFolded((previous) => {
      const next = new Set(previous);
      if (next.has(model)) next.delete(model);
      else next.add(model);
      return next;
    });

  const pendingBytes = sets
    .filter((s) => visible.has(s.id) && !loaded.has(s.id))
    .reduce((sum, s) => sum + s.bytes, 0);

  return (
    <aside className="panel floors">
      <div className="panel-head">
        <h2>층 / 형상 세트</h2>
        <span className="mode-tag" title={note ?? undefined}>
          {mode === "spatial" ? "공간 분할" : mode === "level" ? "레벨 분할" : "Revit 뷰"}
        </span>
      </div>

      <div className="floor-groups">
        {groups.map((group) => (
          <section key={group.model} className="floor-group">
            {!singleModel && (
              <h3 className="group-head">
                <button
                  className="fold"
                  onClick={() => toggleFold(group.model)}
                  aria-expanded={!folded.has(group.model)}
                  title={folded.has(group.model) ? "펼치기" : "접기"}
                >
                  <span className={`model-swatch ${group.kind}`} aria-hidden="true" />
                  {group.label}
                  <span className="group-count">
                    {visibleInGroup(group, visible)} / {group.bands.length + group.complete.length}
                  </span>
                  <span className="chevron">{folded.has(group.model) ? "▸" : "▾"}</span>
                </button>
              </h3>
            )}
            <ul className={folded.has(group.model) ? "floor-list folded" : "floor-list"}>
              {group.bands.map((set) => (
                <FloorRow
                  key={set.id}
                  set={set}
                  label={set.band ?? set.label}
                  checked={visible.has(set.id)}
                  loading={mounted.has(set.id) && !loaded.has(set.id)}
                  loaded={loaded.has(set.id)}
                  onToggle={() => onToggle(set.id)}
                  onOnly={() => onOnly(set.id)}
                  onOnlyBand={
                    set.band && group.kind === "mep" && !singleModel
                      ? () => onOnlyBand(set.band!)
                      : undefined
                  }
                  showPartialBadge={mode === "view"}
                  isContext={group.kind !== "mep"}
                />
              ))}
              {group.complete.map((set) => (
                <FloorRow
                  key={set.id}
                  set={set}
                  label={set.label}
                  checked={visible.has(set.id)}
                  loading={mounted.has(set.id) && !loaded.has(set.id)}
                  loaded={loaded.has(set.id)}
                  onToggle={() => onToggle(set.id)}
                  onOnly={() => onOnly(set.id)}
                  showPartialBadge={mode === "view"}
                  emphasis
                  isContext={group.kind !== "mep"}
                />
              ))}
            </ul>
          </section>
        ))}
      </div>

      <p className="note compact">
        {mode === "spatial" ? (
          <>
            층별 세트는 각 요소가 <strong>실제로 차지하는 높이 구간</strong>으로 쪼갠
            것입니다. 라이저와 기둥은 관통하는 모든 층에 전체 형상으로 들어가므로
            세트끼리 일부 겹치지만, 뷰어는 중복 사본 중 하나만 그리므로 화면 비용은
            늘지 않습니다.
            {!singleModel && (
              <>
                {" "}
                <strong>층 전체</strong>는 그 층을 세 분야 모두 켜고{" "}
                <strong>나머지 선택은 전부 해제합니다</strong> — 층을 더하려면
                체크박스를 쓰세요.
              </>
            )}
          </>
        ) : (
          <>층별 세트는 전체 세트를 레벨 배정으로 쪼갠 것이라 서로 겹치지 않습니다.</>
        )}
      </p>

      <div className="quick">
        <button onClick={onAll}>전체</button>
        <button onClick={onNone}>해제</button>
        {defaultBand && (
          <button onClick={() => onOnlyBand(defaultBand)}>{defaultBand}만</button>
        )}
      </div>

      {children}

      <div className={overBudget ? "budget over" : "budget"}>
        <div className="budget-bar">
          <span style={{ width: `${Math.min(100, (drawn / TRIANGLE_BUDGET) * 100)}%` }} />
        </div>
        <div className="budget-text">
          삼각형 {formatTriangles(drawn)} / 예산 {formatTriangles(TRIANGLE_BUDGET)}
          {stats && stats.duplicateElements > 0 && (
            <span className="dim"> · 중복 {stats.duplicateElements} 숨김</span>
          )}
        </div>
      </div>

      {pendingBytes > 0 && (
        <p className="note compact">
          {(pendingBytes / 1048576).toFixed(1)} MB 수신 중…
        </p>
      )}
      {overBudget && (
        <p className="warn">
          예산을 넘었습니다. 프레임이 떨어질 수 있습니다 — 차단하지는 않습니다.
          좌상단 FPS로 실제를 확인하세요.
        </p>
      )}
    </aside>
  );
}

function FloorRow({
  set,
  label,
  checked,
  loading,
  loaded,
  onToggle,
  onOnly,
  onOnlyBand,
  showPartialBadge,
  emphasis = false,
  isContext = false,
}: {
  set: GeometrySet;
  label?: string;
  checked: boolean;
  loading: boolean;
  loaded: boolean;
  onToggle: () => void;
  onOnly: () => void;
  onOnlyBand?: () => void;
  showPartialBadge: boolean;
  emphasis?: boolean;
  isContext?: boolean;
}) {
  const partial =
    showPartialBadge && set.ownLevelCoverage !== null && set.ownLevelCoverage < 95
      ? set.ownLevelCoverage
      : null;

  const classes = [
    "floor-row",
    checked ? "on" : "",
    emphasis ? "complete" : "",
  ].filter(Boolean).join(" ");

  return (
    <li className={classes}>
      <label>
        <input type="checkbox" checked={checked} onChange={onToggle} />
        <span className="floor-name">{label ?? set.label}</span>
      </label>
      {/*
        A context set matches no assets by design, so `assetCount` is 0 for
        every architectural and structural row - which reads as "this set is
        empty" rather than "this set holds no MEP assets". For those, the
        honest number is how many elements it draws.
      */}
      {isContext ? (
        <span className="floor-assets dim" title="이 세트가 그리는 요소 수 (자산 레코드 없음)">
          {set.elementIds.toLocaleString()}
          <span className="unit"> 요소</span>
        </span>
      ) : (
        <span className="floor-assets" title="이 세트가 담고 있는 자산 수">
          {set.assetCount.toLocaleString()}
        </span>
      )}
      <span className="floor-cost" title={`${set.triangles.toLocaleString()} 삼각형`}>
        {(set.bytes / 1048576).toFixed(1)}MB
      </span>
      {onOnlyBand && (
        <button
          className="link tiny"
          onClick={onOnlyBand}
          title="이 층만 세 분야 모두 켭니다 — 다른 층 선택은 해제됩니다"
        >
          층 전체
        </button>
      )}
      <span className="floor-state">
        {loading ? (
          <span className="spinner" title="수신 중" />
        ) : loaded ? (
          <span className="dot loaded" title="로드됨 — 체크 해제해도 다시 받지 않습니다" />
        ) : (
          <span className="dot" title="아직 로드하지 않음" />
        )}
      </span>
      {partial !== null && (
        <span className="floor-partial" title={
          `이 Revit 뷰는 단면 상자로 잘려 있어 해당 층 자산의 ${partial.toFixed(0)}%만 담고 있습니다. ` +
          `나머지는 전체 세트에만 있습니다.`
        }>
          {partial.toFixed(0)}%
        </span>
      )}
      <button className="link only" onClick={onOnly} title="이 세트만 보기">
        단독
      </button>
    </li>
  );
}

function formatTriangles(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
  if (n >= 1000) return `${(n / 1000).toFixed(0)}K`;
  return String(n);
}
