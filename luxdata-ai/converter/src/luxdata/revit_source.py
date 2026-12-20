"""Read the Revit add-in's exports into records.

Two kinds of file come out of the add-in (revit-bridge/): the extract
(`<model>.extract.json`: elements, systems, connector-to-connector joints) and the room
schedule (`<model>.rooms.json`). Each file is read as a source of its own and
`dataset.merge` joins them, the way it joins several IFC files.

Only what the export states is written. Three things follow from that:

- A door joins rooms only when the export carries Revit's own From Room and To Room. An
  export made before the add-in wrote them has doors and no space graph; nothing is
  guessed from boxes instead.
- A pipe accessory stays a `DistributionElement`. Revit files valves, strainers and
  floor drains under that one category, and which is which is only in the family's name.
- Values are read by the export's fixed keys, never from its `parameters`: those are
  named in the language Revit was running in.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import model
from .model import SourceModel, sha256_of
from .vocabulary import classify_revit

MM_TO_M = 0.001
EXTRACT_SUFFIX, ROOMS_SUFFIX = ".extract.json", ".rooms.json"

# Connections run to these as well; they are the systems, written from the export's own list.
SYSTEM_CATEGORIES = {"OST_PipingSystem", "OST_DuctSystem", "OST_ElectricalCircuit"}


class NotAnExport(ValueError):
    """The file is not something the add-in wrote, or not in units this reader knows."""


def files_of(path: Path) -> list[Path]:
    """The exports a path stands for: the file itself, or those in a published `.twin/<model>/` folder."""
    if not path.is_dir():
        return [path]
    return sorted(path.glob("*" + EXTRACT_SUFFIX)) + sorted(path.glob("*" + ROOMS_SUFFIX))


def read_revit(files: list[tuple[str, Path]], rights: dict | None = None) -> list[SourceModel]:
    """One source per (source id, file). Relations that lead out of the given files are left out, and counted."""
    payloads = [(source_id, path, _load(path)) for source_id, path in files]
    sources = [_read(source_id, path, payload, rights or {}) for source_id, path, payload in payloads]

    known = {r["space_id"] for s in sources for r in s.spaces} | {r["entity_id"] for s in sources for r in s.entities}
    for source in sources:
        kept = [r for r in source.relations if r["source"] in known and r["target"] in known]
        dropped: dict[str, int] = {}
        for record in source.relations:
            if record["source"] not in known or record["target"] not in known:
                dropped[record["type"]] = dropped.get(record["type"], 0) + 1
        source.relations = kept
        for kind, count in sorted(dropped.items()):
            source.notes.append(
                f"{source.manifest['source_id']}: {count} {kind} relations lead to something that is in none of the files"
            )

    # A room schedule and an extract of one document only belong together at one revision.
    revisions: dict[str, tuple[str, tuple]] = {}
    for source_id, _, payload in payloads:
        document = payload["document"]
        project, revision = document.get("projectInfoUniqueId"), (document.get("versionGuid"), document.get("numberOfSaves"))
        first = revisions.setdefault(project, (source_id, revision)) if project and revision[0] else None
        if first and first[1] != revision:
            sources[0].notes.append(
                f"{source_id} and {first[0]} are exports of different revisions of one Revit document; export them together"
            )
    return sources


def _load(path: Path) -> dict:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(payload, dict) and "jsonrpc" in payload:
        payload = payload.get("result")  # an answer of the bridge, saved as it came
    if not isinstance(payload, dict) or not isinstance(payload.get("document"), dict) or \
            not ("assets" in payload or "rooms" in payload):
        raise NotAnExport(f"{path.name} is not an extract or a room schedule of the Revit add-in")
    if "millimetres" not in str(payload.get("units")):
        raise NotAnExport(f"{path.name} does not say its lengths are in millimetres")
    return payload


def _read(source_id: str, path: Path, payload: dict, rights: dict) -> SourceModel:
    document = payload["document"]
    version = document.get("revitVersion")
    project = document.get("projectInfoUniqueId")
    result = SourceModel(
        manifest={
            "source_id": source_id,
            "type": "RVT",
            "schema": None,
            "file": path.name,
            "sha256": sha256_of(path),
            "application": f"Autodesk Revit {version}" if version else None,
            "project_key": project,
            "length_unit_to_m": MM_TO_M,
            "license": rights.get("license"),
            "rights_holder": rights.get("rights_holder"),
            "origin_url": rights.get("origin_url"),
        }
    )

    def ref(source_class: str, key: str, name: str | None) -> dict:
        return model.source_ref(source_id, "RVT", source_class, key, name)

    # ---- the building and its storeys -----------------------------------------------------
    building = f"rvt:{project}" if project else "ds:building"
    title = document.get("title")
    result.spaces.append({
        "space_id": building, "kind": "building", "name": title, "long_name": None, "parent": None,
        "source": ref("ProjectInfo", project or "building", title), "geometry": None,
    })
    assets = payload.get("assets") or []
    rooms = payload.get("rooms") or []
    levels = {level["name"]: level for level in payload.get("levels") or [] if level.get("name")}
    storeys: dict[str, str] = {}
    for name in [*levels, *sorted({r["level"] for r in [*assets, *rooms] if r.get("level")} - set(levels))]:
        level = levels.get(name, {})
        unique_id = level.get("uniqueId")
        # An export without a level table knows a level by its name alone.
        storeys[name] = f"rvt:{unique_id}" if unique_id else _named_storey(name)
        result.spaces.append({
            "space_id": storeys[name], "kind": "storey", "name": name, "long_name": None, "parent": building,
            "source": ref("Level", unique_id or name, name), "geometry": None,
            "elevation_m": model.sourced(_metres(level.get("elevationMm")), "design", "Level.ProjectElevation"),
        })
        result.relations.append(model.relation("contains", building, storeys[name], "Level"))

    # ---- rooms ------------------------------------------------------------------------------
    for room in rooms:
        if not room.get("uniqueId"):
            continue
        space_id, storey = f"rvt:{room['uniqueId']}", storeys.get(room.get("level"))
        area, height = room.get("areaM2"), room.get("unboundedHeightMm")
        result.spaces.append({
            # Number and name the way IFC has them: the short mark first, the words beside it.
            "space_id": space_id, "kind": "room", "name": room.get("number"), "long_name": room.get("name"),
            "parent": storey, "source": ref("OST_Rooms", room["uniqueId"], room.get("label")), "geometry": _box(room),
            "area_m2": model.sourced(None if area is None else round(float(area), 3), "design", "ROOM_AREA"),
            "height_m": model.sourced(_metres(height), "design", "ROOM_HEIGHT"),
            "is_external": model.sourced(None),
        })
        if storey:
            result.relations.append(model.relation("contains", storey, space_id, "Room.Level"))

    # ---- elements ---------------------------------------------------------------------------
    materials = {m.get("id"): m.get("name") for m in payload.get("materials") or []}
    systems = payload.get("systems") or []
    system_ids = {s["uniqueId"] for s in systems if s.get("uniqueId")}
    doors = doors_stated = 0
    for asset in assets:
        key, category = asset.get("uniqueId"), asset.get("builtInCategory") or "unknown"
        if not key or key in system_ids or category in SYSTEM_CATEGORIES:
            continue
        entity_id, storey = f"rvt:{key}", storeys.get(asset.get("level"))
        dataset_class, domain = classify_revit(category)
        family, type_name = asset.get("family"), asset.get("type")
        record = {
            "entity_id": entity_id, "name": asset.get("name"), "source": ref(category, key, asset.get("name")),
            "semantic": {
                "class": dataset_class, "domain": domain, "source_class": category, "predefined_type": None,
                "type_name": f"{family}: {type_name}" if family and type_name else type_name or family,
            },
            "storey": storey, "geometry": _box(asset),
        }
        names = sorted({materials[i] for i in asset.get("materialIds") or [] if materials.get(i)})
        if names:
            record["materials"] = [{"name": name, "value_source": "design"} for name in names]
        if storey:
            result.relations.append(model.relation("contains", storey, entity_id, "Element.LevelId"))
        if dataset_class == "Door":
            doors += 1
            if isinstance(asset.get("door"), dict):
                doors_stated += 1
                _door(asset["door"], record, result)
        result.entities.append(record)
    if doors > doors_stated:
        result.notes.append(
            f"{source_id}: {doors - doors_stated} of {doors} doors carry no From Room and To Room, so they join no rooms; "
            "export the model again with the current add-in"
        )

    _systems(systems, assets, ref, result)
    _connections(payload.get("edges") or [], system_ids, result)
    return result


def _named_storey(name: str) -> str:
    # An identifier is ASCII and a level's name often is not.
    return "ds:storey-" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]


def _metres(millimetres) -> float | None:
    return None if millimetres is None else model.round_m(float(millimetres) * MM_TO_M)


def _point(point) -> list[float] | None:
    return [float(point[axis]) * MM_TO_M for axis in "xyz"] if point else None


def _box(item: dict) -> dict | None:
    box = item.get("boundingBox")
    if not box:
        return None
    return model.box(_point(item.get("location")), _point(box["min"]), _point(box["max"]))


def _door(door: dict, record: dict, result: SourceModel) -> None:
    record["dimensions"] = {
        "width_m": model.sourced(_metres(door.get("widthMm")), "design", "DOOR_WIDTH"),
        "height_m": model.sourced(_metres(door.get("heightMm")), "design", "DOOR_HEIGHT"),
    }
    joined = set()
    for key, side in (("fromRoom", "from"), ("toRoom", "to")):
        room = (door.get(key) or {}).get("uniqueId")
        if room and room not in joined:  # a door inside one room has it on both sides
            joined.add(room)
            relation = model.relation("connects", record["entity_id"], f"rvt:{room}", "FamilyInstance.FromRoom, ToRoom")
            relation["detail"] = {"side": side}
            result.relations.append(relation)
    if door.get("hostUniqueId"):
        result.relations.append(
            model.relation("hosted_by", record["entity_id"], f"rvt:{door['hostUniqueId']}", "FamilyInstance.Host")
        )


def _systems(systems: list[dict], assets: list[dict], ref, result: SourceModel) -> None:
    by_name: dict[str, list[str]] = {}
    for system in systems:
        key, name = system.get("uniqueId"), system.get("name")
        if not key:
            continue
        system_id = f"rvt:{key}"
        result.entities.append({
            "entity_id": system_id, "name": name, "source": ref("MEPSystem", key, name),
            "semantic": {"class": "System", "domain": "system", "source_class": "MEPSystem", "predefined_type": None,
                         "type_name": system.get("classification")},
            "storey": None, "geometry": None,
        })
        if name:
            by_name.setdefault(name, []).append(system_id)
        for member in system.get("members") or []:
            if member.get("uniqueId"):
                result.relations.append(
                    model.relation("member_of", f"rvt:{member['uniqueId']}", system_id, "MEPSystem.Elements"))
        if system.get("membersTruncated"):
            result.notes.append(f"{result.manifest['source_id']}: the member list of system {name!r} was cut short in the export")
    # A system lists its terminals; a pipe or a duct names the system it is in.
    systems_seen = {f"rvt:{s.get('uniqueId')}" for s in systems}
    for asset in assets:
        entity_id = f"rvt:{asset.get('uniqueId')}"
        if not asset.get("uniqueId") or entity_id in systems_seen or asset.get("builtInCategory") in SYSTEM_CATEGORIES:
            continue
        for name in (asset.get("systemName") or "").split(","):
            found = by_name.get(name.strip(), [])
            if len(found) == 1:
                result.relations.append(model.relation("member_of", entity_id, found[0], "RBS_SYSTEM_NAME_PARAM"))


def _connections(edges: list[dict], system_ids: set[str], result: SourceModel) -> None:
    """`connected_to`, from Revit's connectors. The direction is the one of the `from` end's connector."""
    entities = {r["entity_id"] for r in result.entities if r["semantic"]["domain"] != "system"}
    outside = 0
    for edge in edges:
        a, b = edge.get("fromUniqueId"), edge.get("toUniqueId")
        if not a or not b or a == b or a in system_ids or b in system_ids:
            continue
        first, second = f"rvt:{a}", f"rvt:{b}"
        if first not in entities or second not in entities:
            outside += 1
            continue
        direction = edge.get("flowDirection")
        if direction == "Out":
            source, target, flow = first, second, "source_to_target"
        elif direction == "In":
            source, target, flow = second, first, "source_to_target"
        else:
            (source, target), flow = sorted((first, second)), "not_stated"
        relation = model.relation("connected_to", source, target, "Connector.AllRefs")
        relation["detail"] = {"flow": flow}
        result.relations.append(relation)
    if outside:
        result.notes.append(f"{result.manifest['source_id']}: {outside} connections lead to elements the export does not hold")
