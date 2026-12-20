"""Join the records of several source files into one dataset, and write it.

A building usually arrives as several files - architecture, structure, each service - and
each file has its own copy of the site, the building and the storeys, with its own
identifiers. The first source given is the primary one: its spatial tree is the dataset's.
The other sources' sites, buildings and storeys are matched to it (storeys by elevation)
and recorded as aliases, so an object filed under "the ground floor of the heating model"
ends up under the one ground floor.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from . import SCHEMA_VERSION, __version__, model
from .model import SourceModel

STOREY_TOLERANCE_M = 0.05
FILES = {"spaces": "spaces.jsonl", "entities": "entities.jsonl", "relations": "relations.jsonl"}


def merge(sources: list[SourceModel], dataset_id: str, name: str, created_at: str | None = None) -> dict:
    """One dataset from the sources, the first being primary. Returns manifest and record lists."""
    if not sources:
        raise ValueError("a dataset needs at least one source")
    primary = sources[0]
    notes = list(primary.notes)
    spaces = {record["space_id"]: record for record in primary.spaces}
    entities: dict[str, dict] = {}
    relations: list[dict] = []
    replaced: dict[str, str] = {}

    def by_kind(kind: str) -> list[dict]:
        return [record for record in spaces.values() if record["kind"] == kind]

    for source in sources[1:]:
        notes.extend(source.notes)
        source_id = source.manifest["source_id"]
        offsets: dict[float, int] = {}
        for record in source.spaces:
            match = _match_space(record, spaces, by_kind)
            if match is not None:
                heights = [(r.get("elevation_m") or {}).get("value") for r in (record, match)]
                if None not in heights and abs(heights[0] - heights[1]) > STOREY_TOLERANCE_M:
                    offset = round(heights[0] - heights[1], 3)
                    offsets[offset] = offsets.get(offset, 0) + 1
                if match["space_id"] != record["space_id"] or match["source"] != record["source"]:
                    match.setdefault("aliases", []).append(record["source"])
                replaced[record["space_id"]] = match["space_id"]
                continue
            if record["kind"] == "storey":
                elevation = (record.get("elevation_m") or {}).get("value")
                notes.append(
                    f"{source_id}: storey {record['name']!r} (elevation {elevation}) matches no storey of the "
                    "primary source and was added as its own storey"
                )
            spaces[record["space_id"]] = record
        for offset, count in sorted(offsets.items()):
            notes.append(
                f"{source_id}: {count} storeys were matched by name but lie {offset:+g} m from the primary source's; the "
                "models may have different origins. Nothing was moved"
            )

    def resolve(identifier: str | None) -> str | None:
        return replaced.get(identifier, identifier) if identifier else identifier

    for record in spaces.values():
        record["parent"] = resolve(record["parent"])

    for source in sources:
        source_id = source.manifest["source_id"]
        for record in source.entities:
            if record["entity_id"] in entities:
                notes.append(
                    f"{source_id}: {record['entity_id']} is already in the dataset from "
                    f"{entities[record['entity_id']]['source']['source_id']}; the later copy was left out"
                )
                continue
            record["storey"] = resolve(record["storey"])
            entities[record["entity_id"]] = record
        for record in source.relations:
            relations.append({**record, "source": resolve(record["source"]), "target": resolve(record["target"])})

    # What rests on what is worked out over the whole building: the columns may be in one
    # file and the slabs they carry in another.
    from . import structure

    support_relations = structure.supports(list(entities.values()))
    relations.extend(support_relations)

    # A relation between two aliased spaces now repeats one of the primary's; one entity can
    # also be filed twice. Keep each (type, source, target) once, and none that points at itself.
    unique: dict[tuple, dict] = {}
    for record in relations:
        if record["source"] == record["target"]:
            continue
        unique.setdefault((record["type"], record["source"], record["target"]), record)

    space_list = sorted(spaces.values(), key=lambda r: r["space_id"])
    entity_list = sorted(entities.values(), key=lambda r: r["entity_id"])
    relation_list = sorted(unique.values(), key=lambda r: (r["type"], r["source"], r["target"]))

    frame = {
        "frame_id": model.FRAME,
        "parent": None,
        "handedness": "right",
        "up_axis": "z",
        "description": (
            "The project coordinate system of the primary source, in metres. The other sources are "
            "assumed to share it; nothing here checks that they do."
        ),
    }
    if primary.georeference:
        frame["georeference"] = primary.georeference

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "dataset_id": dataset_id,
        "name": name,
        "created_at": created_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "generator": {"name": "luxdata", "version": __version__},
        "state": "as_designed",
        "units": {"length": "m", "angle": "rad", "mass": "kg", "time": "s"},
        "frames": [frame],
        "sources": [source.manifest for source in sources],
        "files": dict(FILES),
        "counts": {"spaces": len(space_list), "entities": len(entity_list), "relations": len(relation_list)},
    }
    if any(source.has_space_graph for source in sources):
        from . import space_graph

        manifest["space_graph"] = {
            "method": space_graph.METHOD,
            "probe_distances_m": list(space_graph.PROBE_DISTANCES_M),
            "probe_height_m": space_graph.PROBE_HEIGHT_M,
        }
    if support_relations:
        manifest["structure"] = {
            "method": structure.METHOD,
            "contact_tolerance_m": structure.CONTACT_TOLERANCE_M,
            "min_overlap_m2": structure.MIN_OVERLAP_M2,
        }
    if notes:
        manifest["notes"] = notes
    return {"manifest": manifest, "spaces": space_list, "entities": entity_list, "relations": relation_list}


def _match_space(record: dict, spaces: dict[str, dict], by_kind) -> dict | None:
    """The space of the dataset that `record` is another source's copy of, if any."""
    if record["space_id"] in spaces:
        return spaces[record["space_id"]]
    kind = record["kind"]
    if kind in ("site", "building"):
        # One site and one building is the normal case; with several, only an equal name is a match.
        candidates = by_kind(kind)
        if len(candidates) == 1:
            return candidates[0]
        named = [c for c in candidates if c["name"] and c["name"] == record["name"]]
        return named[0] if len(named) == 1 else None
    if kind == "storey":
        elevation = (record.get("elevation_m") or {}).get("value")
        if elevation is not None:
            near = sorted(
                ((round(abs(c["elevation_m"]["value"] - elevation), 4), c) for c in by_kind("storey")
                 if (c.get("elevation_m") or {}).get("value") is not None),
                key=lambda pair: pair[0],
            )
            near = [pair for pair in near if pair[0] <= STOREY_TOLERANCE_M]
            # Revit models keep datums (ground line, benchmark) centimetres from the ground floor: the
            # nearest one is meant. Two at the same distance are left to the name.
            if near and (len(near) == 1 or near[0][0] < near[1][0]):
                return near[0][1]
        named = [c for c in by_kind("storey") if c["name"] and c["name"] == record["name"]]
        return named[0] if len(named) == 1 else None
    return None


def write(dataset: dict, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "dataset.json").write_text(
        json.dumps(dataset["manifest"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    for key, file_name in FILES.items():
        with (folder / file_name).open("w", encoding="utf-8", newline="\n") as handle:
            for record in dataset[key]:
                handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")


def read(folder: Path) -> dict:
    manifest = json.loads((folder / "dataset.json").read_text(encoding="utf-8"))
    result = {"manifest": manifest}
    for key in FILES:
        path = folder / manifest.get("files", {}).get(key, FILES[key])
        with path.open(encoding="utf-8") as handle:
            result[key] = [json.loads(line) for line in handle if line.strip()]
    return result
