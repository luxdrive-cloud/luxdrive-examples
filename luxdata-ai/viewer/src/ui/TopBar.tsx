import { useState } from "react";
import type { AlarmCounts } from "../model/live";
import type { ViewerBundle } from "../model/types";
import type { SceneStats } from "../scene/Model";

interface Props {
  bundle: ViewerBundle;
  stats: SceneStats | null;
  counts: AlarmCounts;
  connected: boolean;
  onSearch: (elementId: number) => void;
}

export function TopBar({ bundle, stats, counts, connected, onSearch }: Props) {
  const geometry = bundle.stats.geometry;
  return (
    <header className="topbar">
      <div className="title">
        <strong>BimTwin</strong>
        <span className="subtitle">사무소 건물 설비 Digital Twin · 뷰어 프로토타입</span>
      </div>

      <Search bundle={bundle} onSearch={onSearch} />

      <div className="metrics">
        {connected && (
          <div className="metric alarm-headline" title="활성 경보 (P1 서비스 중단·안전 / P2 성능 저하·주의)">
            <span className="metric-value">
              <span className={counts.P1 ? "pri p1" : "pri p1 zero"}>{counts.P1}</span>
              <span className={counts.P2 ? "pri p2" : "pri p2 zero"}>{counts.P2}</span>
              <span className={counts.P3 ? "pri p3" : "pri p3 zero"}>{counts.P3}</span>
            </span>
            <span className="metric-label">활성 경보</span>
          </div>
        )}
        <Metric label="자산" value={bundle.stats.assets.toLocaleString()} />
        <Metric
          label="형상 보유"
          value={bundle.stats.assetsWithGeometry.toLocaleString()}
          hint={geometry ? `${geometry.assetsWithoutGeometry.toLocaleString()}개는 이 뷰에 형상 없음` : undefined}
        />
        <Metric label="연결 간선" value={bundle.stats.edges.toLocaleString()} />
        <Metric label="격리 장치" value={String(bundle.stats.isolationDevices)} />
        {stats && (
          <>
            <Metric
              label="표시 중 세트"
              value={String(stats.visibleSetCount)}
              hint={
                `화면에 그려지는 세트 ${stats.visibleSetCount}개. ` +
                `GPU에 올라와 있는 세트는 ${stats.loadedSets.length}개입니다 — ` +
                `층을 끄거나 바꿔도 내려받은 형상은 유지합니다: ` +
                stats.loadedSets.join(", ")
              }
            />
            <Metric label="메시" value={stats.drawnMeshes.toLocaleString()} />
            <Metric
              label="삼각형"
              value={stats.drawnTriangles.toLocaleString()}
              hint="현재 그려지는 수 — 숨긴 층·계통과 중복 메시는 제외됩니다"
            />
          </>
        )}
      </div>

      {/*
        Identity provenance, stated rather than assumed. A scene joined on
        ElementId renders exactly as confidently as one joined on UniqueId, and
        a stale pairing looks completely normal, so the only honest place for
        this is on screen next to the data it qualifies.
      */}
      {(bundle.provenance?.mismatchedSets?.length || stats?.identityMismatches) ? (
        <div className="banner-warn" title={
          bundle.provenance?.mismatchedSets?.map((m) => `${m.set}: ${m.reason}`).join(" · ")
        }>
          <span className="badge">ID 불일치</span>
          형상과 자산 데이터가 <strong>서로 다른 모델 리비전</strong>에서 나왔습니다. ElementId는
          모델 재작업 시 재할당되므로 일부 형상이 다른 자산으로 귀속될 수 있습니다. 양쪽을 같은
          리비전에서 다시 내보내십시오.
        </div>
      ) : bundle.provenance?.joinKey === "elementId" ? (
        <div className="banner-warn">
          <span className="badge">ID 미검증</span>
          자산 ID가 <strong>ElementId</strong>로 연결되어 있습니다. 이 추출본의 리비전에서만
          유효합니다 — <code>tools/glb_stamp.py</code>로 GLB에 UniqueId를 주입하면 재작업에도
          안전해집니다.
        </div>
      ) : null}

    </header>
  );
}

/**
 * Find an asset by Revit ElementId or tag.
 *
 * Added because "element 17295280 is not visible" turned out to mean "it is
 * rendered, as a 35 cm stub of a 25 m riser, somewhere in a 100 m building".
 * There was no way to go to a known element, so there was no way to tell
 * 'missing' from 'tiny and far away'.
 */
function Search({
  bundle,
  onSearch,
}: {
  bundle: ViewerBundle;
  onSearch: (elementId: number) => void;
}) {
  const [query, setQuery] = useState("");
  const [miss, setMiss] = useState<string | null>(null);

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    const text = query.trim();
    if (!text) return;

    if (/^\d+$/.test(text) && bundle.assets[text]) {
      setMiss(null);
      onSearch(Number(text));
      return;
    }

    const lowered = text.toLowerCase();
    const hit = Object.entries(bundle.assets).find(
      ([elementId, asset]) =>
        asset.tag?.toLowerCase() === lowered || elementId === text,
    );
    if (hit) {
      setMiss(null);
      onSearch(Number(hit[0]));
    } else {
      setMiss(`'${text}' 을(를) 찾지 못했습니다`);
    }
  };

  return (
    <form className="search" onSubmit={submit}>
      <input
        value={query}
        onChange={(event) => {
          setQuery(event.target.value);
          setMiss(null);
        }}
        placeholder="ElementId 또는 태그 (예: 17295280, 1F-P-001)"
        aria-label="자산 찾기 — ElementId 또는 태그"
        spellCheck={false}
      />
      <button type="submit">찾기</button>
      {miss && <span className="search-miss">{miss}</span>}
    </form>
  );
}

function Metric({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="metric" title={hint}>
      <span className="metric-value">{value}</span>
      <span className="metric-label">{label}</span>
    </div>
  );
}
