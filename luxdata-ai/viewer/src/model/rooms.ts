import type { Vec3 } from "./types";

/**
 * The room schedule, fetched separately from the main bundle.
 *
 * Rooms are not needed for first paint and the standalone room window needs
 * them without the MEP graph, so they are their own document rather than a
 * section of a 2 MB bundle.
 */
export interface Room {
  uniqueId: string;
  elementId: number;
  /** room type, e.g. 事務室 - Revit concatenates this with `number` in `label` */
  name: string | null;
  number: string | null;
  label: string | null;
  /** that model's own Revit level name, e.g. 2FL */
  level: string | null;
  /** the shared band key the rest of the twin uses, e.g. 2F */
  band: string | null;
  placed: boolean;
  areaM2: number | null;
  perimeterMm: number | null;
  unboundedHeightMm: number | null;
  /** the level this room's upper boundary is tied to, e.g. 2FL */
  upperLimit: string | null;
  /** offset above `upperLimit`, in millimetres */
  limitOffsetMm: number | null;
  /** null unless the document has volume computation switched on */
  volumeM3: number | null;
  department: string | null;
  occupancy: string | null;
  /** Revit coordinates in millimetres, Z-up. Null for an unplaced room. */
  boundingBox: { min: Vec3; max: Vec3 } | null;
  location: Vec3 | null;
}

export interface RoomsBundle {
  schemaVersion: string;
  model: string | null;
  document: string | null;
  counts: {
    rooms: number;
    placed: number;
    unplaced: number;
    notEnclosed: number;
    totalAreaM2: number;
  };
  bands: { band: string; rooms: number; areaM2: number }[];
  unbanded: string[];
  rooms: Room[];
  note: string;
}

export const ROOMS_URL = "/data/twin/rooms_model.json";

export async function fetchRooms(): Promise<RoomsBundle> {
  const response = await fetch(ROOMS_URL);
  if (!response.ok) {
    throw new Error(
      `${ROOMS_URL}: ${response.status} ${response.statusText}. ` +
        `importer의 'viewer' 명령이 실 데이터를 함께 써야 합니다.`,
    );
  }
  return response.json();
}

/** A box in the 3D scene's own space: metres, Y-up. */
export interface SceneBox {
  min: [number, number, number];
  max: [number, number, number];
}

/**
 * Revit millimetres (Z-up) to scene metres (Y-up).
 *
 * MEASURED, not derived from the spec. Nothing in the viewer mixed these two
 * spaces before - asset `bbox` came from the extract and scene bounds came
 * from `Box3.expandByObject` - so putting a room's box into the scene is the
 * first time they have to agree, and an axis convention that is merely assumed
 * is how every mesh ends up one floor out.
 *
 * Reference element `1F-PIPE-256` (elementId 17296499), read from the bundle
 * and from `__bimtwin.find` in the same session:
 *
 *   bundle bbox (mm)   x 7964 .. 22996   y 11778 .. 11893   z 4143 .. 4257
 *   scene bounds (m)   x 7.964 .. 22.996  y 4.143 .. 4.257  z -11.893 .. -11.778
 *
 * So x -> x, z -> y, y -> -z, all divided by 1000. The Y axis negates, which
 * means min and max SWAP on the scene's z - getting that backwards produces a
 * box that is inside out rather than obviously wrong.
 */
export function toSceneBox(box: { min: Vec3; max: Vec3 }): SceneBox {
  return {
    min: [box.min.x / 1000, box.min.z / 1000, -box.max.y / 1000],
    max: [box.max.x / 1000, box.max.z / 1000, -box.min.y / 1000],
  };
}

/** Centre and radius, the shape `CameraFit` wants. */
export function sceneBounds(box: { min: Vec3; max: Vec3 }): {
  center: [number, number, number];
  radius: number;
} {
  const { min, max } = toSceneBox(box);
  const center: [number, number, number] = [
    (min[0] + max[0]) / 2,
    (min[1] + max[1]) / 2,
    (min[2] + max[2]) / 2,
  ];
  const radius = Math.max(
    Math.hypot(max[0] - min[0], max[1] - min[1], max[2] - min[2]) / 2,
    0.5,
  );
  return { center, radius };
}

/** A room's bounding box in metres: width, depth, height, and floor area. */
export interface RoomExtent {
  widthM: number;
  depthM: number;
  heightM: number;
  footprintM2: number;
}

/**
 * The size of the box the viewer actually draws.
 *
 * Deliberately separate from `areaM2`. Revit measures a room's area to its
 * boundary (wall centreline by default) while `boundingBox` is the extent of
 * the room's own solid, so the two disagree - measured on this model, 84 of
 * 113 rooms report an area LARGER than their box footprint, by 1.9% on a
 * 164 m² shop and 47% on a 0.34 m deep pipe shaft. Showing the box without
 * saying which number is which invites the reader to call one of them wrong.
 */
export function roomExtent(room: Room): RoomExtent | null {
  if (!room.boundingBox) return null;
  const { min, max } = room.boundingBox;
  const widthM = (max.x - min.x) / 1000;
  const depthM = (max.y - min.y) / 1000;
  const heightM = (max.z - min.z) / 1000;
  return {
    widthM,
    depthM,
    heightM,
    footprintM2: widthM * depthM,
  };
}

export type RoomSort = "band" | "area" | "name";

export function sortRooms(rooms: Room[], by: RoomSort, bandOrder: string[]): Room[] {
  const rank = new Map(bandOrder.map((band, index) => [band, index]));
  const bandRank = (room: Room) =>
    rank.get(room.band ?? "") ?? Number.MAX_SAFE_INTEGER;

  return [...rooms].sort((a, b) => {
    if (by === "area") return (b.areaM2 ?? 0) - (a.areaM2 ?? 0);
    if (by === "name") {
      return (a.name ?? "").localeCompare(b.name ?? "", "ja")
        || (a.number ?? "").localeCompare(b.number ?? "", undefined, { numeric: true });
    }
    return (
      bandRank(a) - bandRank(b) ||
      (a.number ?? "").localeCompare(b.number ?? "", undefined, { numeric: true })
    );
  });
}

/** Rooms of one type, for "how many 事務室 are there". */
export function groupByType(rooms: Room[]): { name: string; count: number; areaM2: number }[] {
  const types = new Map<string, { name: string; count: number; areaM2: number }>();
  for (const room of rooms) {
    const name = room.name ?? "(이름 없음)";
    const entry = types.get(name) ?? { name, count: 0, areaM2: 0 };
    entry.count += 1;
    entry.areaM2 += room.areaM2 ?? 0;
    types.set(name, entry);
  }
  return [...types.values()]
    .map((t) => ({ ...t, areaM2: Math.round(t.areaM2 * 10) / 10 }))
    .sort((a, b) => b.areaM2 - a.areaM2);
}
