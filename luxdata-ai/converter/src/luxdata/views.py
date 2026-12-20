"""Where a camera goes on one storey, and what its pictures mean.

The way leads from room to room along the space graph, through the doors that join them, so the pictures show what
a robot passes. `render_views` then keeps the poses with enough room around them, renders, and checks itself.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import numpy

from . import __version__
from .scene import SceneError, find_blender
from .space_graph import graph_of, route

#: Distance between two possible camera places on the way.
STEP_M = 0.25
#: Grid on which the middle of a room is looked for.
GRID_M = 0.25
DOORWAY_M = 0.6


def way_of(dataset: dict, storey_id: str) -> list[dict]:
    """Camera places along a walk through every room of the storey that a door or an open passage leads to.

    They look where the walk goes; in the middle of each room there are four more, looking around.
    """
    rooms = {s["space_id"]: s for s in dataset["spaces"]
             if s["kind"] == "room" and s["parent"] == storey_id and s.get("footprint")}
    graph = {room: [n for n in neighbours if n in rooms] for room, neighbours in graph_of(dataset).items() if room in rooms}
    centres = {e["entity_id"]: _centre(e["geometry"]) for e in dataset["entities"] if e.get("geometry")}
    middles = {room: middle_of(space["footprint"]["loops_m"]) for room, space in rooms.items()}
    floors = {room: space["footprint"]["z_m"] for room, space in rooms.items()}

    # Corridors are walked many times; the same place with the same direction counts once.
    places: list[dict] = []
    for room in sorted(r for r in rooms if graph.get(r)):
        x, y = middles[room]
        places += [{"x": x, "y": y, "floor": floors[room], "yaw": turn * math.pi / 2, "room": room} for turn in range(4)]
    left = {room for room in rooms if graph.get(room)}
    while left:
        here = min(left)
        left.discard(here)
        while True:
            reachable = []
            for goal in sorted(left):
                steps = route(dataset, here, goal)
                # A way over another storey leaves the scene.
                if steps and all(step["room"] in rooms for step in steps):
                    points = _points(steps, middles, centres)
                    reachable.append((_length(points), goal, steps, points))
            if not reachable:
                break
            _, goal, steps, points = min(reachable, key=lambda r: (r[0], r[1]))
            left -= {step["room"] for step in steps}
            places += _walk(points, rooms, floors, centres)
            here = goal
    seen: dict[tuple, dict] = {}
    for place in places:
        seen.setdefault((round(place["x"] / STEP_M), round(place["y"] / STEP_M), round(place["yaw"] / (math.pi / 4)) % 8), place)
    return list(seen.values())


def _points(steps: list[dict], middles: dict, centres: dict) -> list[tuple]:
    """The corners of a way: (x, y, room it is in or None in a doorway)."""
    points = [(*middles[steps[0]["room"]], steps[0]["room"])]
    for step in steps[1:]:
        if step["via"] in centres:
            points.append((*centres[step["via"]][:2], None))
        points.append((*middles[step["room"]], step["room"]))
    return points


def _length(points: list[tuple]) -> float:
    return sum(math.dist(a[:2], b[:2]) for a, b in zip(points, points[1:]))


def _walk(points: list[tuple], rooms: dict, floors: dict, centres: dict) -> list[dict]:
    places = []
    for a, b in zip(points, points[1:]):
        length = math.dist(a[:2], b[:2])
        if length < 1e-6:
            continue
        room = a[2] or b[2]
        yaw = math.atan2(b[1] - a[1], b[0] - a[0])
        for n in range(max(1, math.ceil(length / STEP_M))):
            along = min(n * STEP_M / length, 1.0)
            x, y = a[0] + (b[0] - a[0]) * along, a[1] + (b[1] - a[1]) * along
            inside = next((r for r in (a[2], b[2]) if r and contains(rooms[r]["footprint"]["loops_m"], x, y)), None)
            doorway = any(p[2] is None and math.dist(p[:2], (x, y)) <= DOORWAY_M for p in (a, b))
            if inside is None and not doorway:
                continue  # the straight line to the door cuts a corner of the room
            places.append({"x": x, "y": y, "floor": floors[inside or room], "yaw": yaw, "room": inside or room})
    return places


def contains(loops: list, x: float, y: float) -> bool:
    inside = False
    for loop in loops:
        for (ax, ay), (bx, by) in zip(loop, loop[1:] + loop[:1]):
            if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                inside = not inside
    return inside


def middle_of(loops: list) -> tuple[float, float]:
    """The place in a room farthest from its edges, on a grid: a centre of gravity can lie outside an L-shaped room."""
    corners = numpy.array([p for loop in loops for p in loop], dtype=float)
    ends = numpy.array([q for loop in loops for q in loop[1:] + loop[:1]], dtype=float)
    low, high = corners.min(axis=0), corners.max(axis=0)
    best, place = -1.0, tuple((low + high) / 2)
    counts = numpy.maximum(2, numpy.ceil((high - low) / GRID_M).astype(int) + 1)
    for x in numpy.linspace(low[0], high[0], counts[0]):
        for y in numpy.linspace(low[1], high[1], counts[1]):
            along = ends - corners
            share = ((numpy.array([x, y]) - corners) * along).sum(axis=1) / numpy.maximum((along ** 2).sum(axis=1), 1e-12)
            nearest = corners + along * numpy.clip(share, 0, 1)[:, None]
            away = float(numpy.hypot(*(nearest - [x, y]).T).min())
            if away > best + 1e-9 and contains(loops, x, y):
                best, place = away, (float(x), float(y))
    return place


def _centre(geometry: dict) -> list[float]:
    return [(a + b) / 2 for a, b in zip(geometry["bbox_min_m"], geometry["bbox_max_m"])]


def lights_of(dataset: dict, storey_id: str) -> list[dict]:
    """One lamp under the middle of each room's ceiling. Models say little about lighting, so this is made up."""
    lamps = []
    for space in dataset["spaces"]:
        if space["kind"] == "room" and space["parent"] == storey_id and space.get("footprint"):
            x, y = middle_of(space["footprint"]["loops_m"])
            low, high = space["geometry"]["bbox_min_m"], space["geometry"]["bbox_max_m"]
            lamps.append({"x": x, "y": y, "floor": low[2], "ceiling": high[2],
                          "area": (high[0] - low[0]) * (high[1] - low[1])})
    return lamps


def render(scene: Path, job: dict, output: Path, blender: str | None = None, timeout: float | None = None) -> dict:
    """Run the renderer in Blender; it writes the pictures and hands back what it saw in each."""
    output.mkdir(parents=True, exist_ok=True)
    asked, answered = output / "_job.json", output / "_views.json"
    asked.write_text(json.dumps(job), encoding="utf-8")
    try:
        run = subprocess.run(
            [find_blender(blender), "--background", "--factory-startup", "--python-exit-code", "1", "--python",
             str(Path(__file__).with_name("render_views.py")), "--", str(scene), str(asked), str(output), str(answered)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
        )
        if run.returncode != 0 or not answered.is_file():
            print(run.stdout[-3000:], run.stderr[-2000:], file=sys.stderr)
            raise SceneError("Blender could not render the views; its output is above")
        return json.loads(answered.read_text(encoding="utf-8"))
    finally:
        asked.unlink(missing_ok=True)
        answered.unlink(missing_ok=True)


def openlabel(dataset: dict, storey: dict, seen: dict) -> dict:
    """The labels as an ASAM OpenLABEL 1.0.0 document. An object's key is its number in the index images."""
    entities = {e["entity_id"]: e for e in dataset["entities"]}
    camera, frames = seen["camera"], {}
    for number, view in enumerate(seen["views"]):
        frames[str(number)] = {
            "frame_properties": {
                "timestamp": number,
                "streams": {"camera": {"uri": view["files"]["rgb"], "description": "8-bit colour"}},
                "transforms": {"camera_to_map": {"src": "camera", "dst": "map", "transform_src_to_dst": {
                    "matrix4x4": [v for row in view["camera_to_map"] for v in row]}}},
                "depth_uri": view["files"]["depth"], "index_uri": view["files"]["index"],
                **({"lidar_uri": view["files"]["lidar"]} if "lidar" in view["files"] else {}),
                "room": view["room"],
            },
            "objects": {
                str(o["index"]): {"object_data": {
                    "bbox": [{"name": "visible_box", "val": o["box"], "coordinate_system": "camera",
                              "attributes": {"num": [{"name": "visible_pixels", "val": o["pixels"]},
                                                     {"name": "visible_share", "val": o["share"]}]}}]}}
                for o in view["objects"]
            },
        }
    in_view = {str(o["index"]) for view in seen["views"] for o in view["objects"]}
    return {"openlabel": {
        "metadata": {"schema_version": "1.0.0", "name": f"{dataset['manifest']['name']}, {storey['name']}",
                     "annotator": f"luxdata {__version__}, computed from the model",
                     "comment": "Pixel (0, 0) is the centre of the top left pixel. visible_share is the visible part of the "
                                "pixels the object would cover in this image with nothing before it."},
        "coordinate_systems": {
            "map": {"type": "scene_cs", "parent": "", "children": ["camera"]},
            "camera": {"type": "sensor_cs", "parent": "map", "children": []},
        },
        "streams": {"camera": {"type": "camera", "description": "X right, Y down, Z forward; an ideal pinhole without noise",
                               "stream_properties": {"intrinsics_pinhole": {
                                   "width_px": camera["width"], "height_px": camera["height"],
                                   "camera_matrix": [camera["fx"], 0.0, camera["cx"], 0.0,
                                                     0.0, camera["fy"], camera["cy"], 0.0, 0.0, 0.0, 1.0, 0.0],
                                   "distortion_coeffs": [0.0, 0.0, 0.0, 0.0, 0.0]}}}},
        "objects": {
            str(o["index"]): {"name": o["entity_id"], "type": entities[o["entity_id"]]["semantic"]["class"] if o["entity_id"] in entities else o["class"],
                              "coordinate_system": "map",
                              "object_data": {"cuboid": [{"name": "box", "val": o["cuboid"], "coordinate_system": "map"}]}}
            for o in seen["objects"] if str(o["index"]) in in_view
        },
        "frames": frames,
    }}
