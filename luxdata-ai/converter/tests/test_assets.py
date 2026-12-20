"""Support relations and the building-services network, on cases small enough to check by hand."""
import ifcopenshell
import ifcopenshell.api
import pytest

from luxdata import services, structure
from luxdata.dataset import merge
from luxdata.ifc_source import read_ifc
from luxdata.validate import validate


def entity(entity_id, name, low, high, kind=None, ports=None):
    record = {
        "entity_id": entity_id, "name": None, "storey": None,
        "semantic": {"class": name, "domain": "structure", "source_class": f"Ifc{name}", "predefined_type": kind, "type_name": None},
        "geometry": {"frame_id": "map", "bbox_min_m": list(low), "bbox_max_m": list(high), "value_source": "design"},
    }
    if ports:
        record["ports"] = ports
    return record


def pairs(relations):
    return {(r["source"], r["target"]) for r in relations}


def test_a_slab_rests_on_the_column_under_it_and_the_column_on_the_slab_below():
    entities = [
        entity("ds:base", "Slab", (0, 0, -0.3), (10, 10, 0.0)),
        entity("ds:col", "Column", (4.8, 4.8, 0.0), (5.2, 5.2, 3.0)),
        entity("ds:floor", "Slab", (0, 0, 3.0), (10, 10, 3.3)),
    ]
    relations = structure.supports(entities)
    assert pairs(relations) == {("ds:col", "ds:base"), ("ds:floor", "ds:col")}
    by_pair = {(r["source"], r["target"]): r for r in relations}
    assert by_pair[("ds:floor", "ds:col")]["detail"] == {"overlap_m2": 0.16, "gap_m": 0.0}
    assert all(r["value_source"] == "inferred" for r in relations)
    assert structure.load_path({"relations": relations}, "ds:floor") == [["ds:col"], ["ds:base"]]


def test_the_models_word_on_a_support_being_load_bearing_is_passed_on():
    partition = entity("ds:partition", "Wall", (0, 0, 0), (10, 0.1, 3.0))
    partition["properties"] = {"load_bearing": {"value": False, "value_source": "design", "basis": "Pset_WallCommon.LoadBearing"}}
    entities = [partition, entity("ds:silent", "Wall", (0, 5, 0), (10, 5.2, 3.0)), entity("ds:floor", "Slab", (0, 0, 3.0), (10, 10, 3.3))]
    by_support = {r["target"]: r["detail"] for r in structure.supports(entities)}
    # Still written: the box says it reaches the slab. But a reader can see the model calls it non-bearing.
    assert by_support["ds:partition"]["support_stated_load_bearing"] is False
    assert "support_stated_load_bearing" not in by_support["ds:silent"]


def test_a_column_running_through_a_slab_carries_it():
    entities = [
        entity("ds:col", "Column", (4.8, 4.8, 0.0), (5.2, 5.2, 6.6)),      # two storeys high
        entity("ds:mid", "Slab", (0, 0, 3.0), (10, 10, 3.3)),
    ]
    relations = structure.supports(entities)
    assert pairs(relations) == {("ds:mid", "ds:col")}
    assert relations[0]["detail"]["gap_m"] == -3.6      # the column's top is 3.6 m above the slab's underside


def test_what_stands_beside_or_far_below_carries_nothing():
    entities = [
        entity("ds:floor", "Slab", (0, 0, 3.0), (10, 10, 3.3)),
        entity("ds:beside", "Column", (10.5, 4.8, 0.0), (10.9, 5.2, 3.0)),   # outside the slab in plan
        entity("ds:short", "Column", (2.0, 2.0, 0.0), (2.4, 2.4, 2.0)),      # stops a metre short
        entity("ds:above", "Wall", (0, 0, 3.3), (10, 0.2, 6.0)),             # stands on the slab
        entity("ds:edge", "Wall", (0, 9.8, 3.0), (10, 10, 6.0)),             # starts at the slab's underside, beside it: not on it
    ]
    assert pairs(structure.supports(entities)) == {("ds:above", "ds:floor")}


def test_a_beam_rests_on_columns_but_is_not_said_to_rest_on_a_slab_or_a_beam():
    entities = [
        entity("ds:c1", "Column", (0, 0, 0), (0.4, 0.4, 3.0)),
        entity("ds:c2", "Column", (5.6, 0, 0), (6.0, 0.4, 3.0)),
        entity("ds:beam", "Beam", (0, 0.1, 3.0), (6.0, 0.3, 3.5)),
        entity("ds:other", "Beam", (2.0, 0.0, 2.5), (2.2, 6.0, 3.0)),
        entity("ds:slab", "Slab", (0, 0, 2.7), (6, 6, 3.0)),
    ]
    carried = {target for source, target in pairs(structure.supports(entities)) if source == "ds:beam"}
    assert carried == {"ds:c1", "ds:c2"}


def test_a_beam_drawn_between_the_faces_of_its_columns_still_rests_on_them():
    entities = [
        entity("ds:c1", "Column", (0, 0, 0), (0.25, 0.25, 3.5)),
        entity("ds:c2", "Column", (7.0, 0, 0), (7.25, 0.25, 3.5)),
        entity("ds:beam", "Beam", (0.25, 0, 3.0), (7.0, 0.25, 3.5)),         # from face to face
        entity("ds:far", "Column", (3.0, 2.0, 0), (3.25, 2.25, 3.5)),         # beside the beam, 1.75 m away
        entity("ds:upper", "Column", (0, 0, 3.75), (0.25, 0.25, 7.0)),        # the storey above: starts above the beam
    ]
    relations = [r for r in structure.supports(entities) if r["source"] == "ds:beam"]
    assert pairs(relations) == {("ds:beam", "ds:c1"), ("ds:beam", "ds:c2")}
    assert all(r["detail"]["overlap_m2"] == 0.0 for r in relations)


def network_dataset():
    """tank - pipe1 - valve A - pipe2 - radiator - pipe3 - check valve - pipe4 - valve B - pipe5 - pump"""
    def item(entity_id, name, kind=None, ports=None):
        record = entity(entity_id, name, (0, 0, 0), (1, 1, 1), kind, ports)
        record["semantic"]["domain"] = "mep"
        return record

    entities = [
        item("ds:tank", "Tank"), item("ds:p1", "PipeSegment"), item("ds:va", "Valve", "ISOLATING"),
        item("ds:p2", "PipeSegment"), item("ds:rad", "SpaceHeater"), item("ds:p3", "PipeSegment", ports={"count": 3, "unconnected": 1}),
        item("ds:check", "Valve", "CHECK"), item("ds:p4", "PipeSegment"), item("ds:vb", "Valve"),
        item("ds:p5", "PipeSegment"), item("ds:pump", "Pump"),
    ]
    chain = ["ds:tank", "ds:p1", "ds:va", "ds:p2", "ds:rad", "ds:p3", "ds:check", "ds:p4", "ds:vb", "ds:p5", "ds:pump"]
    relations = [{"type": "connected_to", "source": a, "target": b} for a, b in zip(chain, chain[1:])]
    return {"entities": entities, "relations": relations, "spaces": []}


def test_isolating_an_object_stops_at_the_valves_that_shut():
    result = services.isolate(network_dataset(), "ds:rad")
    assert [v["entity_id"] for v in result["valves"]] == ["ds:va", "ds:vb"]
    # A check valve does not shut a line: the section runs through it.
    assert result["section"] == ["ds:check", "ds:p2", "ds:p3", "ds:p4", "ds:rad"]
    assert result["valves"][0] == {"entity_id": "ds:va", "predefined_type": "ISOLATING", "type_stated": True}
    # Valve B has no type in the model: it is used, and flagged.
    assert result["valves"][1]["type_stated"] is False
    assert result["open_ends"] == ["ds:p3"]


def test_isolating_knows_nothing_about_an_object_that_is_not_connected():
    dataset = network_dataset()
    dataset["entities"].append(entity("ds:loose", "Valve", (0, 0, 0), (1, 1, 1)))
    assert services.isolate(dataset, "ds:loose") is None
    assert services.isolate(dataset, "ds:missing") is None


def test_connections_are_read_from_the_ports_with_their_flow_direction(tmp_path):
    run = ifcopenshell.api.run
    ifc = run("project.create_file", version="IFC4")
    run("root.create_entity", ifc, ifc_class="IfcProject", name="P")
    run("unit.assign_unit", ifc, units=[run("unit.add_si_unit", ifc, unit_type="LENGTHUNIT")])
    site = run("root.create_entity", ifc, ifc_class="IfcSite", name="S")
    building = run("root.create_entity", ifc, ifc_class="IfcBuilding", name="B")
    storey = run("root.create_entity", ifc, ifc_class="IfcBuildingStorey", name="G")
    run("aggregate.assign_object", ifc, products=[site], relating_object=ifc.by_type("IfcProject")[0])
    run("aggregate.assign_object", ifc, products=[building], relating_object=site)
    run("aggregate.assign_object", ifc, products=[storey], relating_object=building)
    pipe = run("root.create_entity", ifc, ifc_class="IfcPipeSegment", name="pipe")
    valve = run("root.create_entity", ifc, ifc_class="IfcValve", name="valve")
    valve.PredefinedType = "ISOLATING"
    heater = run("root.create_entity", ifc, ifc_class="IfcSpaceHeater", name="heater")
    run("spatial.assign_container", ifc, products=[pipe, valve, heater], relating_structure=storey)

    def port(element):
        return run("system.add_port", ifc, element=element)

    out_of_pipe, into_valve, out_of_valve, into_heater = port(pipe), port(valve), port(valve), port(heater)
    port(heater)                                             # joined to nothing
    run("system.connect_port", ifc, port1=out_of_pipe, port2=into_valve)
    run("system.connect_port", ifc, port1=out_of_valve, port2=into_heater)
    # Set after connecting: connect_port writes its own directions.
    out_of_pipe.FlowDirection, into_valve.FlowDirection = "SOURCE", "SINK"
    out_of_valve.FlowDirection, into_heater.FlowDirection = "SOURCEANDSINK", "SOURCEANDSINK"
    path = tmp_path / "mep.ifc"
    ifc.write(str(path))

    source = read_ifc(path, "mep", with_geometry=False)
    connected = [r for r in source.relations if r["type"] == "connected_to"]
    stated = next(r for r in connected if r["detail"]["flow"] == "source_to_target")
    assert (stated["source"], stated["target"]) == (f"ifc:{pipe.GlobalId}", f"ifc:{valve.GlobalId}")
    other = next(r for r in connected if r["detail"]["flow"] == "not_stated")
    assert {other["source"], other["target"]} == {f"ifc:{valve.GlobalId}", f"ifc:{heater.GlobalId}"}
    assert all(r["value_source"] == "design" and r["basis"] == "IfcRelConnectsPorts" for r in connected)

    entities = {e["entity_id"]: e for e in source.entities}
    assert entities[f"ifc:{heater.GlobalId}"]["ports"] == {"count": 2, "unconnected": 1}
    assert entities[f"ifc:{valve.GlobalId}"]["ports"] == {"count": 2, "unconnected": 0}

    dataset = merge([source], "t", "T")
    report = validate(dataset)
    assert report.error_count == 0, report.errors
    assert report.counts["warning:port_joined_to_nothing"] == 1
    result = services.isolate(dataset, f"ifc:{heater.GlobalId}")
    assert [v["entity_id"] for v in result["valves"]] == [f"ifc:{valve.GlobalId}"]
