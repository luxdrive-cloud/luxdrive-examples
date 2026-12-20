/**
 * Building a single-line schematic from the connectivity graph.
 *
 * The whole value is in the contraction: forty elbows between a chiller and an
 * indoor unit must become one line. Get that wrong and the diagram is either a
 * hairball of fittings or silently missing connections, and both look like a
 * plausible drawing to anyone who does not already know the plant.
 */

import { describe, expect, it } from "vitest";
import { AssetGraph, type BundleEdge } from "./graph";
import { MAX_NODES, buildSchematic } from "./schematic";
import type { ViewerAsset } from "./types";

const U = 0 as const; // undirected edge marker

function asset(
  sys: string | null,
  role: string | null,
  extra: Partial<ViewerAsset> = {},
): ViewerAsset {
  return {
    uid: "u", tag: null, sys, sysLabel: sys, role, roleLabel: role,
    level: null, cat: null, family: null, type: null, sysName: null,
    iso: false, curve: false, deg: null, comp: null,
    geo: true, sets: [], bbox: null, ...extra,
  } as ViewerAsset;
}

/** `spec` maps elementId -> [system, role, isSource?] */
function build(
  spec: Record<number, [string | null, string | null, boolean?]>,
  edges: [number, number][],
) {
  const assets: Record<string, ViewerAsset> = {};
  for (const [id, [sys, role, src]] of Object.entries(spec)) {
    assets[id] = asset(sys, role, { tag: `T-${id}`, src: Boolean(src) });
  }
  const bundleEdges: BundleEdge[] = edges.map(([a, b]) => [a, b, U]);
  return { graph: new AssetGraph(bundleEdges, assets), assets };
}

describe("contraction", () => {
  it("turns a run of pipework between two machines into one line", () => {
    // chiller - pipe - elbow - pipe - indoor unit
    const { graph, assets } = build(
      {
        1: ["PCW", "heat_source", true],
        2: ["PCW", "conduit"],
        3: ["PCW", "conduit"],
        4: ["PCW", "conduit"],
        5: ["PCW", "terminal_unit"],
      },
      [[1, 2], [2, 3], [3, 4], [4, 5]],
    );
    const schematic = buildSchematic(1, graph, assets)!;

    expect(schematic.nodes.map((n) => n.elementId)).toEqual([1, 5]);
    expect(schematic.edges).toEqual([[1, 5]]);
    // The pipework is still part of the circuit, just not of the diagram.
    expect(schematic.circuitSize).toBe(5);
    expect(schematic.totalEquipment).toBe(2);
  });

  it("keeps a valve in the line, because a valve is equipment", () => {
    const { graph, assets } = build(
      {
        1: ["PCW", "heat_source", true],
        2: ["PCW", "conduit"],
        3: ["PCW", "isolation_valve"],
        4: ["PCW", "conduit"],
        5: ["PCW", "terminal_unit"],
      },
      [[1, 2], [2, 3], [3, 4], [4, 5]],
    );
    const schematic = buildSchematic(1, graph, assets)!;
    expect(schematic.nodes.map((n) => n.elementId)).toEqual([1, 3, 5]);
    expect(schematic.edges).toEqual([[1, 3], [3, 5]]);
  });

  it("does not jump past equipment to the machine behind it", () => {
    // 1 - valve 3 - unit 5. The chiller connects to the valve, not to the unit:
    // a line straight from 1 to 5 would imply an isolation that is not there.
    const { graph, assets } = build(
      {
        1: ["PCW", "heat_source", true],
        3: ["PCW", "isolation_valve"],
        5: ["PCW", "terminal_unit"],
      },
      [[1, 3], [3, 5]],
    );
    const schematic = buildSchematic(1, graph, assets)!;
    expect(schematic.edges).toEqual([[1, 3], [3, 5]]);
  });

  it("draws a shared header as a header, not as a clique", () => {
    // One chiller and three units on a common run. Joining them pairwise would
    // imply three-to-three connections that do not exist; with twenty units it
    // would be 190 lines. The run itself is the object, so it gets a node.
    const { graph, assets } = build(
      {
        1: ["PCW", "heat_source", true],
        2: ["PCW", "conduit"],
        3: ["PCW", "terminal_unit"],
        4: ["PCW", "terminal_unit"],
        5: ["PCW", "terminal_unit"],
      },
      [[1, 2], [2, 3], [2, 4], [2, 5]],
    );
    const schematic = buildSchematic(1, graph, assets)!;

    const junctions = schematic.nodes.filter((n) => n.role === "junction");
    expect(junctions).toHaveLength(1);
    const header = junctions[0].elementId;

    // Every machine hangs off the header, and nothing hangs off another machine.
    expect(schematic.edges.length).toBe(4);
    for (const [a, b] of schematic.edges) {
      expect(a === header || b === header).toBe(true);
    }
    expect(junctions[0].rank).toBe(1);
  });

  it("does not invent a header for a plain run between two machines", () => {
    const { graph, assets } = build(
      {
        1: ["PCW", "heat_source", true],
        2: ["PCW", "conduit"],
        3: ["PCW", "conduit"],
        5: ["PCW", "terminal_unit"],
      },
      [[1, 2], [2, 3], [3, 5]],
    );
    const schematic = buildSchematic(1, graph, assets)!;
    expect(schematic.nodes.some((n) => n.role === "junction")).toBe(false);
    expect(schematic.edges).toEqual([[1, 5]]);
  });

  it("ignores a dead leg that connects nothing to anything", () => {
    const { graph, assets } = build(
      {
        1: ["PCW", "heat_source", true],
        2: ["PCW", "terminal_unit"],
        7: ["PCW", "conduit"],
      },
      [[1, 2], [2, 7]],
    );
    const schematic = buildSchematic(1, graph, assets)!;
    expect(schematic.nodes.some((n) => n.role === "junction")).toBe(false);
    expect(schematic.edges).toEqual([[1, 2]]);
  });

  it("records each connection once however many ways round it is walked", () => {
    const { graph, assets } = build(
      { 1: ["PCW", "heat_source", true], 2: ["PCW", "conduit"], 3: ["PCW", "terminal_unit"] },
      [[1, 2], [2, 3], [1, 3]],
    );
    expect(buildSchematic(1, graph, assets)!.edges).toEqual([[1, 3]]);
  });
});

describe("scope", () => {
  it("stays inside the starting asset's system", () => {
    // The VRF condensate join again: cooling water touches drainage, but a
    // chilled-water schematic does not include the building's drains.
    const { graph, assets } = build(
      {
        1: ["PCW", "heat_source", true],
        2: ["PCW", "conduit"],
        3: ["PCW", "terminal_unit"],
        4: ["WWT", "drain_pit"],
      },
      [[1, 2], [2, 3], [3, 4]],
    );
    const schematic = buildSchematic(1, graph, assets)!;
    expect(schematic.nodes.map((n) => n.elementId)).not.toContain(4);
  });

  it("draws only the circuit the asset is on", () => {
    // Two independent VRF circuits in one system.
    const { graph, assets } = build(
      {
        1: ["PCW", "heat_source", true], 2: ["PCW", "terminal_unit"],
        8: ["PCW", "heat_source", true], 9: ["PCW", "terminal_unit"],
      },
      [[1, 2], [8, 9]],
    );
    const schematic = buildSchematic(1, graph, assets)!;
    expect(schematic.nodes.map((n) => n.elementId)).toEqual([1, 2]);
  });

  it("has no schematic for a fitting with no equipment near it", () => {
    const { graph, assets } = build(
      { 1: ["PCW", "conduit"], 2: ["PCW", "conduit"] },
      [[1, 2]],
    );
    expect(buildSchematic(1, graph, assets)).toBeNull();
  });

  it("has no schematic for an unknown element", () => {
    const { graph, assets } = build({ 1: ["PCW", "conduit"] }, []);
    expect(buildSchematic(999, graph, assets)).toBeNull();
  });

  it("caps a circuit that is too big to read, and says so", () => {
    const spec: Record<number, [string, string, boolean?]> = {
      1: ["PCW", "heat_source", true],
    };
    const edges: [number, number][] = [];
    for (let i = 2; i < MAX_NODES + 20; i++) {
      spec[i] = ["PCW", "terminal_unit"];
      edges.push([1, i]);
    }
    const schematic = buildSchematic(1, build(spec, edges).graph, build(spec, edges).assets)!;
    expect(schematic.nodes.length).toBe(MAX_NODES);
    expect(schematic.truncated).toBe(true);
    expect(schematic.totalEquipment).toBeGreaterThan(MAX_NODES);
  });
});

describe("ranking", () => {
  it("puts the source at the top and counts hops outward", () => {
    const { graph, assets } = build(
      {
        1: ["PCW", "heat_source", true],
        2: ["PCW", "conduit"],
        3: ["PCW", "isolation_valve"],
        4: ["PCW", "conduit"],
        5: ["PCW", "terminal_unit"],
      },
      [[1, 2], [2, 3], [3, 4], [4, 5]],
    );
    const byId = new Map(
      buildSchematic(1, graph, assets)!.nodes.map((n) => [n.elementId, n.rank]),
    );
    expect(byId.get(1)).toBe(0);
    expect(byId.get(3)).toBe(1);
    expect(byId.get(5)).toBe(2);
  });

  it("leaves everything unranked when no source is designated", () => {
    // Most water systems on this model. Without a source there is no
    // "upstream" to draw, and inventing one would be the diagram asserting a
    // direction of supply nobody established.
    const { graph, assets } = build(
      { 1: ["FP", "isolation_valve"], 2: ["FP", "conduit"], 3: ["FP", "isolation_valve"] },
      [[1, 2], [2, 3]],
    );
    const schematic = buildSchematic(1, graph, assets)!;
    expect(schematic.nodes.every((n) => n.rank === null)).toBe(true);
    expect(schematic.edges).toEqual([[1, 3]]);
  });

  it("ranks from the nearest of several sources", () => {
    const { graph, assets } = build(
      {
        1: ["PCW", "heat_source", true],
        2: ["PCW", "terminal_unit"],
        3: ["PCW", "heat_source", true],
      },
      [[1, 2], [2, 3]],
    );
    const byId = new Map(
      buildSchematic(1, graph, assets)!.nodes.map((n) => [n.elementId, n.rank]),
    );
    expect(byId.get(1)).toBe(0);
    expect(byId.get(3)).toBe(0);
    expect(byId.get(2)).toBe(1);
  });
});
