"""The Revit reader, on a hand-written export: two rooms, a door between them, a pipe run."""
import copy
import json

import pytest

from luxdata import space_graph
from luxdata.dataset import merge
from luxdata.revit_source import NotAnExport, files_of, read_revit
from luxdata.validate import validate

DOCUMENT = {"title": "Test", "projectInfoUniqueId": "pi-01", "versionGuid": "v1", "numberOfSaves": 3, "revitVersion": "2027"}


def asset(key, category, low, high, **more):
    return {"uniqueId": key, "builtInCategory": category, "name": key, "type": "T", "level": "1층",
            "boundingBox": {"min": dict(zip("xyz", low)), "max": dict(zip("xyz", high))}, **more}


def room(key, number, x):
    return {"uniqueId": key, "number": number, "name": "Office", "label": f"Office {number}", "level": "1층",
            "areaM2": 12.0, "unboundedHeightMm": 2700,
            "boundingBox": {"min": {"x": x, "y": 0, "z": 0}, "max": {"x": x + 4000, "y": 3000, "z": 2700}}}


ROOMS = {"document": DOCUMENT, "units": "lengths in millimetres, areas in square metres",
         "rooms": [room("r1", "101", 0), room("r2", "102", 4200)]}
EXTRACT = {
    "document": DOCUMENT, "units": "millimetres (Revit internal feet converted at 304.8)",
    "levels": [{"uniqueId": "lv1", "name": "1층", "elevationMm": 100}],
    "materials": [{"id": 7, "name": "Steel"}],
    "systems": [{"uniqueId": "sys", "name": "CW 1", "classification": "Cold water", "members": [{"uniqueId": "tap"}]}],
    "assets": [
        asset("wall", "OST_Walls", (4000, 0, 0), (4200, 3000, 2700)),
        asset("door", "OST_Doors", (4000, 1000, 0), (4200, 1900, 2100), materialIds=[7, 8], family="Flush", door={
            "fromRoom": {"uniqueId": "r1"}, "toRoom": {"uniqueId": "r2"}, "hostUniqueId": "wall",
            "widthMm": 900, "heightMm": 2100}),
        asset("pipe", "OST_PipeCurves", (0, 0, 0), (1000, 20, 20), systemName="CW 1"),
        asset("gate", "OST_PipeAccessory", (1000, 0, 0), (1100, 20, 20), systemName="CW 1"),
        asset("tap", "OST_PlumbingFixtures", (1100, 0, 0), (1200, 20, 20)),
        asset("sys", "OST_PipingSystem", (0, 0, 0), (1, 1, 1)),
    ],
    "edges": [
        {"fromUniqueId": "pipe", "toUniqueId": "gate", "flowDirection": "Out"},
        {"fromUniqueId": "tap", "toUniqueId": "gate", "flowDirection": "In"},
        {"fromUniqueId": "pipe", "toUniqueId": "sys", "flowDirection": "Bidirectional"},
    ],
}


def convert(tmp_path, extract=EXTRACT, rooms=ROOMS):
    files = []
    for source_id, payload in (("arc", extract), ("rooms", rooms)):
        if payload is not None:
            path = tmp_path / f"{source_id}.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            files.append((source_id, path))
    return merge(read_revit(files), "test", "Test")


def relations(dataset, kind):
    return {(r["source"], r["target"]): r for r in dataset["relations"] if r["type"] == kind}


def test_the_export_becomes_a_dataset_without_errors(tmp_path):
    dataset = convert(tmp_path)
    report = validate(dataset)
    assert report.errors == []
    assert "warning:graph_source" not in report.counts  # Revit states the rooms of a door; nothing was inferred
    assert "space_graph" not in dataset["manifest"]
    assert [s["space_id"] for s in dataset["spaces"] if s["kind"] == "storey"] == ["rvt:lv1"]
    assert {e["entity_id"] for e in dataset["entities"]} == {"rvt:wall", "rvt:door", "rvt:pipe", "rvt:gate", "rvt:tap", "rvt:sys"}


def test_lengths_are_metres_and_unknown_is_null(tmp_path):
    dataset = convert(tmp_path)
    by_id = {r.get("space_id") or r["entity_id"]: r for r in [*dataset["spaces"], *dataset["entities"]]}
    assert by_id["rvt:lv1"]["elevation_m"]["value"] == 0.1
    assert by_id["rvt:r1"]["geometry"]["bbox_max_m"] == [4.0, 3.0, 2.7]
    assert by_id["rvt:r1"]["is_external"] == {"value": None, "value_source": "unknown"}
    door = by_id["rvt:door"]
    assert door["dimensions"]["width_m"] == {"value": 0.9, "value_source": "design", "basis": "DOOR_WIDTH"}
    assert door["materials"] == [{"name": "Steel", "value_source": "design"}]
    assert door["semantic"]["type_name"] == "Flush: T"


def test_a_door_joins_the_rooms_revit_names(tmp_path):
    dataset = convert(tmp_path)
    assert set(relations(dataset, "connects")) == {("rvt:door", "rvt:r1"), ("rvt:door", "rvt:r2")}
    assert set(relations(dataset, "hosted_by")) == {("rvt:door", "rvt:wall")}
    assert [s["via"] for s in space_graph.route(dataset, "rvt:r1", "rvt:r2")] == [None, "rvt:door"]


def test_an_older_export_has_no_connections_and_says_so(tmp_path):
    extract = copy.deepcopy(EXTRACT)
    del extract["levels"]
    for item in extract["assets"]:
        item.pop("door", None)
    dataset = convert(tmp_path, extract)
    assert relations(dataset, "connects") == {}
    assert any("1 of 1 doors carry no From Room" in note for note in dataset["manifest"]["notes"])
    storeys = [s for s in dataset["spaces"] if s["kind"] == "storey"]
    assert len(storeys) == 1 and storeys[0]["space_id"].startswith("ds:storey-")
    assert storeys[0]["elevation_m"]["value"] is None
    assert validate(dataset).errors == []


def test_connections_follow_the_connectors_and_skip_the_systems(tmp_path):
    dataset = convert(tmp_path)
    joined = relations(dataset, "connected_to")
    assert set(joined) == {("rvt:pipe", "rvt:gate"), ("rvt:gate", "rvt:tap")}
    assert all(r["detail"]["flow"] == "source_to_target" for r in joined.values())
    assert set(relations(dataset, "member_of")) == {
        ("rvt:tap", "rvt:sys"), ("rvt:pipe", "rvt:sys"), ("rvt:gate", "rvt:sys")}


def test_a_pipe_accessory_is_not_called_a_valve(tmp_path):
    gate = next(e for e in convert(tmp_path)["entities"] if e["entity_id"] == "rvt:gate")
    assert gate["semantic"]["class"] == "DistributionElement"


def test_a_door_to_rooms_that_were_not_given_is_counted_not_broken(tmp_path):
    dataset = convert(tmp_path, rooms=None)
    assert validate(dataset).errors == []
    assert any("2 connects relations" in note for note in dataset["manifest"]["notes"])


def test_exports_of_two_revisions_are_reported(tmp_path):
    rooms = {**ROOMS, "document": {**DOCUMENT, "versionGuid": "v2"}}
    assert any("different revisions" in note for note in convert(tmp_path, rooms=rooms)["manifest"]["notes"])


def test_a_saved_answer_of_the_bridge_is_read_and_anything_else_refused(tmp_path):
    path = tmp_path / "answer.json"
    path.write_text(json.dumps({"jsonrpc": "2.0", "id": "1", "result": EXTRACT}), encoding="utf-8")
    assert len(read_revit([("a", path)])[0].entities) == 6
    for wrong in ({"hello": 1}, {**EXTRACT, "units": "feet"}):
        path.write_text(json.dumps(wrong), encoding="utf-8")
        with pytest.raises(NotAnExport):
            read_revit([("a", path)])


def test_a_published_folder_stands_for_its_exports(tmp_path):
    for name in ("m.extract.json", "m.rooms.json", "m.properties.json"):
        (tmp_path / name).write_text("{}", encoding="utf-8")
    assert [p.name for p in files_of(tmp_path)] == ["m.extract.json", "m.rooms.json"]


def test_a_storey_is_matched_to_the_nearest_level_and_not_to_a_datum_beside_it(tmp_path):
    arc = {**EXTRACT, "levels": [*EXTRACT["levels"], {"uniqueId": "datum", "name": "Average ground", "elevationMm": 70}]}
    services = {
        "document": {**DOCUMENT, "projectInfoUniqueId": "pi-02"}, "units": EXTRACT["units"],
        "levels": [{"uniqueId": "lv-mep", "name": "1F", "elevationMm": 100}],
        "assets": [{**asset("duct", "OST_DuctCurves", (0, 0, 2000), (1000, 200, 2200)), "level": "1F"}],
    }
    (tmp_path / "mep.json").write_text(json.dumps(services), encoding="utf-8")
    (tmp_path / "arc.json").write_text(json.dumps(arc, ensure_ascii=False), encoding="utf-8")
    dataset = merge(read_revit([("arc", tmp_path / "arc.json"), ("mep", tmp_path / "mep.json")]), "test", "Test")
    assert {s["space_id"] for s in dataset["spaces"] if s["kind"] == "storey"} == {"rvt:lv1", "rvt:datum"}
    assert next(e for e in dataset["entities"] if e["entity_id"] == "rvt:duct")["storey"] == "rvt:lv1"


def test_storeys_matched_by_name_at_another_height_are_reported(tmp_path):
    structure = {
        "document": {**DOCUMENT, "projectInfoUniqueId": "pi-03"}, "units": EXTRACT["units"],
        "levels": [{"uniqueId": "lv-str", "name": "1층", "elevationMm": 0}],
        "assets": [asset("slab", "OST_Floors", (0, 0, -200), (4000, 3000, 0))],
    }
    paths = []
    for source_id, payload in (("arc", EXTRACT), ("str", structure)):
        paths.append((source_id, tmp_path / f"{source_id}.json"))
        paths[-1][1].write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    dataset = merge(read_revit(paths), "test", "Test")
    assert any(note.startswith("str: 1 storeys were matched by name but lie -0.1 m") for note in dataset["manifest"]["notes"])
    slab = next(e for e in dataset["entities"] if e["entity_id"] == "rvt:slab")
    assert slab["storey"] == "rvt:lv1" and slab["geometry"]["bbox_max_m"][2] == 0.0
