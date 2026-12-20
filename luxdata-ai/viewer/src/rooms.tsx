import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { fetchRooms, type Room, type RoomsBundle } from "./model/rooms";
import { RoomDetail, RoomList, RoomSummary } from "./ui/RoomList";
import "./styles.css";

/**
 * The room schedule as its own window.
 *
 * A separate Vite entry rather than a route, because what is wanted is a
 * second WINDOW - something to put on the other monitor next to the 3D view -
 * not navigation. The main app never goes here; it calls `window.open`. A
 * router's entire value is URL-to-state mapping and back/forward, none of
 * which applies.
 *
 * Separate entry also means separate module graph: this page never imports
 * three.js, never opens an SSE connection and never fetches the 2 MB bundle,
 * because rendering a table needs none of it.
 */
function RoomsWindow() {
  const [bundle, setBundle] = useState<RoomsBundle | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [linked, setLinked] = useState(false);

  useEffect(() => {
    let cancelled = false;
    fetchRooms()
      .then((data) => !cancelled && setBundle(data))
      .catch((cause: Error) => !cancelled && setError(cause.message));
    return () => {
      cancelled = true;
    };
  }, []);

  // With an opener, picking a room drives the 3D view in the other window.
  // Without one this is a perfectly good read-only schedule, which is why
  // nothing here depends on the link existing.
  useEffect(() => {
    setLinked(Boolean(window.opener));
  }, []);

  const picked = bundle?.rooms.find((r) => r.uniqueId === selected) ?? null;

  const select = (room: Room) => {
    setSelected(room.uniqueId);
    if (!window.opener) return;
    // Explicit origin, never "*". This viewer is loopback-only, but an
    // unchecked postMessage target is a habit worth not forming.
    window.opener.postMessage(
      { type: "bimtwin:selectRoom", uniqueId: room.uniqueId },
      window.location.origin,
    );
  };

  return (
    <div className="rooms-window">
      <header className="topbar">
        <div className="title">
          <strong>BimTwin</strong>
          <span className="subtitle">실 목록 · 건축 모델</span>
        </div>
        <div className="metrics">
          <div className="metric">
            <span className="metric-value">
              {bundle ? bundle.counts.rooms : "—"}
            </span>
            <span className="metric-label">실</span>
          </div>
          <div className="metric">
            <span className="metric-value">
              {bundle ? bundle.counts.totalAreaM2.toLocaleString() : "—"}
            </span>
            <span className="metric-label">m² 연면적</span>
          </div>
          <div className="metric">
            <span className="metric-value">{linked ? "연결됨" : "단독"}</span>
            <span className="metric-label">3D 창</span>
          </div>
        </div>
      </header>

      <main className="rooms-main">
        {error && <p className="warn">{error}</p>}
        {!bundle && !error && <p className="note">실 데이터를 읽는 중…</p>}
        {bundle && (
          <>
            <section className="rooms-col list">
              <RoomList
                bundle={bundle}
                selected={selected}
                onSelect={select}
              />
            </section>
            <section className="rooms-col side">
              {/*
                The selected room takes the side column; the building summary
                is what it shows when nothing is picked. Picking a room used to
                change only the row highlight, leaving the reader with a
                building total they had already read.
              */}
              {picked ? (
                <RoomDetail room={picked} onClear={() => setSelected(null)} />
              ) : (
                <RoomSummary bundle={bundle} />
              )}
              {!linked && (
                <p className="note compact">
                  이 창은 단독으로 열렸습니다. 메인 화면의 <strong>실 → 창으로
                  열기</strong>로 열면 실을 고를 때 3D 뷰가 따라 움직입니다.
                </p>
              )}
            </section>
          </>
        )}
      </main>
    </div>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <RoomsWindow />
  </StrictMode>,
);
