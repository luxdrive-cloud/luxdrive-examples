"""Read the building-services network back from a dataset: what is joined to what, and
which valves shut a part of it off.

The connections themselves are the model's (`connected_to`, from the ports). What is
worked out here is a question asked of them: starting at an object, spread along the
connections and stop at every valve that can be closed. The valves reached are the ones
to close; everything passed on the way goes out of service with the object.
"""
from __future__ import annotations

# Valve types that do not shut a line: they let flow through one way, relieve or mix it.
NOT_SHUTTING = {
    "CHECK", "SAFETY", "PRESSURERELIEF", "PRESSUREREDUCING", "AIRRELEASE", "ANTIVACUUM",
    "MIXING", "DIVERTING", "CHANGEOVER", "COMMISSIONING", "DOUBLEREGULATING", "REGULATING", "DRAWOFFCOCK",
}


def network(dataset: dict) -> dict[str, set[str]]:
    """Each object's neighbours along `connected_to`, both ways."""
    neighbours: dict[str, set[str]] = {}
    for record in dataset["relations"]:
        if record["type"] == "connected_to":
            neighbours.setdefault(record["source"], set()).add(record["target"])
            neighbours.setdefault(record["target"], set()).add(record["source"])
    return neighbours


def shuts(entity: dict) -> bool | None:
    """Whether a valve can be closed to stop flow: True, False, or None when its type is not stated."""
    if entity["semantic"]["class"] != "Valve":
        return False
    kind = entity["semantic"].get("predefined_type")
    if kind is None:
        return None
    return kind.upper() not in NOT_SHUTTING


def isolate(dataset: dict, entity_id: str) -> dict | None:
    """The valves to close around an object, and what else is shut off with it.

    A valve whose type the model does not state is treated as one that shuts and listed
    with `type_stated: false`: the reader must check it. `open_ends` are places where the
    section runs out of the model with no valve - an unconnected port, or a piece of
    equipment at the end of a line - so the section may not be closed there.
    """
    entities = {e["entity_id"]: e for e in dataset["entities"]}
    neighbours = network(dataset)
    if entity_id not in entities or entity_id not in neighbours:
        return None

    valves: dict[str, dict] = {}
    section, queue = {entity_id}, [entity_id]
    start_shuts = shuts(entities[entity_id])
    while queue:
        current = queue.pop()
        for neighbour in sorted(neighbours.get(current, ())):
            if neighbour in section or neighbour in valves:
                continue
            closes = shuts(entities[neighbour])
            if closes is False:
                section.add(neighbour)
                queue.append(neighbour)
            else:
                valves[neighbour] = {
                    "entity_id": neighbour,
                    "predefined_type": entities[neighbour]["semantic"].get("predefined_type"),
                    "type_stated": closes is True,
                }
    open_ends = sorted(
        e for e in section if (entities[e].get("ports") or {}).get("unconnected", 0) > 0
    )
    return {
        "target": entity_id,
        "target_is_valve": start_shuts is not False,
        "valves": [valves[key] for key in sorted(valves)],
        "section": sorted(section),
        "open_ends": open_ends,
    }
