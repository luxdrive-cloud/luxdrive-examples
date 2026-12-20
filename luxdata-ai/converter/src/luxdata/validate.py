"""Check a dataset: every record against its schema, then the things a schema cannot see.

Errors make the dataset unusable as it stands (a record that breaks its schema, an
identifier used twice, a reference to something that is not there). Warnings are facts a
reader should know before trusting a value (a door wider than it is high, an object filed
under no storey); they do not fail the check.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from . import SCHEMA_VERSION
from .dataset import read

SCHEMA_FILES = ("common", "dataset", "space", "entity", "relation")
MAX_LISTED = 50


def schema_dir() -> Path:
    """schema/v0.4 of this checkout: the specification is the single copy, beside the converter."""
    folder = Path(__file__).resolve().parents[3] / "schema" / "v0.4"
    if not folder.is_dir():
        raise FileNotFoundError(f"the schemas are not at {folder}; run luxdata from a checkout of luxdata-ai")
    return folder


def load_validators(folder: Path | None = None) -> dict[str, Draft202012Validator]:
    folder = folder or schema_dir()
    schemas = {name: json.loads((folder / f"{name}.schema.json").read_text(encoding="utf-8")) for name in SCHEMA_FILES}
    registry = Registry().with_resources(
        (schema["$id"], Resource.from_contents(schema)) for schema in schemas.values()
    )
    return {
        name: Draft202012Validator(schema, registry=registry, format_checker=Draft202012Validator.FORMAT_CHECKER)
        for name, schema in schemas.items()
        if name != "common"
    }


class Report:
    def __init__(self) -> None:
        self.errors: list[dict] = []
        self.warnings: list[dict] = []
        self.counts: Counter = Counter()

    def error(self, code: str, where: str, message: str) -> None:
        self.counts[f"error:{code}"] += 1
        if len(self.errors) < MAX_LISTED:
            self.errors.append({"code": code, "where": where, "message": message})

    def warn(self, code: str, where: str, message: str) -> None:
        self.counts[f"warning:{code}"] += 1
        if len(self.warnings) < MAX_LISTED:
            self.warnings.append({"code": code, "where": where, "message": message})

    @property
    def error_count(self) -> int:
        return sum(n for key, n in self.counts.items() if key.startswith("error:"))

    @property
    def warning_count(self) -> int:
        return sum(n for key, n in self.counts.items() if key.startswith("warning:"))

    def as_dict(self, dataset: dict) -> dict:
        manifest = dataset.get("manifest", {})
        records = sum(len(dataset.get(key, [])) for key in ("spaces", "entities", "relations")) + 1
        return {
            "schema_version": SCHEMA_VERSION,
            "dataset_id": manifest.get("dataset_id"),
            "ok": self.error_count == 0,
            "records": records,
            "errors": self.error_count,
            "warnings": self.warning_count,
            "by_code": dict(sorted(self.counts.items())),
            # Only the first of each list is kept; by_code has the full counts.
            "first_errors": self.errors,
            "first_warnings": self.warnings,
            "summary": summarise(dataset),
        }


def summarise(dataset: dict) -> dict:
    spaces, entities, relations = dataset.get("spaces", []), dataset.get("entities", []), dataset.get("relations", [])
    with_box = sum(1 for e in entities if e.get("geometry"))
    physical = sum(1 for e in entities if e.get("semantic", {}).get("domain") != "system")
    result = {
        "spaces_by_kind": dict(Counter(s.get("kind") for s in spaces)),
        "entities_by_domain": dict(Counter(e.get("semantic", {}).get("domain") for e in entities)),
        "entities_by_class": dict(Counter(e.get("semantic", {}).get("class") for e in entities).most_common()),
        "relations_by_type": dict(Counter(r.get("type") for r in relations)),
        "objects_with_geometry": with_box,
        "objects_without_geometry": physical - with_box,
        "objects_without_storey": sum(
            1 for e in entities if e.get("storey") is None and e.get("semantic", {}).get("domain") != "system"
        ),
    }
    if _has_graph(dataset):
        result["space_graph"] = _graph_summary(dataset)
    openings = [e["opening"] for e in entities if e.get("opening")]
    if openings:
        result["door_openings"] = {
            "doors": len(openings),
            "with_joints": sum(1 for o in openings if o.get("joints")),
            "by_operation": dict(Counter(str((o.get("operation") or {}).get("value")) for o in openings)),
            "by_handle_check": dict(Counter(o.get("handle_check") for o in openings)),
        }
    if any(r.get("type") == "connected_to" for r in relations):
        result["services"] = _services_summary(dataset)
    if dataset.get("manifest", {}).get("structure"):
        result["structure"] = _structure_summary(dataset)
    return result


def _has_graph(dataset: dict) -> bool:
    """Worked out from geometry (the manifest says how), or stated by the model (the relations are there)."""
    return bool(dataset.get("manifest", {}).get("space_graph")) or \
        any(r.get("type") == "connects" for r in dataset.get("relations", []))


def _services_summary(dataset: dict) -> dict:
    from . import services

    neighbours = services.network(dataset)
    seen, groups = set(), []
    for start in sorted(neighbours):
        if start in seen:
            continue
        size, queue = 0, [start]
        seen.add(start)
        while queue:
            current = queue.pop()
            size += 1
            for following in neighbours[current]:
                if following not in seen:
                    seen.add(following)
                    queue.append(following)
        groups.append(size)
    entities = dataset.get("entities", [])
    connections = [r for r in dataset.get("relations", []) if r.get("type") == "connected_to"]
    valves = [e for e in entities if e.get("semantic", {}).get("class") == "Valve"]
    return {
        "connections": len(connections),
        "connections_with_flow_direction": sum(1 for r in connections if (r.get("detail") or {}).get("flow") == "source_to_target"),
        "objects_connected": len(neighbours),
        "objects_with_ports_joined_to_nothing": sum(1 for e in entities if (e.get("ports") or {}).get("unconnected", 0) > 0),
        "networks": len(groups),
        "largest_networks": sorted(groups, reverse=True)[:5],
        "valves": len(valves),
        "valves_that_shut": sum(1 for v in valves if services.shuts(v) is True),
        "valves_of_unstated_type": sum(1 for v in valves if services.shuts(v) is None),
    }


def _structure_summary(dataset: dict) -> dict:
    carried: Counter = Counter()
    for record in dataset.get("relations", []):
        if record.get("type") == "supported_by":
            carried[record.get("source")] += 1
    result: dict = {"supports": sum(carried.values())}
    for name in ("Column", "Beam", "Slab", "Wall"):
        members = [e for e in dataset.get("entities", []) if e.get("semantic", {}).get("class") == name and e.get("geometry")]
        result[f"{name.lower()}s"] = len(members)
        result[f"{name.lower()}s_resting_on_something"] = sum(1 for e in members if carried[e["entity_id"]])
    return result


def _graph_summary(dataset: dict) -> dict:
    from . import space_graph

    entities = {e.get("entity_id"): e for e in dataset.get("entities", [])}
    joins: Counter = Counter()
    for record in dataset.get("relations", []):
        if record.get("type") == "connects":
            joins[record.get("source")] += 1
    doors = [e for e in entities.values() if e.get("semantic", {}).get("class") == "Door"]
    graph = space_graph.graph_of(dataset)
    groups = space_graph.components(graph)
    return {
        "doors_joining_two_rooms": sum(1 for d in doors if joins[d["entity_id"]] >= 2),
        "doors_joining_one_room": sum(1 for d in doors if joins[d["entity_id"]] == 1),
        "doors_joining_no_room": sum(1 for d in doors if joins[d["entity_id"]] == 0),
        "vertical_connectors": sum(
            1 for identifier in joins if entities.get(identifier, {}).get("semantic", {}).get("class") != "Door"
        ),
        "open_passages": sum(1 for r in dataset.get("relations", []) if r.get("type") == "open_to"),
        "rooms": len(graph),
        "rooms_in_largest_group": len(groups[0]) if groups else 0,
        "rooms_reached_by_nothing": sum(1 for group in groups if len(group) == 1 and not graph[group[0]]),
        "groups": len(groups),
    }


def validate(dataset: dict, validators: dict[str, Draft202012Validator] | None = None) -> Report:
    validators = validators or load_validators()
    report = Report()

    def check(kind: str, record: dict, where: str) -> None:
        for problem in validators[kind].iter_errors(record):
            path = "/".join(str(part) for part in problem.absolute_path)
            report.error("schema", f"{where}{'/' + path if path else ''}", problem.message[:300])

    manifest = dataset["manifest"]
    check("dataset", manifest, "dataset.json")

    spaces, entities, relations = dataset["spaces"], dataset["entities"], dataset["relations"]
    for record in spaces:
        check("space", record, f"spaces:{record.get('space_id')}")
    for record in entities:
        check("entity", record, f"entities:{record.get('entity_id')}")
    for index, record in enumerate(relations):
        check("relation", record, f"relations[{index}]")

    # ---- identifiers --------------------------------------------------------------------
    ids = Counter([s.get("space_id") for s in spaces] + [e.get("entity_id") for e in entities])
    for identifier, count in ids.items():
        if count > 1:
            report.error("duplicate_id", str(identifier), f"used by {count} records")
    known = set(ids)
    space_ids = {s.get("space_id") for s in spaces}
    storeys = {s.get("space_id") for s in spaces if s.get("kind") == "storey"}

    # ---- references ---------------------------------------------------------------------
    for record in spaces:
        parent = record.get("parent")
        if parent is not None and parent not in space_ids:
            report.error("missing_reference", f"spaces:{record.get('space_id')}/parent", f"{parent} is not a space")
        if parent is None and record.get("kind") in ("storey", "room"):
            report.warn("no_parent", f"spaces:{record.get('space_id')}", f"a {record.get('kind')} with no parent")
    for record in entities:
        storey = record.get("storey")
        if storey is not None and storey not in storeys:
            report.error("missing_reference", f"entities:{record.get('entity_id')}/storey", f"{storey} is not a storey")
    for index, record in enumerate(relations):
        for end in ("source", "target"):
            if record.get(end) not in known:
                report.error("missing_reference", f"relations[{index}]/{end}", f"{record.get(end)} is not in the dataset")

    seen = Counter((r.get("type"), r.get("source"), r.get("target")) for r in relations)
    for key, count in seen.items():
        if count > 1:
            report.error("duplicate_relation", f"{key[0]} {key[1]} -> {key[2]}", f"written {count} times")

    source_ids = {s.get("source_id") for s in manifest.get("sources", [])}
    for record in [*spaces, *entities]:
        refs = [record.get("source", {}), *record.get("aliases", [])]
        for ref in refs:
            if ref.get("source_id") not in source_ids:
                where = record.get("space_id") or record.get("entity_id")
                report.error("missing_reference", f"{where}/source", f"source {ref.get('source_id')} is not in dataset.json")

    counts = manifest.get("counts", {})
    for key, records in (("spaces", spaces), ("entities", entities), ("relations", relations)):
        if counts.get(key) != len(records):
            report.error("count", f"dataset.json/counts/{key}", f"says {counts.get(key)}, the file holds {len(records)}")

    # ---- values a reader should know about -------------------------------------------------
    for record in [*spaces, *entities]:
        where = record.get("space_id") or record.get("entity_id")
        geometry = record.get("geometry")
        if geometry and any(low > high for low, high in zip(geometry["bbox_min_m"], geometry["bbox_max_m"])):
            report.error("geometry", f"{where}/geometry", "bbox_min_m is above bbox_max_m")
    for record in entities:
        where = f"entities:{record.get('entity_id')}"
        semantic = record.get("semantic", {})
        if semantic.get("domain") == "system":
            continue
        if record.get("storey") is None:
            report.warn("no_storey", where, "filed under no storey in the source")
        if record.get("geometry") is None:
            report.warn("no_geometry", where, "no geometry could be read")
        if semantic.get("class") == "Other":
            report.warn("unclassified", where, f"{semantic.get('source_class')} has no class in this version")
        dimensions = record.get("dimensions", {})
        width = (dimensions.get("width_m") or {}).get("value")
        height = (dimensions.get("height_m") or {}).get("value")
        if semantic.get("class") == "Door" and width and height and width > height:
            report.warn(
                "door_proportions", where,
                f"width {width} m is more than height {height} m; the source may have the two swapped",
            )
        opening = record.get("opening") or {}
        if opening.get("handle_check") == "disagrees":
            operation = (opening.get("operation") or {}).get("value")
            report.warn("door_opening_disputed", where, f"{operation} puts the hinges on the side the handle is on; no joint is given")
        elif opening and not opening.get("joints"):
            operation = (opening.get("operation") or {}).get("value")
            report.warn("door_without_joint", where, f"operation {operation}: not stated, or not a hinged door this version describes")
    for record in spaces:
        if record.get("kind") == "room" and (record.get("area_m2") or {}).get("value") is None:
            report.warn("no_area", f"spaces:{record.get('space_id')}", "the source gives no floor area")

    # ---- the space graph ------------------------------------------------------------------
    rooms = {s.get("space_id") for s in spaces if s.get("kind") == "room"}
    for index, record in enumerate(relations):
        kind = record.get("type")
        if kind == "connects" and record.get("target") in known and record.get("target") not in rooms:
            report.error("graph", f"relations[{index}]", "connects must point at a room")
        if kind == "open_to" and not {record.get("source"), record.get("target")} <= rooms and \
                {record.get("source"), record.get("target")} <= known:
            report.error("graph", f"relations[{index}]", "open_to must join two rooms")
        if kind in ("connects", "open_to", "supported_by") and record.get("value_source") == "design" and \
                not (kind == "connects" and str(record.get("source")).startswith("rvt:")):  # Revit states a door's rooms
            report.warn("graph_source", f"relations[{index}]", "a worked-out relation should not say 'design'")
    for record in entities:
        unconnected = (record.get("ports") or {}).get("unconnected", 0)
        if unconnected:
            report.warn(
                "port_joined_to_nothing", f"entities:{record.get('entity_id')}",
                f"{unconnected} of its {record['ports']['count']} ports are joined to nothing in the model",
            )
    if manifest.get("structure"):
        resting = {r.get("source") for r in relations if r.get("type") == "supported_by"}
        for record in entities:
            name = record.get("semantic", {}).get("class")
            if name in ("Column", "Beam") and record.get("geometry") and record.get("entity_id") not in resting:
                report.warn("nothing_below", f"entities:{record.get('entity_id')}", f"no support was found under this {name.lower()}")
    if _has_graph(dataset):
        from . import space_graph

        joined = Counter(r.get("source") for r in relations if r.get("type") == "connects")
        for record in entities:
            if record.get("semantic", {}).get("class") == "Door" and joined[record.get("entity_id")] == 0:
                report.warn("door_joins_no_room", f"entities:{record.get('entity_id')}", "stands at the edge of no room")
        graph = space_graph.graph_of(dataset)
        for room, neighbours in graph.items():
            if not neighbours:
                report.warn("room_unreached", f"spaces:{room}", "no door, stair or open passage leads to this room")
    return report


def validate_folder(folder: Path) -> tuple[dict, Report]:
    dataset = read(folder)
    return dataset, validate(dataset)
