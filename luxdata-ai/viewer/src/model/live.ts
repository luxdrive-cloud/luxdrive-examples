import { useCallback, useEffect, useMemo, useRef, useState } from "react";

export const BACKEND = "http://127.0.0.1:8800";

export type Priority = "P1" | "P2" | "P3";

export interface WorkOrder {
  id: string;
  title: string;
  assetUid: string | null;
  assetTag: string | null;
  elementId: number | null;
  system: string | null;
  systemLabel: string | null;
  level: string | null;
  priority: Priority;
  status: "open" | "closed";
  createdAt: number;
  createdBy: string;
  sourceAlarmId: string | null;
  note: string;
  closedAt: number | null;
  closedBy: string | null;
  closingNote: string;
}

export interface LiveAlarm {
  id: string;
  tagId: string | null;
  assetUid: string | null;
  assetTag: string | null;
  elementId: number | null;
  system: string | null;
  systemLabel: string | null;
  level: string | null;
  role: string | null;
  condition: string;
  priority: Priority;
  message: string;
  value: number | null;
  limit: number | null;
  unit: string;
  state: "raised" | "acked" | "shelved" | "cleared";
  shelvedAt: number | null;
  shelvedBy: string | null;
  shelveReason: string | null;
  shelvedUntil: number | null;
  raisedAt: number;
  ackedBy: string | null;
  rootCauseId: string | null;
  derivedCount: number;
}

export interface AlarmCounts {
  P1: number;
  P2: number;
  P3: number;
  acked: number;
  suppressed: number;
}

export interface LiveTag {
  id: string;
  label: string;
  unit: string;
  kind: string;
  assetTag: string;
  elementId: number | null;
  nominal: number;
  span: [number, number];
  thresholds: { loLo: number | null; lo: number | null; hi: number | null; hiHi: number | null };
  consequence: string;
  value: number | null;
  quality: string | null;
}

export interface LiveState {
  connected: boolean;
  error: string | null;
  values: Record<string, number>;
  quality: Record<string, string>;
  alarms: LiveAlarm[];
  counts: AlarmCounts;
  /** worst active priority per elementId (string key) */
  assetAlarmState: Record<string, Priority>;
  lastTick: number | null;
}

const EMPTY_COUNTS: AlarmCounts = { P1: 0, P2: 0, P3: 0, acked: 0, suppressed: 0 };

/**
 * Subscribe to the telemetry service.
 *
 * The stream sends a full snapshot on connect and deltas afterwards, so a tab
 * opened mid-run is never blind. Alarm arrays arrive whole rather than as
 * patches: there are tens of them, not thousands, and reconciling patches in
 * the client is a bug farm for no gain.
 */
export function useLive(): LiveState & {
  ack: (id: string) => Promise<void>;
  /** Resolves to a refusal message, or null when the shelve took. */
  shelve: (id: string, reason: string, durationSec: number) => Promise<string | null>;
  unshelve: (id: string) => Promise<void>;
  runScenario: (name: string) => Promise<string | null>;
  clearFaults: () => Promise<void>;
} {
  const [state, setState] = useState<LiveState>({
    connected: false,
    error: null,
    values: {},
    quality: {},
    alarms: [],
    counts: EMPTY_COUNTS,
    assetAlarmState: {},
    lastTick: null,
  });

  // Alarm deltas arrive per tick; keep the authoritative map in a ref so a
  // burst of ticks does not queue a render per alarm.
  const alarmsRef = useRef<Map<string, LiveAlarm>>(new Map());

  useEffect(() => {
    const source = new EventSource(`${BACKEND}/events`);

    source.onopen = () => setState((s) => ({ ...s, connected: true, error: null }));

    source.onerror = () =>
      setState((s) => ({
        ...s,
        connected: false,
        error:
          `텔레메트리 서비스(${BACKEND})에 연결할 수 없습니다. ` +
          `backend를 먼저 실행하세요: python -m bimtwin_backend`,
      }));

    source.onmessage = (event) => {
      const payload = JSON.parse(event.data);
      if (payload.type === "error") return;

      if (payload.type === "snapshot") alarmsRef.current.clear();
      for (const alarm of (payload.alarms ?? []) as LiveAlarm[]) {
        if (alarm.state === "cleared") alarmsRef.current.delete(alarm.id);
        else alarmsRef.current.set(alarm.id, alarm);
      }

      setState((previous) => ({
        connected: true,
        error: null,
        values:
          payload.type === "snapshot"
            ? payload.values
            : { ...previous.values, ...payload.values },
        quality:
          payload.type === "snapshot"
            ? payload.quality ?? {}
            : { ...previous.quality, ...(payload.quality ?? {}) },
        alarms: [...alarmsRef.current.values()],
        counts: payload.alarmCounts ?? previous.counts,
        assetAlarmState: payload.assetAlarmState ?? previous.assetAlarmState,
        lastTick: payload.t ?? previous.lastTick,
      }));
    };

    return () => source.close();
  }, []);

  const ack = useCallback(async (id: string) => {
    await fetch(`${BACKEND}/alarms/${id}/ack?who=viewer`, { method: "POST" });
  }, []);

  const runScenario = useCallback(async (name: string): Promise<string | null> => {
    const response = await fetch(`${BACKEND}/scenarios/${name}`, { method: "POST" });
    if (response.ok) return null;
    const body = await response.json().catch(() => ({}));
    return body.detail ?? `${response.status} ${response.statusText}`;
  }, []);

  const clearFaults = useCallback(async () => {
    await fetch(`${BACKEND}/faults`, { method: "DELETE" });
  }, []);

  /**
   * Silence an alarm for a bounded time.
   *
   * The backend refuses an empty reason, a safety-consequence alarm and
   * anything over one shift, each with a 400 and a message. Surfacing that
   * message matters: an operator who believes they shelved something and did
   * not is worse off than one who was told no.
   */
  const shelve = useCallback(
    async (id: string, reason: string, durationSec: number): Promise<string | null> => {
      const response = await fetch(`${BACKEND}/alarms/${id}/shelve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason, durationSec, by: "viewer" }),
      });
      if (response.ok) return null;
      const body = await response.json().catch(() => ({}));
      return body.detail ?? `보류 실패 (${response.status})`;
    },
    [],
  );

  const unshelve = useCallback(async (id: string) => {
    await fetch(`${BACKEND}/alarms/${id}/unshelve`, { method: "POST" }).catch(() => {});
  }, []);

  return { ...state, ack, shelve, unshelve, runScenario, clearFaults };
}

/** Tag catalogue for one asset, fetched on selection. */
export function useAssetTags(elementId: number | null) {
  const [tags, setTags] = useState<LiveTag[]>([]);

  useEffect(() => {
    if (elementId === null) {
      setTags([]);
      return;
    }
    let cancelled = false;
    fetch(`${BACKEND}/tags?limit=5000`)
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((body: { tags: LiveTag[] }) => {
        if (!cancelled) setTags(body.tags.filter((t) => t.elementId === elementId));
      })
      .catch(() => {
        if (!cancelled) setTags([]);
      });
    return () => {
      cancelled = true;
    };
  }, [elementId]);

  return tags;
}

export function useScenarios() {
  const [scenarios, setScenarios] = useState<{ name: string; label: string; description: string }[]>([]);
  useEffect(() => {
    fetch(`${BACKEND}/scenarios`)
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((body) => setScenarios(body.scenarios))
      .catch(() => setScenarios([]));
  }, []);
  return scenarios;
}

export interface EnergyMetric {
  key: string;
  label: string;
  unit: string;
  value: number;
  baseline: number | null;
  deviationPct: number | null;
  higherIsBetter: boolean;
  degraded: boolean;
  samples: number;
}

export interface EnergyAsset {
  assetTag: string;
  elementId: number | null;
  role: string;
  system: string | null;
  systemLabel: string | null;
  level: string | null;
  ratedKw: number | null;
  kw: number;
  kwh: number;
  running: boolean;
  loadFactorPct: number | null;
  metrics: EnergyMetric[];
  degraded: boolean;
}

export interface EnergySnapshot {
  windowSec: number;
  meteredAssets: number;
  totalKw: number;
  totalKwh: number;
  bySystem: Record<
    string,
    { systemLabel: string | null; kw: number; kwh: number; assets: number; running: number; degraded: number }
  >;
  equipment: EnergyAsset[];
  degraded: EnergyAsset[];
  baseline: { warmupTicks: number; driftPct: number; note: string };
  unsupported: { item: string; reason: string }[];
  note: string;
}

/**
 * S4 energy, polled rather than streamed.
 *
 * Consumption is an integral: it moves smoothly and nobody acts on a one-second
 * change, so putting it on the alarm SSE would add traffic for no decision. Ten
 * seconds is well inside the reaction time of anything this panel shows.
 */
export function useEnergy(intervalMs = 10_000) {
  const [energy, setEnergy] = useState<EnergySnapshot | null>(null);
  useEffect(() => {
    let alive = true;
    const pull = () => {
      fetch(`${BACKEND}/energy`)
        .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
        .then((body) => alive && setEnergy(body))
        .catch(() => alive && setEnergy(null));
    };
    pull();
    const timer = setInterval(pull, intervalMs);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [intervalMs]);
  return energy;
}

export interface Projection {
  tagId: string;
  assetTag: string;
  elementId: number | null;
  systemLabel: string | null;
  label: string;
  unit: string;
  value: number;
  ratePerMin: number;
  limit: number;
  limitKind: "hi" | "hi_hi" | "lo" | "lo_lo";
  etaSec: number;
  r2: number;
  basis: "measured";
}

export interface RideThrough {
  assetUid: string;
  assetTag: string | null;
  elementId: number | null;
  systemLabel: string | null;
  ratedKw: number | null;
  dutyKw: number;
  servedAreaM2: number;
  marginK: number | null;
  limitValue: number | null;
  currentValue: number | null;
  holdSec: number | null;
  spares: number;
  restartSec: number;
  verdict: { code: "covered" | "tight" | "no_spare" | "unknown"; text: string };
  loadsServed: number;
  basis: "assumed";
}

export interface ForecastSnapshot {
  t: number;
  projections: Projection[];
  rideThrough: RideThrough[];
  assumptions: { key: string; value: number; unit: string; label: string; basis: string; assumed: boolean }[];
  note: string;
}

/**
 * S2 timing, polled.
 *
 * A deadline measured in minutes does not need a one-second feed, and the
 * trend fit behind it moves over a two-minute window anyway.
 */
export function useForecast(intervalMs = 15_000) {
  const [forecast, setForecast] = useState<ForecastSnapshot | null>(null);
  useEffect(() => {
    let alive = true;
    const pull = () => {
      fetch(`${BACKEND}/forecast`)
        .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
        .then((body) => alive && setForecast(body))
        .catch(() => alive && setForecast(null));
    };
    pull();
    const timer = setInterval(pull, intervalMs);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [intervalMs]);
  return forecast;
}

/**
 * Work orders, with the open set exposed for the 3D maintenance treatment.
 *
 * Polled rather than streamed: a work order changes when a person does
 * something, which is minutes apart, and putting it on the telemetry SSE would
 * mean a message a second carrying nothing.
 */
export function useWorkOrders(intervalMs = 20_000) {
  const [orders, setOrders] = useState<WorkOrder[]>([]);
  const [openElementIds, setOpenElementIds] = useState<Set<number>>(new Set());
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let alive = true;
    const pull = () => {
      fetch(`${BACKEND}/workorders`)
        .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
        .then((body) => {
          if (!alive) return;
          setOrders(body.workOrders ?? []);
          setOpenElementIds(new Set<number>(body.openElementIds ?? []));
        })
        .catch(() => {
          if (!alive) return;
          setOrders([]);
          setOpenElementIds(new Set());
        });
    };
    pull();
    const timer = setInterval(pull, intervalMs);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [intervalMs, version]);

  const create = useCallback(
    async (payload: {
      title: string;
      elementId?: number | null;
      priority?: Priority;
      note?: string;
      sourceAlarmId?: string | null;
    }): Promise<string | null> => {
      const response = await fetch(`${BACKEND}/workorders`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...payload, by: "viewer" }),
      });
      if (response.ok) {
        setVersion((n) => n + 1);
        return null;
      }
      const body = await response.json().catch(() => ({}));
      return body.detail ?? `작업지시 생성 실패 (${response.status})`;
    },
    [],
  );

  const close = useCallback(async (id: string, note = "") => {
    await fetch(`${BACKEND}/workorders/${id}/close`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ by: "viewer", note }),
    }).catch(() => {});
    setVersion((n) => n + 1);
  }, []);

  return { orders, openElementIds, create, close };
}

// --- S3 isolation planning -------------------------------------------------

export type Severity = "blocked" | "caution" | "clear";

export interface IsolationCheck {
  id: "feasible" | "redundancy" | "running" | "work_orders";
  severity: Severity;
  title: string;
  detail: string;
  elementIds: number[];
}

export interface IsolationDevice {
  uid: string;
  tag: string | null;
  elementId: number | null;
  role: string | null;
  roleLabel: string | null;
  stage: "electrical" | "fluid" | "residual";
  normallyOpen: boolean | null;
  step: number;
}

export interface IsolationStage {
  stage: string;
  label: string;
  devices: IsolationDevice[];
}

export interface IsolationPlan {
  target: { uid: string; tag: string | null; elementId: number | null; roleLabel: string | null };
  method: "min_cut" | "boundary_walk" | "none";
  situation:
    | "cut"
    | "boundary"
    | "no_source_on_circuit"
    | "no_device"
    | "no_boundary"
    | "disconnected";
  feasible: boolean;
  sourceCount: number;
  devices: IsolationDevice[];
  stages: IsolationStage[];
  recovery: IsolationDevice[];
  collateral: {
    count: number;
    instrumentedCount: number;
    assets: { uid: string; tag: string | null; elementId: number | null; roleLabel: string | null }[];
    elementIds: number[];
    truncated: boolean;
  };
  permissibility: { verdict: "allowed" | "conditional" | "blocked"; checks: IsolationCheck[] };
}

/**
 * The backend's isolation plan for one asset.
 *
 * Fetched rather than computed in the browser: permissibility depends on what
 * is running and what work is open, which the viewer does not hold, and a plan
 * somebody executes should come from one place. The viewer keeps its own
 * boundary walk as the offline fallback - with the backend down you still get
 * the geometry highlighted, clearly labelled as the lesser answer.
 */
export function useIsolationPlan(elementId: number | null, enabled: boolean) {
  const [plan, setPlan] = useState<IsolationPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  useEffect(() => {
    if (!enabled || elementId === null) {
      setPlan(null);
      setError(null);
      return;
    }
    let alive = true;
    setPending(true);
    fetch(`${BACKEND}/isolation`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ elementId }),
    })
      .then(async (r) => {
        if (r.ok) return r.json();
        const body = await r.json().catch(() => ({}));
        throw new Error(body.detail ?? `HTTP ${r.status}`);
      })
      .then((body) => {
        if (!alive) return;
        setPlan(body);
        setError(null);
      })
      .catch((e) => {
        if (!alive) return;
        setPlan(null);
        setError(e instanceof Error ? e.message : String(e));
      })
      .finally(() => alive && setPending(false));
    return () => {
      alive = false;
    };
  }, [elementId, enabled]);

  return { plan, error, pending };
}

export interface TagHistory {
  tag: LiveTag;
  points: { t: number; v: number }[];
}

/** Trend series for one tag, for the sparkline in the asset panel (PRD S1 step 4). */
export function useTagHistory(tagId: string | null, intervalMs = 5_000) {
  const [history, setHistory] = useState<TagHistory | null>(null);
  useEffect(() => {
    if (!tagId) {
      setHistory(null);
      return;
    }
    let alive = true;
    const pull = () => {
      fetch(`${BACKEND}/tags/${encodeURIComponent(tagId)}/history`)
        .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
        .then((body) => alive && setHistory(body))
        .catch(() => alive && setHistory(null));
    };
    pull();
    const timer = setInterval(pull, intervalMs);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [tagId, intervalMs]);
  return history;
}

/** Alarms that are root causes or standalone, with their derived ones attached. */
export function useGroupedAlarms(alarms: LiveAlarm[]) {
  return useMemo(() => {
    const byId = new Map(alarms.map((a) => [a.id, a]));
    const derived = new Map<string, LiveAlarm[]>();
    for (const alarm of alarms) {
      if (alarm.rootCauseId && byId.has(alarm.rootCauseId)) {
        const list = derived.get(alarm.rootCauseId);
        if (list) list.push(alarm);
        else derived.set(alarm.rootCauseId, [alarm]);
      }
    }
    const order: Record<Priority, number> = { P1: 0, P2: 1, P3: 2 };
    const roots = alarms
      .filter((a) => !a.rootCauseId || !byId.has(a.rootCauseId))
      .sort((a, b) => order[a.priority] - order[b.priority] || b.raisedAt - a.raisedAt);
    return roots.map((root) => ({ root, derived: derived.get(root.id) ?? [] }));
  }, [alarms]);
}
