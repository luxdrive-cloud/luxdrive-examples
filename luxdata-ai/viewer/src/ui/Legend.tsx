import { useMemo } from "react";
import type { ViewerBundle } from "../model/types";

interface Props {
  bundle: ViewerBundle;
  hiddenSystems: Set<string>;
  /** context models switched off by discipline */
  hiddenModels: Set<string>;
  visibleSets: Set<string>;
  /** distinct elements actually drawn, per model key; from the scene itself */
  drawnByModel: Record<string, number>;
  onToggle: (id: string) => void;
  onToggleModel: (key: string) => void;
  onShowAll: () => void;
}

export function Legend({
  bundle,
  hiddenSystems,
  hiddenModels,
  visibleSets,
  drawnByModel,
  onToggle,
  onToggleModel,
  onShowAll,
}: Props) {
  /**
   * Per-system counts for the *current* floor selection.
   *
   * The bundle ships a static `withGeometry` per system, but that number is
   * for every set at once. Showing it while only 2F is on would claim 816
   * cooling-water assets are visible when 40 are. The legend's job is to say
   * what is on screen, so it recounts.
   */
  const counts = useMemo(() => {
    const visible = new Map<string, number>();
    for (const asset of Object.values(bundle.assets)) {
      if (!asset.sys) continue;
      if (!asset.sets.some((setId) => visibleSets.has(setId))) continue;
      visible.set(asset.sys, (visible.get(asset.sys) ?? 0) + 1);
    }
    return visible;
  }, [bundle, visibleSets]);

  const contextModels = Object.entries(bundle.models?.context ?? {});

  return (
    <aside className="panel legend">
      {/*
        Two filters, kept apart because they answer different questions. A
        system is a network inside the MEP model; a model is a whole Revit
        document. Until this existed, context geometry could not be hidden by
        any filter at all - the system filter needed an asset with a system,
        and a wall has neither - so the only way to get architecture off the
        screen was to uncheck its whole set.
      */}
      {contextModels.length > 0 && (
        <>
          <div className="panel-head">
            <h2>분야</h2>
          </div>
          <ul className="legend-list">
            {contextModels.map(([key, info]) => {
              const hidden = hiddenModels.has(key);
              // Same contract as the system rows below: on screen / in the
              // document. This used to print `info.elements` alone, so the row
              // read "건축 4,618" with one floor loaded and 846 drawn - the
              // static total, sitting directly above rows that meant something
              // else, under a note that says the first number follows the floor
              // selection.
              const onScreen = drawnByModel[key] ?? 0;
              return (
                <li key={key}>
                  <button
                    className={hidden ? "legend-item hidden" : "legend-item"}
                    onClick={() => onToggleModel(key)}
                    title={
                      hidden
                        ? `${info.document ?? key} — 숨김. 문서 전체는 요소 ${info.elements.toLocaleString()}개입니다.`
                        : `${info.document ?? key} — 지금 화면에 ${onScreen.toLocaleString()}개, 문서 전체는 ${info.elements.toLocaleString()}개. 자산 레지스트리 밖의 참조 형상입니다.`
                    }
                  >
                    <span className={`swatch model ${info.kind}`} />
                    <span className="legend-label">{info.label}</span>
                    <span className="legend-count">
                      {onScreen.toLocaleString()}
                      <span className="dim"> / {info.elements.toLocaleString()}</span>
                      {info.rooms ? <span className="dim"> · 실 {info.rooms}</span> : null}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
          <p className="note compact">
            숫자는 <strong>지금 화면에 그려진 요소 / 그 문서의 전체 요소</strong>입니다.
            뒤 숫자는 추출한 요소 수이므로, 형상이 없는 요소만큼 전부 켜도 앞
            숫자가 모자랍니다. 건축·구조는 <strong>참조 형상</strong>입니다 —
            선택하면 이름과 분류가 뜨지만 영향도·격리·에너지·알람에는 참여하지
            않습니다. 벽에는 커넥터도 계통도 계측점도 없기 때문입니다.
          </p>
        </>
      )}

      <div className="panel-head">
        <h2>유틸리티 계통</h2>
        {hiddenSystems.size > 0 && (
          <button className="link" onClick={onShowAll}>
            전체 표시
          </button>
        )}
      </div>

      <ul className="legend-list">
        {bundle.systems.map((system) => {
          const hidden = hiddenSystems.has(system.id);
          const onScreen = counts.get(system.id) ?? 0;
          return (
            <li key={system.id}>
              <button
                className={hidden ? "legend-item hidden" : "legend-item"}
                onClick={() => onToggle(system.id)}
                title={
                  onScreen === 0
                    ? "현재 선택한 층에 이 계통의 자산이 없습니다"
                    : `현재 층 선택에서 ${onScreen}개가 3D에 있습니다`
                }
              >
                <span className="swatch" style={{ background: system.color }} />
                <span className="legend-label">{system.label}</span>
                <span className="legend-count">
                  {onScreen.toLocaleString()}
                  <span className="dim"> / {system.count.toLocaleString()}</span>
                </span>
              </button>
            </li>
          );
        })}
      </ul>

      {/*
       * Why the gap between the two numbers exists depends entirely on how the
       * sets were cut, so this note has to follow `geometryMode`. Leaving the
       * section-box wording up under a spatial split told the operator the
       * opposite of what the floor panel said right above it.
       */}
      <p className="note">
        숫자는 <strong>현재 층 선택에서 보이는 자산 / 전체 자산</strong>입니다.
        층을 바꾸면 앞 숫자가 따라 변합니다.{" "}
        {bundle.geometryMode === "spatial" ? (
          <>
            세트는 각 요소가 실제로 차지하는 높이 구간으로 나뉘므로, 여러 층을
            관통하는 라이저는 지나가는 모든 층에서 함께 집계됩니다. 남는 차이는
            꺼져 있는 층의 자산입니다.
          </>
        ) : bundle.geometryMode === "level" ? (
          <>
            세트는 Revit의 레벨 배정으로 나뉩니다. 레벨 배정은 공간 필터가
            아니라서, 1F에 배정된 라이저는 전 층을 관통하더라도 1F에서만
            집계됩니다.
          </>
        ) : (
          <>
            차이가 남는 것은 해당 Revit 뷰가 단면 상자로 잘려 있기 때문이고,
            레벨 배정은 공간 필터가 아니라서 1F에 배정된 라이저가 전 층을
            관통합니다.
          </>
        )}
      </p>
    </aside>
  );
}
