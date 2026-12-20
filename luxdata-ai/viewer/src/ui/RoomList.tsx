import { useMemo, useState } from "react";
import {
  groupByType,
  roomExtent,
  sortRooms,
  type Room,
  type RoomSort,
  type RoomsBundle,
} from "../model/rooms";

interface Props {
  bundle: RoomsBundle;
  /** band order from the main bundle; falls back to the order rooms arrive in */
  bandOrder?: string[];
  selected?: string | null;
  onSelect?: (room: Room) => void;
  /** compact enough for the 360px analysis panel */
  dense?: boolean;
}

/**
 * The room schedule, shared by the panel tab and the standalone window.
 *
 * One component for both surfaces so the two cannot drift into disagreeing
 * about the same building - which is the whole reason the numbers are worth
 * showing twice.
 */
export function RoomList({ bundle, bandOrder, selected, onSelect, dense = false }: Props) {
  const [sort, setSort] = useState<RoomSort>("band");
  const [band, setBand] = useState<string | null>(null);
  const [query, setQuery] = useState("");

  const order = bandOrder?.length ? bandOrder : bundle.bands.map((b) => b.band);

  const rooms = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const filtered = bundle.rooms.filter((room) => {
      if (band && room.band !== band) return false;
      if (!needle) return true;
      return (
        (room.name ?? "").toLowerCase().includes(needle) ||
        (room.number ?? "").toLowerCase().includes(needle) ||
        (room.level ?? "").toLowerCase().includes(needle)
      );
    });
    return sortRooms(filtered, sort, order);
  }, [bundle.rooms, band, query, sort, order]);

  const shownArea = useMemo(
    () => rooms.reduce((sum, room) => sum + (room.areaM2 ?? 0), 0),
    [rooms],
  );

  return (
    <div className={dense ? "rooms dense" : "rooms"}>
      <div className="rooms-summary">
        <span>
          <strong>{bundle.counts.rooms}</strong> 실
        </span>
        <span>
          <strong>{bundle.counts.totalAreaM2.toLocaleString()}</strong> m²
        </span>
        {bundle.counts.unplaced > 0 && (
          <span className="warn-inline" title="모델에 위치가 없는 실 - 일정표에는 있지만 3D에는 없습니다">
            미배치 {bundle.counts.unplaced}
          </span>
        )}
        {bundle.counts.notEnclosed > 0 && (
          <span className="warn-inline" title="배치됐지만 경계가 닫히지 않아 면적이 0인 실 - 모델링 결함입니다">
            미폐합 {bundle.counts.notEnclosed}
          </span>
        )}
      </div>

      <div className="rooms-controls">
        {/*
          Labelled, not just placeheld. A placeholder vanishes on the first
          keystroke and is not an accessible name, and the two selects below
          have no placeholder at all - they reached assistive tech as a bare
          "combo box", with nothing to say which was the floor filter and
          which the sort order.
        */}
        <input
          type="search"
          value={query}
          placeholder="실명 · 번호 · 레벨"
          aria-label="실 검색 — 실명 · 번호 · 레벨"
          onChange={(event) => setQuery(event.target.value)}
        />
        <select
          value={band ?? ""}
          aria-label="층으로 거르기"
          onChange={(event) => setBand(event.target.value || null)}
        >
          <option value="">전체 층</option>
          {bundle.bands.map((entry) => (
            <option key={entry.band} value={entry.band}>
              {entry.band} ({entry.rooms})
            </option>
          ))}
        </select>
        <select
          value={sort}
          aria-label="정렬 기준"
          onChange={(event) => setSort(event.target.value as RoomSort)}
        >
          <option value="band">층·번호순</option>
          <option value="area">면적순</option>
          <option value="name">실명순</option>
        </select>
      </div>

      {(band || query) && (
        <p className="note compact">
          {rooms.length}실 · {Math.round(shownArea).toLocaleString()} m² 표시 중
        </p>
      )}

      <ul className="room-rows">
        {rooms.map((room) => (
          <li
            key={room.uniqueId}
            className={[
              "room-row",
              selected === room.uniqueId ? "on" : "",
              room.placed ? "" : "unplaced",
            ].filter(Boolean).join(" ")}
          >
            <button
              onClick={() => room.placed && onSelect?.(room)}
              disabled={!room.placed || !onSelect}
              title={
                room.placed
                  ? "3D에서 이 실의 범위를 표시합니다"
                  : "배치되지 않은 실 — 모델에 위치가 없습니다"
              }
            >
              <span className="room-band">{room.band ?? room.level ?? "—"}</span>
              <span className="room-no">{room.number ?? "—"}</span>
              <span className="room-name">{room.name ?? "(이름 없음)"}</span>
              <span className="room-area">
                {room.areaM2 === null ? "—" : room.areaM2.toFixed(1)}
                <span className="unit"> m²</span>
              </span>
            </button>
          </li>
        ))}
      </ul>

      {rooms.length === 0 && <p className="note">조건에 맞는 실이 없습니다.</p>}
    </div>
  );
}

/**
 * What one room actually holds.
 *
 * Until this existed, picking a room highlighted the row, drew its box and
 * flew the camera - and then showed nothing. Every field below was already in
 * `rooms_model.json` and none of it reached a screen, while the panel beside
 * it kept saying "3D에서 설비를 클릭하면" with a room selected.
 *
 * Finishes (仕上表 床/壁/天井) and the per-room lighting and power densities
 * are visible in Revit and are NOT here, because `bimtwin_export_rooms` does
 * not read them yet. Saying so is the point: a detail panel that quietly stops
 * at the fields that happen to exist teaches the reader the rest is absent
 * from the model.
 */
export function RoomDetail({ room, onClear }: { room: Room; onClear?: () => void }) {
  const extent = roomExtent(room);
  const rows: [string, string][] = [
    ["층", room.band ? `${room.band}${room.level && room.level !== room.band ? ` (${room.level})` : ""}` : room.level ?? "—"],
    ["번호", room.number ?? "—"],
    ["면적", room.areaM2 === null ? "—" : `${room.areaM2.toFixed(2)} m²`],
    [
      "둘레",
      room.perimeterMm === null ? "—" : `${(room.perimeterMm / 1000).toFixed(2)} m`,
    ],
    [
      "높이",
      room.unboundedHeightMm === null
        ? "—"
        : `${(room.unboundedHeightMm / 1000).toFixed(2)} m`,
    ],
    [
      "상한",
      room.upperLimit
        ? `${room.upperLimit}${room.limitOffsetMm ? ` + ${(room.limitOffsetMm / 1000).toFixed(2)} m` : ""}`
        : "—",
    ],
    [
      "범위 상자",
      extent
        ? `${extent.widthM.toFixed(2)} × ${extent.depthM.toFixed(2)} × ${extent.heightM.toFixed(2)} m`
        : "—",
    ],
    ["체적", room.volumeM3 === null ? "계산 꺼짐" : `${room.volumeM3.toFixed(1)} m³`],
    ["ElementId", String(room.elementId)],
  ];

  return (
    <div className="room-detail">
      <div className="panel-head">
        <h4 className="sub-head">
          {room.name ?? "(이름 없음)"} <span className="dim">{room.number ?? ""}</span>
        </h4>
        {onClear && (
          <button className="link" onClick={onClear} title="선택을 해제합니다">
            해제
          </button>
        )}
      </div>

      <dl className="room-facts">
        {rows.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>

      {extent && room.areaM2 !== null && room.areaM2 > extent.footprintM2 && (
        <p className="note compact">
          면적({room.areaM2.toFixed(1)} m²)이 범위 상자의 바닥면적(
          {extent.footprintM2.toFixed(1)} m²)보다 큽니다. Revit은 면적을
          <strong> 실 경계선</strong>(기본값: 벽 중심선) 기준으로 재고, 상자는
          <strong> 실 형상의 외곽</strong>이라 벽 두께의 절반만큼 어긋납니다.
          좁은 실일수록 차이가 큽니다.
        </p>
      )}

      <p className="note compact">
        마감(床·壁·天井)과 실별 조명·전력 부하는 Revit에는 있지만 아직 추출하지
        않습니다 — <code>bimtwin_export_rooms</code>가 읽는 파라미터에 없습니다.
      </p>
    </div>
  );
}

/** Per-floor and per-type totals - the summary view for the main screen. */
export function RoomSummary({ bundle, bandOrder }: { bundle: RoomsBundle; bandOrder?: string[] }) {
  const order = bandOrder?.length ? bandOrder : bundle.bands.map((b) => b.band);
  const bands = useMemo(() => {
    const rank = new Map(order.map((band, index) => [band, index]));
    return [...bundle.bands].sort(
      (a, b) => (rank.get(a.band) ?? 99) - (rank.get(b.band) ?? 99),
    );
  }, [bundle.bands, order]);

  // Top 6 by area, and what that leaves out. The chart used to stop at six
  // with no marker: this building has 29 room types, so a reader saw six types
  // totalling 16 rooms under a heading that says 113 실 and had no way to tell
  // the list was cut. The remainder is now a row of its own.
  const TYPES_SHOWN = 6;
  const allTypes = useMemo(() => groupByType(bundle.rooms), [bundle.rooms]);
  const types = allTypes.slice(0, TYPES_SHOWN);
  const rest = allTypes.slice(TYPES_SHOWN);
  const restRooms = rest.reduce((sum, t) => sum + t.count, 0);
  const restArea = rest.reduce((sum, t) => sum + t.areaM2, 0);
  const widest = Math.max(...bands.map((b) => b.areaM2), 1);

  return (
    <div className="rooms summary">
      <div className="energy-total">
        <span>
          {bundle.counts.totalAreaM2.toLocaleString()}
          <span className="dim"> m² 연면적</span>
        </span>
        <span>
          {bundle.counts.rooms}
          <span className="dim"> 실</span>
        </span>
      </div>

      <h4 className="sub-head">층별</h4>
      <ul className="energy-bars">
        {bands.map((entry) => (
          <li key={entry.band}>
            <span className="energy-name">{entry.band}</span>
            <span className="energy-bar">
              <span style={{ width: `${(entry.areaM2 / widest) * 100}%` }} />
            </span>
            <span className="energy-kw">
              {Math.round(entry.areaM2).toLocaleString()} m²
            </span>
          </li>
        ))}
      </ul>

      <h4 className="sub-head">
        실 유형 (면적순){" "}
        <span className="dim">
          상위 {types.length} / {allTypes.length}
        </span>
      </h4>
      <ul className="energy-bars">
        {types.map((type) => (
          <li key={type.name}>
            <span className="energy-name">{type.name}</span>
            <span className="energy-bar">
              <span style={{ width: `${(type.areaM2 / types[0].areaM2) * 100}%` }} />
            </span>
            <span className="energy-kw">
              {type.count}실 · {Math.round(type.areaM2).toLocaleString()} m²
            </span>
          </li>
        ))}
        {rest.length > 0 && (
          <li className="rest" title={rest.map((t) => `${t.name} ${t.count}실`).join(", ")}>
            <span className="energy-name dim">그 외 {rest.length}종</span>
            <span className="energy-bar">
              <span style={{ width: `${(restArea / types[0].areaM2) * 100}%` }} />
            </span>
            <span className="energy-kw dim">
              {restRooms}실 · {Math.round(restArea).toLocaleString()} m²
            </span>
          </li>
        )}
      </ul>

      <p className="note compact">
        건축 모델(<code>2_サンプル意匠</code>)의 실 객체입니다. 면적은 Revit이 계산한
        값이며, 이 연면적이 있어야 에너지원단위(EUI)를 낼 수 있습니다.
      </p>
    </div>
  );
}
