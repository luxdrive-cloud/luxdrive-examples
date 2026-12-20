/**
 * Section plane maths.
 *
 * Worth testing rather than eyeballing because a sign error here does not look
 * like a bug: the model simply shows the other half, which is a perfectly
 * plausible picture of a building.
 */

import { describe, expect, it } from "vitest";
import * as THREE from "three";
import {
  DEFAULT_SECTION,
  XRAY_OPACITY,
  cutPosition,
  extentFor,
  planeFor,
  type SectionState,
} from "./section";

// A box, not a sphere: the slider has to map onto the model's real span.
const BOUNDS = {
  min: [5, 15, 25] as [number, number, number],
  max: [15, 25, 35] as [number, number, number],
};

function state(overrides: Partial<SectionState> = {}): SectionState {
  return { ...DEFAULT_SECTION, enabled: true, ...overrides };
}

describe("extentFor", () => {
  it("spans the bounds on the chosen axis", () => {
    expect(extentFor(BOUNDS, "x")).toEqual({ min: 5, max: 15 });
    expect(extentFor(BOUNDS, "y")).toEqual({ min: 15, max: 25 });
    expect(extentFor(BOUNDS, "z")).toEqual({ min: 25, max: 35 });
  });

  it("has no extent before anything is loaded", () => {
    expect(extentFor(null, "y")).toBeNull();
  });

  it("has no extent for a degenerate axis", () => {
    // A single flat plate has no thickness to slide a cut through, and a
    // zero-width extent would put every slider position at the same place.
    const flat = { min: [0, 5, 0] as [number, number, number], max: [10, 5, 10] as [number, number, number] };
    expect(extentFor(flat, "y")).toBeNull();
    expect(extentFor(flat, "x")).toEqual({ min: 0, max: 10 });
  });
});

describe("planeFor", () => {
  it("produces nothing while sectioning is off", () => {
    expect(planeFor(state({ enabled: false }), extentFor(BOUNDS, "y"))).toBeNull();
  });

  it("produces nothing before the model has bounds", () => {
    expect(planeFor(state(), null)).toBeNull();
  });

  it("cuts at the requested fraction of the extent", () => {
    // y extent is 15..25, so 0.5 is y=20.
    const plane = planeFor(state({ axis: "y", position: 0.5 }), extentFor(BOUNDS, "y"))!;
    expect(plane.distanceToPoint(new THREE.Vector3(0, 20, 0))).toBeCloseTo(0, 6);
  });

  it("keeps the side the normal points at, and flips on request", () => {
    const extent = extentFor(BOUNDS, "y");
    const below = new THREE.Vector3(0, 17, 0);
    const above = new THREE.Vector3(0, 23, 0);

    // Unflipped: the normal points down, so the lower half survives.
    const down = planeFor(state({ axis: "y", position: 0.5 }), extent)!;
    expect(down.distanceToPoint(below)).toBeGreaterThan(0);
    expect(down.distanceToPoint(above)).toBeLessThan(0);

    // Flipped: exactly the other half. A section that can only look one way is
    // wrong half the time.
    const up = planeFor(state({ axis: "y", position: 0.5, flipped: true }), extent)!;
    expect(up.distanceToPoint(below)).toBeLessThan(0);
    expect(up.distanceToPoint(above)).toBeGreaterThan(0);
  });

  it("cuts on each axis independently", () => {
    // Compared by magnitude: negate() yields -0 on the untouched components,
    // which is numerically identical and fails a strict toBe(0).
    const x = planeFor(state({ axis: "x", position: 0.5 }), extentFor(BOUNDS, "x"))!;
    expect(Math.abs(x.normal.x)).toBe(1);
    expect(Math.abs(x.normal.y)).toBe(0);
    expect(Math.abs(x.normal.z)).toBe(0);

    const z = planeFor(state({ axis: "z", position: 0.5 }), extentFor(BOUNDS, "z"))!;
    expect(Math.abs(z.normal.z)).toBe(1);
    expect(Math.abs(z.normal.x)).toBe(0);
  });

  it("clamps a position outside 0..1 instead of cutting into nothing", () => {
    const extent = extentFor(BOUNDS, "y");
    const over = planeFor(state({ position: 9 }), extent)!;
    expect(over.distanceToPoint(new THREE.Vector3(0, 25, 0))).toBeCloseTo(0, 6);
    const under = planeFor(state({ position: -4 }), extent)!;
    expect(under.distanceToPoint(new THREE.Vector3(0, 15, 0))).toBeCloseTo(0, 6);
  });

  it("puts the whole model on one side at the extremes", () => {
    const extent = extentFor(BOUNDS, "y");
    const centre = new THREE.Vector3(10, 20, 30);
    // Cut at the very bottom, keeping upwards: everything survives.
    expect(
      planeFor(state({ position: 0, flipped: true }), extent)!.distanceToPoint(centre),
    ).toBeGreaterThan(0);
    // Cut at the very top, keeping upwards: nothing does.
    expect(
      planeFor(state({ position: 1, flipped: true }), extent)!.distanceToPoint(centre),
    ).toBeLessThan(0);
  });
});

describe("cutPosition", () => {
  it("reports where the cut sits in world units", () => {
    expect(cutPosition(state({ axis: "y", position: 0.5 }), extentFor(BOUNDS, "y"))).toBe(20);
    expect(cutPosition(state({ axis: "y", position: 0 }), extentFor(BOUNDS, "y"))).toBe(15);
  });

  it("has no answer before the model has bounds", () => {
    expect(cutPosition(state(), null)).toBeNull();
  });
});

describe("x-ray", () => {
  it("stays visible enough to keep the plant as context", () => {
    // The point is to find something *within* the plant, which needs the plant
    // to still be there. Fully transparent context would just be an empty room.
    expect(XRAY_OPACITY).toBeGreaterThan(0.1);
    expect(XRAY_OPACITY).toBeLessThan(0.4);
  });
});
