"""Work out what rests on what, from the objects' boxes.

A model draws a column under a slab; it rarely states that the slab bears on it. This
reads it off the geometry, crudely: B supports A when B reaches up to A's underside (or
passes through it), starts below A, and the two overlap in plan. The boxes are
axis-aligned, so a member that runs diagonally in plan, or an L-shaped slab, can be
credited with a support it only passes near. Every relation is written as inferred, with
the overlap and the gap that produced it, so a reader can set a stricter bar.

It is a first reading for "what is under this", not a structural analysis: nothing here
knows about loads, connections or which elements are structural by design.
"""
from __future__ import annotations

from . import model

CONTACT_TOLERANCE_M = 0.06
MIN_OVERLAP_M2 = 0.01
MIN_OVERLAP_SIDE_M = 0.05
# The support must start at least this far below what it carries: two objects side by side
# at the same level do not carry each other.
MIN_BELOW_M = 0.1
# A beam is usually drawn between the faces of its columns, not over them: its box ends
# where the column's begins. For a beam, touching in plan within this distance counts.
BEAM_END_CONTACT_M = 0.05
METHOD = "bounding boxes: the support reaches the underside of what it carries, starts below it and overlaps it in plan"

# What can be carried, and by which classes. A beam is not said to rest on a slab or on
# another beam: from boxes alone that cannot be told from a beam that merely crosses one.
CARRIED_BY = {
    "Slab": ("Column", "Wall", "Beam", "Footing", "Pile"),
    "Beam": ("Column", "Wall"),
    "Column": ("Slab", "Footing", "Pile", "Column", "Beam", "Wall"),
    "Wall": ("Slab", "Footing", "Pile", "Wall", "Beam"),
    "Footing": ("Pile",),
}


def supports(entities: list[dict]) -> list[dict]:
    """`supported_by` relations among the entities that have a box."""
    # What the model itself says about each object being load-bearing, where it says anything.
    stated = {
        e["entity_id"]: (e.get("properties") or {}).get("load_bearing", {}).get("value")
        for e in entities
    }
    boxed = [
        (e["entity_id"], e["semantic"]["class"], e["geometry"]["bbox_min_m"], e["geometry"]["bbox_max_m"])
        for e in entities
        if e.get("geometry") and (e["semantic"]["class"] in CARRIED_BY or any(e["semantic"]["class"] in v for v in CARRIED_BY.values()))
    ]
    by_class: dict[str, list] = {}
    for item in boxed:
        by_class.setdefault(item[1], []).append(item)

    relations = []
    for carried_id, carried_class, a_min, a_max in sorted(boxed):
        for support_class in CARRIED_BY.get(carried_class, ()):
            for support_id, _, b_min, b_max in by_class.get(support_class, ()):
                if support_id == carried_id:
                    continue
                if b_min[2] >= a_min[2] - MIN_BELOW_M or b_max[2] < a_min[2] - CONTACT_TOLERANCE_M:
                    continue
                side_x = min(a_max[0], b_max[0]) - max(a_min[0], b_min[0])
                side_y = min(a_max[1], b_max[1]) - max(a_min[1], b_min[1])
                framed = False
                if carried_class == "Beam" and min(side_x, side_y) < MIN_OVERLAP_SIDE_M:
                    # Meets the support at its face: touching on one axis, overlapping on the other.
                    framed = min(side_x, side_y) >= -BEAM_END_CONTACT_M and max(side_x, side_y) >= MIN_OVERLAP_SIDE_M
                    if not framed:
                        continue
                elif side_x < MIN_OVERLAP_SIDE_M or side_y < MIN_OVERLAP_SIDE_M or side_x * side_y < MIN_OVERLAP_M2:
                    continue
                record = model.relation(
                    "supported_by", carried_id, support_id,
                    "structure: the support's box reaches the underside of the carried object's box and overlaps it in plan",
                    value_source="inferred",
                )
                record["detail"] = {
                    # 0 for a beam that meets its support at the face.
                    "overlap_m2": 0.0 if framed else round(side_x * side_y, 3),
                    # Negative: the support's top is above the carried object's underside (it runs into or through it).
                    "gap_m": round(a_min[2] - b_max[2], 3),
                }
                # A partition that reaches the slab looks like a support from its box. The model's own
                # word on the support is passed on, so a reader can drop the ones it calls non-bearing.
                if isinstance(stated.get(support_id), bool):
                    record["detail"]["support_stated_load_bearing"] = stated[support_id]
                relations.append(record)
    return relations


def load_path(dataset: dict, entity_id: str) -> list[list[str]]:
    """What the entity rests on, level by level, down to the objects that rest on nothing."""
    below: dict[str, list[str]] = {}
    for record in dataset["relations"]:
        if record["type"] == "supported_by":
            below.setdefault(record["source"], []).append(record["target"])
    levels, seen, current = [], {entity_id}, [entity_id]
    while current:
        following = sorted({t for e in current for t in below.get(e, []) if t not in seen})
        if not following:
            break
        seen.update(following)
        levels.append(following)
        current = following
    return levels
