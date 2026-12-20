"""Draw one storey of a dataset as an SVG plan: room outlines, doors, and what each door joins.

A picture to check the space graph against by eye. It is drawn from the dataset alone, so
what it shows is what a reader of the dataset gets.
"""
from __future__ import annotations

from html import escape


def storey_plan(dataset: dict, storey_id: str, scale: float = 14.0) -> str:
    rooms = [s for s in dataset["spaces"] if s["kind"] == "room" and s["parent"] == storey_id and s.get("footprint")]
    room_ids = {room["space_id"] for room in rooms}
    entities = {e["entity_id"]: e for e in dataset["entities"]}
    joins: dict[str, list[str]] = {}
    for relation in dataset["relations"]:
        if relation["type"] == "connects" and relation["target"] in room_ids:
            joins.setdefault(relation["source"], []).append(relation["target"])
    doors = [e for e in dataset["entities"] if e["semantic"]["class"] == "Door" and e["storey"] == storey_id and e.get("geometry")]

    points = [p for room in rooms for loop in room["footprint"]["loops_m"] for p in loop]
    for door in doors:
        points += [door["geometry"]["bbox_min_m"][:2], door["geometry"]["bbox_max_m"][:2]]
    if not points:
        return '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="40"><text x="8" y="24">nothing to draw</text></svg>'
    min_x, max_x = min(p[0] for p in points), max(p[0] for p in points)
    min_y, max_y = min(p[1] for p in points), max(p[1] for p in points)
    margin = 20.0

    def at(x: float, y: float) -> tuple[float, float]:
        # SVG's y grows downwards; the plan's north stays up.
        return (round((x - min_x) * scale + margin, 1), round((max_y - y) * scale + margin, 1))

    def centre(record) -> tuple[float, float]:
        low, high = record["geometry"]["bbox_min_m"], record["geometry"]["bbox_max_m"]
        return at((low[0] + high[0]) / 2, (low[1] + high[1]) / 2)

    width = round((max_x - min_x) * scale + 2 * margin)
    height = round((max_y - min_y) * scale + 2 * margin)
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        'font-family="Arial, sans-serif">',
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
    ]
    room_centres = {}
    for room in rooms:
        path = " ".join(
            "M " + " L ".join(f"{x} {y}" for x, y in (at(*p) for p in loop)) + " Z" for loop in room["footprint"]["loops_m"]
        )
        connected = any(room["space_id"] in targets for targets in joins.values())
        out.append(f'<path d="{path}" fill="{"#eef3fb" if connected else "#fde8e8"}" fill-rule="evenodd" stroke="#33415c" stroke-width="1"/>')
        room_centres[room["space_id"]] = centre(room)
    for index, door in enumerate(sorted(doors, key=lambda e: e["entity_id"]), start=1):
        x, y = centre(door)
        targets = joins.get(door["entity_id"], [])
        colour = {2: "#1a7f37", 1: "#b35900"}.get(len(targets), "#cf222e")
        for target in targets:
            tx, ty = room_centres[target]
            out.append(f'<line x1="{x}" y1="{y}" x2="{tx}" y2="{ty}" stroke="{colour}" stroke-width="0.8" opacity="0.55"/>')
        out.append(f'<circle cx="{x}" cy="{y}" r="4" fill="{colour}"/>')
        out.append(f'<text x="{x + 5}" y="{y - 5}" font-size="9" fill="{colour}">D{index}</text>')
    for room in rooms:
        x, y = room_centres[room["space_id"]]
        out.append(f'<text x="{x}" y="{y}" font-size="10" text-anchor="middle" fill="#111">{escape(room["name"] or "")}</text>')
        if room.get("long_name"):
            out.append(f'<text x="{x}" y="{y + 11}" font-size="8" text-anchor="middle" fill="#555">{escape(room["long_name"])}</text>')
    out.append("</svg>")
    return "\n".join(out)


def door_index(dataset: dict, storey_id: str) -> list[dict]:
    """The doors of a storey in the order the plan numbers them, with the rooms each joins."""
    names = {s["space_id"]: s["name"] for s in dataset["spaces"]}
    joins: dict[str, list[str]] = {}
    for relation in dataset["relations"]:
        if relation["type"] == "connects":
            joins.setdefault(relation["source"], []).append(relation["target"])
    doors = [e for e in dataset["entities"] if e["semantic"]["class"] == "Door" and e["storey"] == storey_id and e.get("geometry")]
    return [
        {"label": f"D{index}", "door": door["entity_id"], "rooms": sorted(names.get(t, t) for t in joins.get(door["entity_id"], []))}
        for index, door in enumerate(sorted(doors, key=lambda e: e["entity_id"]), start=1)
    ]
