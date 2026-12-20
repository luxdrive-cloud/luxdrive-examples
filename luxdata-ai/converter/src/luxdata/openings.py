"""How a door opens: the hinge of each leaf, from what the model states, checked against its shape.

IFC states a door's operation (hinged on the left or the right) relative to the door's own placement: seen along
the placement's +Y axis, with the leaf swinging towards +Y. Real exports get this wrong - in the public sample
models some doors have their handle on the very side the operation puts the hinges. A door hinged on the wrong side
opens the wrong way in a simulation, so the statement is compared with where the handle is, and a door whose two
disagree gets no joint at all instead of a guess.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy

from . import model

#: Operation -> the side of each leaf's hinges along the door's own X axis.
HINGED = {
    "SINGLE_SWING_LEFT": ("low",),
    "SINGLE_SWING_RIGHT": ("high",),
    "DOUBLE_DOOR_SINGLE_SWING": ("low", "high"),
    "DOUBLE_PANEL_SINGLE_SWING": ("low", "high"),  # the same thing in IFC4X3
}

#: How far a leaf is taken to open. Models do not say.
ASSUMED_OPEN_RAD = round(math.pi / 2, 4)

# A handle is a separate piece of the door's shape that is present at hand height, is narrow, and does not sit on
# the very edge, where hinges are.
HAND_HEIGHT_M = (0.85, 1.25)
HANDLE_MAX_WIDTH = 0.3  # of the door's width
EDGE_M = 0.05
OFF_CENTRE = 0.1  # of the door's width: nearer the middle than this, a handle tells no side

# A leaf is one of the solids the door is made of: a panel without holes, nearly as high as the door. The frame is as
# large but hollow. A glazed leaf drawn as a ring and a pane is not recognised.
LEAF_MIN_HEIGHT = 0.75  # of the door's height
LEAF_MIN_WIDTH = 0.6  # of the door's width, shared between its leaves
LEAF_MAX_THICKNESS_M = 0.12
LEAF_MIN_SOLID = 0.95  # of its outline seen from the front
# What moves with a leaf: the pieces in front of it or behind it, such as its handles.
FITTING_SLACK_M = 0.01
FITTING_MAX_GAP_M = 0.15


@dataclass
class Leaf:
    """One leaf in the door's own axes: its box, and which of the door's faces move with it."""

    low: numpy.ndarray
    high: numpy.ndarray
    faces: numpy.ndarray


def to_local(verts, placement) -> numpy.ndarray:
    """Points of `map` in the axes of a placement."""
    placement = numpy.asarray(placement, dtype=float)
    return (numpy.asarray(verts, dtype=float) - placement[:3, 3]) @ placement[:3, :3]


def leaves_of(local, faces, items, count: int) -> list[Leaf] | None:
    """The door's leaves from low X to high X, or None unless exactly `count` of its solids look like one."""
    faces, items = numpy.asarray(faces, dtype=int), numpy.asarray(items, dtype=int)
    size = local.max(axis=0) - local.min(axis=0)
    solids, panels = {}, []
    for item in numpy.unique(items):
        corners = local[faces[items == item]]
        low, high = corners.reshape(-1, 3).min(axis=0), corners.reshape(-1, 3).max(axis=0)
        solids[item] = (low, high)
        extent = high - low
        outline = extent[0] * extent[2]
        normals = numpy.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        # The front and the back of a panel without holes each cover its whole outline. (A cross product is twice
        # a triangle's area, and there are two sides: hence the 4.)
        if (
            outline > 0
            and extent[2] >= LEAF_MIN_HEIGHT * size[2]
            and extent[0] >= LEAF_MIN_WIDTH * size[0] / count
            and extent[1] <= LEAF_MAX_THICKNESS_M
            and abs(numpy.abs(normals[:, 1]).sum() / 4 / outline - 1) <= 1 - LEAF_MIN_SOLID
        ):
            panels.append(item)
    if len(panels) != count:
        return None
    panels.sort(key=lambda item: solids[item][0][0])
    result = []
    for panel in panels:
        low, high = solids[panel]
        mask = items == panel
        for item, (other_low, other_high) in solids.items():
            in_front = all(
                other_low[k] >= low[k] - FITTING_SLACK_M and other_high[k] <= high[k] + FITTING_SLACK_M for k in (0, 2)
            )
            gap = max(other_low[1] - high[1], low[1] - other_high[1])
            if item not in panels and in_front and gap <= FITTING_MAX_GAP_M:
                mask = mask | (items == item)
        result.append(Leaf(low, high, mask))
    return result


def opening_of(operation: str | None, basis: str, verts, faces, placement, items=None) -> dict:
    """The `opening` of a door.

    `verts` are in `map`; `placement` is the door's 4x4 matrix, in metres. `items` says which of the door's solids
    each face belongs to, and lets the hinge be put at the edge of the leaf instead of the edge of the whole door.
    """
    record: dict = {"operation": model.sourced(operation, "design", basis), "handle_check": "not_checked", "joints": []}
    sides = HINGED.get(operation or "")
    if sides is None:
        return record
    placement = numpy.asarray(placement, dtype=float)
    local = to_local(verts, placement)
    low, high = local.min(axis=0), local.max(axis=0)
    pieces = _pieces(local, numpy.asarray(faces, dtype=int))
    if len(sides) == 1:
        handle = _handle_side(pieces, low, high)
        record["handle_check"] = "no_handle_found" if handle is None else "disagrees" if handle == sides[0] else "agrees"
        if record["handle_check"] == "disagrees":
            return record

    # A leaf is hinged at the face it swings towards, its +Y face. Where no leaf can be told apart the whole door
    # stands in for it, with the face of its largest piece, so a handle standing off the door does not move the hinge.
    leaves = None if items is None else leaves_of(local, faces, items, len(sides))
    body = max(pieces, key=lambda piece: float(numpy.prod(piece[1] - piece[0] + 1e-3)))
    for index, side in enumerate(sides):
        near, far, face = (leaves[index].low, leaves[index].high, leaves[index].high[1]) if leaves else (low, high, body[1][1])
        pivot = numpy.array([near[0] if side == "low" else far[0], face, near[2]])
        # A leaf reaching along +X opens towards +Y by turning about +Z; one reaching along -X, about -Z. With the
        # axis chosen so, opening is always a positive angle.
        axis = placement[:3, 2] * (1.0 if side == "low" else -1.0)
        record["joints"].append(
            {
                "type": "revolute",
                "axis": model.sourced([model.round_m(v) for v in axis], "design", f"{basis}, ObjectPlacement"),
                "pivot_m": model.sourced(
                    [model.round_m(v) for v in placement[:3, :3] @ pivot + placement[:3, 3]],
                    "inferred", f"edge of the {'leaf' if leaves else 'whole door'} on the hinge side",
                ),
                "lower_rad": model.sourced(0.0, "assumed", "closed"),
                "upper_rad": model.sourced(ASSUMED_OPEN_RAD, "assumed", "a quarter turn"),
            }
        )
    return record


def _handle_side(pieces, low, high) -> str | None:
    width = high[0] - low[0]
    if width <= 0:
        return None
    bottom, centre = low[2], (low[0] + high[0]) / 2
    sides = set()
    for piece_low, piece_high in pieces:
        middle = (piece_low[0] + piece_high[0]) / 2
        if (
            piece_high[0] - piece_low[0] > HANDLE_MAX_WIDTH * width
            or piece_low[2] > bottom + HAND_HEIGHT_M[1]
            or piece_high[2] < bottom + HAND_HEIGHT_M[0]
            or min(middle - low[0], high[0] - middle) < EDGE_M
            or abs(middle - centre) < OFF_CENTRE * width
        ):
            continue
        sides.add("low" if middle < centre else "high")
    return sides.pop() if len(sides) == 1 else None


def _pieces(verts, faces) -> list[tuple]:
    """The boxes of the shape's connected pieces."""
    _, index = numpy.unique(numpy.round(verts, 5), axis=0, return_inverse=True)
    index = index.ravel()
    parent = list(range(int(index.max()) + 1))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b, c in index[faces]:
        parent[find(a)] = find(b)
        parent[find(b)] = find(c)
    groups: dict[int, list[int]] = {}
    for vertex, welded in enumerate(index):
        groups.setdefault(find(welded), []).append(vertex)
    return [(verts[group].min(axis=0), verts[group].max(axis=0)) for group in groups.values()]
