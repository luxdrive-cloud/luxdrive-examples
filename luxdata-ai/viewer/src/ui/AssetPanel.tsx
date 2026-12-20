import { useMemo, useState } from "react";
import type { IsolationPlan, LiveTag, WorkOrder } from "../model/live";
import { useTagHistory } from "../model/live";
import { TrendChart } from "./TrendChart";
import type { SelectedInfo } from "../scene/Model";
import type { Analysis, ViewerAsset, ViewerBundle } from "../model/types";

/** What `useIsolationPlan` returns, threaded down from App. */
export interface IsolationQuery {
  plan: IsolationPlan | null;
  error: string | null;
  pending: boolean;
}

interface Props {
  bundle: ViewerBundle;
  elementId: number | null;
  asset: ViewerAsset | null;
  degree: number | null;
  analysis: Analysis;
  selectedInfo: SelectedInfo | null;
  onFocus: () => void;
  onShowComplete: () => void;
  completeSetId: string | null;
  completeVisible: boolean;
  tags: LiveTag[];
  workOrders: WorkOrder[];
  onWorkOrder: (title: string) => void;
  onCloseWorkOrder: (id: string) => void;
  values: Record<string, number>;
  quality: Record<string, string>;
  onImpact: (direction?: "downstream" | "upstream" | null) => void;
  onSupply: () => void;
  onIsolate: () => void;
  isolation: IsolationQuery;
  onClear: () => void;
  onSelect: (elementId: number) => void;
}

export function AssetPanel({
  bundle,
  elementId,
  asset,
  degree,
  analysis,
  selectedInfo,
  onFocus,
  onShowComplete,
  completeSetId,
  completeVisible,
  tags,
  workOrders,
  onWorkOrder,
  onCloseWorkOrder,
  values,
  quality,
  onImpact,
  onSupply,
  onIsolate,
  isolation,
  onClear,
  onSelect,
}: Props) {
  if (elementId === null) {
    return (
      <aside className="panel inspector">
        <div className="panel-head"><h2>자산 정보</h2></div>
        <p className="note">
          3D에서 설비를 클릭하면 Revit 속성과 계통 정보가 표시됩니다.
          건축·구조 형상도 클릭되지만 <strong>참조 형상</strong>이라 자산 레코드가
          없고, 영향도·격리·에너지에는 참여하지 않습니다.
        </p>
      </aside>
    );
  }

  if (!asset) {
    return (
      <aside className="panel inspector">
        <div className="panel-head"><h2>자산 정보</h2></div>
        <Row label="Revit ElementId" value={String(elementId)} />
        <p className="warn">
          이 형상에는 대응하는 자산 레코드가 없습니다 — 건축·구조 모델의 참조
          형상이거나, 설비 모델에서 추출 범위 밖인 요소
          ({bundle.stats.geometry?.geometryWithoutAsset ?? "?"}개) 중 하나입니다.
          선택은 되지만 영향도·격리·에너지 분석의 대상이 아닙니다.
        </p>
      </aside>
    );
  }

  // Direction coverage is per system, not global: 100% on return air, 4.2% on
  // the hydronic loop. Whether a directed trace means anything here depends on
  // which system this asset belongs to.
  const flowCoverage = asset.sys
    ? (bundle.stats.flow?.coverageBySystem?.[asset.sys] ?? 0)
    : 0;

  return (
    <aside className="panel inspector">
      <div className="panel-head">
        <h2>{asset.tag ?? `element ${elementId}`}</h2>
        {asset.src && (
          <span className="badge small" title="이 계통의 공급을 만들어내는 설비로 지정됨">
            공급원
          </span>
        )}
      </div>

      <Row label="역할" value={asset.roleLabel ?? asset.role ?? "—"} />
      <Row label="계통" value={asset.sysLabel ?? asset.sys ?? "미매핑"} />
      <Row label="층" value={asset.level ?? "—"} />
      <Row label="카테고리" value={asset.cat ?? "—"} />
      <Row label="패밀리" value={asset.family ?? "—"} />
      <Row label="타입" value={asset.type ?? "—"} />
      <Row label="Revit 시스템" value={asset.sysName ?? "—"} />
      <Row label="연결 차수" value={degree === null ? "—" : String(degree)} />
      <Row label="연결 성분" value={asset.comp === null ? "—" : `#${asset.comp}`} />
      <Row label="격리 장치" value={asset.iso ? "예" : "아니오"} />
      <Row
        label="공급원"
        value={
          asset.srcN === undefined
            ? "—"
            : asset.srcN === 0
              ? supplyDesignated(bundle, asset)
                ? "미도달"
                : "미지정 계통"
              : asset.srcN === 1
                ? "1개 (단일 공급)"
                : `${asset.srcN}개 (이중 공급)`
        }
      />
      <Row label="ElementId" value={String(elementId)} mono />
      <Row label="UniqueId" value={asset.uid} mono small />

      {tags.length > 0 && (
        <LiveReadout tags={tags} values={values} quality={quality} />
      )}

      <WorkOrderSection
        assetTag={asset.tag}
        orders={workOrders}
        onCreate={onWorkOrder}
        onClose={onCloseWorkOrder}
      />

      {selectedInfo && (
        <GeometryNotice
          asset={asset}
          info={selectedInfo}
          onFocus={onFocus}
          onShowComplete={onShowComplete}
          completeSetId={completeSetId}
          completeVisible={completeVisible}
        />
      )}

      <div className="actions">
        <button onClick={() => onImpact(null)} disabled={degree === 0}>
          영향도 추적
        </button>
        {/*
         * Offered only where the model actually declares direction for this
         * system. At 0% coverage a "downstream" walk returns exactly the
         * connected region, and a button that silently does nothing different
         * is worse than no button.
         */}
        <button
          onClick={() => onImpact("downstream")}
          disabled={degree === 0 || flowCoverage === 0}
          title={
            flowCoverage === 0
              ? `${asset.sysLabel ?? "이 계통"}에는 흐름 방향 데이터가 없어 하류 추적이 연결 범위와 같습니다`
              : `이 계통 간선의 ${flowCoverage}%가 방향을 가집니다`
          }
        >
          하류
        </button>
        <button
          onClick={() => onImpact("upstream")}
          disabled={degree === 0 || flowCoverage === 0}
          title={
            flowCoverage === 0
              ? `${asset.sysLabel ?? "이 계통"}에는 흐름 방향 데이터가 없습니다`
              : `이 계통 간선의 ${flowCoverage}%가 방향을 가집니다`
          }
        >
          상류
        </button>
        {asset.src && (
          <button onClick={onSupply} title="이 공급원이 멈추면 무엇이 공급을 잃는가">
            공급 상실
          </button>
        )}
        <button onClick={onIsolate} disabled={degree === 0}>
          격리 계획
        </button>
        {analysis.kind !== "none" && (
          <button className="ghost" onClick={onClear}>
            해제
          </button>
        )}
      </div>

      {degree === 0 && (
        <p className="warn">
          이 자산은 연결 간선이 없습니다. Revit 커넥터가 결선되지 않은 요소이며
          영향도·격리 계산이 성립하지 않습니다.
        </p>
      )}

      {analysis.kind === "impact" && (
        <ImpactResult bundle={bundle} analysis={analysis} onSelect={onSelect} />
      )}
      {analysis.kind === "supply" && (
        <SupplyResult bundle={bundle} analysis={analysis} onSelect={onSelect} />
      )}
      {analysis.kind === "isolation" && (
        <IsolationResult
          bundle={bundle}
          analysis={analysis}
          isolation={isolation}
          onSelect={onSelect}
        />
      )}
    </aside>
  );
}

/**
 * Says where the element is and how complete the drawn copy is.
 *
 * The second part matters because a section-boxed floor view can clip a 25 m
 * riser down to a 35 cm stub. Rendering that stub is correct - it is what the
 * view contains - but silently showing 2% of an element while the full
 * geometry sits in another set reads as "the object is missing".
 */
function GeometryNotice({
  asset,
  info,
  onFocus,
  onShowComplete,
  completeSetId,
  completeVisible,
}: {
  asset: ViewerAsset;
  info: SelectedInfo;
  onFocus: () => void;
  onShowComplete: () => void;
  completeSetId: string | null;
  completeVisible: boolean;
}) {
  if (!info.bounds) {
    return (
      <p className="warn">
        이 자산은 현재 보이는 세트에 형상이 없습니다. 층 패널에서 해당 세트를 켜거나
        전체 세트를 사용하세요.
      </p>
    );
  }

  // Clipping is measured against Revit's own bounding box, not against another
  // loaded set: comparing sets would only notice once the complete set happened
  // to be loaded, which is exactly when the user no longer needs telling.
  //
  // Only for MEPCurves. A pipe's bounding box hugs its geometry, so the
  // comparison is sound - a 25 m riser clipped to 35 cm reads as 1.5%. A family
  // instance's box covers the whole family's extents and routinely exceeds the
  // visible solid: a 45 kW outdoor unit measures 1.56 x 4.06 x 2.81 m by its
  // box while drawing a 2.28 m sphere, which this test would call "56% clipped"
  // when nothing is clipped at all.
  const drawnSize = info.bounds.radius * 2;
  const revitSize =
    asset.curve && asset.bbox
      ? Math.max(
          asset.bbox.max.x - asset.bbox.min.x,
          asset.bbox.max.y - asset.bbox.min.y,
          asset.bbox.max.z - asset.bbox.min.z,
        ) / 1000
      : null;
  const fraction = revitSize && revitSize > 0 ? (drawnSize / revitSize) * 100 : 100;
  const clipped = revitSize !== null && revitSize > 0.5 && fraction < 60;

  return (
    <div className="geo-notice">
      <button className="link" onClick={onFocus}>
        3D에서 위치 보기
      </button>
      <span className="dim">
        {" "}· 표시 크기 {drawnSize.toFixed(2)} m
        {revitSize !== null && ` / 실제 ${revitSize.toFixed(2)} m`}
        {" "}· 세트 {info.drawnSet} · {info.drawnTriangles.toLocaleString()} 삼각형
      </span>

      {clipped && (
        <p className="warn">
          이 세트에서는 형상의 <strong>약 {fraction.toFixed(0)}%</strong>만 그려집니다
          — Revit 뷰가 단면 상자로 잘려 있어 {revitSize?.toFixed(1)} m 요소가
          {" "}{drawnSize.toFixed(2)} m 토막으로 들어왔습니다. 찾기 어려운 것이 당연합니다.
          {completeSetId && !completeVisible && (
            <>
              {" "}
              <button className="link" onClick={onShowComplete}>
                '{completeSetId}' 세트로 전체 형상 보기
              </button>
            </>
          )}
        </p>
      )}
    </div>
  );
}

const STATUS_TEXT: Record<number, string> = { 0: "정지", 1: "운전", 2: "트립" };

function LiveReadout({
  tags,
  values,
  quality,
}: {
  tags: LiveTag[];
  values: Record<string, number>;
  quality: Record<string, string>;
}) {
  // The chart follows whichever analogue point the operator last clicked, and
  // defaults to the first one: a status bit has nothing worth plotting.
  const plottable = tags.filter((t) => t.kind !== "status");
  const [plotted, setPlotted] = useState<string | null>(null);
  const activeTagId = plotted ?? plottable[0]?.id ?? null;
  const history = useTagHistory(activeTagId);

  return (
    <section className="readout">
      <div className="panel-head"><h2>실시간 계측</h2></div>
      <TrendChart history={history} />
      <ul className="tags">
        {tags.map((tag) => {
          const value = values[tag.id];
          const bad = quality[tag.id] === "bad";
          const breach = !bad && value !== undefined ? limitBreached(tag, value) : null;
          return (
            <li
              key={tag.id}
              className={[
                breach ? `breach ${breach}` : "",
                tag.id === activeTagId ? "plotted" : "",
              ].filter(Boolean).join(" ") || undefined}
              onClick={() => tag.kind !== "status" && setPlotted(tag.id)}
            >
              <span className="tag-label">{tag.label}</span>
              <span className="tag-value">
                {bad ? (
                  <span className="bad" title="계측 품질 불량 — 설비 이상이 아니라 '보이지 않는 상태'입니다">
                    계측 불량
                  </span>
                ) : value === undefined ? (
                  "—"
                ) : tag.kind === "status" ? (
                  STATUS_TEXT[Math.round(value)] ?? value
                ) : (
                  `${formatValue(value)} ${tag.unit}`
                )}
              </span>
              <span className="tag-id">{tag.id}</span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/**
 * Work raised against this asset.
 *
 * Creation only - PRD §4.2 keeps CMMS integration out of v1 - but an open order
 * also changes how the asset is drawn in 3D, which is what makes it more than a
 * list: "somebody is working on that one" is visible from across the room.
 */
function WorkOrderSection({
  assetTag,
  orders,
  onCreate,
  onClose,
}: {
  assetTag: string | null;
  orders: WorkOrder[];
  onCreate: (title: string) => void;
  onClose: (id: string) => void;
}) {
  const [title, setTitle] = useState("");
  const mine = orders.filter((o) => o.assetTag === assetTag);
  const open = mine.filter((o) => o.status === "open");

  return (
    <section className="workorders">
      <div className="panel-head">
        <h2>작업지시</h2>
        {open.length > 0 && <span className="badge small">진행 {open.length}</span>}
      </div>

      {mine.length > 0 && (
        <ul className="wo-list">
          {mine.slice(0, 5).map((order) => (
            <li key={order.id} className={order.status}>
              <span className="wo-id">{order.id}</span>
              <span className="wo-title">{order.title}</span>
              {order.status === "open" ? (
                <button className="link" onClick={() => onClose(order.id)}>완료</button>
              ) : (
                <span className="dim">완료</span>
              )}
            </li>
          ))}
        </ul>
      )}

      <form
        className="wo-form"
        onSubmit={(event) => {
          event.preventDefault();
          if (!title.trim()) return;
          onCreate(title.trim());
          setTitle("");
        }}
      >
        <input
          value={title}
          onChange={(event) => setTitle(event.target.value)}
          placeholder="작업 내용"
          maxLength={200}
        />
        <button type="submit" disabled={!title.trim()}>생성</button>
      </form>
    </section>
  );
}

function limitBreached(tag: LiveTag, value: number): "hi" | "lo" | null {
  const { hi, hiHi, lo, loLo } = tag.thresholds;
  if (hiHi !== null && value >= hiHi) return "hi";
  if (hi !== null && value >= hi) return "hi";
  if (loLo !== null && value <= loLo) return "lo";
  if (lo !== null && value <= lo) return "lo";
  return null;
}

function formatValue(value: number): string {
  const absolute = Math.abs(value);
  if (absolute >= 1000) return value.toFixed(0);
  if (absolute >= 10) return value.toFixed(1);
  return value.toFixed(2);
}

/**
 * Whether this asset's system has any source designated at all.
 *
 * Distinguishes "no source reaches this" (a gap worth looking at) from "this
 * system has no sources by design" - drainage has no supply origin, and
 * reporting both as 0 would read as a data fault.
 */
function supplyDesignated(bundle: ViewerBundle, asset: ViewerAsset): boolean {
  if (!asset.sys) return false;
  return (bundle.stats.supply?.bySystem?.[asset.sys]?.sources ?? 0) > 0;
}

function SupplyResult({
  bundle,
  analysis,
  onSelect,
}: {
  bundle: ViewerBundle;
  analysis: Extract<Analysis, { kind: "supply" }>;
  onSelect: (id: number) => void;
}) {
  const grouped = useMemo(() => groupByRole(bundle, analysis.starved), [bundle, analysis]);
  const equipment = useMemo(
    () => [...analysis.starved].filter((id) => bundle.assets[String(id)]?.roleLabel),
    [bundle, analysis],
  );

  return (
    <section className="result">
      <h3>
        <span className="chip impact" /> 공급 상실 {analysis.starved.size}개 자산
      </h3>
      {analysis.held.size > 0 ? (
        <p className="note compact">
          다른 공급원도 닿는 <strong>{analysis.held.size}개</strong>는 이 설비가 멈춰도
          공급을 유지합니다.
        </p>
      ) : (
        <p className="note compact">
          이 공급원의 영역에 이중 공급 자산이 없습니다 — 전부 단일 공급입니다.
        </p>
      )}
      <ul className="tally">
        {grouped.map(([role, count]) => (
          <li key={role}>
            <span>{role}</span>
            <span className="dim">{count}</span>
          </li>
        ))}
      </ul>
      {equipment.length > 0 && (
        <>
          <h4>공급을 잃는 설비</h4>
          <ul className="asset-links">
            {equipment.slice(0, 20).map((id) => (
              <li key={id}>
                <button className="link" onClick={() => onSelect(id)}>
                  {bundle.assets[String(id)].tag ?? id}
                </button>
                <span className="dim">{bundle.assets[String(id)].roleLabel}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      <p className="note">
        공급원에서의 <strong>도달 범위</strong>이지 하류 탐색이 아닙니다 — 이 계통은
        루프를 이루고 공급/환수 라벨이 없어, 공급원에서 바깥으로 방향을 매기면 환수
        구간이 반대로 뒤집힙니다. 또한 도달 가능성은 대칭이라 <strong>한 연결
        구역 안의 공급원들은 서로의 영역을 모두 공유</strong>합니다. 따라서 이중 공급
        판정은 "이 구역에 공급원이 둘 이상인가"까지이며, 진짜 N+1과 같은 헤더에 단지
        닿아 있는 것을 구분하지는 못합니다.
      </p>
    </section>
  );
}

function ImpactResult({
  bundle,
  analysis,
  onSelect,
}: {
  bundle: ViewerBundle;
  analysis: Extract<Analysis, { kind: "impact" }>;
  onSelect: (id: number) => void;
}) {
  const grouped = useMemo(() => groupByRole(bundle, analysis.members), [bundle, analysis]);
  const equipment = useMemo(
    () => [...analysis.members].filter((id) => bundle.assets[String(id)]?.roleLabel),
    [bundle, analysis],
  );

  return (
    <section className="result">
      <h3>
        <span className="chip impact" />{" "}
        {analysis.direction === "downstream"
          ? "하류 범위"
          : analysis.direction === "upstream"
            ? "상류 범위"
            : "영향 범위"}{" "}
        {analysis.members.size}개 자산
      </h3>
      {analysis.direction && (
        <p className={analysis.confidence > 0 ? "note compact" : "warn"}>
          {analysis.confidence > 0 ? (
            <>
              탐색 간선의 <strong>{Math.round(analysis.confidence * 100)}%</strong>가 모델에
              선언된 흐름 방향을 따랐고, 역방향 {analysis.pruned}개 분기를 제외했습니다.
              {analysis.confidence < 1 && " 나머지는 방향 정보가 없어 무방향으로 지났습니다."}
            </>
          ) : (
            <>
              이 계통에는 흐름 방향 데이터가 없어 <strong>연결 범위와 동일한 결과</strong>
              입니다. "하류"로 읽지 마십시오.
            </>
          )}
        </p>
      )}
      <ul className="tally">
        {grouped.map(([role, count]) => (
          <li key={role}>
            <span>{role}</span>
            <span className="dim">{count}</span>
          </li>
        ))}
      </ul>
      {equipment.length > 0 && (
        <>
          <h4>영향 설비</h4>
          <ul className="asset-links">
            {equipment.slice(0, 20).map((id) => (
              <li key={id}>
                <button className="link" onClick={() => onSelect(id)}>
                  {bundle.assets[String(id)].tag ?? id}
                </button>
                <span className="dim">{bundle.assets[String(id)].roleLabel}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      <p className="note">
        Revit은 계통 종류가 방향을 함의하는 곳에만 커넥터 방향을 선언합니다 — 이 모델
        전체 간선의 <strong>{bundle.stats.flow?.coveragePct ?? 0}%</strong>이며 계통별
        편차가 큽니다(환기 100%, 배기 45.9%, 냉온수 4.2%). 방향이 없는 구간은 무방향으로
        지나므로, 방향 없는 계통의 결과는 "같은 연결 영역"이지 엄밀한 하류가 아닙니다.
        탐색은 동일 계통 내로 한정됩니다.
      </p>
    </section>
  );
}

const VERDICT = {
  allowed: { label: "실행 가능", className: "ok" },
  conditional: { label: "조건부 — 확인 필요", className: "caution" },
  blocked: { label: "실행 불가", className: "bad" },
} as const;

const SEVERITY_MARK = { blocked: "✕", caution: "!", clear: "✓" } as const;

/**
 * The isolation procedure, from the backend where it can reach it.
 *
 * The device list is a minimum cut computed against designated supply sources,
 * staged in the order the steps have to be executed, and gated on four
 * permissibility checks. Without the backend this degrades to the browser's own
 * boundary walk, which is labelled as such: it cannot tell an over-isolation
 * from a correct one, and on this model there are fifteen targets where it hands
 * back a damper to close and the asset stays connected to a source afterwards.
 */
function IsolationResult({
  bundle,
  analysis,
  isolation,
  onSelect,
}: {
  bundle: ViewerBundle;
  analysis: Extract<Analysis, { kind: "isolation" }>;
  isolation: IsolationQuery;
  onSelect: (id: number) => void;
}) {
  const grouped = useMemo(() => groupByRole(bundle, analysis.collateral), [bundle, analysis]);
  const plan = isolation.plan;

  if (!plan) {
    return (
      <section className="result">
        <h3>
          <span className="chip device" /> 닫아야 할 격리 장치 {analysis.devices.size}개
        </h3>
        {isolation.pending ? (
          <p className="note">격리 계획을 계산하는 중…</p>
        ) : (
          <p className="warn">
            텔레메트리 서비스에 연결할 수 없어 <strong>브라우저 경계 탐색</strong> 결과만
            표시합니다{isolation.error ? ` (${isolation.error})` : ""}. 최소 차단 집합도,
            실행 가능 여부(이중화·운전상태·작업지시) 판정도 포함되지 않았습니다.
          </p>
        )}
        {analysis.devices.size > 0 && (
          <ul className="asset-links">
            {[...analysis.devices].map((id) => (
              <li key={id}>
                <button className="link" onClick={() => onSelect(id)}>
                  {bundle.assets[String(id)]?.tag ?? id}
                </button>
                <span className="dim">{bundle.assets[String(id)]?.roleLabel}</span>
              </li>
            ))}
          </ul>
        )}
        <h3>
          <span className="chip collateral" /> 부수 상실 {analysis.collateral.size}개 자산
        </h3>
        <ul className="tally">
          {grouped.map(([role, count]) => (
            <li key={role}>
              <span>{role}</span>
              <span className="dim">{count}</span>
            </li>
          ))}
        </ul>
        <p className="warn">의사결정 지원 정보이며 법적 LOTO 절차서를 대체하지 않습니다.</p>
      </section>
    );
  }

  const verdict = VERDICT[plan.permissibility.verdict];

  return (
    <section className="result">
      <h3>
        격리 계획
        <span className={`verdict ${verdict.className}`}>{verdict.label}</span>
      </h3>

      <ul className="checks">
        {plan.permissibility.checks.map((check) => (
          <li key={check.id} className={`check ${check.severity}`}>
            <div className="check-head">
              <span className="mark">{SEVERITY_MARK[check.severity]}</span>
              <strong>{check.title}</strong>
            </div>
            <p>{check.detail}</p>
            {check.elementIds.length > 0 && (
              <p className="check-links">
                {check.elementIds.slice(0, 8).map((id) => (
                  <button key={id} className="link" onClick={() => onSelect(id)}>
                    {bundle.assets[String(id)]?.tag ?? id}
                  </button>
                ))}
                {check.elementIds.length > 8 && (
                  <span className="dim">외 {check.elementIds.length - 8}개</span>
                )}
              </p>
            )}
          </li>
        ))}
      </ul>

      {plan.stages.length > 0 ? (
        <>
          <h3>
            <span className="chip device" /> 차단 순서 {plan.devices.length}단계
          </h3>
          {plan.stages.map((stage) => (
            <div key={stage.stage} className="iso-stage">
              <div className="iso-stage-head">{stage.label}</div>
              <ol className="steps">
                {stage.devices.map((device) => (
                  <li key={device.uid} value={device.step}>
                    {/* Rendered, not left to the list marker: the laid-out row
                        is a flex box, which suppresses the marker, and the step
                        order is the safety content of the procedure. */}
                    <span className="step-no">{device.step}</span>
                    <button
                      className="link"
                      onClick={() => device.elementId !== null && onSelect(device.elementId)}
                    >
                      {device.tag ?? device.uid.slice(0, 8)}
                    </button>
                    <span className="dim">{device.roleLabel}</span>
                    {device.normallyOpen === false && (
                      <span className="dim small">상시닫힘</span>
                    )}
                  </li>
                ))}
              </ol>
            </div>
          ))}
          <p className="note compact">
            복구는 역순입니다 —{" "}
            {plan.recovery.map((d) => d.tag ?? d.uid.slice(0, 8)).join(" → ")}. 유체를
            회복한 뒤 전원을 넣어, 닫힌 밸브를 향해 기동하는 일이 없도록 합니다.
          </p>
        </>
      ) : (
        <p className="note">
          닫을 차단 기기가 없습니다. 위의 판정 이유를 확인하십시오 — 격리가 완료되었다는
          뜻이 아닙니다.
        </p>
      )}

      <h3>
        <span className="chip collateral" /> 부수 상실 {plan.collateral.count}개 자산
      </h3>
      {plan.collateral.count === 0 ? (
        <p className="note compact">이 격리로 공급을 잃는 다른 자산은 없습니다.</p>
      ) : (
        <>
          <ul className="tally">
            {grouped.map(([role, count]) => (
              <li key={role}>
                <span>{role}</span>
                <span className="dim">{count}</span>
              </li>
            ))}
          </ul>
          {plan.collateral.instrumentedCount > 0 && (
            <p className="note compact">
              이 중 계측 설비 {plan.collateral.instrumentedCount}대:{" "}
              {plan.collateral.assets.slice(0, 6).map((a) => a.tag ?? a.uid.slice(0, 8)).join(", ")}
              {plan.collateral.truncated ? " …" : ""}
            </p>
          )}
        </>
      )}

      <p className="note">
        {plan.method === "min_cut"
          ? `지정 공급원 ${plan.sourceCount}개와 분리하는 최소 차단 집합입니다.`
          : "지정 공급원이 없어 경계 탐색으로 계산했으며, 최소 집합이라는 보장은 없습니다."}{" "}
        전기 차단 → 유체 차단 → 잔압 해소 순서이며, 비어 있는 단계는 표시하지 않습니다.
      </p>
      <p className="warn">
        의사결정 지원 정보이며 법적 LOTO 절차서를 대체하지 않습니다. BimTwin은 설비에
        제어 신호를 쓰지 않습니다 — 모든 조작은 사람이 현장에서 수행합니다.
      </p>
    </section>
  );
}

function groupByRole(bundle: ViewerBundle, ids: Set<number>): [string, number][] {
  const tally = new Map<string, number>();
  for (const id of ids) {
    const asset = bundle.assets[String(id)];
    const role = asset?.roleLabel ?? (asset?.curve ? "배관/덕트" : "기타");
    tally.set(role, (tally.get(role) ?? 0) + 1);
  }
  return [...tally.entries()].sort((a, b) => b[1] - a[1]);
}

function Row({
  label,
  value,
  mono,
  small,
}: {
  label: string;
  value: string;
  mono?: boolean;
  small?: boolean;
}) {
  const classes = ["row-value"];
  if (mono) classes.push("mono");
  if (small) classes.push("small");
  return (
    <div className="row">
      <span className="row-label">{label}</span>
      <span className={classes.join(" ")}>{value}</span>
    </div>
  );
}
