export interface ViewerAsset {
  uid: string;
  tag: string | null;
  sys: string | null;
  sysLabel: string | null;
  role: string | null;
  roleLabel: string | null;
  level: string | null;
  cat: string | null;
  family: string | null;
  type: string | null;
  sysName: string | null;
  /**
   * MEP sub-discipline: mechanical / piping / electrical / other.
   *
   * NOT the 건축/구조/설비 axis - that is `modelKind` on the geometry set. Two
   * different vocabularies, and conflating them is a one-way trip because
   * nothing would look wrong afterwards.
   */
  disc: string | null;
  iso: boolean;
  curve: boolean;
  deg: number | null;
  comp: number | null;
  /** a designated supply origin for its system */
  src?: boolean;
  /**
   * How many designated sources reach it. >1 means losing one does not starve
   * it; 0 means supply cannot be attributed (no source designated for that
   * system, or a disconnected sub-network).
   */
  srcN?: number;
  geo: boolean;
  /** geometry set ids this asset's mesh appears in; an element can be in several */
  sets: string[];
  bbox: { min: Vec3; max: Vec3 } | null;
}

export interface GeometrySet {
  /**
   * Opaque. Do NOT parse it.
   *
   * It used to be the Revit level name, and two places read it as one: the
   * coverage statistic and the spanning count. With three models there is a
   * `MEP-2F` and an `ARC-2F` and the architectural model calls that floor
   * `2FL`, so everything a reader might want is a field below.
   */
  id: string;
  label: string;
  url: string;
  /** which Revit document this set came from: MEP / ARC / STR */
  model: string | null;
  /** that model's display name: 설비 / 건축 / 구조 */
  modelLabel: string | null;
  /** mep / architecture / structure */
  modelKind: string | null;
  /** shared band key (`2F`), null on a model's complete set */
  band: string | null;
  /** this model's own Revit level name for that band (`2FL`) */
  level: string | null;
  kind: "band" | "complete" | null;
  bytes: number;
  triangles: number;
  elementIds: number;
  /** nodes carrying a stamped Revit UniqueId; 0 on an unstamped GLB */
  uniqueIds: number;
  /** which identity the importer joined this set on */
  joinKey: "uniqueId" | "elementId";
  /** drawn elements with no asset behind them (walls, slabs); null if unstamped */
  unstampedElements: number | null;
  matchedAssets: number;
  assetCount: number;
  isFloor: boolean;
  ownLevelAssets: number;
  ownLevelTotal: number;
  /** % of that level's assets this set actually contains; null for non-floor sets */
  ownLevelCoverage: number | null;
}

export interface Vec3 {
  x: number;
  y: number;
  z: number;
}

export interface ViewerSystem {
  id: string;
  label: string;
  color: string;
  count: number;
  withGeometry: number;
}

export interface ViewerBundle {
  schemaVersion: string;
  geometryFile: string | null;
  geometrySets: GeometrySet[];
  /** how the sets were produced; changes what a set's membership means */
  geometryMode: "view" | "level" | "spatial";
  geometryNote: string | null;
  /** band the viewer opens on; replaces a hardcoded "1F" */
  defaultBand: string | null;
  /** which document feeds the asset registry, and what the others contribute */
  models: {
    registry: { document: string | null; assets: number };
    context: Record<string, {
      label: string;
      kind: string;
      document: string | null;
      elements: number;
      categories: Record<string, number>;
      /**
       * Elements the model's own materials say are glazed.
       *
       * `null` means the extract carried no material table — not that the
       * document has no glass. `elementIds: []` is the "asked, found none"
       * answer and means something different.
       */
      glazing: {
        elementIds: number[];
        count: number;
        source: string;
        /** Revit's own 0-100. NOT the viewer's alpha - see importer/glazing.py */
        transparency?: { min: number; max: number };
        color?: { r: number; g: number; b: number } | null;
        categories?: string[];
        note?: string;
      } | null;
      /**
       * Palette for painting reference geometry as what it is made of.
       * `null` means the extract carried no material table, not that the
       * document has no materials.
       */
      materials: {
        count: number;
        palette: Record<string, {
          name: string | null;
          class: string | null;
          color: { r: number; g: number; b: number } | null;
          transparency: number;
          /** Revit's own `#`-prefixed category default - flat, uninformative */
          isDefault: boolean;
        }>;
        /** materialId -> elementIds wearing it */
        byMaterial: Record<string, number[]>;
        elementsColoured: number;
        elementsWithoutColour: number;
        /** how often picking one material of several was a guess */
        multiMaterial: number;
        defaults: number;
        note?: string;
      } | null;
      rooms: number | null;
    }> | null;
  } | null;
  /** ElementId ranges per document, and any overlap between them */
  identity: {
    ranges: Record<string, { count: number; min: number; max: number }>;
    collisions: { models: string[]; count: number; sample: number[] }[];
    enforced: boolean;
  } | null;
  /** architecture and structure: drawn and named, outside the asset registry */
  context: {
    byModel: Record<string, { label: string; kind: string; elements: number; rooms: number | null }> | null;
    elements: number;
    rooms: { rooms: number; placed: number; unplaced: number; totalAreaM2: number } | null;
  } | null;
  /**
   * Whether the geometry/asset pairing in this bundle is provable.
   *
   * `joinKey: "uniqueId"` means asset identity came from Revit UniqueIds
   * stamped into the GLBs, which survive model rework. `"elementId"` means it
   * came from node names, which are only valid for the document revision the
   * extract was taken from. `mismatchedSets` being non-empty means the two
   * sides are known to disagree.
   */
  provenance: {
    joinKey: "uniqueId" | "elementId" | "mixed" | null;
    revision: {
      document?: string | null;
      versionGuid?: string | null;
      numberOfSaves?: number | null;
      isModified?: boolean | null;
    } | null;
    verifiedSets: string[];
    unverifiableSets: string[];
    mismatchedSets: { set: string; reason: string }[];
  };
  unmappedColor: string;
  source: { document: { title?: string; path?: string } | null; units: string | null };
  mapping: { sourceKind: string | null; note: string | null };
  systems: ViewerSystem[];
  /** keyed by Revit elementId as a string */
  assets: Record<string, ViewerAsset>;
  /**
   * `[a, b, dir]` where dir is 0 unknown, 1 for a->b, -1 for b->a. The pair
   * order is a stable sort key and carries no direction of its own, so the
   * marker has to be read, never inferred from position.
   */
  edges: [number, number, 0 | 1 | -1][];
  isolationElementIds: number[];
  stats: {
    assets: number;
    assetsWithGeometry: number;
    edges: number;
    isolationDevices: number;
    byLevel: Record<string, number>;
    geometry: {
      /** distinct node identities across all sets, in whichever key space was joined on */
      geometryNodeIds: number;
      matchedWithAssets: number;
      geometryWithoutAsset: number;
      assetsWithoutGeometry: number;
      note: string;
    } | null;
    /** Designated supply sources and how much of each system they attribute. */
    supply?: {
      designated: number;
      bySystem: Record<
        string,
        { sources: number; coveragePct: number; redundantlyFed: number }
      >;
      unmatchedRules: { system: string; role: string }[];
      note: string;
    } | null;
    /** How much of the graph carries a flow direction, overall and per system. */
    flow?: {
      directedEdges: number;
      totalEdges: number;
      coveragePct: number;
      declaredEdges: number;
      inferredEdges: number;
      coverageBySystem: Record<string, number>;
      note: string;
    } | null;
  };
}

/** What the 3D scene is currently emphasising. */
export type Analysis =
  | { kind: "none" }
  | {
      kind: "impact";
      origin: number;
      members: Set<number>;
      /** null when the walk was undirected by request */
      direction: "downstream" | "upstream" | null;
      /** share of traversed edges whose direction the model knew, 0-1 */
      confidence: number;
      /** branches refused because flow there runs the other way */
      pruned: number;
    }
  | { kind: "isolation"; origin: number; devices: Set<number>; collateral: Set<number> }
  | {
      kind: "supply";
      origin: number;
      /** loses supply when this source trips */
      starved: Set<number>;
      /** another source also reaches these, so they hold */
      held: Set<number>;
    };
