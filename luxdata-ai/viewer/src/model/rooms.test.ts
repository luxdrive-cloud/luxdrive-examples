import { describe, expect, it } from "vitest";
import { groupByType, roomExtent, sortRooms, toSceneBox, type Room } from "./rooms";

/**
 * The transform is the only part of the room feature that can be silently
 * wrong. A mis-sorted list is obvious on screen; a box drawn in the wrong
 * place looks like a box drawn in the right place for some other room.
 */
describe("toSceneBox", () => {
  it("reproduces the measured reference element", () => {
    // 1F-PIPE-256 (elementId 17296499), read from the bundle and from
    // `__bimtwin.find` in the same session. This is the measurement the
    // conversion was derived from, pinned so a later "tidy-up" cannot quietly
    // change the axis convention.
    const box = toSceneBox({
      min: { x: 7964, y: 11778, z: 4143 },
      max: { x: 22996, y: 11893, z: 4257 },
    });
    expect(box.min[0]).toBeCloseTo(7.964, 3);
    expect(box.max[0]).toBeCloseTo(22.996, 3);
    expect(box.min[1]).toBeCloseTo(4.143, 3);
    expect(box.max[1]).toBeCloseTo(4.257, 3);
    expect(box.min[2]).toBeCloseTo(-11.893, 3);
    expect(box.max[2]).toBeCloseTo(-11.778, 3);
  });

  it("keeps min below max on every axis", () => {
    // The Y axis negates, so min and max swap on the scene's z. Getting that
    // backwards gives an inside-out box, which three.js renders as nothing at
    // all rather than as something visibly wrong.
    const box = toSceneBox({
      min: { x: 0, y: 1000, z: 0 },
      max: { x: 1000, y: 5000, z: 3000 },
    });
    expect(box.min[0]).toBeLessThan(box.max[0]);
    expect(box.min[1]).toBeLessThan(box.max[1]);
    expect(box.min[2]).toBeLessThan(box.max[2]);
  });

  it("maps Revit Z to scene Y, which is what puts a room on its own floor", () => {
    const ground = toSceneBox({
      min: { x: 0, y: 0, z: 0 },
      max: { x: 1000, y: 1000, z: 3000 },
    });
    const seventh = toSceneBox({
      min: { x: 0, y: 0, z: 27000 },
      max: { x: 1000, y: 1000, z: 30000 },
    });
    expect(seventh.min[1]).toBeGreaterThan(ground.max[1]);
  });
});

function room(partial: Partial<Room>): Room {
  return {
    uniqueId: "u", elementId: 1, name: null, number: null, label: null,
    level: null, band: null, placed: true, areaM2: null, perimeterMm: null,
    unboundedHeightMm: null, upperLimit: null, limitOffsetMm: null,
    volumeM3: null, department: null, occupancy: null,
    boundingBox: null, location: null,
    ...partial,
  };
}

describe("sortRooms", () => {
  const bandOrder = ["PIT", "1F", "2F", "7F"];

  it("orders by the building's own band order, not alphabetically", () => {
    const rooms = [
      room({ band: "7F", number: "88" }),
      room({ band: "PIT", number: "125" }),
      room({ band: "1F", number: "27" }),
    ];
    expect(sortRooms(rooms, "band", bandOrder).map((r) => r.band))
      .toEqual(["PIT", "1F", "7F"]);
  });

  it("orders room numbers numerically, so 9 comes before 10", () => {
    const rooms = [
      room({ band: "1F", number: "10" }),
      room({ band: "1F", number: "9" }),
    ];
    expect(sortRooms(rooms, "band", bandOrder).map((r) => r.number))
      .toEqual(["9", "10"]);
  });

  it("puts the largest room first when sorting by area", () => {
    const rooms = [
      room({ areaM2: 6.3 }),
      room({ areaM2: 640.8 }),
      room({ areaM2: null }),
    ];
    expect(sortRooms(rooms, "area", bandOrder).map((r) => r.areaM2))
      .toEqual([640.8, 6.3, null]);
  });

  it("does not mutate its input", () => {
    const rooms = [room({ band: "7F" }), room({ band: "PIT" })];
    const before = rooms.map((r) => r.band);
    sortRooms(rooms, "band", bandOrder);
    expect(rooms.map((r) => r.band)).toEqual(before);
  });
});

describe("groupByType", () => {
  it("answers 'how many 事務室 are there', which the concatenated label cannot", () => {
    // Revit's `Room.Name` arrives as "事務室 1" - name and number glued
    // together - so grouping has to use the separated `name`.
    const rooms = [
      room({ name: "事務室", number: "1", areaM2: 640.6 }),
      room({ name: "事務室", number: "32", areaM2: 640.8 }),
      room({ name: "EPS", number: "2", areaM2: 8.4 }),
    ];
    const types = groupByType(rooms);
    expect(types[0]).toEqual({ name: "事務室", count: 2, areaM2: 1281.4 });
    expect(types[1]).toEqual({ name: "EPS", count: 1, areaM2: 8.4 });
  });

  /**
   * Regression: ISSUE-003 - the summary chart sliced to 6 types with no
   * marker. This model has 29 types, so six rows totalling 16 rooms sat under
   * a heading reading 113 실 and the remaining 97 rooms were invisible.
   * Found by /qa on 2026-11-22.
   */
  it("returns every type, so the caller decides what to truncate", () => {
    const rooms = [
      room({ name: "事務室", areaM2: 640 }),
      room({ name: "EPS", areaM2: 9 }),
      room({ name: "PS", areaM2: 3 }),
      room({ name: "WC男", areaM2: 15 }),
      room({ name: "WC女", areaM2: 17 }),
      room({ name: "階段室", areaM2: 14 }),
      room({ name: "給湯室", areaM2: 7 }),
      room({ name: "倉庫", areaM2: 23 }),
    ];
    const types = groupByType(rooms);
    expect(types).toHaveLength(8);
    // The remainder a 6-row chart must still account for.
    const rest = types.slice(6);
    expect(rest.reduce((sum, t) => sum + t.count, 0)).toBe(2);
    expect(types.reduce((sum, t) => sum + t.count, 0)).toBe(rooms.length);
  });
});

describe("roomExtent", () => {
  it("is null for an unplaced room rather than a zero-size box", () => {
    expect(roomExtent(room({ placed: false, boundingBox: null }))).toBeNull();
  });

  it("converts the Revit box to metres without reordering the axes", () => {
    // 1F 店舗 (elementId 52842358), straight from rooms_model.json.
    const extent = roomExtent(
      room({
        boundingBox: {
          min: { x: -1910, y: 3090, z: 100 },
          max: { x: 13460, y: 13555, z: 3100 },
        },
      }),
    )!;
    expect(extent.widthM).toBeCloseTo(15.37, 2);
    expect(extent.depthM).toBeCloseTo(10.465, 3);
    expect(extent.heightM).toBeCloseTo(3.0, 3);
    expect(extent.footprintM2).toBeCloseTo(160.85, 1);
  });

  it("can report a footprint smaller than the room's own area", () => {
    // Not a defect, and the reason the detail panel explains itself: Revit
    // measures area to the boundary (wall centreline) and the box is the room
    // solid, so 84 of this model's 113 rooms come out this way. Pinned so a
    // later "fix" does not start clamping one number to the other.
    const shaft = room({
      areaM2: 1.09,
      boundingBox: {
        min: { x: 0, y: 0, z: 0 },
        max: { x: 2200, y: 340, z: 2600 },
      },
    });
    const extent = roomExtent(shaft)!;
    expect(extent.footprintM2).toBeCloseTo(0.748, 3);
    expect(shaft.areaM2!).toBeGreaterThan(extent.footprintM2);
  });
});
