"""A small building written with IfcOpenShell, so the tests need no model file.

Two storeys, one room, a wall with a door in it, and a pipe that belongs to a system.
`length_prefix` makes the same building in millimetres, which is how the services model
of a real project often arrives next to an architectural model in metres.
"""
from __future__ import annotations

import ifcopenshell
import ifcopenshell.api
import numpy
import pytest


def make_building(path, length_prefix: str | None = None, with_services: bool = False, storey_names=("Ground", "First")):
    scale = 1000.0 if length_prefix == "MILLI" else 1.0
    run = ifcopenshell.api.run
    ifc = run("project.create_file", version="IFC4")
    run("root.create_entity", ifc, ifc_class="IfcProject", name="Test project")
    length = run("unit.add_si_unit", ifc, unit_type="LENGTHUNIT", prefix=length_prefix)
    area = run("unit.add_si_unit", ifc, unit_type="AREAUNIT")
    run("unit.assign_unit", ifc, units=[length, area])
    run("context.add_context", ifc, context_type="Model")

    site = run("root.create_entity", ifc, ifc_class="IfcSite", name="Site")
    building = run("root.create_entity", ifc, ifc_class="IfcBuilding", name="Building")
    run("aggregate.assign_object", ifc, products=[site], relating_object=ifc.by_type("IfcProject")[0])
    run("aggregate.assign_object", ifc, products=[building], relating_object=site)

    storeys = []
    for name, elevation in zip(storey_names, (0.0, 3.5)):
        storey = run("root.create_entity", ifc, ifc_class="IfcBuildingStorey", name=name)
        storey.Elevation = elevation * scale
        run("aggregate.assign_object", ifc, products=[storey], relating_object=building)
        storeys.append(storey)
    ground = storeys[0]

    def place(product, x, y, z):
        matrix = numpy.eye(4)
        matrix[:3, 3] = (x * scale, y * scale, z * scale)
        run("geometry.edit_object_placement", ifc, product=product, matrix=matrix, is_si=False)

    made = {"ifc": ifc, "storeys": storeys}
    if not with_services:
        room = run("root.create_entity", ifc, ifc_class="IfcSpace", name="101")
        room.LongName = "Office"
        run("aggregate.assign_object", ifc, products=[room], relating_object=ground)
        quantities = run("pset.add_qto", ifc, product=room, name="Qto_SpaceBaseQuantities")
        run("pset.edit_qto", ifc, qto=quantities, properties={"NetFloorArea": 12.5, "Height": 2.7 * scale})

        wall = run("root.create_entity", ifc, ifc_class="IfcWall", name="Wall A")
        door = run("root.create_entity", ifc, ifc_class="IfcDoor", name="Door 101")
        door.OverallWidth, door.OverallHeight = 0.9 * scale, 2.1 * scale
        opening = run("root.create_entity", ifc, ifc_class="IfcOpeningElement", name="Opening")
        run("spatial.assign_container", ifc, products=[wall, door], relating_structure=ground)
        ifc.create_entity(
            "IfcRelVoidsElement", GlobalId=ifcopenshell.guid.new(), RelatingBuildingElement=wall, RelatedOpeningElement=opening
        )
        ifc.create_entity(
            "IfcRelFillsElement", GlobalId=ifcopenshell.guid.new(), RelatingOpeningElement=opening, RelatedBuildingElement=door
        )
        place(door, 12.5, 8.3, 0.0)
        pset = run("pset.add_pset", ifc, product=wall, name="Pset_WallCommon")
        run("pset.edit_pset", ifc, pset=pset, properties={"IsExternal": True, "LoadBearing": False})
        proxy = run("root.create_entity", ifc, ifc_class="IfcBuildingElementProxy", name="Bike stand")
        run("spatial.assign_container", ifc, products=[proxy], relating_structure=room)
        made.update(room=room, wall=wall, door=door, proxy=proxy)
    else:
        pipe = run("root.create_entity", ifc, ifc_class="IfcPipeSegment", name="Pipe 1")
        valve = run("root.create_entity", ifc, ifc_class="IfcValve", name="Valve 1")
        run("spatial.assign_container", ifc, products=[pipe, valve], relating_structure=ground)
        place(pipe, 3.0, 4.0, 2.5)
        system = run("system.add_system", ifc, ifc_class="IfcSystem")
        system.Name = "Heating supply"
        run("system.assign_system", ifc, products=[pipe, valve], system=system)
        port = run("root.create_entity", ifc, ifc_class="IfcDistributionPort", name="Port")
        made.update(pipe=pipe, valve=valve, system=system, port=port)

    ifc.write(str(path))
    return made


@pytest.fixture
def architecture(tmp_path):
    path = tmp_path / "arc.ifc"
    return path, make_building(path)


@pytest.fixture
def services_mm(tmp_path):
    path = tmp_path / "heating.ifc"
    return path, make_building(path, length_prefix="MILLI", with_services=True, storey_names=("EG", "OG1"))
