import { describe, expect, it } from "vitest";
import { glazingKeys, glazingSource } from "./glazing";
import type { ViewerBundle } from "./types";

/**
 * These tests used to pin a Japanese name heuristic (`ガラス` yes, `ガラリ`
 * no, `外倒`/`框` counted as glass on my reading). The bridge now exports
 * Material.Transparency and the importer decides, so what is left to pin here
 * is the join: the right ids, keyed by the right document.
 *
 * The rule itself is tested in `importer/tests/test_glazing.py`, including the
 * trap it exists for - 1,040 lighting fixtures at transparency 80.
 */

function bundle(context: unknown): ViewerBundle {
  return { models: { registry: { document: "MEP", assets: 0 }, context } } as unknown as ViewerBundle;
}

const ARC = {
  label: "건축", kind: "architecture", document: "2_サンプル意匠",
  elements: 6327, categories: {}, rooms: 113,
};

describe("glazingKeys", () => {
  it("keys by model, so documents cannot inherit each other's glass", () => {
    // ElementIds repeat across Revit documents. Keyed by the bare number, an
    // MEP pipe sharing 52770835 with an architectural panel would be drawn as
    // window glass.
    const keys = glazingKeys(bundle({
      ARC: { ...ARC, glazing: { elementIds: [52770835], count: 1, source: "material" } },
    }));
    expect(keys.has("ARC:52770835")).toBe(true);
    expect(keys.has("MEP:52770835")).toBe(false);
    expect(keys.size).toBe(1);
  });

  it("collects every context model", () => {
    const keys = glazingKeys(bundle({
      ARC: { ...ARC, glazing: { elementIds: [1, 2], count: 2, source: "material" } },
      STR: { ...ARC, label: "구조", kind: "structure", glazing: { elementIds: [9], count: 1, source: "material" } },
    }));
    expect([...keys].sort()).toEqual(["ARC:1", "ARC:2", "STR:9"]);
  });

  it("is empty when a model reports no glazing", () => {
    // Structure genuinely has none - 0 of 2,008 - and that is a real answer.
    const keys = glazingKeys(bundle({
      STR: { ...ARC, glazing: { elementIds: [], count: 0, source: "material" } },
    }));
    expect(keys.size).toBe(0);
  });

  it("survives a bundle with no context models at all", () => {
    expect(glazingKeys(bundle(null)).size).toBe(0);
    expect(glazingKeys({} as ViewerBundle).size).toBe(0);
  });

  it("treats a missing glazing block as no keys, not a crash", () => {
    const keys = glazingKeys(bundle({ ARC: { ...ARC, glazing: null } }));
    expect(keys.size).toBe(0);
  });
});

describe("glazingSource", () => {
  it("separates 'not asked' from 'asked, found none'", () => {
    // The distinction that matters: an extract taken before the bridge
    // exported materials says nothing about glass, and must not be reported
    // as a building without any.
    const notAsked = glazingSource(bundle({ ARC: { ...ARC, glazing: null } }));
    expect(notAsked.measured).toBe(false);
    expect(notAsked.modelsWithout).toEqual(["ARC"]);

    const asked = glazingSource(bundle({
      ARC: { ...ARC, glazing: { elementIds: [], count: 0, source: "material" } },
    }));
    expect(asked.measured).toBe(true);
    expect(asked.total).toBe(0);
  });

  it("totals across models and carries the model's colour", () => {
    const out = glazingSource(bundle({
      ARC: {
        ...ARC,
        glazing: {
          elementIds: [1, 2, 3], count: 3, source: "material",
          transparency: { min: 18, max: 100 },
          color: { r: 210, g: 220, b: 225 },
        },
      },
      STR: { ...ARC, glazing: { elementIds: [], count: 0, source: "material" } },
    }));
    expect(out.total).toBe(3);
    expect(out.measured).toBe(true);
    expect(out.color).toEqual({ r: 210, g: 220, b: 225 });
  });
});
