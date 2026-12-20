/**
 * Section planes and x-ray, as pure geometry so the maths can be tested.
 *
 * A mechanical room is a solid block of pipework from the outside. PRD §4.1
 * asks for 단면·투시 because the only way to see what is in the middle of it is
 * to cut it open or to see through it, and the two answer different questions:
 * a section says "what is at this height", x-ray says "where is that one
 * machine among everything else".
 */

import * as THREE from "three";

export type Axis = "x" | "y" | "z";

export interface SectionState {
  enabled: boolean;
  axis: Axis;
  /** 0..1 along the model's extent on that axis. */
  position: number;
  /** Which side survives the cut. */
  flipped: boolean;
}

export const DEFAULT_SECTION: SectionState = {
  enabled: false,
  axis: "y",
  position: 0.5,
  flipped: false,
};

export interface Extent {
  min: number;
  max: number;
}

/** Axis-aligned bounds of what is drawn. */
export interface Box {
  min: [number, number, number];
  max: [number, number, number];
}

/**
 * The model's span on one axis.
 *
 * Takes the bounding BOX, not the bounding sphere. A plant room is wide and
 * low, so its sphere radius is set by the horizontal span: deriving a vertical
 * extent from it gave a slider running -10.8 m to 39.4 m over a building barely
 * 30 m tall, and most of the travel did nothing.
 */
export function extentFor(box: Box | null, axis: Axis): Extent | null {
  if (!box) return null;
  const index = axis === "x" ? 0 : axis === "y" ? 1 : 2;
  const min = box.min[index];
  const max = box.max[index];
  return max > min ? { min, max } : null;
}

/**
 * The cutting plane for a section state, or null when sectioning is off.
 *
 * three.js keeps what is on the POSITIVE side of a plane, so the normal points
 * at the half that survives. `flipped` swaps which half that is - without it a
 * section can only ever look one way, and half the time the interesting side is
 * the one being discarded.
 */
export function planeFor(
  section: SectionState,
  extent: Extent | null,
): THREE.Plane | null {
  if (!section.enabled || !extent) return null;

  const span = extent.max - extent.min;
  const at = extent.min + span * clamp01(section.position);

  const normal = new THREE.Vector3(
    section.axis === "x" ? 1 : 0,
    section.axis === "y" ? 1 : 0,
    section.axis === "z" ? 1 : 0,
  );
  if (!section.flipped) normal.negate();

  // Plane constant such that the plane passes through `at` on its axis.
  // For normal n and point p on the plane, constant = -n · p.
  const point = new THREE.Vector3(
    section.axis === "x" ? at : 0,
    section.axis === "y" ? at : 0,
    section.axis === "z" ? at : 0,
  );
  return new THREE.Plane(normal, -normal.dot(point));
}

/** Where the cut sits in world units, for showing the operator a number. */
export function cutPosition(
  section: SectionState,
  extent: Extent | null,
): number | null {
  if (!extent) return null;
  return extent.min + (extent.max - extent.min) * clamp01(section.position);
}

export function clamp01(value: number): number {
  return value < 0 ? 0 : value > 1 ? 1 : value;
}

export const AXIS_LABEL: Record<Axis, string> = {
  x: "X (동서)",
  y: "Y (높이)",
  z: "Z (남북)",
};

/**
 * Opacity for ordinary geometry while x-ray is on.
 *
 * Low enough to see through a few layers of pipework, high enough that the
 * context does not vanish - the point is to locate something *within* the
 * plant, which needs the plant to still be visible.
 */
export const XRAY_OPACITY = 0.18;
