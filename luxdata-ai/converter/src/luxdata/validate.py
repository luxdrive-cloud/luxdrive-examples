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
    """schema/v0.1 of this checkout: the specification is the single copy, beside the converter."""
    folder = Path(__file__).resolve().parents[3] / "schema" / "v0.1"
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
    return {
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
    for record in spaces:
        if record.get("kind") == "room" and (record.get("area_m2") or {}).get("value") is None:
            report.warn("no_area", f"spaces:{record.get('space_id')}", "the source gives no floor area")
    return report


def validate_folder(folder: Path) -> tuple[dict, Report]:
    dataset = read(folder)
    return dataset, validate(dataset)
