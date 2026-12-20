import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useGLTF } from "@react-three/drei";
import { useThree, type ThreeEvent } from "@react-three/fiber";
import { chooseDrawn, preferAsset, registryKey } from "./visibility";
import { Pulse } from "./Pulse";
import {
  XRAY_OPACITY,
  extentFor,
  planeFor,
  type SectionState,
} from "./section";
import * as THREE from "three";
import type { Analysis, GeometrySet, ViewerBundle } from "../model/types";
import { glazingKeys } from "../model/glazing";

/**
 * Pull the Revit ElementId out of a node name.
 *
 * Revit writes it bracketed into the FBX, and it survives Blender's glTF
 * export intact: the GLB on disk really does say
 * `011_エルボ Common [17293320]`.
 *
 * three.js does NOT keep that spelling. GLTFLoader runs every node name
 * through `PropertyBinding.sanitizeNodeName`, which strips the characters
 * reserved for animation property paths - `[`, `]`, `.`, `/` - and turns
 * spaces into underscores, so by the time a Mesh exists the name reads
 * `011_エルボ_Common_17293320`. Matching on brackets finds nothing, silently,
 * and every asset falls back to the unmapped colour.
 *
 * Both spellings are accepted. The 5-digit floor keeps family names that
 * merely end in a number (`..._9` for 9.0kW) from being mistaken for ids.
 */
const ID_BRACKETED = /\[(\d+)\]/;
const ID_SANITIZED = /[_\s](\d{5,})$/;

export function elementIdFromName(name: string): number | null {
  const bracketed = ID_BRACKETED.exec(name);
  if (bracketed) return Number(bracketed[1]);
  const sanitized = ID_SANITIZED.exec(name);
  return sanitized ? Number(sanitized[1]) : null;
}

export interface NodeIdentity {
  /** Valid within one document revision; the viewer's session-local handle. */
  elementId: number | null;
  /** Revit Element.UniqueId - the persistent asset id. Null on an unstamped GLB. */
  uniqueId: string | null;
}

/**
 * Both Revit identities behind a loaded object.
 *
 * `extras` is the authoritative source and is read first: GLTFLoader copies a
 * node's glTF `extras` straight into `object.userData`, so a GLB stamped by
 * `tools/glb_stamp.py` carries its UniqueId into the browser untouched. The
 * name fallback exists for GLBs produced before stamping, and it only ever
 * yields an ElementId - which Revit reassigns on model rework, so an asset id
 * derived from a name is good for exactly one revision.
 */
export function identityOf(object: THREE.Object3D): NodeIdentity {
  for (let node: THREE.Object3D | null = object; node; node = node.parent) {
    const data = node.userData as { elementId?: unknown; uniqueId?: unknown };
    const stampedId = typeof data?.elementId === "number" ? data.elementId : null;
    const uniqueId = typeof data?.uniqueId === "string" ? data.uniqueId : null;
    if (stampedId !== null || uniqueId !== null) {
      return { elementId: stampedId ?? elementIdFromName(node.name ?? ""), uniqueId };
    }
    const fromName = elementIdFromName(node.name ?? "");
    if (fromName !== null) {
      return { elementId: fromName, uniqueId: null };
    }
  }
  return { elementId: null, uniqueId: null };
}

export interface SceneStats {
  /**
   * Sets whose GLB is on the GPU. NOT what is on screen: unchecking a floor
   * deliberately keeps its geometry mounted so re-checking is instant, and
   * switching bands mounts the new one without unmounting the old.
   */
  loadedSets: string[];
  /** Sets actually being drawn. This is the one a reader means by "showing". */
  visibleSetCount: number;
  drawnTriangles: number;
  /**
   * Meshes on screen. NOT the element count: an assembled stair is one
   * ElementId and up to 105 meshes. Those two were assumed equal until the
   * stairs turned out to be invisible - the draw rule was keeping one mesh
   * per element instead of one SET per element.
   */
  drawnMeshes: number;
  /**
   * Elements on screen that had a copy in another *visible* set, so that set's
   * copy was suppressed. Not "drawn twice" - exactly one SET ever draws an
   * element, and every mesh of that set draws.
   */
  duplicateElements: number;
  /**
   * Distinct elements on screen, per model key (`MEP` / `ARC` / `STR`).
   *
   * Counted here rather than in the legend because this loop is the only place
   * that knows which copy of a spanning element actually draws. Summing a
   * model's visible sets would count a column that crosses four bands four
   * times; the legend would then report more architecture on screen than the
   * scene contains, which is the failure it exists to prevent.
   */
  drawnByModel: Record<string, number>;
  /** world-space bounds of what is actually visible, for camera framing */
  bounds: { center: [number, number, number]; radius: number } | null;
  /** Axis-aligned bounds of what is drawn, for the section slider's range. */
  box: { min: [number, number, number]; max: [number, number, number] } | null;
  /** meshes carrying a stamped UniqueId; 0 means every GLB loaded is unstamped */
  meshesWithUniqueId: number;
  /**
   * Meshes whose stamped UniqueId disagrees with the one the bundle holds for
   * the same ElementId. Non-zero means the GLB and the bundle were built from
   * different document revisions, and some geometry on screen belongs to a
   * different asset than the panel says. Nothing else on screen looks wrong,
   * which is exactly why it is counted.
   */
  identityMismatches: number;
}

interface Props {
  bundle: ViewerBundle;
  /**
   * Every set that has ever been switched on. Mounting is driven by this, not
   * by what is currently visible: unchecking a floor must not unmount its GLB,
   * or re-checking it would download 13 MB again for geometry already on the
   * GPU.
   */
  mountedSets: GeometrySet[];
  /** ids currently shown; a subset of `mountedSets` */
  visibleSets: Set<string>;
  hiddenSystems: Set<string>;
  /**
   * Context models switched off by discipline (건축 / 구조).
   *
   * A separate set from `hiddenSystems` because they are different questions:
   * a system is a network within the MEP model, a model is a whole Revit
   * document. Collapsing them would mean a wall and a duct could not be
   * filtered independently.
   */
  hiddenModels: Set<string>;
  selected: number | null;
  analysis: Analysis;
  alarmState: Record<string, "P1" | "P2" | "P3">;
  /** elements with an open work order - rendered in the maintenance treatment */
  maintenanceElementIds: Set<number>;
  /** elements whose sensor the backend reports as bad quality */
  staleElementIds: Set<number>;
  /** true while any alarm is unacknowledged, which drives the pulse */
  pulsing: boolean;
  section: SectionState;
  /** see-through context so a single machine can be found inside the plant */
  xray: boolean;
  /** paint reference geometry with its Revit material colour, not its discipline */
  materialColour: boolean;
  onPick: (elementId: number | null) => void;
  onSetLoaded: (setId: string) => void;
  onStats: (stats: SceneStats) => void;
  onSelectedInfo: (info: SelectedInfo | null) => void;
}

export interface SelectedInfo {
  elementId: number;
  /**
   * The persistent asset id as the *geometry* reports it. Null on an unstamped
   * GLB. Worth keeping separate from the bundle's uid: when the two disagree,
   * the scene and the asset registry are from different document revisions.
   */
  uniqueId: string | null;
  /**
   * World bounds of what is drawn. Lets the UI frame the camera on it -
   * without this there is no way to find a 100 mm pipe in a 100 m building,
   * however correctly it is rendered.
   */
  bounds: SceneStats["bounds"];
  /** The set whose copy is on screen, and how much geometry that copy has. */
  drawnSet: string | null;
  drawnTriangles: number;
  /** The richest copy available anywhere, loaded or not yet shown. */
  bestSet: string | null;
  bestTriangles: number;
}

interface MeshEntry {
  mesh: THREE.Mesh;
  setId: string;
  triangles: number;
  /** from the GLB itself, not from the bundle; null on an unstamped file */
  uniqueId: string | null;
  /**
   * Which Revit document this copy came from, taken from its geometry SET.
   *
   * Never from the node: an unstamped GLB carries only a bare `[elementId]`
   * in the node name, which says nothing about which document it belongs to.
   */
  model: string;
  elementId: number;
  /**
   * Decided from the node name, which is the only place that says so - the
   * GLB has no materials and most of the drawn facade has no extract record.
   * See `model/glazing.ts`.
   */
  glazed: boolean;
}

const SELECTED = new THREE.Color("#ffffff");
const IMPACT = new THREE.Color("#fb7185");
const DEVICE = new THREE.Color("#fbbf24");
const COLLATERAL = new THREE.Color("#60a5fa");

/** Loads one GLB. Kept separate so each set suspends on its own. */
function SetLoader({
  set,
  onScene,
}: {
  set: GeometrySet;
  onScene: (setId: string, scene: THREE.Object3D) => void;
}) {
  const { scene } = useGLTF(set.url);
  useEffect(() => {
    onScene(set.id, scene);
  }, [set.id, scene, onScene]);
  return <primitive object={scene} />;
}

export function Model({
  bundle,
  mountedSets,
  visibleSets,
  hiddenSystems,
  hiddenModels,
  selected,
  analysis,
  alarmState,
  maintenanceElementIds,
  staleElementIds,
  pulsing,
  section,
  xray,
  materialColour,
  onPick,
  onSetLoaded,
  onStats,
  onSelectedInfo,
}: Props) {
  const [scenes, setScenes] = useState<Map<string, THREE.Object3D>>(new Map());
  /**
   * Bounds of what is currently drawn, kept in a ref.
   *
   * The section slider is a fraction of the model's extent, so it needs the
   * bounds - but as a dependency it would recompute the plane on every
   * visibility pass and fight the operator's own slider.
   */
  const lastBox = useRef<SceneStats["box"]>(null);

  const handleScene = useCallback(
    (setId: string, scene: THREE.Object3D) => {
      setScenes((previous) => {
        if (previous.get(setId) === scene) return previous;
        const next = new Map(previous);
        next.set(setId, scene);
        return next;
      });
      onSetLoaded(setId);
    },
    [onSetLoaded],
  );

  // Which model key feeds the asset registry. Everything else is context, and
  // its ElementIds must never be looked up in `bundle.assets` - they belong to
  // a different Revit document and any match would be a coincidence.
  const contextModelKeys = useMemo(
    () => new Set(Object.keys(bundle.models?.context ?? {})),
    [bundle.models],
  );
  const isRegistryModel = useCallback(
    (model: string) => !contextModelKeys.has(model),
    [contextModelKeys],
  );

  /**
   * The model key that feeds the asset registry.
   *
   * Empty string for a single-model bundle, which is also what its sets carry,
   * so the key shape is the same either way.
   */
  const registryModel = useMemo(() => {
    const set = bundle.geometrySets.find((s) => !contextModelKeys.has(s.model ?? ""));
    return set?.model ?? "";
  }, [bundle.geometrySets, contextModelKeys]);

  const materials = useMemo(() => {
    const bySystem = new Map<string, THREE.MeshStandardMaterial>();
    for (const system of bundle.systems) {
      bySystem.set(
        system.id,
        new THREE.MeshStandardMaterial({
          color: new THREE.Color(system.color),
          metalness: 0.1,
          roughness: 0.65,
        }),
      );
    }
    const unmapped = new THREE.MeshStandardMaterial({
      color: new THREE.Color(bundle.unmappedColor),
      metalness: 0.05,
      roughness: 0.8,
    });
    // Geometry with no asset behind it (walls, slabs): present for context but
    // visibly inert, so nobody mistakes it for a tracked asset.
    const context = new THREE.MeshStandardMaterial({
      color: new THREE.Color("#3f3f46"),
      metalness: 0,
      roughness: 1,
      transparent: true,
      opacity: 0.25,
    });
    // One per context model, and deliberately OPAQUE.
    //
    // The single translucent `context` material above was fine for the ~600
    // walls and slabs that came along with the MEP export. Architecture and
    // structure bring 11,635 nodes, and making all of them transparent would
    // (a) render two entire disciplines as one indistinguishable grey mass and
    // (b) force a back-to-front sort of tens of thousands of meshes every
    // frame - a cost that appears in neither the triangle nor the draw-call
    // budget. Transparency is reserved for x-ray, which is a deliberate act.
    const byModel = new Map<string, THREE.MeshStandardMaterial>();
    for (const [key, info] of Object.entries(bundle.models?.context ?? {})) {
      byModel.set(key, new THREE.MeshStandardMaterial({
        color: new THREE.Color(
          info.kind === "structure" ? "#8a7f72" : "#6b7280",
        ),
        metalness: 0.02,
        roughness: 0.95,
      }));
    }
    // Glazing, which is the one part of a context model that must NOT take its
    // discipline colour. An office tower read as a solid grey block because
    // every window and curtain panel got the same opaque material as the
    // concrete beside it.
    //
    // Scoped deliberately: ~257 of 4,472 ARC elements, not the 11,635 that the
    // note above refuses to make transparent. That is a small enough set to
    // sort per frame, and it is the set that carries the meaning.
    //
    // depthWrite is off so panes behind panes still blend instead of punching
    // a hole in each other, and DoubleSide because a pane is a single sheet -
    // backface-culled, the facade disappears when the camera is inside.
    const glass = new THREE.MeshStandardMaterial({
      color: new THREE.Color("#9fc6d8"),
      metalness: 0.1,
      roughness: 0.15,
      transparent: true,
      opacity: 0.22,
      depthWrite: false,
      side: THREE.DoubleSide,
    });
    // One three.js material per distinct Revit material, shared by every
    // element wearing it - 8,407 context elements across 152 materials, so
    // per-element materials would be 55x the objects for the same picture.
    const palette = new Map<string, THREE.MeshStandardMaterial>();
    const paletteByKey = new Map<string, THREE.MeshStandardMaterial>();
    for (const [model, info] of Object.entries(bundle.models?.context ?? {})) {
      const block = info.materials;
      if (!block) continue;
      for (const [materialId, entry] of Object.entries(block.palette ?? {})) {
        const colour = entry.color;
        if (!colour) continue;
        // Revit's `#`-prefixed category defaults are flat white on this model
        // - 3,195 elements of it, including every luminaire and curtain
        // mullion. Painting them white says less than the discipline colour
        // does, so they keep it. `isDefault` is carried for exactly this.
        if (entry.isDefault) continue;
        const hex = (colour.r << 16) | (colour.g << 8) | colour.b;
        const cacheKey = String(hex);
        let material = palette.get(cacheKey);
        if (!material) {
          material = new THREE.MeshStandardMaterial({
            color: new THREE.Color(hex),
            metalness: 0.02,
            roughness: 0.9,
          });
          palette.set(cacheKey, material);
        }
        for (const elementId of block.byMaterial?.[materialId] ?? []) {
          paletteByKey.set(registryKey(model, elementId), material);
        }
      }
    }

    const emissive = (hex: string, intensity: number) =>
      new THREE.MeshStandardMaterial({
        color: new THREE.Color(hex),
        emissive: new THREE.Color(hex),
        emissiveIntensity: intensity,
      });
    return {
      bySystem,
      unmapped,
      context,
      byModel,
      glass,
      palette,
      paletteByKey,
      highlight: new THREE.MeshStandardMaterial({
        color: SELECTED,
        emissive: SELECTED,
        emissiveIntensity: 0.6,
      }),
      impact: emissive(`#${IMPACT.getHexString()}`, 0.35),
      device: emissive(`#${DEVICE.getHexString()}`, 0.5),
      collateral: emissive(`#${COLLATERAL.getHexString()}`, 0.25),
      // Alarm colouring outranks system colouring: an operator glancing at the
      // scene needs to see what is wrong, not what medium it carries.
      alarm: {
        P1: emissive("#ef4444", 0.75),
        P2: emissive("#f59e0b", 0.5),
        P3: emissive("#facc15", 0.25),
      },
      /**
       * A machine with work outstanding against it.
       *
       * PRD S1 asks for a hatch pattern; a procedural hatch on arbitrary Revit
       * geometry needs a shader and UVs this model does not carry, so this is a
       * flat desaturated teal instead. Distinct from every system colour and
       * from every alarm colour, which is what the state actually has to be.
       */
      maintenance: new THREE.MeshStandardMaterial({
        color: new THREE.Color("#2dd4bf"),
        emissive: new THREE.Color("#0f766e"),
        emissiveIntensity: 0.3,
        roughness: 0.9,
      }),
      /**
       * A sensor the backend has marked bad quality - the data is stale or the
       * transmitter is dead, so the colour must not be read as a process state.
       * Wireframe rather than a dashed outline: three.js cannot dash a solid's
       * silhouette without a separate edge pass, and "see-through" carries the
       * same meaning of "we are not actually measuring this".
       */
      stale: new THREE.MeshStandardMaterial({
        color: new THREE.Color("#94a3b8"),
        wireframe: true,
      }),
    };
  }, [bundle]);

  /**
   * elementId -> every mesh drawing it, across all loaded sets.
   *
   * Floor views overlap: a riser appears in every floor it passes through, so
   * the same element arrives in several GLBs. Drawing both copies costs
   * triangles and z-fights, so exactly one copy is shown - but which one is
   * decided per render against the *visible* sets, not fixed here. Pinning the
   * owner at load time would make a riser vanish when the floor that happened
   * to load first is switched off, even though another visible floor has it.
   */
  const registry = useMemo(() => {
    // Keyed `model:elementId`, not elementId. ElementIds are unique within one
    // Revit document and nowhere else, and this building is three documents.
    // Keyed by the number alone, an architectural wall and an MEP pipe sharing
    // an id would become one entry with two copies, and `chooseDrawn` would
    // hide one of them permanently, in every view, with nothing on screen
    // looking wrong.
    const byElement = new Map<string, MeshEntry[]>();
    // From the bundle, not from the node name: the importer decided this from
    // Material.Transparency, which is the model's statement rather than a
    // reading of a Japanese family name.
    const glazed = glazingKeys(bundle);
    const order = bundle.geometrySets.map((s) => s.id);
    const modelOfSet = new Map(
      bundle.geometrySets.map((s) => [s.id, s.model ?? ""]),
    );

    const sorted = [...scenes.entries()].sort(
      (a, b) => order.indexOf(a[0]) - order.indexOf(b[0]),
    );

    for (const [setId, scene] of sorted) {
      const model = modelOfSet.get(setId) ?? "";
      scene.traverse((object) => {
        if (!(object instanceof THREE.Mesh)) return;
        const { elementId: id, uniqueId } = identityOf(object);
        if (id === null) return;

        const geometry = object.geometry as THREE.BufferGeometry;
        const index = geometry.getIndex();
        const triangles = index
          ? index.count / 3
          : (geometry.attributes.position?.count ?? 0) / 3;

        const key = registryKey(model, id);
        object.userData.elementId = id;
        object.userData.uniqueId = uniqueId;
        object.userData.setId = setId;
        object.userData.model = model;
        object.userData.registryKey = key;

        const entry: MeshEntry = {
          mesh: object, setId, triangles, uniqueId, model, elementId: id,
          glazed: glazed.has(key),
        };
        const list = byElement.get(key);
        if (list) list.push(entry);
        else byElement.set(key, [entry]);
      });
    }
    return byElement;
  }, [scenes, bundle.geometrySets]);

  /**
   * Mesh copies of one REGISTRY-model element.
   *
   * Selection, impact, isolation and the dev hook all speak in bare
   * ElementIds, and all of them mean the registry model - a wall in the
   * architectural document is not a traceable asset. Resolving the key in one
   * place keeps that assumption stated once rather than implied five times.
   */
  const entriesOf = useCallback(
    (elementId: number) => registry.get(registryKey(registryModel, elementId)),
    [registry, registryModel],
  );


  /**
   * Does the geometry agree with the bundle about what each element *is*?
   *
   * The two arrive separately - a GLB from a Revit view, the bundle from an
   * asset extract - and ElementIds are only unique within a document revision.
   * Pair a GLB with a bundle from a later revision and every id still resolves,
   * every mesh still colours, and some of them are the wrong asset. Comparing
   * the stamped UniqueId against the bundle's is the only way to see it.
   */
  const identity = useMemo(() => {
    let withUniqueId = 0;
    let mismatches = 0;
    const examples: string[] = [];

    for (const [id, entries] of registry) {
      const expected = bundle.assets[String(id)]?.uid;
      for (const entry of entries) {
        if (!entry.uniqueId) continue;
        withUniqueId += 1;
        if (expected && entry.uniqueId !== expected) {
          mismatches += 1;
          if (examples.length < 5) {
            examples.push(`${id}: glb ${entry.uniqueId} vs bundle ${expected}`);
          }
        }
      }
    }
    return { withUniqueId, mismatches, examples };
  }, [registry, bundle.assets]);

  useEffect(() => {
    if (identity.mismatches > 0) {
      console.error(
        `[bimtwin] ${identity.mismatches} mesh(es) carry a UniqueId that disagrees ` +
          `with the bundle. The GLBs and viewer_model.json were built from different ` +
          `document revisions; asset attribution in this scene is not reliable.`,
        identity.examples,
      );
    }
  }, [identity]);

  // Demand rendering: mutating a mesh does not schedule a frame by itself.
  const invalidate = useThree((state) => state.invalidate);
  const set = useThree((state) => state.set);
  const gl = useThree((state) => state.gl);

  /**
   * Section and x-ray, applied to the shared materials.
   *
   * Both are global looks rather than per-mesh state, so they belong on the
   * materials - there are a dozen of those and five thousand meshes.
   *
   * State treatments are deliberately exempt from x-ray: an alarmed machine or
   * the selected asset stays opaque while everything else fades, which is the
   * entire point of switching it on.
   */
  const sectionPlane = useMemo(
    () => planeFor(section, extentFor(lastBox.current, section.axis)),
    [section],
  );

  useEffect(() => {
    const planes = sectionPlane ? [sectionPlane] : [];
    const all = [
      ...materials.bySystem.values(),
      ...materials.byModel.values(),
      // Without these the section tool cuts everything except the geometry
      // painted by material colour - the same bug byModel had.
      ...materials.palette.values(),
      materials.unmapped,
      materials.context,
      materials.glass,
      materials.highlight,
      materials.impact,
      materials.device,
      materials.collateral,
      materials.maintenance,
      materials.stale,
      materials.alarm.P1,
      materials.alarm.P2,
      materials.alarm.P3,
    ];
    const dimmable = [...materials.bySystem.values(), materials.unmapped];

    for (const material of all) {
      material.clippingPlanes = planes;
      material.clipShadows = true;
      material.needsUpdate = true;
    }
    for (const material of dimmable) {
      material.transparent = xray;
      material.opacity = xray ? XRAY_OPACITY : 1;
      material.depthWrite = !xray;
    }
    // Context geometry is already translucent; x-ray takes it further down so
    // it stops competing with the plant for attention.
    materials.context.opacity = xray ? XRAY_OPACITY * 0.5 : 0.25;
    // Glass is transparent in both modes - it is transparent because it is
    // glass, not because x-ray is on - but it drops further so it never hides
    // the plant it is in front of.
    materials.glass.opacity = xray ? XRAY_OPACITY * 0.4 : 0.22;

    invalidate();
  }, [materials, sectionPlane, xray, invalidate]);

  const resolveBase = useCallback(
    (id: number, model = "", glazed = false): THREE.Material => {
      // A context model is coloured by discipline before anything else is
      // consulted. Its ids live in a different document, so an alarm or an
      // asset lookup here would be reading the registry model's records for
      // a number that only coincidentally matches.
      const contextMaterial = materials.byModel.get(model);
      // Material colour outranks the discipline colour when asked for, but
      // never outranks glass: a window is glass whichever palette is on.
      //
      // The REGISTRY model is deliberately excluded, and the gate below does
      // it structurally rather than by convention - `byModel` only answers for
      // a context document. MEP geometry is coloured by utility system (급기
      // green, 냉온수 blue), which is what an operator is reading the screen
      // for. Its materials are galvanised steel and insulation on nearly
      // everything, so painting by material would trade a system diagram for
      // a uniformly grey one.
      if (contextMaterial && materialColour && !glazed) {
        const painted = materials.paletteByKey.get(registryKey(model, id));
        if (painted) return painted;
      }
      // ...except its glazing, which has to read as an opening rather than as
      // more wall. The discipline colour is about which document a thing came
      // from; glass is about what it IS, and a building whose windows are the
      // same opaque grey as its concrete reads as a solid block.
      if (contextMaterial) return glazed ? materials.glass : contextMaterial;

      // A failed sensor outranks even the alarm colour. Painting it red would
      // assert a process excursion; the truth is that nobody is measuring this
      // at all, and those call for different actions.
      if (staleElementIds.has(id)) return materials.stale;
      const priority = alarmState[String(id)];
      if (priority) return materials.alarm[priority];
      if (maintenanceElementIds.has(id)) return materials.maintenance;
      const asset = bundle.assets[String(id)];
      if (!asset) return materials.context;
      if (!asset.sys) return materials.unmapped;
      return materials.bySystem.get(asset.sys) ?? materials.unmapped;
    },
    [alarmState, bundle, materials, maintenanceElementIds, staleElementIds, materialColour],
  );

  // Base colouring, visibility and ownership. Runs on any filter change.
  useEffect(() => {
    let drawnTriangles = 0;
    let drawnMeshes = 0;
    let duplicates = 0;
    const drawnByModel: Record<string, number> = {};
    const box = new THREE.Box3();

    for (const [, entries] of registry) {
      const { elementId: id, model } = entries[0];
      const asset = isRegistryModel(model) ? bundle.assets[String(id)] : undefined;
      // Three independent subtract rules now, not two. Context geometry used
      // to be unhideable by ANY filter - `systemHidden` required `asset.sys`
      // to be truthy, and a wall has no system - so the only way to get
      // architecture off the screen was to uncheck its whole set. With two
      // entire models arriving as context that is not a filter at all.
      const hidden =
        Boolean(asset?.sys && hiddenSystems.has(asset.sys)) ||
        hiddenModels.has(model);
      const material = resolveBase(id, model, entries[0].glazed);

      // Which copy draws is decided in `visibility.ts`, so the rule can be
      // tested without a WebGL context. Both bugs the QA pass found were in
      // this decision, and neither was visible in a screenshot.
      const { drawing, hiddenDuplicate } = chooseDrawn(
        entries,
        visibleSets,
        hidden,
      );
      if (hiddenDuplicate) duplicates += 1;
      // One increment per distinct element, not per mesh, and only when
      // something of it draws - so a filter that hides this element counts 0.
      if (drawing.length) drawnByModel[model] = (drawnByModel[model] ?? 0) + 1;

      // `drawing` is every mesh of the winning set, not one mesh. A stair is
      // one element and 105 meshes; comparing identity against a single
      // winner drew one tread and hid the staircase.
      const draws = drawing.length > 1 ? new Set<MeshEntry>(drawing) : null;
      for (const entry of entries) {
        const visible = draws ? draws.has(entry) : entry === drawing[0];
        entry.mesh.visible = visible;
        entry.mesh.material = material;
        if (visible) {
          drawnTriangles += entry.triangles;
          drawnMeshes += 1;
          box.expandByObject(entry.mesh);
        }
      }
    }

    let bounds: SceneStats["bounds"] = null;
    if (!box.isEmpty()) {
      const sphere = box.getBoundingSphere(new THREE.Sphere());
      bounds = {
        center: [sphere.center.x, sphere.center.y, sphere.center.z],
        radius: sphere.radius,
      };
    }

    const drawnBox = box.isEmpty()
      ? null
      : {
          min: box.min.toArray() as [number, number, number],
          max: box.max.toArray() as [number, number, number],
        };
    lastBox.current = drawnBox;
    onStats({
      loadedSets: [...scenes.keys()],
      visibleSetCount: visibleSets.size,
      drawnTriangles: Math.round(drawnTriangles),
      drawnMeshes,
      duplicateElements: duplicates,
      drawnByModel,
      bounds,
      box: drawnBox,
      meshesWithUniqueId: identity.withUniqueId,
      identityMismatches: identity.mismatches,
    });

    // Visibility and colour were written straight onto the meshes above,
    // outside React, so nothing has scheduled a frame.
    invalidate();

    if (import.meta.env.DEV) {
      (window as unknown as Record<string, unknown>).__bimtwin = {
        loadedSets: [...scenes.keys()],
        visibleSetCount: visibleSets.size,
        distinctElementIds: registry.size,
        drawnTriangles: Math.round(drawnTriangles),
        drawnMeshes,
        duplicateElements: duplicates,
        meshesWithUniqueId: identity.withUniqueId,
        identityMismatches: identity.mismatches,
        identityExamples: identity.examples,
        /**
         * Ask for a frame. The canvas renders on demand, so a benchmark that
         * counts frames has to drive it - otherwise it measures an idle page
         * and reports it as the renderer's speed.
         */
        invalidate,
        /**
         * Switch the render loop for a benchmark, then switch it back.
         *
         * `invalidate()` coalesces - many calls before a frame still produce
         * one - so driving it measures how often frames were *asked for*, not
         * how fast they can be drawn. A capability benchmark needs continuous
         * rendering; the product does not, which is the whole point of demand
         * mode. DEV only.
         */
        setFrameloop: (mode: "always" | "demand") => set({ frameloop: mode }),
        /**
         * The mesh registry and the scene root, for experiments that have to
         * walk the graph rather than read a total.
         *
         * Draw calls are the renderer's cost (FRD §11.2) and every reduction
         * - merging an element's meshes, instancing a repeated family, culling
         * by band - is a change to the GRAPH. Measuring one of those outside
         * the app means rebuilding the graph outside the app, which measures
         * the rebuild. Handing the real graph out instead keeps the experiment
         * honest, and `registry` already carries the element->meshes mapping a
         * merge has to respect.
         *
         * DEV only, and read-only by convention: a script that mutates this is
         * running an experiment on a throwaway page, not configuring the app.
         */
        registry,
        /**
         * The app's own three.js namespace.
         *
         * An experiment needs classes the scene has no instance of -
         * `InstancedMesh` is the one that matters here - and a second copy
         * pulled in by a dynamic import is a DIFFERENT module instance. The
         * renderer dispatches on `.isInstancedMesh` rather than `instanceof`
         * so a foreign copy would mostly work, which is worse than it not
         * working: the measurement would be of a near-miss.
         */
        three: THREE,
        /**
         * The renderer, for `renderer.info` and for the switches that isolate
         * a cost (`sortObjects`, `shadowMap.enabled`).
         *
         * Hooking `gl.drawElements` counts draw CALLS, which is all it can
         * see. It cannot say how many PROGRAMS the frame switched between or
         * how many instances a call carried, and both are candidate
         * explanations when a call turns out to cost more than another call.
         * `renderer.info` knows, and disagreeing with the GL hook is itself
         * a finding rather than noise.
         */
        renderer: gl,
        /**
         * The Scene, or null.
         *
         * Walks up to an ancestor that `isScene` rather than to whatever has
         * no parent. An experiment that has already detached meshes leaves
         * orphan subtrees behind, and the top of an orphan has no parent
         * either - returning it looked like success and silently added 878
         * InstancedMeshes to a node nothing renders. One draw call, 2
         * triangles, 379 fps: a spectacular result for an empty screen.
         */
        sceneRoot: () => {
          for (const entries of registry.values()) {
            for (const entry of entries) {
              let node: THREE.Object3D | null = entry.mesh;
              while (node) {
                if ((node as THREE.Scene).isScene) return node;
                node = node.parent;
              }
            }
          }
          return null;
        },
        /** Why is the section not cutting? Answers it instead of guessing. */
        clipping: () => ({
          rendererEnabled: gl.localClippingEnabled,
          planesOnSystemMaterial:
            [...materials.bySystem.values()][0]?.clippingPlanes?.length ?? 0,
          box: lastBox.current,
          sectionPlane: sectionPlane
            ? { normal: sectionPlane.normal.toArray(), constant: sectionPlane.constant }
            : null,
        }),
        /**
         * Why is element N not on screen? Answers it directly instead of
         * leaving you to guess between "not in a loaded set", "its system is
         * filtered", "another set owns the draw" and "it is there but tiny".
         */
        find: (elementId: number, model?: string) => {
          // Search EVERY model, not just the registry one. `entriesOf` keys on
          // `registryModel:elementId`, so asking it about an architectural
          // stair returned "no such element in the bundle" for geometry that
          // was sitting in six loaded sets - the diagnostic answering for the
          // wrong document is worse than having no diagnostic.
          const found = model
            ? [[model, registry.get(registryKey(model, elementId))] as const]
            : [...new Set(bundle.geometrySets.map((s) => s.model ?? ""))]
                .map((m) => [m, registry.get(registryKey(m, elementId))] as const);
          const hit = found.find(([, e]) => e && e.length);
          const entries = hit?.[1];
          const foundModel = hit?.[0] ?? null;
          const asset = isRegistryModel(foundModel ?? "")
            ? bundle.assets[String(elementId)]
            : undefined;
          if (!entries) {
            return {
              elementId,
              inRegistry: false,
              knownAsset: Boolean(bundle.assets[String(elementId)]),
              assetSets: bundle.assets[String(elementId)]?.sets ?? null,
              searchedModels: found.map(([m]) => m),
              loadedSets: [...scenes.keys()],
              visibleSetCount: visibleSets.size,
              reason: bundle.assets[String(elementId)]
                ? "asset exists but no loaded set draws it - switch on one of assetSets"
                : "no loaded set holds this elementId in any model. It may belong "
                  + "to a set that is not switched on, or have no mesh at all "
                  + "(a Revit grouping element such as MultistoryStairs).",
            };
          }
          const box = new THREE.Box3();
          for (const e of entries) if (e.mesh.visible) box.expandByObject(e.mesh);
          return {
            elementId,
            model: foundModel,
            nodeName: entries[0]?.mesh.name ?? null,
            modelHidden: hiddenModels.has(foundModel ?? ""),
            tag: asset?.tag ?? null,
            system: asset?.sys ?? null,
            systemHidden: Boolean(asset?.sys && hiddenSystems.has(asset.sys)),
            // Both sides of the identity, so a stale pairing is visible here
            // rather than inferred from colours that all look plausible.
            uidInBundle: asset?.uid ?? null,
            uidInGeometry: entries.map((e) => e.uniqueId),
            copies: entries.map((e) => ({
              setId: e.setId,
              visible: e.mesh.visible,
              triangles: Math.round(e.triangles),
              setVisible: visibleSets.has(e.setId),
            })),
            /**
             * What colour it is drawn in, and which rule chose it.
             *
             * The scene has four overlapping state treatments now - failed
             * sensor, alarm, maintenance, system - and "it looks wrong" is not
             * a reportable bug without knowing which rule won.
             */
            colour: (() => {
              const material = entries[0]?.mesh.material as
                | THREE.MeshStandardMaterial
                | undefined;
              const reason = staleElementIds.has(elementId)
                ? "stale (failed sensor)"
                : alarmState[String(elementId)]
                  ? `alarm ${alarmState[String(elementId)]}`
                  : maintenanceElementIds.has(elementId)
                    ? "maintenance (open work order)"
                    : asset?.sys
                      ? `system ${asset.sys}`
                      : "unmapped / context";
              return {
                hex: material?.color ? `#${material.color.getHexString()}` : null,
                reason,
              };
            })(),
            visibleBounds: box.isEmpty()
              ? null
              : { min: box.min.toArray(), max: box.max.toArray() },
          };
        },
      };
    }
  }, [
    invalidate,
    registry,
    bundle,
    hiddenSystems,
    visibleSets,
    resolveBase,
    scenes,
    onStats,
    identity,
  ]);

  // Emphasis layer on top of the base colouring.
  useEffect(() => {
    const paint = (ids: Iterable<number>, material: THREE.Material) => {
      for (const id of ids) {
        for (const entry of entriesOf(id) ?? []) {
          if (entry.mesh.visible) entry.mesh.material = material;
        }
      }
    };

    if (analysis.kind === "impact") paint(analysis.members, materials.impact);
    else if (analysis.kind === "isolation") {
      paint(analysis.collateral, materials.collateral);
      paint(analysis.devices, materials.device);
    } else if (analysis.kind === "supply") {
      // Held last so a dual-fed asset reads as surviving, not as lost.
      paint(analysis.starved, materials.impact);
      paint(analysis.held, materials.collateral);
    }
    if (selected !== null) paint([selected], materials.highlight);
    invalidate();

    return () => {
      const restore: number[] = [];
      if (analysis.kind === "impact") restore.push(...analysis.members);
      if (analysis.kind === "isolation") {
        restore.push(...analysis.devices, ...analysis.collateral);
      }
      if (analysis.kind === "supply") {
        restore.push(...analysis.starved, ...analysis.held);
      }
      if (selected !== null) restore.push(selected);
      for (const id of restore) {
        // Restore to the *current* base, which may be an alarm colour.
        const material = resolveBase(id);
        for (const entry of entriesOf(id) ?? []) {
          entry.mesh.material = material;
        }
      }
      // The cleanup restores base colours the same way, and equally needs a
      // frame or the highlight stays on screen after it has been cleared.
      invalidate();
    };
  }, [analysis, selected, registry, materials, resolveBase, invalidate]);

  // Report where the selected element is and how complete the drawn copy is,
  // once the visibility pass has run.
  useEffect(() => {
    if (selected === null) {
      onSelectedInfo(null);
      return;
    }
    const entries = entriesOf(selected) ?? [];
    const box = new THREE.Box3();
    let drawn: MeshEntry | null = null;
    let best: MeshEntry | null = null;

    for (const entry of entries) {
      if (!best || entry.triangles > best.triangles) best = entry;
      if (entry.mesh.visible) {
        box.expandByObject(entry.mesh);
        if (!drawn || entry.triangles > drawn.triangles) drawn = entry;
      }
    }

    let bounds: SceneStats["bounds"] = null;
    if (!box.isEmpty()) {
      const sphere = box.getBoundingSphere(new THREE.Sphere());
      bounds = {
        center: [sphere.center.x, sphere.center.y, sphere.center.z],
        radius: sphere.radius,
      };
    }

    onSelectedInfo({
      elementId: selected,
      uniqueId: (drawn ?? best)?.uniqueId ?? null,
      bounds,
      drawnSet: drawn?.setId ?? null,
      drawnTriangles: Math.round(drawn?.triangles ?? 0),
      bestSet: best?.setId ?? null,
      bestTriangles: Math.round(best?.triangles ?? 0),
    });
  }, [selected, registry, visibleSets, hiddenSystems, onSelectedInfo]);

  /**
   * Pick the nearest element that has an asset record; fall back to the
   * nearest thing hit.
   *
   * Taking `event.object` - the closest intersection - stopped working the
   * moment the architectural model arrived. Measured: of 29 clicks that hit
   * geometry across the viewport, **all 19 distinct elements were ARC**. The
   * envelope shields the plant, so every click produced "이 형상에는 대응하는
   * 자산 레코드가 없습니다" and the twin looked like selection was broken.
   *
   * Reference geometry stays selectable - click a wall with nothing behind it
   * and you get the wall. It just stops winning a contest against the asset
   * the viewer exists to show. To inspect architecture that is in front of
   * plant, switch the discipline off in the 분야 panel.
   */
  const pickFrom = (event: ThreeEvent<MouseEvent>): number | null =>
    preferAsset(
      event.intersections.map((hit) => {
        const data = hit.object.userData as { elementId?: unknown; model?: unknown };
        return {
          elementId: typeof data?.elementId === "number" ? data.elementId : null,
          model: typeof data?.model === "string" ? data.model : "",
        };
      }),
      (id, model) => isRegistryModel(model) && Boolean(bundle.assets[String(id)]),
    );

  const handleClick = (event: ThreeEvent<MouseEvent>) => {
    event.stopPropagation();
    const id = pickFrom(event);
    if (import.meta.env.DEV) {
      // "Is the click even reaching the scene?" is the first question when
      // selection appears dead, and it cannot be answered from the outside:
      // a click that misses and a click that never arrived look identical.
      const dev = window as unknown as Record<string, unknown>;
      const log = (dev.__bimtwinClicks ??= { hits: 0, missed: 0, last: null }) as {
        hits: number; missed: number; last: unknown;
      };
      log.hits += 1;
      log.last = {
        elementId: id ?? null,
        object: event.object.name ?? null,
        // How deep the asset was behind whatever the cursor touched first.
        depth: event.intersections.length,
        skippedContext: id !== null && event.object.userData?.elementId !== id,
      };
    }
    onPick(typeof id === "number" ? id : null);
  };

  return (
    <group
      onClick={handleClick}
      onPointerMissed={() => {
        if (import.meta.env.DEV) {
          const dev = window as unknown as Record<string, unknown>;
          const log = (dev.__bimtwinClicks ??= { hits: 0, missed: 0, last: null }) as {
            hits: number; missed: number; last: unknown;
          };
          log.missed += 1;
        }
        onPick(null);
      }}
    >
      <Pulse
        materials={[materials.alarm.P1, materials.alarm.P2, materials.alarm.P3]}
        active={pulsing}
      />
      {mountedSets.map((set) => (
        <Suspense key={set.id} fallback={null}>
          <SetLoader set={set} onScene={handleScene} />
        </Suspense>
      ))}
    </group>
  );
}
