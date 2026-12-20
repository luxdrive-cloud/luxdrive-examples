"""How a door opens: the hinge of each leaf, from what the model states, checked against its shape.

IFC states a door's operation (hinged on the left or the right) relative to the door's own placement: seen along
the placement's +Y axis, with the leaf swinging towards +Y. Real exports get this wrong - in the public sample
models some doors have their handle on the very side the operation puts the hinges. A door hinged on the wrong side
opens the wrong way in a simulation, so the statement is compared with where the handle is, and a door whose two
disagree gets no joint at all instead of a guess.
"""
from __future__ import annotations

import math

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


def opening_of(operation: str | None, basis: str, verts, faces, placement) -> dict:
    """The `opening` of a door. `verts` are in `map`; `placement` is the door's 4x4 matrix, in metres."""
    record: dict = {"operation": model.sourced(operation, "design", basis), "handle_check": "not_checked", "joints": []}
    sides = HINGED.get(operation or "")
    if sides is None:
        return record
    placement = numpy.asarray(placement, dtype=float)
    local = (numpy.asarray(verts, dtype=float) - placement[:3, 3]) @ placement[:3, :3]
    low, high = local.min(axis=0), local.max(axis=0)
    pieces = _pieces(local, numpy.asarray(faces, dtype=int))
    if len(sides) == 1:
        handle = _handle_side(pieces, low, high)
        record["handle_check"] = "no_handle_found" if handle is None else "disagrees" if handle == sides[0] else "agrees"
        if record["handle_check"] == "disagrees":
            return record

    # The leaf is hinged at the face it swings towards: the +Y face of the largest piece, so a handle standing
    # off the door does not move the hinge.
    body = max(pieces, key=lambda piece: float(numpy.prod(piece[1] - piece[0] + 1e-3)))
    for side in sides:
        pivot = numpy.array([low[0] if side == "low" else high[0], body[1][1], low[2]])
        # A leaf reaching along +X opens towards +Y by turning about +Z; one reaching along -X, about -Z. With the
        # axis chosen so, opening is always a positive angle.
        axis = placement[:3, 2] * (1.0 if side == "low" else -1.0)
        record["joints"].append(
            {
                "type": "revolute",
                "axis": model.sourced([model.round_m(v) for v in axis], "design", f"{basis}, ObjectPlacement"),
                "pivot_m": model.sourced(
                    [model.round_m(v) for v in placement[:3, :3] @ pivot + placement[:3, 3]],
                    "inferred", "edge of the door's shape on the hinge side",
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
