/**
 * A single-line schematic of one utility circuit.
 *
 * PRD §4.1 asks for a 계통 모식도 alongside the 3D view, and the useful thing a
 * schematic does is throw the geometry away. Where a pipe physically runs is
 * the 3D view's job; a schematic answers "what feeds what", which means showing
 * equipment and contracting the pipework between it into a single line.
 *
 * Two deliberate reductions:
 *
 *   1. **Only equipment are nodes.** A run of forty elbows between a chiller
 *      and an indoor unit is one connection, not forty. Conduits, fittings and
 *      plenums are intermediates, not entries.
 *   2. **One circuit at a time.** Drawing all 830 cooling-water assets produces
 *      a hairball nobody reads. The connected sub-network around the selected
 *      asset, confined to its system, is a circuit - on this model that is one
 *      VRF outdoor unit and the indoor units it feeds, which is exactly the
 *      scope an operator thinks in.
 *
 * Pure functions over plain data so the graph work can be tested without a DOM.
 */

import type { AssetGraph } from "./graph";
import type { ViewerAsset } from "./types";

/** Roles that carry flow rather than do anything to it. */
export const TRANSPORT_ROLES = new Set(["conduit", "plenum", "flex_joint"]);

/** Beyond this the diagram stops being readable and starts being decoration. */
export const MAX_NODES = 60;

export interface SchematicNode {
  elementId: number;
  tag: string | null;
  role: string | null;
  roleLabel: string | null;
  isSource: boolean;
  /** Hops from the nearest source, 0 for a source. null when no source reaches it. */
  rank: number | null;
}

export interface Schematic {
  system: string | null;
  systemLabel: string | null;
  nodes: SchematicNode[];
  /** elementId pairs, after contracting the pipework between equipment. */
  edges: [number, number][];
  /** Equipment found in the circuit, before the MAX_NODES cap. */
  totalEquipment: number;
  /** Assets of any kind in the circuit, including the contracted pipework. */
  circuitSize: number;
  truncated: boolean;
}

function isEquipment(asset: ViewerAsset | undefined): boolean {
  if (!asset) return false;
  if (!asset.role) return false;
  return !TRANSPORT_ROLES.has(asset.role);
}

/**
 * Build the schematic for the circuit containing `start`.
 *
 * `graph` supplies the connectivity and the system confinement; `assets` the
 * roles. Returns null when the starting asset has no circuit worth drawing.
 */
export function buildSchematic(
  start: number,
  graph: AssetGraph,
  assets: Record<string, ViewerAsset>,
): Schematic | null {
  const origin = assets[String(start)];
  if (!origin) return null;

  // The circuit: everything electrically/hydraulically continuous with the
  // starting asset, inside its own system.
  const circuit = graph.reachable(start, { confine: true });
  const equipment = [...circuit].filter((id) => isEquipment(assets[String(id)]));

  // A lone fitting with no equipment anywhere near it has no schematic.
  if (equipment.length === 0) return null;

  const equipmentSet = new Set(equipment);
  const { edges, junctions } = contract(equipmentSet, circuit, graph);
  const ranks = rankFromSources([...equipment, ...junctions], edges, assets);

  const ordered = [...equipment, ...junctions].sort((a, b) => {
    const ra = ranks.get(a);
    const rb = ranks.get(b);
    if (ra !== rb) return (ra ?? 999) - (rb ?? 999);
    return a - b;
  });
  const kept = ordered.slice(0, MAX_NODES);
  const keptSet = new Set(kept);

  return {
    system: origin.sys,
    systemLabel: origin.sysLabel,
    nodes: kept.map((id) => {
      if (id < 0) {
        return {
          elementId: id,
          tag: null,
          role: "junction",
          roleLabel: "헤더 / 분기",
          isSource: false,
          rank: ranks.get(id) ?? null,
        };
      }
      const asset = assets[String(id)];
      return {
        elementId: id,
        tag: asset?.tag ?? null,
        role: asset?.role ?? null,
        roleLabel: asset?.roleLabel ?? null,
        isSource: Boolean(asset?.src),
        rank: ranks.get(id) ?? null,
      };
    }),
    edges: edges.filter(([a, b]) => keptSet.has(a) && keptSet.has(b)),
    totalEquipment: equipment.length,
    circuitSize: circuit.size,
    truncated: equipment.length > MAX_NODES,
  };
}

/**
 * Contract each run of pipework, drawing headers as headers.
 *
 * Every maximal connected region of transport-only assets becomes one thing on
 * the diagram, and what it becomes depends on how much equipment it touches:
 *
 *   2 pieces  -> a direct line. Forty elbows between a chiller and an indoor
 *                unit are one connection.
 *   3 or more -> a JUNCTION node, with a line to each. This is the part worth
 *                getting right: joining them pairwise instead would draw a
 *                clique, so a header serving twenty units would carry 190
 *                lines implying 190 separate connections that do not exist.
 *                A shared header is one object, and a schematic draws it.
 *   0 or 1    -> nothing. A dead leg connects nothing to anything.
 *
 * Junctions get negative ids so they cannot collide with Revit elementIds.
 */
function contract(
  equipment: Set<number>,
  circuit: Set<number>,
  graph: AssetGraph,
): { edges: [number, number][]; junctions: number[] } {
  const seen = new Set<string>();
  const edges: [number, number][] = [];
  const junctions: number[] = [];
  const visited = new Set<number>();
  let nextJunction = -1;

  const link = (a: number, b: number) => {
    const key = a < b ? `${a}|${b}` : `${b}|${a}`;
    if (seen.has(key)) return;
    seen.add(key);
    edges.push(a < b ? [a, b] : [b, a]);
  };

  for (const start of circuit) {
    if (equipment.has(start) || visited.has(start)) continue;

    // Flood this transport region and collect the equipment on its edge.
    const region: number[] = [];
    const touching = new Set<number>();
    const queue = [start];
    visited.add(start);
    while (queue.length > 0) {
      const node = queue.shift()!;
      region.push(node);
      for (const neighbour of graph.neighbours(node)) {
        if (!circuit.has(neighbour)) continue;
        if (equipment.has(neighbour)) {
          touching.add(neighbour);
          continue;
        }
        if (visited.has(neighbour)) continue;
        visited.add(neighbour);
        queue.push(neighbour);
      }
    }

    const ends = [...touching];
    if (ends.length === 2) {
      link(ends[0], ends[1]);
    } else if (ends.length > 2) {
      const junction = nextJunction--;
      junctions.push(junction);
      for (const end of ends) link(junction, end);
    }
  }

  // Equipment wired straight to equipment, with no pipework between them.
  for (const from of equipment) {
    for (const neighbour of graph.neighbours(from)) {
      if (circuit.has(neighbour) && equipment.has(neighbour)) link(from, neighbour);
    }
  }

  return { edges, junctions };
}

/**
 * Hops from the nearest supply source, which becomes the diagram's layout.
 *
 * A schematic reads top-to-bottom from the thing that makes the supply. With
 * no designated source - most water systems on this model - everything is
 * unranked and the diagram falls back to a flat row, which is honest: without
 * a source there is no "upstream" to draw.
 */
function rankFromSources(
  equipment: number[],
  edges: [number, number][],
  assets: Record<string, ViewerAsset>,
): Map<number, number> {
  const adjacency = new Map<number, number[]>();
  for (const [a, b] of edges) {
    if (!adjacency.has(a)) adjacency.set(a, []);
    if (!adjacency.has(b)) adjacency.set(b, []);
    adjacency.get(a)!.push(b);
    adjacency.get(b)!.push(a);
  }

  const ranks = new Map<number, number>();
  const queue = equipment.filter((id) => assets[String(id)]?.src);
  for (const id of queue) ranks.set(id, 0);

  let index = 0;
  while (index < queue.length) {
    const node = queue[index++];
    const depth = ranks.get(node)!;
    for (const neighbour of adjacency.get(node) ?? []) {
      if (ranks.has(neighbour)) continue;
      ranks.set(neighbour, depth + 1);
      queue.push(neighbour);
    }
  }
  return ranks;
}
