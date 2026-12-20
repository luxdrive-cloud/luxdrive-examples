import { useState } from "react";
import {
  type AlarmCounts,
  type LiveAlarm,
  type Priority,
  useGroupedAlarms,
} from "../model/live";

interface Props {
  connected: boolean;
  error: string | null;
  alarms: LiveAlarm[];
  counts: AlarmCounts;
  onAck: (id: string) => void;
  onShelve: (id: string, reason: string, durationSec: number) => Promise<string | null>;
  onUnshelve: (id: string) => void;
  shelved: LiveAlarm[];
  onWorkOrder: (alarm: LiveAlarm) => void;
  onSelect: (elementId: number) => void;
  scenarios: { name: string; label: string; description: string }[];
  onScenario: (name: string) => void;
  onClearFaults: () => void;
  scenarioError: string | null;
}

/** Shelve durations an operator picks from. All well inside the one-shift cap. */
const SHELVE_CHOICES: { label: string; seconds: number }[] = [
  { label: "30분", seconds: 30 * 60 },
  { label: "2시간", seconds: 2 * 3600 },
  { label: "8시간 (1교대)", seconds: 8 * 3600 },
];

/**
 * Shelving needs a reason before it will submit.
 *
 * Not a nicety: the reason is the only thing that makes a silenced alarm
 * auditable later, and the backend refuses without it. Asking here means the
 * operator is told before the round trip rather than after.
 */
function ShelveForm({
  onSubmit,
  onCancel,
}: {
  onSubmit: (reason: string, seconds: number) => Promise<string | null>;
  onCancel: () => void;
}) {
  const [reason, setReason] = useState("");
  const [seconds, setSeconds] = useState(SHELVE_CHOICES[0].seconds);
  const [error, setError] = useState<string | null>(null);

  return (
    <form
      className="shelve-form"
      onSubmit={async (event) => {
        event.preventDefault();
        setError(await onSubmit(reason, seconds));
      }}
    >
      <input
        autoFocus
        value={reason}
        onChange={(event) => setReason(event.target.value)}
        placeholder="보류 사유 (필수)"
        maxLength={200}
      />
      <div className="shelve-row">
        <select
          value={seconds}
          onChange={(event) => setSeconds(Number(event.target.value))}
        >
          {SHELVE_CHOICES.map((choice) => (
            <option key={choice.seconds} value={choice.seconds}>
              {choice.label}
            </option>
          ))}
        </select>
        <button type="submit" disabled={!reason.trim()}>보류</button>
        <button type="button" className="ghost" onClick={onCancel}>취소</button>
      </div>
      {error && <p className="warn compact">{error}</p>}
    </form>
  );
}

/** How long a shelve has left, in the units an operator thinks in. */
function remaining(until: number | null): string {
  if (!until) return "";
  const left = until - Date.now() / 1000;
  if (left <= 0) return "곧 복귀";
  if (left < 90) return `${Math.round(left)}초 남음`;
  if (left < 5400) return `${Math.round(left / 60)}분 남음`;
  return `${(left / 3600).toFixed(1)}시간 남음`;
}

const PRIORITY_TEXT: Record<Priority, string> = {
  P1: "서비스 중단·안전",
  P2: "이중화 상실 / 주의",
  P3: "권고",
};

export function AlarmPanel({
  connected,
  error,
  alarms,
  counts,
  onAck,
  onShelve,
  onUnshelve,
  shelved,
  onWorkOrder,
  onSelect,
  scenarios,
  onScenario,
  onClearFaults,
  scenarioError,
}: Props) {
  const grouped = useGroupedAlarms(alarms);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [shelving, setShelving] = useState<string | null>(null);
  const [showScenarios, setShowScenarios] = useState(false);

  const toggle = (id: string) =>
    setExpanded((previous) => {
      const next = new Set(previous);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <aside className="panel alarms">
      <div className="panel-head">
        <h2>경보</h2>
        <span className={connected ? "live on" : "live off"}>
          {connected ? "실시간" : "연결 끊김"}
        </span>
      </div>

      {error && <p className="warn">{error}</p>}

      <div className="alarm-counts">
        <Count priority="P1" value={counts.P1} />
        <Count priority="P2" value={counts.P2} />
        <Count priority="P3" value={counts.P3} />
      </div>
      {counts.suppressed > 0 && (
        <p className="note compact">
          파생 경보 <strong>{counts.suppressed}건</strong>이 근본 원인 아래로 묶였습니다.
          냉동기 한 대가 트립하면 상관된 경보가 수십 건 쏟아지는 것이 현실이고,
          묶지 않으면 정작 중요한 한 건이 묻힙니다.
        </p>
      )}

      {grouped.length === 0 && connected && (
        <p className="note">활성 경보가 없습니다.</p>
      )}

      <ul className="alarm-list">
        {grouped.map(({ root, derived }) => (
          <li key={root.id} className={`alarm ${root.priority.toLowerCase()}`}>
            <div className="alarm-row">
              <span className={`pri ${root.priority.toLowerCase()}`} title={PRIORITY_TEXT[root.priority]}>
                {root.priority}
              </span>
              <button
                className="alarm-message"
                onClick={() => root.elementId !== null && onSelect(root.elementId)}
                disabled={root.elementId === null}
                title={root.elementId === null ? "3D에 형상이 없는 그룹 경보입니다" : "3D에서 보기"}
              >
                {root.message}
              </button>
              {root.state === "acked" ? (
                <span className="acked" title={`확인: ${root.ackedBy}`}>확인됨</span>
              ) : (
                <button className="link" onClick={() => onAck(root.id)}>확인</button>
              )}
            </div>

            <div className="alarm-actions">
              <button className="link" onClick={() => setShelving(root.id)}>보류</button>
              <button className="link" onClick={() => onWorkOrder(root)}>작업지시</button>
            </div>

            {shelving === root.id && (
              <ShelveForm
                onCancel={() => setShelving(null)}
                onSubmit={async (reason, seconds) => {
                  const refusal = await onShelve(root.id, reason, seconds);
                  if (refusal) return refusal;
                  setShelving(null);
                  return null;
                }}
              />
            )}

            <div className="alarm-meta">
              {root.systemLabel && <span>{root.systemLabel}</span>}
              {root.level && <span>{root.level}</span>}
              <span>{new Date(root.raisedAt * 1000).toLocaleTimeString("ko-KR")}</span>
              {derived.length > 0 && (
                <button className="link" onClick={() => toggle(root.id)}>
                  파생 {derived.length}건 {expanded.has(root.id) ? "접기" : "펼치기"}
                </button>
              )}
            </div>

            {expanded.has(root.id) && (
              <ul className="derived">
                {derived.map((child) => (
                  <li key={child.id}>
                    <span className={`pri small ${child.priority.toLowerCase()}`}>{child.priority}</span>
                    <span>{child.message}</span>
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>

      {shelved.length > 0 && (
        <>
          <div className="panel-head">
            <h2>보류 중 {shelved.length}건</h2>
          </div>
          <ul className="shelved-list">
            {shelved.map((alarm) => (
              <li key={alarm.id}>
                <div className="shelved-top">
                  <button
                    className="alarm-message"
                    onClick={() => alarm.elementId !== null && onSelect(alarm.elementId)}
                    disabled={alarm.elementId === null}
                  >
                    {alarm.message}
                  </button>
                  <button className="link" onClick={() => onUnshelve(alarm.id)}>
                    해제
                  </button>
                </div>
                <div className="alarm-meta">
                  <span>{alarm.shelveReason}</span>
                  <span className="dim">{alarm.shelvedBy}</span>
                  <span className="dim">{remaining(alarm.shelvedUntil)}</span>
                </div>
              </li>
            ))}
          </ul>
          <p className="note compact">
            보류는 반드시 만료됩니다. 안전 등급 경보와 사유 없는 보류는 거부됩니다.
          </p>
        </>
      )}

      <div className="panel-head">
        <h2>고장 주입</h2>
        <button className="link" onClick={() => setShowScenarios((v) => !v)}>
          {showScenarios ? "숨기기" : "보기"}
        </button>
      </div>

      {showScenarios && (
        <>
          <p className="note compact">
            시뮬레이터에 고장을 주입해 경보 동작을 확인합니다. 실제 설비에는 아무것도
            쓰지 않습니다 — 이 시스템은 읽기 전용입니다.
          </p>
          {scenarioError && <p className="warn">{scenarioError}</p>}
          <div className="scenarios">
            {scenarios.map((scenario) => (
              <button key={scenario.name} onClick={() => onScenario(scenario.name)} title={scenario.description}>
                {scenario.label}
              </button>
            ))}
            <button className="ghost" onClick={onClearFaults}>전체 해제</button>
          </div>
        </>
      )}
    </aside>
  );
}

function Count({ priority, value }: { priority: Priority; value: number }) {
  return (
    <div className={`count ${priority.toLowerCase()} ${value === 0 ? "zero" : ""}`}>
      <span className="count-value">{value}</span>
      <span className="count-label">{priority}</span>
    </div>
  );
}
