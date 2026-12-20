/**
 * The draw-selection rules, which are where this viewer has actually broken.
 *
 * Both bugs the 2026-11-21 QA pass found were here, and neither showed up in a
 * screenshot: a 25 m riser drawn as a 0.38 m stub, and a duplicate counter that
 * reported sets which were loaded but switched off. Scene bugs are invisible by
 * nature - the picture still looks like a building - so they need assertions.
 */

import { describe, expect, it } from "vitest";
import { chooseDrawn, preferAsset, summarise, type DrawCandidate } from "./visibility";

const sets = (...ids: string[]) => new Set(ids);

function copy(setId: string, triangles: number): DrawCandidate {
  return { setId, triangles };
}

describe("chooseDrawn", () => {
  it("draws nothing when no copy is in a visible set", () => {
    const { drawing } = chooseDrawn([copy("2F", 100)], sets("1F"));
    expect(drawing).toEqual([]);
  });

  it("draws the only visible copy", () => {
    const only = copy("1F", 100);
    expect(chooseDrawn([only], sets("1F")).drawing).toEqual([only]);
  });

  it("prefers the copy with the most geometry, not the first", () => {
    // The bug this encodes: riser 17295280 is 7,315 triangles in the ALL set
    // and 148 in the section-boxed 1F set. Taking the first match drew the
    // 0.38 m stub of a 25.04 m pipe and the element read as "missing".
    const stub = copy("1F", 148);
    const full = copy("ALL", 7315);
    expect(chooseDrawn([stub, full], sets("1F", "ALL")).drawing).toEqual([full]);
    // ...and the same answer regardless of the order they arrived in.
    expect(chooseDrawn([full, stub], sets("1F", "ALL")).drawing).toEqual([full]);
  });

  it("ignores a richer copy whose set is not visible", () => {
    const stub = copy("1F", 148);
    const full = copy("ALL", 7315);
    expect(chooseDrawn([stub, full], sets("1F")).drawing).toEqual([stub]);
  });

  it("is deterministic when two copies tie", () => {
    const a = copy("1F", 7315);
    const b = copy("2F", 7315);
    expect(chooseDrawn([a, b], sets("1F", "2F")).drawing).toEqual([a]);
  });

  it("draws nothing when the system filter hides the element", () => {
    const { drawing } = chooseDrawn([copy("1F", 100)], sets("1F"), true);
    expect(drawing).toEqual([]);
  });
});

describe("duplicate accounting", () => {
  it("reports a hidden duplicate only when a sibling took the draw", () => {
    const entries = [copy("1F", 7315), copy("2F", 7315)];
    expect(chooseDrawn(entries, sets("1F", "2F")).hiddenDuplicate).toBe(true);
  });

  it("does not count a copy whose set is merely mounted", () => {
    // Unchecking a floor keeps its GLB on the GPU on purpose, so re-checking
    // is instant. Counting loaded copies made soloing 1F after visiting 2F
    // claim 28 hidden duplicates with one set on screen.
    const entries = [copy("1F", 7315), copy("2F", 7315)];
    expect(chooseDrawn(entries, sets("1F")).hiddenDuplicate).toBe(false);
  });

  it("does not count duplicates when nothing is visible at all", () => {
    const entries = [copy("1F", 7315), copy("2F", 7315)];
    expect(chooseDrawn(entries, sets()).hiddenDuplicate).toBe(false);
  });

  it("does not count a duplicate the system filter removed", () => {
    const entries = [copy("1F", 10), copy("2F", 10)];
    expect(chooseDrawn(entries, sets("1F", "2F"), true).hiddenDuplicate).toBe(false);
  });
});

describe("summarise", () => {
  /** Three elements: one single-set, one spanning two floors, one elsewhere. */
  function registry(): Map<string, DrawCandidate[]> {
    return new Map<string, DrawCandidate[]>([
      ["MEP:1", [copy("1F", 100)]],
      ["MEP:2", [copy("1F", 148), copy("2F", 7315)]],   // a riser through both
      ["MEP:3", [copy("PHF", 50)]],
    ]);
  }

  it("draws exactly one SET's copy per element", () => {
    // The invariant the live scene is checked against: an element draws from
    // one set only, at any set combination.
    const totals = summarise(registry(), sets("1F", "2F"));
    expect(totals.drawnElements).toBe(2);      // elements 1 and 2; 3 is on PHF
    expect(totals.drawnMeshes).toBe(2);        // one mesh each, in this fixture
    expect(totals.drawnTriangles).toBe(100 + 7315);
  });

  it("counts an element once however many sets contain it", () => {
    const totals = summarise(registry(), sets("1F", "2F", "PHF"));
    expect(totals.drawnMeshes).toBe(3);
    expect(totals.distinctElements).toBe(3);
  });

  it("adds the richest copy's triangles, never the sum of copies", () => {
    // Loading both floors must not double-count the riser: on the real model
    // 11 overlapping sets hold 2,447,856 triangles on disk and draw exactly
    // 1,988,717 - the same as the complete set alone.
    const totals = summarise(registry(), sets("1F", "2F"));
    expect(totals.drawnTriangles).not.toBe(100 + 148 + 7315);
  });

  it("reports duplicates only for genuinely overlapping visible sets", () => {
    expect(summarise(registry(), sets("1F", "2F")).duplicateElements).toBe(1);
    expect(summarise(registry(), sets("1F")).duplicateElements).toBe(0);
    expect(summarise(registry(), sets()).duplicateElements).toBe(0);
  });

  it("draws nothing, and claims nothing, with every set switched off", () => {
    const totals = summarise(registry(), sets());
    expect(totals.drawnMeshes).toBe(0);
    expect(totals.drawnTriangles).toBe(0);
    expect(totals.duplicateElements).toBe(0);
  });

  it("subtracts a hidden system without disturbing the rest", () => {
    const hidden = (key: string) => key === "MEP:2";
    const totals = summarise(registry(), sets("1F", "2F"), hidden);
    expect(totals.drawnMeshes).toBe(1);
    expect(totals.drawnTriangles).toBe(100);
    expect(totals.duplicateElements).toBe(0);
  });

  it("applies floor and system filters independently of order", () => {
    // They are two subtract rules; composing them either way must agree.
    const hidden = (key: string) => key === "MEP:1";
    const a = summarise(registry(), sets("1F", "2F"), hidden);
    const b = summarise(registry(), sets("2F", "1F"), hidden);
    expect(a).toEqual(b);
  });
});

/**
 * Regression: ISSUE-001 - the 분야 legend printed each context model's whole
 * document total while the utility rows directly below it, under a note saying
 * the first number follows the floor selection, printed "on screen / total".
 * With 1F loaded the row read "건축 4,618" where 825 elements were drawn.
 * Found by /qa on 2026-11-22.
 */
describe("per-model draw counts", () => {
  /** Three documents, overlapping ElementIds, one element spanning two bands. */
  function building(): Map<string, DrawCandidate[]> {
    return new Map<string, DrawCandidate[]>([
      ["MEP:17295280", [copy("MEP-1F", 148), copy("MEP-2F", 7315)]], // a riser
      ["MEP:17295281", [copy("MEP-1F", 100)]],
      ["ARC:52627473", [copy("ARC-1F", 500)]],
      ["ARC:52627474", [copy("ARC-2F", 500)]],
      // Same ElementId as the MEP riser, different document. Keying by number
      // instead of `model:elementId` would merge these two into one element.
      ["STR:17295280", [copy("STR-1F", 900), copy("STR-2F", 900)]],
    ]);
  }

  it("counts a spanning element once, not once per set it belongs to", () => {
    // The riser is a member of MEP-1F and MEP-2F and draws exactly once, so
    // summing the two sets' element counts would report 3 MEP elements here.
    const totals = summarise(building(), sets("MEP-1F", "MEP-2F"));
    expect(totals.drawnByModel).toEqual({ MEP: 2 });
    expect(totals.drawnByModel.MEP).toBe(totals.drawnElements);
  });

  it("splits the count by document, never merging equal ElementIds", () => {
    const totals = summarise(building(), sets("MEP-1F", "ARC-1F", "STR-1F"));
    expect(totals.drawnByModel).toEqual({ MEP: 2, ARC: 1, STR: 1 });
  });

  it("drops a model to zero when its discipline filter hides it", () => {
    // The legend row for a hidden model must read 0, not its last value and
    // not the document total.
    const hidden = (key: string) => key.startsWith("ARC:");
    const totals = summarise(building(), sets("MEP-1F", "ARC-1F"), hidden);
    expect(totals.drawnByModel.ARC ?? 0).toBe(0);
    expect(totals.drawnByModel.MEP).toBe(2);
  });

  it("omits a model with no visible set rather than reporting its total", () => {
    const totals = summarise(building(), sets("MEP-1F"));
    expect(totals.drawnByModel.ARC ?? 0).toBe(0);
    expect(totals.drawnByModel.STR ?? 0).toBe(0);
  });

  it("always totals to drawnMeshes, at any set combination", () => {
    for (const combo of [
      sets(),
      sets("MEP-1F"),
      sets("ARC-1F", "ARC-2F"),
      sets("MEP-1F", "MEP-2F", "ARC-1F", "ARC-2F", "STR-1F", "STR-2F"),
    ]) {
      const totals = summarise(building(), combo);
      const sum = Object.values(totals.drawnByModel).reduce((a, b) => a + b, 0);
      expect(sum).toBe(totals.drawnElements);
    }
  });
});

/**
 * Regression: the stairs were invisible.
 *
 * Reported as "계단이 보이지 않는다" on 2026-11-23. The geometry was in the
 * GLB the whole time: Revit's assembled stairs and railings arrive as dozens
 * of nodes sharing ONE ElementId, and `chooseDrawn` - written for a riser
 * duplicated across floor SETS - applied the same one-mesh rule to siblings
 * inside a single set. Measured on arc1f.glb: 18 elements own 506 meshes
 * between them, so 488 meshes (37.2% of that set) were suppressed. The worst
 * is stair 53566185 with 105 meshes, of which exactly one drew.
 *
 * Re-exporting could never have fixed this.
 */
describe("composite elements - one element, many meshes", () => {
  /** Stair 53566185 as it really is: 105 meshes, all in ARC-1F. */
  const stair = (setId: string, n: number) =>
    Array.from({ length: n }, () => copy(setId, 260));

  it("draws EVERY mesh of a composite element, not the richest one", () => {
    const { drawing } = chooseDrawn(stair("ARC-1F", 105), sets("ARC-1F"));
    expect(drawing).toHaveLength(105);
  });

  it("counts it as one element and many meshes", () => {
    const totals = summarise(
      new Map([["ARC:53566185", stair("ARC-1F", 105)]]),
      sets("ARC-1F"),
    );
    expect(totals.drawnElements).toBe(1);
    expect(totals.drawnMeshes).toBe(105);
    expect(totals.drawnTriangles).toBe(105 * 260);
    expect(totals.drawnByModel).toEqual({ ARC: 1 });
  });

  it("still picks ONE set when a composite spans two, and draws all of it", () => {
    // The two rules have to coexist: dedup BETWEEN sets, keep siblings WITHIN
    // one. A clipped copy in the floor set must lose to the whole stair.
    const entries = [...stair("ARC-1F", 2), ...stair("ARC-ALL", 105)];
    const { drawing, hiddenDuplicate } = chooseDrawn(entries, sets("ARC-1F", "ARC-ALL"));
    expect(drawing).toHaveLength(105);
    expect(drawing.every((e) => e.setId === "ARC-ALL")).toBe(true);
    expect(hiddenDuplicate).toBe(true);
  });

  it("reports one duplicate for the element, not one per tread", () => {
    const entries = [...stair("ARC-1F", 50), ...stair("ARC-2F", 50)];
    const totals = summarise(new Map([["ARC:1", entries]]), sets("ARC-1F", "ARC-2F"));
    expect(totals.duplicateElements).toBe(1);
  });

  it("hides the whole composite when a filter removes it", () => {
    const totals = summarise(
      new Map([["ARC:53566185", stair("ARC-1F", 105)]]),
      sets("ARC-1F"),
      () => true,
    );
    expect(totals.drawnMeshes).toBe(0);
    expect(totals.drawnElements).toBe(0);
    expect(totals.drawnTriangles).toBe(0);
  });
});

/**
 * Regression: "객체 선택이 안되어 자산 정보 값을 확인할 수 없음" (2026-11-23).
 *
 * Clicking was never broken - the architectural envelope was simply winning
 * every raycast. Measured before the fix: 29 clicks spread across the
 * viewport hit 19 distinct elements and ALL 19 were ARC. Every one produced
 * the "no asset record" panel, which reads exactly like a dead UI.
 *
 * After: of the 6 screen points with plant behind the envelope, 5 select the
 * plant.
 */
describe("preferAsset", () => {
  const MEP = (id: number) => ({ elementId: id, model: "MEP" });
  const ARC = (id: number) => ({ elementId: id, model: "ARC" });
  /** only MEP elements have asset records */
  const hasAsset = (_id: number, model: string) => model === "MEP";

  it("looks past reference geometry to the asset behind it", () => {
    // The whole bug: a wall is nearer, the duct is what you wanted.
    expect(preferAsset([ARC(54041622), MEP(17295280)], hasAsset)).toBe(17295280);
  });

  it("still selects reference geometry when nothing is behind it", () => {
    // Context stays inspectable - it just stops winning a contest.
    expect(preferAsset([ARC(54041622)], hasAsset)).toBe(54041622);
  });

  it("takes the NEAREST asset when several are in line", () => {
    expect(preferAsset([ARC(1), MEP(100), MEP(200)], hasAsset)).toBe(100);
  });

  it("prefers an asset even several layers deep", () => {
    // Facade glass, wall, slab, then the duct.
    expect(preferAsset([ARC(1), ARC(2), ARC(3), MEP(99)], hasAsset)).toBe(99);
  });

  it("picks nothing when nothing was hit", () => {
    expect(preferAsset([], hasAsset)).toBeNull();
  });

  it("ignores meshes with no ElementId rather than selecting null", () => {
    expect(preferAsset(
      [{ elementId: null, model: "ARC" }, ARC(7)], hasAsset)).toBe(7);
  });

  it("does not treat an MEP id without a record as an asset", () => {
    // 127 registry assets have no geometry and 175 drawn elements have no
    // asset; the id alone is not proof of a record.
    const strict = (id: number, model: string) => model === "MEP" && id !== 17295280;
    expect(preferAsset([ARC(1), MEP(17295280)], strict)).toBe(1);
  });

  it("never reorders by anything but depth", () => {
    // The nearest asset wins; being 'more interesting' is not a criterion.
    const hits = [MEP(10), ARC(20), MEP(30)];
    expect(preferAsset(hits, hasAsset)).toBe(10);
  });
});
