import { useEffect, useState } from "react";
import { fetchRooms, type Room, type RoomsBundle } from "../model/rooms";
import { RoomDetail, RoomList, RoomSummary } from "./RoomList";
import { PanelTabs, type AnalysisTab } from "./PanelTabs";

interface Props {
  /** the room App has selected, so the panel can show it rather than re-find it */
  room: Room | null;
  onClearRoom: () => void;
  selectedRoom: string | null;
  onSelectRoom: (room: Room) => void;
  tab: AnalysisTab;
  onTab: (tab: AnalysisTab) => void;
}

/**
 * Rooms in the main screen's analysis slot.
 *
 * Summary first, list second, because the panel is 360px wide and 44% tall -
 * enough to answer "how much floor area is there, and where" but not enough to
 * work through 113 rows. The standalone window at /rooms.html is for that, and
 * the button to open it is right here rather than being something you have to
 * know about.
 */
export function RoomPanel({
  room,
  onClearRoom,
  selectedRoom,
  onSelectRoom,
  tab,
  onTab,
}: Props) {
  const [bundle, setBundle] = useState<RoomsBundle | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [view, setView] = useState<"summary" | "list">("summary");

  // Fetched here rather than in App: rooms are not needed for first paint, and
  // a reader who never opens this tab should not pay for them.
  useEffect(() => {
    let cancelled = false;
    fetchRooms()
      .then((data) => !cancelled && setBundle(data))
      .catch((cause: Error) => !cancelled && setError(cause.message));
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <aside className="panel energy rooms-panel">
      <div className="panel-head">
        <PanelTabs active={tab} onChange={onTab} />
        <span className="dim small">
          {bundle ? `${bundle.document ?? ""} · 건축 모델` : ""}
        </span>
      </div>

      {error && <p className="warn">{error}</p>}
      {!bundle && !error && <p className="note">실 데이터를 읽는 중…</p>}

      {bundle && (
        <>
          <div className="rooms-switch">
            <button
              className={view === "summary" ? "on" : ""}
              onClick={() => setView("summary")}
            >
              요약
            </button>
            <button
              className={view === "list" ? "on" : ""}
              onClick={() => setView("list")}
            >
              목록
            </button>
            <button
              className="link"
              onClick={() => window.open("/rooms.html", "bimtwin-rooms")}
              title="실 목록을 별도 창으로 엽니다 — 듀얼 모니터에서 3D와 나란히 둘 수 있습니다"
            >
              창으로 열기 ↗
            </button>
          </div>

          {/*
            The selected room goes ABOVE the view rather than replacing it.
            Replacing it would answer the click and then strand the reader -
            picking a second room would mean clearing the first to get the list
            back. Before this the click produced a camera move and nothing to
            read at all.
          */}
          {room && <RoomDetail room={room} onClear={onClearRoom} />}

          {view === "summary" ? (
            <RoomSummary bundle={bundle} />
          ) : (
            <RoomList
              bundle={bundle}
              selected={selectedRoom}
              onSelect={onSelectRoom}
              dense
            />
          )}
        </>
      )}
    </aside>
  );
}
