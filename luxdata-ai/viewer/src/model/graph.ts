import type { ViewerAsset } from "./types";

/**
 * Adjacency over Revit elementIds.
 *
 * Mirrors the Python implementation in `importer/src/bimtwin_importer/graph.py`
 * deliberately, so the browser and the batch tool cannot drift apart on what
 * "reachable" means. The rules worth remembering:
 *
 * - The graph is only PARTLY directed. Revit declares connector direction where
 *   the system type implies one, which on this model is 25.9% of edges and very
 *   unevenly spread: recirculated air 100%, exhaust 45.9%, drainage 42.4%, but
 *   cooling water 4.2% and fire protection 0%. A directed walk therefore prunes
 *   where the model knows and falls back to undirected where it does not, and
 *   reports the split so "downstream" never silently means "connected".
 * - Walks are confined to one building system by default. The hydronic loop and
 *   sanitary drainage are physically joined in this model (VRF condensate), and
 *   an unconfined walk from one heat source reaches 1,001 assets across both -
 *   true, but useless to an operator asking what lost cooling. Confined, the
 *   same query returns 83.
 */

/** 0 unknown, 1 = a flows to b, -1 = b flows to a. Matches the bundle encoding. */
export type FlowMarker = 0 | 1 | -1;
export type BundleEdge = [number, number, FlowMarker];
export type FlowDirection = "downstream" | "upstream";

export interface TraceResult {
  nodes: Set<number>;
  /** edges crossed whose direction the model knew */
  directedSteps: number;
  /** edges crossed with no known direction, walked as undirected */
  undirectedSteps: number;
  /** neighbours refused because flow there runs the other way */
  pruned: number;
  /** share of the traversed edges that direction actually governed, 0-1 */
  confidence: number;
}

export class AssetGraph {
  private readonly adjacency = new Map<number, number[]>();
  /** `${from}>${to}` present means flow is permitted from -> to. */
  private readonly flow = new Map<string, true>();
  /** edges the model gave a direction, keyed both ways */
  private readonly directed = new Set<string>();

  constructor(
    edges: BundleEdge[] | [number, number][],
    private readonly assets: Record<string, ViewerAsset>,
  ) {
    for (const edge of edges) {
      const [a, b] = edge;
      const marker = (edge as BundleEdge)[2] ?? 0;
      this.push(a, b);
      this.push(b, a);
      if (marker === 0) continue;
      const [src, dst] = marker === 1 ? [a, b] : [b, a];
      this.flow.set(`${src}>${dst}`, true);
      this.directed.add(`${a}>${b}`);
      this.directed.add(`${b}>${a}`);
    }
  }

  /** True/false when the model knows the direction, null when it does not. */
  flowAllows(from: number, to: number, direction: FlowDirection): boolean | null {
    if (!this.directed.has(`${from}>${to}`)) return null;
    return direction === "downstream"
      ? this.flow.has(`${from}>${to}`)
      : this.flow.has(`${to}>${from}`);
  }

  private push(from: number, to: number): void {
    const existing = this.adjacency.get(from);
    if (existing) {
      if (!existing.includes(to)) existing.push(to);
    } else {
      this.adjacency.set(from, [to]);
    }
  }

  /** Direct neighbours, for callers that walk the graph themselves. */
  neighbours(id: number): readonly number[] {
    return this.adjacency.get(id) ?? [];
  }

  degree(id: number): number {
    return this.adjacency.get(id)?.length ?? 0;
  }

  private systemOf(id: number): string | null {
    return this.assets[String(id)]?.sys ?? null;
  }

  /** Nodes with no system are transparent: a bare pipe carries whatever it is attached to. */
  private crossable(origin: string | null, id: number): boolean {
    if (origin === null) return true;
    const system = this.systemOf(id);
    return system === null || system === origin;
  }

  reachable(start: number, options: { blocked?: Set<number>; confine?: boolean } = {}): Set<number> {
    return this.trace(start, options).nodes;
  }

  /**
   * `reachable`, plus how much of the walk flow direction actually governed.
   *
   * With `direction` set, an edge the model directed may only be crossed the
   * way it flows; an edge with no direction is crossed as undirected. Refusing
   * the undirected ones instead would return almost nothing on cooling water,
   * where this model declares direction on 4.2% of edges - a result that looks
   * precise and is just empty. `confidence` is what lets the UI tell a
   * genuinely constrained answer from a connected-region walk wearing a
   * "downstream" label.
   */
  trace(
    start: number,
    options: { blocked?: Set<number>; confine?: boolean; direction?: FlowDirection } = {},
  ): TraceResult {
    const { blocked, confine = true, direction } = options;
    const origin = confine ? this.systemOf(start) : null;
    const nodes = new Set<number>([start]);
    const queue: number[] = [start];
    // Each edge tallied once. Counting every neighbour examination biases the
    // ratio: an undirected edge is seen from both ends, a directed one is
    // pruned on the way back.
    const counted = new Set<string>();
    let directedSteps = 0;
    let undirectedSteps = 0;
    let pruned = 0;

    while (queue.length > 0) {
      const node = queue.shift()!;
      if (blocked?.has(node) && node !== start) continue;
      for (const neighbour of this.adjacency.get(node) ?? []) {
        if (confine && !this.crossable(origin, neighbour)) continue;
        const key = node < neighbour ? `${node}|${neighbour}` : `${neighbour}|${node}`;
        const allowed = direction ? this.flowAllows(node, neighbour, direction) : null;
        if (allowed === false) {
          if (!counted.has(key)) {
            counted.add(key);
            pruned += 1;
          }
          continue;
        }
        if (!counted.has(key)) {
          counted.add(key);
          if (allowed === true) directedSteps += 1;
          else undirectedSteps += 1;
        }
        if (nodes.has(neighbour)) continue;
        nodes.add(neighbour);
        queue.push(neighbour);
      }
    }

    const total = directedSteps + undirectedSteps;
    return {
      nodes,
      directedSteps,
      undirectedSteps,
      pruned,
      confidence: total > 0 ? directedSteps / total : 0,
    };
  }

  /**
   * What a designated supply source reaches, split by whether anything else
   * also reaches it.
   *
   * Answers "this source tripped, what actually loses supply" on systems where
   * Revit declares no flow direction - which is most of the water side. It is
   * reachability from the source, not a downstream walk: these networks are
   * looped and carry no supply/return labelling, so orienting edges outward
   * from a source would run the return leg backwards.
   *
   * `held` is everything another source also reaches, so it does not starve.
   * Note the limit: reachability is symmetric, so two sources inside one
   * connected sub-network both reach all of it and nothing there is ever
   * exclusive. Exclusivity appears across disjoint sub-networks, which is
   * exactly the shape of the VRF circuits in this model.
   */
  supplyLoss(
    source: number,
    otherSources: number[],
  ): { starved: Set<number>; held: Set<number> } {
    const mine = this.reachable(source, { confine: true });
    mine.delete(source);
    const reachedByOthers = new Set<number>();
    for (const other of otherSources) {
      if (other === source) continue;
      // Only sources that could possibly overlap are worth walking.
      if (this.systemOf(other) !== this.systemOf(source)) continue;
      for (const node of this.reachable(other, { confine: true })) {
        if (mine.has(node)) reachedByOthers.add(node);
      }
    }
    const starved = new Set<number>();
    const held = new Set<number>();
    for (const node of mine) (reachedByOthers.has(node) ? held : starved).add(node);
    return { starved, held };
  }

  /**
   * Devices that must close to isolate `target`.
   *
   * A boundary walk, not a true minimum cut: it returns the nearest enclosing
   * devices. On a radial network - which piping and duct systems are - those
   * *are* the minimum cut, and the measured pump case returns exactly its
   * suction and discharge valves. On a trunk it over-reports, because an
   * undirected graph cannot express "upstream"; one riser valve in this model
   * yields eleven. Erring toward over-isolation is the safe direction for a
   * maintenance tool, but it is a limitation, not a theorem.
   */
  isolatingSet(target: number, candidates: Set<number>, confine = true): Set<number> {
    if (!this.adjacency.has(target)) return new Set();

    const origin = confine ? this.systemOf(target) : null;
    const boundary = new Set<number>();
    const seen = new Set<number>([target]);
    const queue: number[] = [target];

    while (queue.length > 0) {
      const node = queue.shift()!;
      for (const neighbour of this.adjacency.get(node) ?? []) {
        if (seen.has(neighbour)) continue;
        if (confine && !this.crossable(origin, neighbour)) continue;
        seen.add(neighbour);
        if (candidates.has(neighbour)) {
          boundary.add(neighbour);
          continue; // stop here; this device will be closed
        }
        queue.push(neighbour);
      }
    }
    return boundary;
  }

  collateral(target: number, isolation: Set<number>, confine = true): Set<number> {
    const region = this.reachable(target, { blocked: isolation, confine });
    region.delete(target);
    for (const device of isolation) region.delete(device);
    return region;
  }
}
