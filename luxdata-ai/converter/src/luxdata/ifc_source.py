"""Read one IFC file into records.

What is read is what the file states: its spatial tree, the storey each object is filed
under, the objects' own identifiers, sizes, materials and a few common properties, and
the relations IFC records explicitly. What has to be worked out from geometry (which
rooms a door joins, where its hinges are) is left to modules of its own and carries
value_source "inferred".

Lengths are converted to metres with the file's own unit, because two files of the same
building routinely disagree: the architectural model in metres, the services in
millimetres.
"""
from __future__ import annotations

import math
import multiprocessing
from pathlib import Path

import ifcopenshell
import ifcopenshell.geom
import numpy
import ifcopenshell.util.element as element_util
import ifcopenshell.util.placement as placement_util
import ifcopenshell.util.system as system_util
import ifcopenshell.util.unit as unit_util

from . import model, openings, space_graph
from .model import SourceModel, sha256_of
from .vocabulary import IFC_SKIPPED, classify_ifc

SPACE_KINDS = {"IfcSite": "site", "IfcBuilding": "building", "IfcBuildingStorey": "storey", "IfcSpace": "room"}

# Pset_<Something>Common carries the same three facts for most element classes.
COMMON_PROPERTIES = {"IsExternal": "is_external", "LoadBearing": "load_bearing", "FireRating": "fire_rating"}


def ifc_id(entity) -> str:
    return f"ifc:{entity.GlobalId}"


def read_ifc(path: Path, source_id: str, with_geometry: bool = True, rights: dict | None = None) -> SourceModel:
    ifc = ifcopenshell.open(str(path))
    to_m = float(unit_util.calculate_unit_scale(ifc))
    try:
        area_to_m2 = float(unit_util.calculate_unit_scale(ifc, "AREAUNIT"))
    except Exception:  # a file without an area unit: its areas are in squared length units
        area_to_m2 = to_m * to_m

    projects = ifc.by_type("IfcProject")
    applications = ifc.by_type("IfcApplication")
    rights = rights or {}
    result = SourceModel(
        manifest={
            "source_id": source_id,
            "type": "IFC",
            "schema": ifc.schema,
            "file": path.name,
            "sha256": sha256_of(path),
            "application": applications[0].ApplicationFullName if applications else None,
            "project_key": projects[0].GlobalId if projects else None,
            "length_unit_to_m": to_m,
            "license": rights.get("license"),
            "rights_holder": rights.get("rights_holder"),
            "origin_url": rights.get("origin_url"),
        }
    )

    def ref(entity) -> dict:
        return model.source_ref(source_id, "IFC", entity.is_a(), entity.GlobalId, entity.Name)

    spatial = [e for name in SPACE_KINDS for e in ifc.by_type(name, include_subtypes=False)]
    elements = [e for e in ifc.by_type("IfcElement") if not any(e.is_a(skip) for skip in IFC_SKIPPED)]
    boxes, meshes, solids = _shapes(ifc, [*elements, *ifc.by_type("IfcSpace")]) if with_geometry else ({}, {}, {})
    if with_geometry:
        missing = sum(1 for e in elements if e.id() not in boxes)
        if missing:
            result.notes.append(f"{source_id}: {missing} of {len(elements)} objects have no geometry that could be read")

    def geometry(entity) -> dict | None:
        position = _position(entity, to_m)
        found = boxes.get(entity.id())
        if found:
            return model.box(position, found[0], found[1])
        return None

    footprints: list[space_graph.Footprint] = []

    # ---- spaces -------------------------------------------------------------------------
    for entity in spatial:
        kind = SPACE_KINDS[entity.is_a()]
        parent = element_util.get_aggregate(entity)
        record: dict = {
            "space_id": ifc_id(entity),
            "kind": kind,
            "name": entity.Name,
            "long_name": getattr(entity, "LongName", None),
            "parent": ifc_id(parent) if parent is not None and parent.is_a() in SPACE_KINDS else None,
            "source": ref(entity),
            "geometry": geometry(entity) if kind == "room" else None,
        }
        if kind == "room" and with_geometry:
            mesh = meshes.get(entity.id())
            footprint = space_graph.footprint_of(record["space_id"], *mesh) if mesh else None
            if footprint is not None and footprint.loops:
                footprints.append(footprint)
                record["footprint"] = {
                    "frame_id": model.FRAME,
                    "z_m": model.round_m(footprint.z_min),
                    "loops_m": [[[model.round_m(x), model.round_m(y)] for x, y in loop] for loop in footprint.loops],
                    "value_source": "design",
                }
            else:
                record["footprint"] = None
        if kind == "storey":
            elevation = entity.Elevation
            record["elevation_m"] = model.sourced(
                None if elevation is None else model.round_m(elevation * to_m), "design", "IfcBuildingStorey.Elevation"
            )
        if kind == "room":
            psets = element_util.get_psets(entity)
            quantities = psets.get("Qto_SpaceBaseQuantities", {})
            area = quantities.get("NetFloorArea")
            height = quantities.get("Height")
            record["area_m2"] = model.sourced(
                None if area is None else round(float(area) * area_to_m2, 3), "design", "Qto_SpaceBaseQuantities.NetFloorArea"
            )
            record["height_m"] = model.sourced(
                None if height is None else model.round_m(float(height) * to_m), "design", "Qto_SpaceBaseQuantities.Height"
            )
            external = psets.get("Pset_SpaceCommon", {}).get("IsExternal")
            record["is_external"] = model.sourced(
                external if isinstance(external, bool) else None, "design", "Pset_SpaceCommon.IsExternal"
            )
        result.spaces.append(record)
        if record["parent"]:
            result.relations.append(model.relation("contains", record["parent"], record["space_id"], "IfcRelAggregates"))

    # ---- entities -----------------------------------------------------------------------
    for entity in elements:
        dataset_class, domain = classify_ifc(entity)
        element_type = element_util.get_type(entity)
        container = element_util.get_container(entity)
        storey = _storey_of(container)
        record = {
            "entity_id": ifc_id(entity),
            "name": entity.Name,
            "source": ref(entity),
            "semantic": {
                "class": dataset_class,
                "domain": domain,
                "source_class": entity.is_a(),
                "predefined_type": _predefined_type(entity),
                "type_name": element_type.Name if element_type is not None else None,
            },
            "storey": ifc_id(storey) if storey is not None else None,
            "geometry": geometry(entity),
        }
        dimensions = _dimensions(entity, to_m)
        if dimensions:
            record["dimensions"] = dimensions
        materials = sorted({m.Name for m in element_util.get_materials(entity) if getattr(m, "Name", None)})
        if materials:
            record["materials"] = [{"name": name, "value_source": "design"} for name in materials]
        properties = _common_properties(entity)
        if properties:
            record["properties"] = properties
        if entity.is_a("IfcDoor") and entity.id() in meshes:
            operation, basis = _operation(entity, element_type)
            record["opening"] = openings.opening_of(
                operation, basis, *meshes[entity.id()], placement_m(entity, to_m), solids[entity.id()]
            )
        result.entities.append(record)

        if container is not None and container.is_a() in SPACE_KINDS:
            result.relations.append(
                model.relation("contains", ifc_id(container), record["entity_id"], "IfcRelContainedInSpatialStructure")
            )
        whole = element_util.get_aggregate(entity)
        if whole is not None and whole.is_a("IfcElement"):
            result.relations.append(model.relation("part_of", record["entity_id"], ifc_id(whole), "IfcRelAggregates"))
        host = _host_of(entity)
        if host is not None:
            result.relations.append(
                model.relation("hosted_by", record["entity_id"], ifc_id(host), "IfcRelFillsElement, IfcRelVoidsElement")
            )

    # ---- systems ------------------------------------------------------------------------
    kept = {record["entity_id"] for record in result.entities}
    for system in ifc.by_type("IfcSystem"):
        system_id = ifc_id(system)
        result.entities.append(
            {
                "entity_id": system_id,
                "name": system.Name,
                "source": ref(system),
                "semantic": {
                    "class": "System",
                    "domain": "system",
                    "source_class": system.is_a(),
                    "predefined_type": _predefined_type(system),
                    "type_name": None,
                },
                "storey": None,
                "geometry": None,
            }
        )
        for member in system_util.get_system_elements(system):
            member_id = f"ifc:{member.GlobalId}"
            if member_id in kept:
                result.relations.append(model.relation("member_of", member_id, system_id, "IfcRelAssignsToGroup"))

    # ---- building services: what is joined to what at the ports ----------------------------
    by_key = {record["source"]["key"]: record for record in result.entities}
    owner: dict[int, dict] = {}
    port_ids: dict[str, list[int]] = {}
    for entity in elements:
        ports = system_util.get_ports(entity)
        if ports:
            record = by_key[entity.GlobalId]
            port_ids[record["entity_id"]] = [port.id() for port in ports]
            for port in ports:
                owner[port.id()] = record
    joined_ports: set[int] = set()
    for connection in ifc.by_type("IfcRelConnectsPorts"):
        first, second = connection.RelatingPort, connection.RelatedPort
        joined_ports.update((first.id(), second.id()))
        a, b = owner.get(first.id()), owner.get(second.id())
        if a is None or b is None or a is b:
            continue
        directions = (getattr(first, "FlowDirection", None), getattr(second, "FlowDirection", None))
        if directions == ("SOURCE", "SINK"):
            source, target, flow = a, b, "source_to_target"
        elif directions == ("SINK", "SOURCE"):
            source, target, flow = b, a, "source_to_target"
        else:
            source, target = sorted((a, b), key=lambda record: record["entity_id"])
            flow = "not_stated"
        relation = model.relation("connected_to", source["entity_id"], target["entity_id"], "IfcRelConnectsPorts")
        relation["detail"] = {"flow": flow}
        result.relations.append(relation)
    for entity_id, ids in port_ids.items():
        by_key[entity_id[4:]]["ports"] = {"count": len(ids), "unconnected": sum(1 for i in ids if i not in joined_ports)}

    # ---- which rooms the doors and stairs join -------------------------------------------
    if footprints:
        doors = {ifc_id(e): meshes[e.id()][0] for e in elements if e.is_a("IfcDoor") and e.id() in meshes}
        door_relations, joined = space_graph.connect_doors(doors, footprints)
        vertical = {}
        for entity in elements:
            if not any(entity.is_a(name) for name in space_graph.VERTICAL_CLASSES):
                continue
            # A stair is usually an assembly with no body of its own: its flights and landings have it.
            parts = [entity, *element_util.get_decomposition(entity)]
            verts = [meshes[p.id()][0] for p in parts if p.id() in meshes]
            if verts:
                vertical[ifc_id(entity)] = numpy.vstack(verts)
        result.relations.extend(door_relations)
        result.relations.extend(space_graph.connect_vertical(vertical, footprints))
        blockers = [
            (record["geometry"]["bbox_min_m"], record["geometry"]["bbox_max_m"])
            for record in result.entities
            if record["geometry"] and record["semantic"]["class"] in space_graph.BLOCKING_CLASSES
        ]
        result.relations.extend(space_graph.open_passages(footprints, blockers))
        result.has_space_graph = True
        unjoined = sum(1 for count in joined.values() if count == 0)
        if unjoined:
            result.notes.append(f"{source_id}: {unjoined} of {len(joined)} doors could not be placed at the edge of any room")

    result.georeference = _georeference(ifc, to_m)
    return result


def _storey_of(container):
    """The storey a spatial container belongs to: itself, or the storey above a room."""
    seen = 0
    while container is not None and seen < 8:
        if container.is_a("IfcBuildingStorey"):
            return container
        container = element_util.get_aggregate(container)
        seen += 1
    return None


def _predefined_type(entity) -> str | None:
    value = getattr(entity, "PredefinedType", None)
    if value in (None, "NOTDEFINED"):
        return None
    if value == "USERDEFINED":
        return getattr(entity, "ObjectType", None) or "USERDEFINED"
    return str(value)


def _dimensions(entity, to_m: float) -> dict:
    """Overall width and height, where the class has them (doors and windows)."""
    result = {}
    for attribute, key in (("OverallWidth", "width_m"), ("OverallHeight", "height_m")):
        if hasattr(entity, attribute):
            value = getattr(entity, attribute)
            result[key] = model.sourced(
                None if value is None else model.round_m(value * to_m), "design", f"{entity.is_a()}.{attribute}"
            )
    return result


def _common_properties(entity) -> dict:
    found: dict = {}
    for pset_name, values in element_util.get_psets(entity, psets_only=True).items():
        if not (pset_name.startswith("Pset_") and pset_name.endswith("Common")):
            continue
        for ifc_name, key in COMMON_PROPERTIES.items():
            value = values.get(ifc_name)
            if isinstance(value, (bool, int, float, str)) and value != "":
                found[key] = model.sourced(value, "design", f"{pset_name}.{ifc_name}")
    return found


def _host_of(entity):
    """The element whose opening this door or window fills."""
    for fills in getattr(entity, "FillsVoids", None) or ():
        opening = fills.RelatingOpeningElement
        for voids in getattr(opening, "VoidsElements", None) or ():
            return voids.RelatingBuildingElement
    return None


def _operation(door, door_type) -> tuple[str | None, str]:
    """How the door opens: its own statement, else its type's (the only place IFC2X3 has it)."""
    for holder in (door, door_type):
        value = getattr(holder, "OperationType", None)
        if value not in (None, "NOTDEFINED"):
            return str(value), f"{holder.is_a()}.OperationType"
    return None, ""


def placement_m(entity, to_m: float) -> numpy.ndarray:
    """The object's placement as a 4x4 matrix, in metres."""
    placement = getattr(entity, "ObjectPlacement", None)
    matrix = numpy.eye(4) if placement is None else numpy.array(placement_util.get_local_placement(placement), dtype=float)
    matrix[:3, 3] *= to_m
    return matrix


def _position(entity, to_m: float):
    placement = getattr(entity, "ObjectPlacement", None)
    if placement is None:
        return None
    matrix = placement_util.get_local_placement(placement)
    return [float(matrix[i][3]) * to_m for i in range(3)]


def _shapes(ifc, products) -> tuple[dict[int, tuple[list[float], list[float]]], dict[int, tuple], dict]:
    """World-space boxes in metres by STEP id, for the products that have a body.

    The meshes (vertices and triangles) are kept as well for the classes the space graph
    reads: rooms, doors, and stairs with their parts. Keeping every mesh would hold the
    whole building in memory for nothing. For a door, the solid each triangle belongs to is
    kept too: it is what tells a leaf from its frame.
    """
    wanted = [p for p in products if getattr(p, "Representation", None) is not None]
    if not wanted:
        return {}, {}, {}
    keep_mesh = {
        p.id() for p in wanted
        if p.is_a("IfcSpace") or p.is_a("IfcDoor") or p.is_a("IfcStairFlight") or p.is_a("IfcSlab")
        or p.is_a("IfcRampFlight") or any(p.is_a(name) for name in space_graph.VERTICAL_CLASSES)
    }
    doors = {p.id() for p in wanted if p.is_a("IfcDoor")}
    meshes: dict[int, tuple] = {}
    solids: dict[int, numpy.ndarray] = {}
    boxes: dict[int, tuple[list[float], list[float]]] = {}
    for shape in shapes_of(ifc, wanted):
        verts = shape.geometry.verts
        if verts:
            xs, ys, zs = verts[0::3], verts[1::3], verts[2::3]
            boxes[shape.id] = ([min(xs), min(ys), min(zs)], [max(xs), max(ys), max(zs)])
            if shape.id in keep_mesh:
                meshes[shape.id] = (
                    numpy.array(verts, dtype=float).reshape(-1, 3),
                    numpy.array(shape.geometry.faces, dtype=int).reshape(-1, 3),
                )
            if shape.id in doors:
                solids[shape.id] = numpy.array(shape.geometry.item_ids, dtype=int)
    return boxes, meshes, solids


def shapes_of(ifc, products):
    """The products' shapes one by one, in metres and in the file's world coordinates."""
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    iterator = ifcopenshell.geom.iterator(settings, ifc, max(1, multiprocessing.cpu_count() - 1), include=products)
    if not iterator.initialize():
        return
    while True:
        yield iterator.get()
        if not iterator.next():
            return


def _georeference(ifc, to_m: float) -> dict | None:
    sites = ifc.by_type("IfcSite")
    site = sites[0] if sites else None
    latitude = _degrees(getattr(site, "RefLatitude", None)) if site else None
    longitude = _degrees(getattr(site, "RefLongitude", None)) if site else None
    elevation = getattr(site, "RefElevation", None) if site else None
    north = None
    for context in ifc.by_type("IfcGeometricRepresentationContext", include_subtypes=False):
        direction = getattr(context, "TrueNorth", None)
        if direction is not None:
            x, y = direction.DirectionRatios[0], direction.DirectionRatios[1]
            north = round(math.degrees(math.atan2(-x, y)), 4) + 0.0  # + 0.0: never write -0.0
            break
    if latitude is None and longitude is None and elevation is None and north is None:
        return None
    return {
        "latitude_deg": latitude,
        "longitude_deg": longitude,
        "elevation_m": None if elevation is None else model.round_m(elevation * to_m),
        "true_north_deg": north,
        "value_source": "design",
        "basis": "IfcSite.RefLatitude, RefLongitude, RefElevation; IfcGeometricRepresentationContext.TrueNorth",
    }


def _degrees(compound) -> float | None:
    """IFC's (degrees, minutes, seconds, millionths of a second) as decimal degrees."""
    if not compound:
        return None
    parts = list(compound) + [0, 0, 0, 0]
    value = abs(parts[0]) + abs(parts[1]) / 60 + (abs(parts[2]) + abs(parts[3]) / 1_000_000) / 3600
    negative = any(p < 0 for p in parts[:4])
    return round(-value if negative else value, 7)
