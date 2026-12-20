"""Work out which rooms a door, a stair or a lift gives passage into.

A model rarely says it. IFC has a relation for it (IfcRelSpaceBoundary) and many exports
leave it out, so the connections are found from geometry and written as inferred:

- A room's footprint is the floor of its volume: the downward-facing triangles of the
  IfcSpace body. A point is in the room when it is inside one of them and within the
  room's height.
- A door is probed on both sides. Its plane is the long horizontal direction of its own
  mesh; points are taken at standing height, a short distance out from each face, further
  out step by step until one lands in a room. The distance is recorded with the relation,
  so a reader can see how far the door had to reach.
- A stair, a ramp or a lift connects the rooms its own footprint lies in, on every storey
  it passes.

This is geometry, not knowledge: a door probed into a room is a door that stands at the
edge of that room. Whether it opens, is locked, or is wide enough is not known here.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy

from . import model

PROBE_DISTANCES_M = (0.15, 0.3, 0.5, 0.8)
PROBE_HEIGHT_M = 1.0
METHOD = (
    "door planes probed into room footprints; vertical connectors by footprint overlap; "
    "open passages where two footprints share an edge that no object stands on"
)

# Two rooms are open to each other where their outlines run along each other this close ...
OPEN_EDGE_GAP_M = 0.05
# ... for at least this long without an object in the way: about a doorway.
OPEN_MIN_WIDTH_M = 0.8
OPEN_SAMPLE_STEP_M = 0.1
# Heights at which the shared edge is checked for an object: a kerb, a body, a head.
OPEN_CHECK_HEIGHTS_M = (0.3, 1.0, 1.7)
# What closes a passage. A covering (a floor finish, a ceiling) and a slab do not.
BLOCKING_CLASSES = ("Wall", "CurtainWall", "Window", "Door", "Plate", "Member", "Railing", "Column", "Other")

# Classes whose own footprint decides which rooms they connect.
VERTICAL_CLASSES = ("IfcStair", "IfcRamp", "IfcTransportElement")


@dataclass
class Footprint:
    """The floor of one room: 2D triangles, its height range, and its outline."""

    space_id: str
    triangles: numpy.ndarray  # (n, 3, 2)
    z_min: float
    z_max: float
    loops: list[list[list[float]]]

    def contains(self, x: float, y: float, z: float, slack: float = 0.1) -> bool:
        if not (self.z_min - slack <= z <= self.z_max + slack):
            return False
        a, b, c = self.triangles[:, 0], self.triangles[:, 1], self.triangles[:, 2]
        point = numpy.array([x, y])
        d1 = _cross(b - a, point - a)
        d2 = _cross(c - b, point - b)
        d3 = _cross(a - c, point - c)
        negative = (d1 < 0) | (d2 < 0) | (d3 < 0)
        positive = (d1 > 0) | (d2 > 0) | (d3 > 0)
        return bool(numpy.any(~(negative & positive)))


def _cross(u: numpy.ndarray, v: numpy.ndarray) -> numpy.ndarray:
    return u[..., 0] * v[..., 1] - u[..., 1] * v[..., 0]


def footprint_of(space_id: str, verts: numpy.ndarray, faces: numpy.ndarray) -> Footprint | None:
    """The room's floor from its body mesh, or None when the body has no downward face."""
    if len(faces) == 0:
        return None
    triangles = verts[faces]  # (n, 3, 3)
    normals = numpy.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    lengths = numpy.linalg.norm(normals, axis=1)
    keep = lengths > 1e-12
    down = numpy.zeros(len(faces), dtype=bool)
    down[keep] = (normals[keep, 2] / lengths[keep]) < -0.5
    if not down.any():
        return None
    floor = triangles[down]
    # A sloped or stepped room has several floor levels; the lowest is where a robot enters.
    z_min = float(verts[:, 2].min())
    z_max = float(verts[:, 2].max())
    flat = floor[:, :, :2]
    return Footprint(space_id, flat, z_min, z_max, _outline(flat))


def _outline(triangles: numpy.ndarray) -> list[list[list[float]]]:
    """The boundary of a set of triangles as closed loops: the edges only one triangle uses."""
    def key(point) -> tuple[float, float]:
        return (round(float(point[0]), 3), round(float(point[1]), 3))

    edges: dict[tuple, int] = {}
    for triangle in triangles:
        points = [key(p) for p in triangle]
        for start, end in ((points[0], points[1]), (points[1], points[2]), (points[2], points[0])):
            if start == end:
                continue
            edge = (start, end) if start <= end else (end, start)
            edges[edge] = edges.get(edge, 0) + 1
    boundary = [edge for edge, count in edges.items() if count == 1]
    neighbours: dict[tuple, list[tuple]] = {}
    for start, end in boundary:
        neighbours.setdefault(start, []).append(end)
        neighbours.setdefault(end, []).append(start)

    loops, used = [], set()
    for first in sorted(neighbours):
        if first in used:
            continue
        loop, previous, current = [first], None, first
        used.add(first)
        while True:
            options = [n for n in neighbours[current] if n != previous and (n not in used or n == first)]
            if not options:
                break
            following = options[0]
            if following == first:
                break
            loop.append(following)
            used.add(following)
            previous, current = current, following
        if len(loop) >= 3:
            loops.append([[x, y] for x, y in _without_collinear(loop)])
    return loops


def _without_collinear(loop: list[tuple]) -> list[tuple]:
    """Drop the points that lie on a straight run: a wall is two corners, not every mesh vertex."""
    result = []
    count = len(loop)
    for index, point in enumerate(loop):
        before, after = loop[index - 1], loop[(index + 1) % count]
        cross = (point[0] - before[0]) * (after[1] - point[1]) - (point[1] - before[1]) * (after[0] - point[0])
        if abs(cross) > 1e-6:
            result.append(point)
    return result if len(result) >= 3 else loop


def door_plane(verts: numpy.ndarray) -> tuple[numpy.ndarray, numpy.ndarray, float]:
    """A door's centre, the horizontal unit normal of its plane, and half its thickness.

    The normal is the horizontal direction in which the mesh is thinnest. Taken from the
    mesh rather than from the placement, because exports disagree about which local axis
    runs along the wall.
    """
    flat = verts[:, :2]
    centre = (flat.min(axis=0) + flat.max(axis=0)) / 2
    covariance = numpy.cov((flat - flat.mean(axis=0)).T)
    values, vectors = numpy.linalg.eigh(covariance)
    normal = vectors[:, int(numpy.argmin(values))]
    normal = normal / numpy.linalg.norm(normal)
    # A fixed sign, so that "side a" and "side b" are the same on every run.
    if normal[0] < -1e-9 or (abs(normal[0]) <= 1e-9 and normal[1] < 0):
        normal = -normal
    offsets = (flat - centre) @ normal
    centre = centre + normal * (offsets.max() + offsets.min()) / 2
    half_thickness = float((offsets.max() - offsets.min()) / 2)
    return centre, normal, half_thickness


def connect_doors(doors: dict[str, numpy.ndarray], footprints: list[Footprint]) -> tuple[list[dict], dict[str, int]]:
    """`connects` relations from each door to the room on either side of it.

    Returns the relations and, per door id, how many rooms it joins (0, 1 or 2).
    """
    relations, joined = [], {}
    for door_id in sorted(doors):
        verts = doors[door_id]
        centre, normal, half_thickness = door_plane(verts)
        z = float(verts[:, 2].min()) + min(PROBE_HEIGHT_M, float(numpy.ptp(verts[:, 2])) / 2 or PROBE_HEIGHT_M)
        found: dict[str, dict] = {}
        for side, sign in (("a", 1.0), ("b", -1.0)):
            for distance in PROBE_DISTANCES_M:
                point = centre + normal * sign * (half_thickness + distance)
                room = next((f for f in footprints if f.contains(point[0], point[1], z)), None)
                if room is not None:
                    found.setdefault(room.space_id, {"side": side, "probe_m": distance})
                    break
        joined[door_id] = len(found)
        for space_id, detail in sorted(found.items()):
            record = model.relation(
                "connects", door_id, space_id, "space_graph: a point beyond the door's face lies in the room's footprint",
                value_source="inferred",
            )
            record["detail"] = detail
            relations.append(record)
    return relations, joined


def connect_vertical(connectors: dict[str, numpy.ndarray], footprints: list[Footprint]) -> list[dict]:
    """`connects` relations from each stair, ramp or lift to the rooms its footprint lies in."""
    relations = []
    for connector_id in sorted(connectors):
        verts = connectors[connector_id]
        low, high = verts.min(axis=0), verts.max(axis=0)
        centre = (low[:2] + high[:2]) / 2
        # The centre and four points a quarter in from the corners: a stair fills its room.
        samples = [centre] + [centre + (corner - centre) * 0.5 for corner in (
            numpy.array([low[0], low[1]]), numpy.array([low[0], high[1]]),
            numpy.array([high[0], low[1]]), numpy.array([high[0], high[1]]),
        )]
        rooms = set()
        for footprint in footprints:
            if footprint.z_max < low[2] - 0.1 or footprint.z_min > high[2] + 0.1:
                continue
            mid_z = min(max(footprint.z_min + 0.5, low[2]), footprint.z_max)
            if any(footprint.contains(p[0], p[1], mid_z, slack=1e9) for p in samples):
                rooms.add(footprint.space_id)
        for space_id in sorted(rooms):
            record = model.relation(
                "connects", connector_id, space_id, "space_graph: the connector's footprint lies in the room's footprint",
                value_source="inferred",
            )
            relations.append(record)
    return relations


def open_passages(footprints: list[Footprint], blockers: list[tuple[list[float], list[float]]]) -> list[dict]:
    """`open_to` relations between rooms whose outlines share an edge with nothing standing on it.

    An open-plan lounge has no door: it is simply not walled off from the corridor. Such a
    pair shows as two outlines running along each other with no gap. The shared stretch is
    sampled, and it counts as a passage when a run of it at least OPEN_MIN_WIDTH_M long is
    clear of every blocking object's box at three heights.
    """
    boxes = numpy.array([[*low, *high] for low, high in blockers], dtype=float) if blockers else numpy.zeros((0, 6))

    def blocked(x: float, y: float, base: float) -> bool:
        if not len(boxes):
            return False
        pad = 0.02
        inside = (boxes[:, 0] - pad <= x) & (x <= boxes[:, 3] + pad) & (boxes[:, 1] - pad <= y) & (y <= boxes[:, 4] + pad)
        if not inside.any():
            return False
        near = boxes[inside]
        return any(bool(((near[:, 2] <= base + h) & (base + h <= near[:, 5])).any()) for h in OPEN_CHECK_HEIGHTS_M)

    def edges(footprint: Footprint):
        for loop in footprint.loops:
            for index, start in enumerate(loop):
                yield numpy.array(start), numpy.array(loop[(index + 1) % len(loop)])

    relations = []
    ordered = sorted(footprints, key=lambda f: f.space_id)
    for index, first in enumerate(ordered):
        for second in ordered[index + 1:]:
            # Different storeys never share a floor edge.
            if abs(first.z_min - second.z_min) > 0.5:
                continue
            best = 0.0
            for a0, a1 in edges(first):
                direction = a1 - a0
                length = float(numpy.linalg.norm(direction))
                if length < OPEN_MIN_WIDTH_M:
                    continue
                unit = direction / length
                normal = numpy.array([-unit[1], unit[0]])
                for b0, b1 in edges(second):
                    # Parallel and on the same line, within the gap?
                    if abs(float(_cross(unit, (b1 - b0) / max(float(numpy.linalg.norm(b1 - b0)), 1e-9)))) > 0.02:
                        continue
                    if abs(float((b0 - a0) @ normal)) > OPEN_EDGE_GAP_M or abs(float((b1 - a0) @ normal)) > OPEN_EDGE_GAP_M:
                        continue
                    t0, t1 = sorted((float((b0 - a0) @ unit), float((b1 - a0) @ unit)))
                    low, high = max(0.0, t0), min(length, t1)
                    if high - low < OPEN_MIN_WIDTH_M:
                        continue
                    run = 0.0
                    for t in numpy.arange(low + OPEN_SAMPLE_STEP_M / 2, high, OPEN_SAMPLE_STEP_M):
                        point = a0 + unit * t
                        if blocked(float(point[0]), float(point[1]), first.z_min):
                            run = 0.0
                        else:
                            run += OPEN_SAMPLE_STEP_M
                            best = max(best, run)
            if best >= OPEN_MIN_WIDTH_M:
                record = model.relation(
                    "open_to", first.space_id, second.space_id,
                    "space_graph: the two outlines share an edge and no object stands on it", value_source="inferred",
                )
                record["detail"] = {"clear_width_m": round(best, 2)}
                relations.append(record)
    return relations


# ---- reading the graph back from a dataset ------------------------------------------------

def graph_of(dataset: dict) -> dict[str, dict[str, list[str]]]:
    """Rooms joined by connectors: {room: {neighbour room: [connector ids]}}."""
    by_connector: dict[str, list[str]] = {}
    for record in dataset["relations"]:
        if record["type"] == "connects":
            by_connector.setdefault(record["source"], []).append(record["target"])
    graph: dict[str, dict[str, list[str]]] = {
        space["space_id"]: {} for space in dataset["spaces"] if space["kind"] == "room"
    }
    for connector, rooms in by_connector.items():
        for room in rooms:
            for other in rooms:
                if room != other and room in graph and other in graph:
                    graph[room].setdefault(other, []).append(connector)
    # An open passage needs no connector: the two rooms are each other's neighbours.
    for record in dataset["relations"]:
        if record["type"] == "open_to" and record["source"] in graph and record["target"] in graph:
            graph[record["source"]].setdefault(record["target"], [])
            graph[record["target"]].setdefault(record["source"], [])
    for neighbours in graph.values():
        for connectors in neighbours.values():
            connectors.sort()
    return graph


def components(graph: dict[str, dict[str, list[str]]]) -> list[list[str]]:
    """The groups of rooms that can reach each other, largest first."""
    seen, groups = set(), []
    for start in sorted(graph):
        if start in seen:
            continue
        group, queue = [], [start]
        seen.add(start)
        while queue:
            room = queue.pop()
            group.append(room)
            for neighbour in graph[room]:
                if neighbour not in seen:
                    seen.add(neighbour)
                    queue.append(neighbour)
        groups.append(sorted(group))
    return sorted(groups, key=lambda g: (-len(g), g))


def route(dataset: dict, start: str, goal: str) -> list[dict] | None:
    """The shortest way from one room to another, as steps of {room, via}.

    Length is measured between the centres of the connectors passed (and from the centre
    of the first room, to the centre of the last), in metres, straight-line: a way to
    compare routes, not a path a robot can drive.
    """
    import heapq

    graph = graph_of(dataset)
    if start not in graph or goal not in graph:
        return None
    centres = {}
    for record in [*dataset["spaces"], *dataset["entities"]]:
        geometry = record.get("geometry")
        if geometry:
            low, high = geometry["bbox_min_m"], geometry["bbox_max_m"]
            centres[record.get("space_id") or record.get("entity_id")] = [(a + b) / 2 for a, b in zip(low, high)]

    def distance(a: str, b: str) -> float:
        if a in centres and b in centres:
            return math.dist(centres[a], centres[b])
        return 1.0

    best = {start: 0.0}
    came_from: dict[str, tuple[str, str]] = {}
    last_point = {start: start}
    queue = [(0.0, start)]
    while queue:
        cost, room = heapq.heappop(queue)
        if room == goal:
            break
        if cost > best.get(room, math.inf):
            continue
        for neighbour, connectors in graph[room].items():
            # No connector means an open passage: the way goes by the neighbour room itself.
            connector = min(connectors, key=lambda c: distance(last_point[room], c)) if connectors else None
            step = distance(last_point[room], connector or neighbour)
            if cost + step < best.get(neighbour, math.inf):
                best[neighbour] = cost + step
                came_from[neighbour] = (room, connector)
                last_point[neighbour] = connector or neighbour
                heapq.heappush(queue, (cost + step, neighbour))
    if goal not in best:
        return None
    steps, room = [], goal
    while room != start:
        previous, connector = came_from[room]
        steps.append({"room": room, "via": connector})
        room = previous
    steps.append({"room": start, "via": None})
    steps.reverse()
    return steps
