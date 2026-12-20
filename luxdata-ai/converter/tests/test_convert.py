import json

from luxdata.dataset import merge, read, write
from luxdata.ifc_source import read_ifc
from luxdata.validate import validate


def by_id(records, key):
    return {record[key]: record for record in records}


def test_spaces_keep_the_files_tree_and_identifiers(architecture):
    path, made = architecture
    source = read_ifc(path, "arc", with_geometry=False)
    spaces = by_id(source.spaces, "space_id")

    room = spaces[f"ifc:{made['room'].GlobalId}"]
    ground = spaces[f"ifc:{made['storeys'][0].GlobalId}"]
    assert room["kind"] == "room" and room["long_name"] == "Office"
    assert room["parent"] == ground["space_id"]
    assert ground["kind"] == "storey" and ground["elevation_m"]["value"] == 0.0
    assert room["area_m2"] == {"value": 12.5, "value_source": "design", "basis": "Qto_SpaceBaseQuantities.NetFloorArea"}
    assert room["height_m"]["value"] == 2.7
    # The file says nothing about IsExternal: unknown, not false.
    assert room["is_external"] == {"value": None, "value_source": "unknown"}
    assert sorted(space["kind"] for space in source.spaces) == ["building", "room", "site", "storey", "storey"]


def test_a_door_keeps_its_size_its_storey_and_its_host_wall(architecture):
    path, made = architecture
    source = read_ifc(path, "arc", with_geometry=False)
    entities = by_id(source.entities, "entity_id")
    door = entities[f"ifc:{made['door'].GlobalId}"]

    assert door["semantic"]["class"] == "Door" and door["semantic"]["domain"] == "architecture"
    assert door["source"] == {
        "source_id": "arc", "type": "IFC", "class": "IfcDoor", "key": made["door"].GlobalId, "name": "Door 101",
    }
    assert door["dimensions"]["width_m"]["value"] == 0.9
    assert door["dimensions"]["height_m"]["value"] == 2.1
    assert door["storey"] == f"ifc:{made['storeys'][0].GlobalId}"
    assert {
        "type": "hosted_by", "source": door["entity_id"], "target": f"ifc:{made['wall'].GlobalId}",
        "value_source": "design", "basis": "IfcRelFillsElement, IfcRelVoidsElement",
    } in source.relations
    # The opening itself is not an object of the building.
    assert not any(e["semantic"]["source_class"] == "IfcOpeningElement" for e in source.entities)


def test_common_properties_carry_their_property_set(architecture):
    path, made = architecture
    wall = by_id(read_ifc(path, "arc", with_geometry=False).entities, "entity_id")[f"ifc:{made['wall'].GlobalId}"]
    assert wall["properties"]["is_external"] == {"value": True, "value_source": "design", "basis": "Pset_WallCommon.IsExternal"}
    assert wall["properties"]["load_bearing"]["value"] is False


def test_an_unknown_class_is_kept_as_other_and_filed_under_its_rooms_storey(architecture):
    path, made = architecture
    source = read_ifc(path, "arc", with_geometry=False)
    proxy = by_id(source.entities, "entity_id")[f"ifc:{made['proxy'].GlobalId}"]
    assert proxy["semantic"] == {
        "class": "Other", "domain": "other", "source_class": "IfcBuildingElementProxy",
        "predefined_type": None, "type_name": None,
    }
    assert proxy["storey"] == f"ifc:{made['storeys'][0].GlobalId}"
    assert {"type": "contains", "source": f"ifc:{made['room'].GlobalId}", "target": proxy["entity_id"],
            "value_source": "design", "basis": "IfcRelContainedInSpatialStructure"} in source.relations


def test_millimetres_become_metres(services_mm):
    path, made = services_mm
    source = read_ifc(path, "heating", with_geometry=False)
    assert source.manifest["length_unit_to_m"] == 0.001
    storeys = sorted(s["elevation_m"]["value"] for s in source.spaces if s["kind"] == "storey")
    assert storeys == [0.0, 3.5]


def test_systems_are_entities_and_ports_are_not(services_mm):
    path, made = services_mm
    source = read_ifc(path, "heating", with_geometry=False)
    entities = by_id(source.entities, "entity_id")
    system = entities[f"ifc:{made['system'].GlobalId}"]
    assert system["semantic"]["class"] == "System" and system["storey"] is None and system["geometry"] is None
    members = {r["source"] for r in source.relations if r["type"] == "member_of" and r["target"] == system["entity_id"]}
    assert members == {f"ifc:{made['pipe'].GlobalId}", f"ifc:{made['valve'].GlobalId}"}
    assert f"ifc:{made['port'].GlobalId}" not in entities


def test_storeys_of_a_second_file_are_matched_by_elevation(architecture, services_mm, tmp_path):
    arc_path, arc = architecture
    mep_path, mep = services_mm
    dataset = merge(
        [read_ifc(arc_path, "arc", with_geometry=False), read_ifc(mep_path, "heating", with_geometry=False)],
        "test", "Test", created_at="2026-12-20T00:00:00+00:00",
    )
    spaces = by_id(dataset["spaces"], "space_id")
    ground_id = f"ifc:{arc['storeys'][0].GlobalId}"

    # One site, one building, two storeys, one room: the second file added no space.
    assert sorted(s["kind"] for s in dataset["spaces"]) == ["building", "room", "site", "storey", "storey"]
    assert spaces[ground_id]["aliases"] == [
        {"source_id": "heating", "type": "IFC", "class": "IfcBuildingStorey", "key": mep["storeys"][0].GlobalId, "name": "EG"}
    ]
    pipe = by_id(dataset["entities"], "entity_id")[f"ifc:{mep['pipe'].GlobalId}"]
    assert pipe["storey"] == ground_id
    assert {"type": "contains", "source": ground_id, "target": pipe["entity_id"],
            "value_source": "design", "basis": "IfcRelContainedInSpatialStructure"} in dataset["relations"]

    report = validate(dataset)
    assert report.error_count == 0, report.errors

    folder = tmp_path / "out"
    write(dataset, folder)
    assert read(folder) == json.loads(json.dumps(dataset))


def test_a_storey_with_no_match_is_added_and_reported(architecture, tmp_path):
    from conftest import make_building

    arc_path, _ = architecture
    other = tmp_path / "other.ifc"
    made = make_building(other, with_services=True, storey_names=("Mezzanine", "First"))
    made["storeys"][0].Elevation = 1.8
    made["ifc"].write(str(other))

    dataset = merge(
        [read_ifc(arc_path, "arc", with_geometry=False), read_ifc(other, "other", with_geometry=False)], "test", "Test"
    )
    assert sum(1 for s in dataset["spaces"] if s["kind"] == "storey") == 3
    assert any("Mezzanine" in note and "matches no storey" in note for note in dataset["manifest"]["notes"])
    assert validate(dataset).error_count == 0


def test_output_is_the_same_on_a_second_run(architecture):
    path, _ = architecture
    first = merge([read_ifc(path, "arc", with_geometry=False)], "test", "Test", created_at="2026-12-20T00:00:00+00:00")
    second = merge([read_ifc(path, "arc", with_geometry=False)], "test", "Test", created_at="2026-12-20T00:00:00+00:00")
    assert first == second
