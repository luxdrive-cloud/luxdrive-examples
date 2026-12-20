import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Canvas } from "@react-three/fiber";
import { Grid, OrbitControls, Stats } from "@react-three/drei";
import { AssetGraph } from "./model/graph";
import type { LiveAlarm } from "./model/live";
import {
  useAssetTags,
  useEnergy,
  useForecast,
  useIsolationPlan,
  useLive,
  useScenarios,
  useWorkOrders,
} from "./model/live";
import type { Analysis, ViewerBundle } from "./model/types";
import { CameraFit, type CameraRequest } from "./scene/CameraFit";
import {
  DEFAULT_SECTION,
  cutPosition,
  extentFor,
  type SectionState,
} from "./scene/section";
import { Model, type SceneStats, type SelectedInfo } from "./scene/Model";
import { FloorPanel } from "./ui/FloorPanel";
import { ViewControls } from "./ui/ViewControls";
import { Legend } from "./ui/Legend";
import { AssetPanel } from "./ui/AssetPanel";
import { AlarmPanel } from "./ui/AlarmPanel";
import { EnergyPanel } from "./ui/EnergyPanel";
import type { AnalysisTab } from "./ui/PanelTabs";
import { ForecastPanel } from "./ui/ForecastPanel";
import { SchematicPanel } from "./ui/SchematicPanel";
import { RoomPanel } from "./ui/RoomPanel";
import { RoomBox } from "./scene/RoomBox";
import { fetchRooms, sceneBounds, type Room } from "./model/rooms";
import { TopBar } from "./ui/TopBar";

const BUNDLE_URL = "/data/twin/viewer_model.json";

export default function App() {
  const [bundle, setBundle] = useState<ViewerBundle | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [hiddenSystems, setHiddenSystems] = useState<Set<string>>(new Set());
  /** context models (건축 / 구조) switched off by discipline */
  const [hiddenModels, setHiddenModels] = useState<Set<string>>(new Set());
  const [selected, setSelected] = useState<number | null>(null);
  const [analysis, setAnalysis] = useState<Analysis>({ kind: "none" });
  const [scenarioError, setScenarioError] = useState<string | null>(null);
  const [sceneStats, setSceneStats] = useState<SceneStats | null>(null);
  // Host element for the DEV fps panel - see the <Stats/> comment below.
  // Typed non-null because drei's `parent` prop wants RefObject<HTMLElement>;
  // the ref is attached on the same render that <Stats/> mounts.
  const stageRef = useRef<HTMLDivElement>(null!);

  // Three separate sets, because they answer different questions:
  //   mounted - has this GLB ever been requested? (drives <SetLoader/>)
  //   loaded  - has it finished arriving? (drives the spinner)
  //   visible - should it be drawn right now? (drives mesh.visible)
  // Unchecking a floor shrinks `visible` only, so the geometry stays on the
  // GPU and re-checking is instant.
  // Seeded empty and filled once the bundle names its own default band. The
  // old `new Set(["1F"])` assumed both the band's name and that exactly one
  // model had a set for it; the opening view is now one band across every
  // model, because a merged scene that opens showing one discipline teaches
  // the reader that the other two failed to load.
  const [mounted, setMounted] = useState<Set<string>>(() => new Set());
  const [loaded, setLoaded] = useState<Set<string>>(() => new Set());
  const [visibleSets, setVisibleSets] = useState<Set<string>>(() => new Set());
  // Incremented whenever the user changes what is shown; CameraFit watches
  // this rather than the bounds, so orbiting never gets interrupted.
  const [fitToken, setFitToken] = useState(0);
  const [toast, setToast] = useState<string | null>(null);
  // Bounds of the selected element, reported by the scene once it has decided
  // what is actually drawn.
  const [selectedInfo, setSelectedInfo] = useState<SelectedInfo | null>(null);
  const [cameraRequest, setCameraRequest] = useState<CameraRequest | null>(null);
  const [section, setSection] = useState<SectionState>(DEFAULT_SECTION);
  const [xray, setXray] = useState(false);
  // On by default: the reader asked for "what is it made of", and the
  // discipline colour is still one checkbox away. Models whose extract carries
  // no material table keep the discipline colour regardless.
  const [materialColour, setMaterialColour] = useState(true);
  /** the room whose extent is drawn in 3D; rooms have no mesh to select */
  const [room, setRoom] = useState<Room | null>(null);
  // Held in a ref so the message listener can stay mounted once rather than
  // re-subscribing every time the callback identity changes.
  const showRoomRef = useRef<((room: Room) => void) | null>(null);

  const live = useLive();
  const scenarios = useScenarios();
  const energy = useEnergy();
  const forecast = useForecast();
  const workOrders = useWorkOrders();

  /**
   * Elements whose sensor has failed, taken from the alarms themselves.
   *
   * The engine already distinguishes a dead transmitter from a process
   * excursion - `bad_quality` is its own condition - so the alarm list is the
   * authoritative source and no second lookup table can drift from it.
   */
  const staleElementIds = useMemo(() => {
    const ids = new Set<number>();
    for (const alarm of live.alarms) {
      if (alarm.condition === "bad_quality" && alarm.elementId !== null) {
        ids.add(alarm.elementId);
      }
    }
    return ids;
  }, [live.alarms]);

  /**
   * Raise a work order straight from an alarm.
   *
   * The title defaults to the alarm message because that is already the best
   * one-line description of what is wrong, and an operator under pressure
   * should not have to retype it.
   */
  const workOrderFromAlarm = useCallback(
    async (alarm: LiveAlarm) => {
      const refusal = await workOrders.create({
        title: alarm.message.slice(0, 180),
        elementId: alarm.elementId,
        priority: alarm.priority,
        sourceAlarmId: alarm.id,
        note: `경보 ${alarm.id} (${alarm.tagId ?? "-"})에서 생성`,
      });
      setToast(refusal ? `작업지시 실패: ${refusal}` : `작업지시를 생성했습니다 — ${alarm.assetTag ?? ""}`);
    },
    [workOrders],
  );
  const [analysisTab, setAnalysisTab] = useState<AnalysisTab>("energy");
  const assetTags = useAssetTags(selected);

  useEffect(() => {
    let cancelled = false;
    fetch(BUNDLE_URL)
      .then((response) => {
        if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
        return response.json();
      })
      .then((data: ViewerBundle) => {
        if (!cancelled) setBundle(data);
      })
      .catch((cause: Error) => {
        if (!cancelled) {
          setError(
            `${BUNDLE_URL} 를 읽지 못했습니다: ${cause.message}. ` +
              `importer의 'viewer' 명령으로 번들을 먼저 생성해야 합니다.`,
          );
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Open on the bundle's own default band, across every model that has one.
  useEffect(() => {
    if (!bundle) return;
    const band = bundle.defaultBand;
    const opening = bundle.geometrySets
      .filter((set) => (band ? set.band === band : set.isFloor))
      .map((set) => set.id);
    const seed = new Set(opening.length ? opening : bundle.geometrySets.slice(0, 1).map((s) => s.id));
    setMounted(seed);
    setVisibleSets(new Set(seed));
  }, [bundle]);

  const graph = useMemo(
    () => (bundle ? new AssetGraph(bundle.edges, bundle.assets) : null),
    [bundle],
  );
  const isolationIds = useMemo(
    () => new Set(bundle?.isolationElementIds ?? []),
    [bundle],
  );

  // Overview framing follows the floor selection.
  useEffect(() => {
    if (fitToken === 0 || !sceneStats?.bounds) return;
    setCameraRequest({ bounds: sceneStats.bounds, margin: 1.6, token: fitToken });
    // sceneStats is intentionally not a dependency: re-framing on every
    // visibility pass would fight the user's own camera moves.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fitToken]);

  const show = useCallback((ids: string[]) => {
    const next = new Set(ids);
    setVisibleSets(next);
    setFitToken((n) => n + 1);
    // Anything newly shown must also be mounted; nothing is ever unmounted.
    setMounted((previous) => {
      const merged = new Set(previous);
      for (const id of ids) merged.add(id);
      return merged;
    });
  }, []);

  const toggleSet = useCallback(
    (id: string) => {
      setFitToken((n) => n + 1);
      setVisibleSets((previous) => {
        const next = new Set(previous);
        if (next.has(id)) next.delete(id);
        else {
          next.add(id);
          setMounted((m) => (m.has(id) ? m : new Set(m).add(id)));
        }
        return next;
      });
    },
    [],
  );

  const markLoaded = useCallback((id: string) => {
    setLoaded((previous) => (previous.has(id) ? previous : new Set(previous).add(id)));
  }, []);

  /**
   * Show a room: draw its box, fly to it, and switch the floor to its band.
   *
   * The band switch is what makes it feel like the twin rather than a viewer
   * with a table bolted on - picking 事務室 32 on 3F and being left looking at
   * 1F would be technically correct and useless.
   */
  const showRoom = useCallback(
    (picked: Room) => {
      setRoom(picked);
      if (picked.band && bundle) {
        const ids = bundle.geometrySets
          .filter((set) => set.band === picked.band)
          .map((set) => set.id);
        if (ids.length) show(ids);
      }
      if (!picked.boundingBox) return;
      setCameraRequest({
        bounds: sceneBounds(picked.boundingBox),
        margin: 1.9,
        token: Date.now(),
      });
    },
    [bundle, show],
  );
  showRoomRef.current = showRoom;

  /**
   * Room picks coming from the standalone window.
   *
   * The origin is checked explicitly rather than trusted. This viewer binds to
   * loopback only, so the realistic risk is low - but a `message` listener
   * that accepts anything is a habit that survives into places where it is not
   * low, and the check costs one line.
   */
  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin) return;
      const data = event.data as { type?: string; uniqueId?: string };
      if (data?.type !== "bimtwin:selectRoom" || !data.uniqueId) return;
      fetchRooms()
        .then((rooms) => {
          const picked = rooms.rooms.find((r) => r.uniqueId === data.uniqueId);
          if (picked) {
            setAnalysisTab("rooms");
            showRoomRef.current?.(picked);
          }
        })
        .catch(() => {
          setToast("다른 창에서 선택한 실을 찾지 못했습니다.");
        });
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, []);

  const toggleModel = useCallback((key: string) => {
    setHiddenModels((previous) => {
      const next = new Set(previous);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }, []);

  const toggleSystem = useCallback((id: string) => {
    setHiddenSystems((previous) => {
      const next = new Set(previous);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  const pick = useCallback((elementId: number | null) => {
    setSelected(elementId);
    setAnalysis({ kind: "none" });
  }, []);

  /**
   * Select an asset, relaxing the filters if they are hiding it.
   *
   * Used when the operator clicks an alarm. An alarm that does nothing when
   * clicked - because its floor is off or its system is filtered out - is
   * worse than no link at all, so the filters give way and the user is told
   * what changed rather than left to wonder why the panel moved.
   */
  const revealAndSelect = useCallback(
    (elementId: number) => {
      if (!bundle) return;
      const asset = bundle.assets[String(elementId)];
      const relaxed: string[] = [];

      if (asset) {
        if (asset.sys && hiddenSystems.has(asset.sys)) {
          const label =
            bundle.systems.find((s) => s.id === asset.sys)?.label ?? asset.sys;
          setHiddenSystems((previous) => {
            const next = new Set(previous);
            next.delete(asset.sys!);
            return next;
          });
          relaxed.push(`계통 '${label}'`);
        }

        const alreadyVisible = asset.sets.some((setId) => visibleSets.has(setId));
        if (!alreadyVisible && asset.sets.length > 0) {
          // Prefer a floor set over the heavy ALL set when both contain it.
          const preferred =
            asset.sets.find((id) =>
              bundle.geometrySets.find((s) => s.id === id)?.isFloor,
            ) ?? asset.sets[0];
          setVisibleSets((previous) => new Set(previous).add(preferred));
          setMounted((previous) =>
            previous.has(preferred) ? previous : new Set(previous).add(preferred),
          );
          setFitToken((n) => n + 1);
          relaxed.push(`세트 '${preferred}'`);
        }

        if (!asset.geo) {
          relaxed.push("이 자산은 어떤 형상 세트에도 없어 3D에 표시할 수 없습니다");
        }
      }

      setToast(relaxed.length ? `${relaxed.join(", ")}을(를) 표시하도록 필터를 완화했습니다.` : null);
      pick(elementId);
    },
    [bundle, hiddenSystems, visibleSets, pick],
  );

  /** Fly to the selected element. The only way to find a small pipe by hand. */
  const focusSelected = useCallback(() => {
    if (!selectedInfo?.bounds) return;
    setCameraRequest({
      bounds: selectedInfo.bounds,
      margin: 3,
      token: Date.now(),
    });
  }, [selectedInfo]);

  /**
   * The complete (not section-boxed) set per model.
   *
   * Was a single `find`, which silently picked whichever of the three came
   * first once there was more than one. Which one is wanted depends on the
   * asset being looked at, so the answer has to be per model.
   */
  const completeSets = useMemo(
    () => (bundle?.geometrySets ?? []).filter((set) => !set.isFloor),
    [bundle],
  );
  const completeSetFor = useCallback(
    (model: string | null | undefined) =>
      completeSets.find((set) => (set.model ?? "") === (model ?? "")) ??
      completeSets[0] ?? null,
    [completeSets],
  );
  const selectedModel = useMemo(() => {
    const sets = bundle?.geometrySets ?? [];
    const registrySet = sets.find((s) => s.kind === "band" && s.model);
    return registrySet?.model ?? null;
  }, [bundle]);
  const completeSet = useMemo(
    () => completeSetFor(selectedModel),
    [completeSetFor, selectedModel],
  );

  const showComplete = useCallback(() => {
    if (!completeSet) return;
    setVisibleSets((previous) => new Set(previous).add(completeSet.id));
    setMounted((previous) =>
      previous.has(completeSet.id) ? previous : new Set(previous).add(completeSet.id),
    );
    setToast(
      `'${completeSet.label}' 세트를 켰습니다 — 층 뷰와 달리 단면 상자로 잘리지 않은 전체 형상입니다.`,
    );
  }, [completeSet]);

  const runImpact = useCallback(
    (direction: "downstream" | "upstream" | null = null) => {
      if (!graph || selected === null) return;
      const trace = graph.trace(selected, { confine: true, direction: direction ?? undefined });
      const members = trace.nodes;
      members.delete(selected);
      setAnalysis({
        kind: "impact",
        origin: selected,
        members,
        direction,
        confidence: trace.confidence,
        pruned: trace.pruned,
      });
    },
    [graph, selected],
  );

  const sourceIds = useMemo(
    () =>
      Object.entries(bundle?.assets ?? {})
        .filter(([, a]) => a.src)
        .map(([id]) => Number(id)),
    [bundle],
  );

  const runSupply = useCallback(() => {
    if (!graph || selected === null) return;
    const { starved, held } = graph.supplyLoss(selected, sourceIds);
    setAnalysis({ kind: "supply", origin: selected, starved, held });
  }, [graph, selected, sourceIds]);

  const runIsolation = useCallback(() => {
    if (!graph || selected === null) return;
    // The local boundary walk, shown immediately and replaced below by the
    // backend's minimum cut when it answers. Keeping it means the 3D still
    // highlights something useful with the telemetry service down.
    const devices = graph.isolatingSet(selected, isolationIds, true);
    const collateral = graph.collateral(selected, devices, true);
    setAnalysis({ kind: "isolation", origin: selected, devices, collateral });
  }, [graph, selected, isolationIds]);

  const isolationTarget = analysis.kind === "isolation" ? analysis.origin : null;
  const isolation = useIsolationPlan(isolationTarget, isolationTarget !== null);

  // Adopt the backend's sets so the geometry and the procedure agree. A screen
  // highlighting the boundary walk under text describing the minimum cut is
  // worse than either answer on its own.
  useEffect(() => {
    const plan = isolation.plan;
    if (!plan) return;
    const devices = new Set(
      plan.devices
        .map((d) => d.elementId)
        .filter((id): id is number => typeof id === "number"),
    );
    const collateral = new Set(plan.collateral.elementIds);
    setAnalysis((current) =>
      current.kind === "isolation" && current.origin === plan.target.elementId
        ? { ...current, devices, collateral }
        : current,
    );
  }, [isolation.plan]);

  const clearAnalysis = useCallback(() => setAnalysis({ kind: "none" }), []);

  const runScenario = useCallback(
    async (name: string) => {
      setScenarioError(await live.runScenario(name));
    },
    [live],
  );

  const clearFaults = useCallback(async () => {
    setScenarioError(null);
    await live.clearFaults();
  }, [live]);

  if (error) {
    return (
      <div className="fatal">
        <h1>BimTwin 뷰어</h1>
        <p>{error}</p>
        <pre>
{`python -m bimtwin_importer viewer data/twin/twin_model.json \\
    -o data/twin/viewer_model.json \\
    --geometry-file /data/geometry/fab1f.glb`}
        </pre>
      </div>
    );
  }

  if (!bundle) {
    return <div className="fatal"><h1>BimTwin 뷰어</h1><p>트윈 번들을 불러오는 중…</p></div>;
  }

  const selectedAsset = selected !== null ? bundle.assets[String(selected)] ?? null : null;
  const mountedSets = bundle.geometrySets.filter((s) => mounted.has(s.id));

  return (
    <div className="app">
      <TopBar
        bundle={bundle}
        stats={sceneStats}
        counts={live.counts}
        connected={live.connected}
        onSearch={revealAndSelect}
      />

      <div className="stage" ref={stageRef}>
        <Canvas
          /*
           * Render on demand, not continuously.
           *
           * Nothing in this scene animates: the camera jumps rather than flies,
           * and colours change only when telemetry or a filter does. Rendering
           * every frame anyway cost 15 of 20 cores when the page was open in a
           * headless browser, where there is no GPU and three.js rasterises on
           * the CPU. On a real GPU it is cheap but never free, and a control
           * room leaves this on a screen all day.
           *
           * The cost of `demand` is that every imperative mutation must ask for
           * a frame. Anything that writes to a mesh outside React's reconciler
           * - visibility, materials, the camera - calls `invalidate()`, or the
           * change is computed and never drawn.
           */
          frameloop="demand"
          camera={{ position: [40, 28, 40], fov: 45, near: 0.1, far: 2000 }}
          dpr={[1, 1.75]}
          // localClippingEnabled is what makes per-material clippingPlanes do
          // anything at all; without it the section silently has no effect.
          gl={{
            antialias: true,
            powerPreference: "high-performance",
            localClippingEnabled: true,
          }}
        >
          <color attach="background" args={["#0b0d12"]} />
          <hemisphereLight intensity={0.55} groundColor="#1b1f2a" />
          <directionalLight position={[30, 50, 20]} intensity={1.4} />
          <directionalLight position={[-25, 20, -30]} intensity={0.5} />

          <CameraFit request={cameraRequest} />

          <Model
            bundle={bundle}
            mountedSets={mountedSets}
            visibleSets={visibleSets}
            hiddenSystems={hiddenSystems}
            hiddenModels={hiddenModels}
            selected={selected}
            analysis={analysis}
            alarmState={live.assetAlarmState}
          maintenanceElementIds={workOrders.openElementIds}
          staleElementIds={staleElementIds}
          pulsing={live.alarms.some((a) => a.state === "raised")}
          section={section}
          xray={xray}
          materialColour={materialColour}
            onPick={pick}
            onSetLoaded={markLoaded}
            onStats={setSceneStats}
            onSelectedInfo={setSelectedInfo}
          />

          <RoomBox box={room?.boundingBox ?? null} />

          <Grid
            args={[200, 200]}
            cellSize={1}
            cellColor="#1f2937"
            sectionSize={10}
            sectionColor="#374151"
            fadeDistance={160}
            fadeStrength={1.2}
            infiniteGrid
            position={[0, -0.01, 0]}
          />
          {/*
            No `target` prop: drei re-applies it on every render, which would
            overwrite the pivot CameraFit sets and leave the model off-screen
            whenever the floor selection changed.
          */}
          <OrbitControls makeDefault maxDistance={4000} />
          {/*
            DEV only, and parented to the canvas wrapper rather than <body>.
            stats.js pins its own container to the viewport top-left, which put
            the fps readout squarely on top of the product name in the header -
            and it shipped that way, because nothing gated it. The rest of the
            instrumentation (`window.__bimtwin`) is already DEV-gated; this now
            matches.
          */}
          {import.meta.env.DEV && <Stats className="fps" parent={stageRef} />}
        </Canvas>

        <FloorPanel
          mode={bundle.geometryMode}
          note={bundle.geometryNote}
          sets={bundle.geometrySets}
          visible={visibleSets}
          mounted={mounted}
          loaded={loaded}
          stats={sceneStats}
          onToggle={toggleSet}
          onOnly={(id) => show([id])}
          defaultBand={bundle.defaultBand}
          onOnlyBand={(band: string) =>
            show(bundle.geometrySets.filter((s) => s.band === band).map((s) => s.id))
          }
          onAll={() => show(bundle.geometrySets.map((s) => s.id))}
          onNone={() => setVisibleSets(new Set())}
        >
          <ViewControls
            section={section}
            onSection={setSection}
            xray={xray}
            onXray={setXray}
            materialColour={materialColour}
            onMaterialColour={setMaterialColour}
            withoutMaterials={Object.values(bundle.models?.context ?? {})
              .filter((info) => !info.materials)
              .map((info) => info.label)}
            cutAt={cutPosition(section, extentFor(sceneStats?.box ?? null, section.axis))}
          />
        </FloorPanel>

        <Legend
          bundle={bundle}
          hiddenSystems={hiddenSystems}
          hiddenModels={hiddenModels}
          visibleSets={visibleSets}
          drawnByModel={sceneStats?.drawnByModel ?? {}}
          onToggle={toggleSystem}
          onToggleModel={toggleModel}
          onShowAll={() => setHiddenSystems(new Set())}
        />

        <AlarmPanel
          connected={live.connected}
          error={live.error}
          alarms={live.alarms}
          counts={live.counts}
          onAck={live.ack}
          onShelve={live.shelve}
          onUnshelve={live.unshelve}
          shelved={live.alarms.filter((a) => a.state === "shelved")}
          onWorkOrder={workOrderFromAlarm}
          onSelect={revealAndSelect}
          scenarios={scenarios}
          onScenario={runScenario}
          onClearFaults={clearFaults}
          scenarioError={scenarioError}
        />

        {analysisTab === "energy" ? (
          <EnergyPanel
            energy={energy}
            onSelect={revealAndSelect}
            tab={analysisTab}
            onTab={setAnalysisTab}
          />
        ) : analysisTab === "forecast" ? (
          <ForecastPanel
            forecast={forecast}
            onSelect={revealAndSelect}
            tab={analysisTab}
            onTab={setAnalysisTab}
          />
        ) : analysisTab === "rooms" ? (
          <RoomPanel
            room={room}
            onClearRoom={() => setRoom(null)}
            selectedRoom={room?.uniqueId ?? null}
            onSelectRoom={showRoom}
            tab={analysisTab}
            onTab={setAnalysisTab}
          />
        ) : (
          <SchematicPanel
            bundle={bundle}
            graph={graph}
            selected={selected}
            alarmState={live.assetAlarmState}
            onSelect={revealAndSelect}
            tab={analysisTab}
            onTab={setAnalysisTab}
          />
        )}

        {toast && (
          <div className="toast" role="status" onClick={() => setToast(null)}>
            {toast}
          </div>
        )}

        <AssetPanel
          bundle={bundle}
          elementId={selected}
          asset={selectedAsset}
          degree={graph && selected !== null ? graph.degree(selected) : null}
          analysis={analysis}
          selectedInfo={selectedInfo}
          onFocus={focusSelected}
          onShowComplete={showComplete}
          completeSetId={completeSet?.id ?? null}
          completeVisible={completeSet ? visibleSets.has(completeSet.id) : true}
          tags={assetTags}
          workOrders={workOrders.orders}
          isolation={isolation}
          onWorkOrder={(title) =>
            workOrders
              .create({ title, elementId: selected, priority: "P3" })
              .then((refusal) => setToast(refusal ? `작업지시 실패: ${refusal}` : "작업지시를 생성했습니다."))
          }
          onCloseWorkOrder={(id) => workOrders.close(id)}
          values={live.values}
          quality={live.quality}
          onImpact={runImpact}
          onSupply={runSupply}
          onIsolate={runIsolation}
          onClear={clearAnalysis}
          onSelect={pick}
        />
      </div>
    </div>
  );
}
