/**
 * Browser-side graph traversal.
 *
 * Deliberately mirrors `importer/tests/test_graph.py` and
 * `test_flow_direction.py`: the viewer and the batch tool answer the same
 * questions and must not drift on what "reachable", "downstream" or "isolate"
 * mean. If a case here disagrees with its Python twin, one of them is wrong.
 */

import { describe, expect, it } from "vitest";
import { AssetGraph, type BundleEdge } from "./graph";
import type { ViewerAsset } from "./types";

function asset(sys: string | null, extra: Partial<ViewerAsset> = {}): ViewerAsset {
  return {
    uid: "u",
    tag: null,
    sys,
    sysLabel: null,
    role: null,
    roleLabel: null,
    level: null,
    cat: null,
    family: null,
    type: null,
    sysName: null,
    iso: false,
    curve: false,
    deg: null,
    comp: null,
    geo: true,
    sets: [],
    bbox: null,
    ...extra,
  } as ViewerAsset;
}

/** `assets` maps elementId -> system code; everything else is irrelevant here. */
function graph(edges: BundleEdge[], systems: Record<number, string | null> = {}) {
  const assets: Record<string, ViewerAsset> = {};
  for (const [id, sys] of Object.entries(systems)) assets[id] = asset(sys);
  return new AssetGraph(edges, assets);
}

const UNDIRECTED = 0 as const;
const A_TO_B = 1 as const;
const B_TO_A = -1 as const;

describe("reachability", () => {
  it("walks the connected region", () => {
    const g = graph([[1, 2, UNDIRECTED], [2, 3, UNDIRECTED]]);
    expect([...g.reachable(1, { confine: false })].sort()).toEqual([1, 2, 3]);
  });

  it("stops at a blocked device but still reports it", () => {
    // A closed valve stops the walk and is itself part of the answer: the
    // operator needs to see which device did the stopping.
    const g = graph([[1, 2, UNDIRECTED], [2, 3, UNDIRECTED]]);
    const seen = g.reachable(1, { blocked: new Set([2]), confine: false });
    expect([...seen].sort()).toEqual([1, 2]);
  });

  it("confines the walk to one building system by default", () => {
    // The VRF condensate join: cooling water and drainage are physically
    // connected, but a chiller does not supply the building's drains. On the
    // real model an unconfined walk reaches 1,001 assets; confined, 83.
    const g = graph(
      [[1, 2, UNDIRECTED], [2, 3, UNDIRECTED]],
      { 1: "PCW", 2: "PCW", 3: "WWT" },
    );
    expect([...g.reachable(1)].sort()).toEqual([1, 2]);
  });

  it("treats an unsystemed node as transparent", () => {
    // A bare pipe carries whatever it is attached to, so it must not cut a
    // system in half.
    const g = graph(
      [[1, 2, UNDIRECTED], [2, 3, UNDIRECTED]],
      { 1: "PCW", 2: null, 3: "PCW" },
    );
    expect([...g.reachable(1)].sort()).toEqual([1, 2, 3]);
  });
});

describe("flow direction", () => {
  it("does not infer direction from endpoint order", () => {
    // The bundle sorts the pair as a stable key; the marker carries direction.
    const g = graph([[1, 2, B_TO_A]]);
    expect(g.flowAllows(2, 1, "downstream")).toBe(true);
    expect(g.flowAllows(1, 2, "downstream")).toBe(false);
    expect(g.flowAllows(1, 2, "upstream")).toBe(true);
  });

  it("reports unknown, not false, for an undirected edge", () => {
    const g = graph([[1, 2, UNDIRECTED]]);
    expect(g.flowAllows(1, 2, "downstream")).toBeNull();
  });

  it("refuses to walk against known flow", () => {
    //  1 -> 2 -> 3   and   4 -> 2
    const g = graph([[1, 2, A_TO_B], [2, 3, A_TO_B], [2, 4, B_TO_A]]);
    expect([...g.trace(2, { confine: false, direction: "downstream" }).nodes].sort())
      .toEqual([2, 3]);
    expect([...g.trace(2, { confine: false, direction: "upstream" }).nodes].sort())
      .toEqual([1, 2, 4]);
  });

  it("still crosses undirected edges during a directed walk", () => {
    // Refusing them would return almost nothing on cooling water, where this
    // model declares direction on 4.2% of edges - precise-looking and empty.
    const g = graph([[1, 2, A_TO_B], [2, 3, UNDIRECTED]]);
    const t = g.trace(1, { confine: false, direction: "downstream" });
    expect([...t.nodes].sort()).toEqual([1, 2, 3]);
  });

  it("reports how much of the walk direction governed", () => {
    const g = graph([[1, 2, A_TO_B], [2, 3, UNDIRECTED]]);
    const t = g.trace(1, { confine: false, direction: "downstream" });
    expect(t.directedSteps).toBe(1);
    expect(t.undirectedSteps).toBe(1);
    expect(t.confidence).toBe(0.5);
  });

  it("reports zero confidence when nothing was directed", () => {
    // The cooling-water case: "downstream" returns the connected region, and
    // confidence says so instead of implying otherwise.
    const g = graph([[1, 2, UNDIRECTED], [2, 3, UNDIRECTED]]);
    const t = g.trace(1, { confine: false, direction: "downstream" });
    expect(t.nodes.size).toBe(3);
    expect(t.confidence).toBe(0);
  });

  it("tallies each edge once, not once per direction", () => {
    // Counting examinations biased confidence down: an undirected edge is seen
    // from both ends, a directed one is pruned on the way back.
    const g = graph([[1, 2, A_TO_B], [2, 3, UNDIRECTED]]);
    const t = g.trace(1, { confine: false, direction: "downstream" });
    expect(t.directedSteps + t.undirectedSteps).toBe(2);
  });

  it("leaves the undirected walk unchanged", () => {
    const g = graph([[1, 2, A_TO_B], [2, 3, A_TO_B]]);
    expect([...g.reachable(2, { confine: false })].sort()).toEqual([1, 2, 3]);
  });
});

describe("isolation", () => {
  it("returns the devices enclosing the target", () => {
    //  v1 - target - v2 , both valves
    const g = graph([[1, 2, UNDIRECTED], [2, 3, UNDIRECTED]]);
    const devices = g.isolatingSet(2, new Set([1, 3]), false);
    expect([...devices].sort()).toEqual([1, 3]);
  });

  it("stops at the first device and does not walk past it", () => {
    const g = graph([
      [1, 2, UNDIRECTED], [2, 3, UNDIRECTED], [3, 4, UNDIRECTED],
    ]);
    // 3 is a valve; 4 sits behind it and must not be dragged in.
    expect([...g.isolatingSet(1, new Set([3]), false)]).toEqual([3]);
  });

  it("returns nothing for an unknown target", () => {
    const g = graph([[1, 2, UNDIRECTED]]);
    expect(g.isolatingSet(99, new Set([1]), false).size).toBe(0);
  });

  it("lists collateral loss excluding the target and the devices", () => {
    const g = graph([[1, 2, UNDIRECTED], [2, 3, UNDIRECTED], [3, 4, UNDIRECTED]]);
    const collateral = g.collateral(1, new Set([3]), false);
    expect([...collateral].sort()).toEqual([2]);
  });
});

describe("supply territory", () => {
  it("starves everything a lone source reaches", () => {
    const g = graph([[1, 2, UNDIRECTED], [2, 3, UNDIRECTED]], { 1: "PCW", 2: "PCW", 3: "PCW" });
    const { starved, held } = g.supplyLoss(1, [1]);
    expect([...starved].sort()).toEqual([2, 3]);
    expect(held.size).toBe(0);
  });

  it("holds what a second source also reaches", () => {
    const g = graph(
      [[1, 2, UNDIRECTED], [2, 3, UNDIRECTED], [3, 4, UNDIRECTED]],
      { 1: "PCW", 2: "PCW", 3: "PCW", 4: "PCW" },
    );
    const { starved, held } = g.supplyLoss(1, [1, 4]);
    expect(starved.size).toBe(0);
    expect([...held].sort()).toEqual([2, 3, 4]);
  });

  it("gives exclusive territory to disjoint sources", () => {
    // Two independent VRF circuits - the real model's shape.
    const g = graph([[1, 2, UNDIRECTED], [3, 4, UNDIRECTED]], {
      1: "PCW", 2: "PCW", 3: "PCW", 4: "PCW",
    });
    const { starved, held } = g.supplyLoss(1, [1, 3]);
    expect([...starved]).toEqual([2]);
    expect(held.size).toBe(0);
  });

  it("ignores a source in another system", () => {
    const g = graph([[1, 2, UNDIRECTED], [2, 3, UNDIRECTED]], {
      1: "PCW", 2: "PCW", 3: "WWT",
    });
    const { starved } = g.supplyLoss(1, [1, 3]);
    expect([...starved]).toEqual([2]);
  });

  it("never counts the source as its own loss", () => {
    const g = graph([[1, 2, UNDIRECTED]], { 1: "PCW", 2: "PCW" });
    const { starved, held } = g.supplyLoss(1, [1]);
    expect(starved.has(1)).toBe(false);
    expect(held.has(1)).toBe(false);
  });
});
