/**
 * Which copy of each element draws, and what that adds up to.
 *
 * Pulled out of `Model.tsx` so it can be tested without a WebGL context. This
 * is the logic that has gone wrong most often in this codebase - both bugs the
 * 2026-11-21 QA pass found were here - and every one of them looked fine on a
 * screenshot:
 *
 *   * a riser rendered as a 0.38 m stub because a clipped copy won the draw
 *   * "중복 N 숨김" counting sets that were loaded but switched off
 *
 * The invariants worth stating, because they are what the tests pin:
 *
 *   1. Exactly one copy of an element is ever visible, so `drawnMeshes` equals
 *      the number of elements drawn.
 *   2. The copy with the MOST geometry wins, not the first one found.
 *   3. Only *visible* sets take part. A mounted-but-hidden set must not affect
 *      any count, because unchecking a floor deliberately keeps its GLB on the
 *      GPU rather than unmounting it.
 */

/** The subset of a mesh entry this decision needs. Keeps the tests free of three.js. */
export interface DrawCandidate {
  setId: string;
  triangles: number;
}

/**
 * The registry key for one element of one model.
 *
 * ElementIds repeat across Revit documents, so the model has to be part of the
 * key. Taken from the geometry SET the mesh came from, never from the node -
 * an unstamped GLB falls back to a bare `[elementId]` in the node name and
 * would otherwise be attributed to whichever document asked last.
 */
export function registryKey(model: string, elementId: number): string {
  return `${model}:${elementId}`;
}

/**
 * The model half of a registry key.
 *
 * Splitting on the FIRST colon, because the model key is written first and an
 * ElementId never contains one. This module owns the key's format, so reading
 * it back here is not the same thing as parsing an opaque id elsewhere - and
 * keeping the two functions adjacent is what makes that stay true.
 */
export function modelOfKey(key: string): string {
  const cut = key.indexOf(":");
  return cut === -1 ? key : key.slice(0, cut);
}

export interface VisibilityDecision<T extends DrawCandidate> {
  /**
   * The meshes that should draw. Empty when none may.
   *
   * A LIST, not one mesh. An element is not one mesh: Revit's assembled
   * stairs and railings arrive as dozens of nodes sharing a single
   * ElementId - 105 for one stair in this model - and drawing only the
   * richest left a single tread floating where a stair should be.
   */
  drawing: readonly T[];
  /** True when a sibling copy in another visible set lost the draw to it. */
  hiddenDuplicate: boolean;
}

/**
 * Pick the drawing copy for one element.
 *
 * `hidden` suppresses the draw without changing which copy would have won: the
 * floor filter, the system filter and the model filter are independent
 * subtract rules, so applying them in any order has to give the same answer.
 */
export function chooseDrawn<T extends DrawCandidate>(
  entries: readonly T[],
  visibleSets: ReadonlySet<string>,
  hidden = false,
): VisibilityDecision<T> {
  // Group by SET first. The choice is between sets - "which copy of this
  // element do we draw" - and every mesh of the winning set then draws.
  // Choosing between individual meshes suppressed 37% of the architectural
  // geometry in this model, because a stair is one element and 105 meshes.
  const bySet = new Map<string, T[]>();
  for (const entry of entries) {
    if (!visibleSets.has(entry.setId)) continue;
    const list = bySet.get(entry.setId);
    if (list) list.push(entry);
    else bySet.set(entry.setId, [entry]);
  }

  // Richest set wins, measured on the element's TOTAL geometry there - a
  // section-boxed set holding a 0.38 m stub of a 25 m riser must lose to the
  // set holding the whole thing. First-seen wins a tie, so the answer does
  // not depend on Map ordering.
  let winner: T[] = [];
  let best = -1;
  for (const list of bySet.values()) {
    const triangles = list.reduce((sum, entry) => sum + entry.triangles, 0);
    if (triangles > best) {
      best = triangles;
      winner = list;
    }
  }

  return {
    drawing: hidden ? [] : winner,
    // A copy is only a "hidden duplicate" if a sibling SET actually lost the
    // draw. Counting loaded copies instead reports duplicates for sets that
    // are switched off entirely - and counting meshes would report one for
    // every tread of every stair.
    hiddenDuplicate: bySet.size > 1 && !hidden,
  };
}

export interface SceneTotals {
  /**
   * Meshes on screen. NOT the element count - a stair is one element and up
   * to 105 meshes, so these two numbers are different and both are wanted.
   */
  drawnMeshes: number;
  /** Distinct elements on screen. */
  drawnElements: number;
  drawnTriangles: number;
  duplicateElements: number;
  /** elements with at least one loaded copy, drawn or not */
  distinctElements: number;
  /**
   * Distinct elements drawn, per model key.
   *
   * The legend needs this to say "on screen / in the document" for a context
   * model the way it already does for a utility system. It cannot be had by
   * adding up a model's visible sets: an element that spans four bands is a
   * member of four sets and draws once.
   */
  drawnByModel: Record<string, number>;
}

/**
 * Run `chooseDrawn` over a whole registry and total it up.
 *
 * Mirrors the loop in `Model.tsx` exactly; the component applies the result to
 * the meshes, this computes it.
 *
 * The registry key is a STRING, not an ElementId, and that is load bearing.
 * ElementIds are unique within one Revit document and nowhere else; this
 * building is three documents. Keyed by number, an architectural wall and an
 * MEP pipe that happen to share an id would become one registry entry with two
 * copies, `chooseDrawn` would draw whichever has more triangles, and the other
 * would be hidden permanently in every view - with nothing on screen looking
 * wrong. The importer refuses a build whose documents overlap, and this is the
 * second line: the key is `model:elementId`, so the question cannot arise.
 */
export function summarise<T extends DrawCandidate>(
  registry: ReadonlyMap<string, readonly T[]>,
  visibleSets: ReadonlySet<string>,
  isHidden: (key: string, entries: readonly T[]) => boolean = () => false,
): SceneTotals {
  let drawnMeshes = 0;
  let drawnElements = 0;
  let drawnTriangles = 0;
  let duplicateElements = 0;
  const drawnByModel: Record<string, number> = {};

  for (const [key, entries] of registry) {
    const { drawing, hiddenDuplicate } = chooseDrawn(
      entries,
      visibleSets,
      isHidden(key, entries),
    );
    if (hiddenDuplicate) duplicateElements += 1;
    if (drawing.length) {
      drawnMeshes += drawing.length;
      drawnElements += 1;
      for (const entry of drawing) drawnTriangles += entry.triangles;
      // Per ELEMENT, not per mesh: the legend row means "how much of this
      // document is on screen", and a reader counts stairs, not treads.
      const model = modelOfKey(key);
      drawnByModel[model] = (drawnByModel[model] ?? 0) + 1;
    }
  }

  return {
    drawnMeshes,
    drawnElements,
    drawnTriangles,
    duplicateElements,
    distinctElements: registry.size,
    drawnByModel,
  };
}


/** The subset of a raycast hit the pick rule needs. Keeps tests free of three.js. */
export interface PickCandidate {
  elementId: number | null;
  /** which document the mesh came from, from its geometry SET */
  model: string;
}

/**
 * Which element a click selects, given everything under the cursor.
 *
 * Nearest-first, like any raycast - but an element that HAS an asset record
 * wins over reference geometry in front of it.
 *
 * Measured before this existed: with the architectural model loaded, 29
 * clicks spread across the viewport hit 19 distinct elements and **every one
 * was ARC**. The envelope shields the plant, so every click answered "이
 * 형상에는 대응하는 자산 레코드가 없습니다" and the twin read as though
 * selection was broken. Afterwards, of the 6 screen points with plant behind
 * the envelope, 5 select the plant.
 *
 * Reference geometry stays selectable: it just stops beating the asset the
 * viewer exists to show. Clicking a wall with nothing behind it still gives
 * the wall.
 */
export function preferAsset(
  hits: readonly PickCandidate[],
  hasAsset: (elementId: number, model: string) => boolean,
): number | null {
  let nearest: number | null = null;
  for (const hit of hits) {
    if (hit.elementId === null) continue;
    if (nearest === null) nearest = hit.elementId;
    if (hasAsset(hit.elementId, hit.model)) return hit.elementId;
  }
  return nearest;
}
