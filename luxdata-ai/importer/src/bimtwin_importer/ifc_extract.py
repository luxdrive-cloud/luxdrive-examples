"""IFC files to the importer's inputs, so that a building without Revit becomes a twin.

    python -m bimtwin_importer from-ifc -o data/digital-hub --title "Digital Hub" \
        --services heating.ifc plumbing.ifc ventilation.ifc --architecture arc.ifc
    python -m bimtwin_importer build --manifest data/digital-hub/models.json -m mapping/digital_hub_mapping.toml \
        -o data/digital-hub/twin/twin_model.json
    python -m bimtwin_importer viewer data/digital-hub/twin/twin_model.json -o data/digital-hub/twin/viewer_model.json

It writes what the Revit add-in writes, in the same shapes, so `build` and `viewer` run unchanged:

  extract/mep.json, extract/arc.json   model extracts (bimtwin_export_model): assets, edges, systems, quality
  extract/arc_rooms.json               the rooms (IfcSpace) of the architecture model
  geometry/<set>.glb                   one GLB per model and storey band, glTF Y-up in metres, every node stamped
  geometry/<set>_ids.json              what tools/glb_element_ids.py would read back out of it
  geometry/_bands.json, models.json    the storey bands and the build plan

How the IFC maps onto the Revit shapes:

  uniqueId        the IFC GlobalId: the persistent key, as Revit's UniqueId is.
  elementId       document number x 10,000,000 + the STEP id. STEP ids restart in every file, and the build refuses
                  two documents whose ids overlap, because the viewer would then draw one element for both.
  category        the IFC class without "Ifc"; builtInCategory is the IFC class.
  family, type    "<IFC class>.<PredefinedType>" and the type object's name, so that mapping rules can match on the
                  class rather than on names in the model's own language.
  systemName, systemClassification
                  what Revit wrote into the IFC (property set HLS: Systemname, Systemklassifizierung, as Revit's
                  German export names them), else the name of the IfcSystem the element is assigned to.
  edges           IfcRelConnectsPorts. A connection from a SOURCE port to a SINK port has its direction; any other
                  is Bidirectional, as in luxdata's own reading of the ports.
  revision stamp  versionGuid is the SHA-256 of the file(s), written into both the extract and every GLB, so the
                  build can tell that geometry and data come from the same files.

Needs IfcOpenShell and numpy (the converter's environment); the rest of the importer does not.
"""

from __future__ import annotations

import hashlib
import json
import math
import multiprocessing
import struct
from collections import Counter, defaultdict
from pathlib import Path

ID_STRIDE = 10_000_000
CURVES = ("IfcPipeSegment", "IfcDuctSegment", "IfcCableCarrierSegment", "IfcCableSegment")
SKIP = ("IfcOpeningElement", "IfcVirtualElement", "IfcFeatureElement", "IfcSpatialElement")
SYSTEM_PSET = "HLS"
# A storey's elevation is its floor level, and what hangs under the next floor (ducts, pipes, lamps) belongs to the
# storey below; so a band runs from its own floor to this far under the next one, which leaves the next floor's slab
# with that floor.
SLAB_ALLOWANCE_MM = 400.0


def _sha256(paths: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in paths:
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _document(title: str, paths: list[Path], project) -> dict:
    return {
        "title": title,
        "path": ", ".join(p.name for p in paths),
        "projectInfoUniqueId": project.GlobalId if project else None,
        "versionGuid": _sha256(paths),
        "numberOfSaves": 0,
        "isModified": False,
        "source": "IFC",
        "note": "versionGuid is the SHA-256 of the IFC file(s); geometry and data from the same files carry the same one.",
    }


def _text(value) -> str | None:
    if value is None or isinstance(value, (list, tuple, dict)):
        return None
    text = str(value)
    return text[:120]


class Document:
    """One IFC file and what it contributes: elements, their meshes, their storeys."""

    def __init__(self, number: int, path: Path):
        import ifcopenshell
        import ifcopenshell.util.element as element_util
        import ifcopenshell.util.unit as unit_util
        self.number, self.path = number, path
        self.ifc = ifcopenshell.open(str(path))
        self.util = element_util
        self.scale_mm = unit_util.calculate_unit_scale(self.ifc) * 1000.0
        self.elements = [e for e in self.ifc.by_type("IfcElement") if not any(e.is_a(s) for s in SKIP)]

    def element_id(self, entity) -> int:
        return self.number * ID_STRIDE + entity.id()

    def storey(self, entity) -> str | None:
        container = self.util.get_container(entity)
        while container is not None and not container.is_a("IfcBuildingStorey"):
            container = self.util.get_aggregate(container) if not container.is_a("IfcBuilding") else None
        return container.Name if container is not None else None


def meshes(document: Document, entities) -> dict[int, tuple]:
    """STEP id -> (vertices in metres, model axes, n x 3; triangles, m x 3; normals, n x 3, or None).

    IfcOpenShell leaves vertices unwelded along sharp edges, so its normals give flat faces where the shape has an
    edge and smooth ones round a pipe."""
    import ifcopenshell.geom
    import numpy
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    out = {}
    if not entities:
        return out
    iterator = ifcopenshell.geom.iterator(settings, document.ifc, max(multiprocessing.cpu_count() - 1, 1), include=list(entities))
    if iterator.initialize():
        while True:
            shape = iterator.get()
            verts = numpy.asarray(shape.geometry.verts, dtype=numpy.float64).reshape(-1, 3)
            faces = numpy.asarray(shape.geometry.faces, dtype=numpy.uint32).reshape(-1, 3)
            normals = numpy.asarray(shape.geometry.normals, dtype=numpy.float64).reshape(-1, 3)
            if len(faces):
                used = sorted(set(int(i) for i in shape.geometry.material_ids if i >= 0))
                styles = [_style(document, shape.geometry.materials[i]) for i in used]
                out[shape.id] = (verts, faces, normals if len(normals) == len(verts) else None,
                                 [m for m in styles if m is not None])
            if not iterator.next():
                break
    return out


def _style(document: "Document", material) -> dict | None:
    """One surface style as the Revit extract's material table has it: id, name, colour 0-255, transparency 0-100."""
    name = getattr(material, "name", "") or ""
    try:
        step = int(name.rsplit("-", 1)[1])
    except (IndexError, ValueError):
        return None
    label = name
    try:
        owners = [o for o in document.ifc.get_inverse(document.ifc.by_id(step)) if o.is_a("IfcSurfaceStyle")]
        if owners and owners[0].Name:
            label = owners[0].Name
    except RuntimeError:
        pass
    diffuse = material.diffuse
    rgb = [diffuse.r(), diffuse.g(), diffuse.b()] if hasattr(diffuse, "r") else list(diffuse)
    transparency = float(getattr(material, "transparency", 0.0) or 0.0)
    return {"id": document.number * ID_STRIDE + step, "name": label, "class": "IfcSurfaceStyle",
            "color": {"r": round(rgb[0] * 255), "g": round(rgb[1] * 255), "b": round(rgb[2] * 255)},
            "transparency": round(transparency * 100)}


def _box(verts) -> tuple[dict, dict]:
    low, high = verts.min(axis=0) * 1000.0, verts.max(axis=0) * 1000.0
    box = {"min": dict(zip("xyz", map(lambda v: round(float(v), 1), low))),
           "max": dict(zip("xyz", map(lambda v: round(float(v), 1), high)))}
    centre = dict(zip("xyz", map(lambda v: round(float(v), 1), (low + high) / 2)))
    return box, centre


def _system_of(document: Document, entity, groups: dict[int, str]) -> tuple[str | None, str | None]:
    props = document.util.get_psets(entity).get(SYSTEM_PSET, {})
    name = _text(props.get("Systemname")) or groups.get(entity.id())
    return name, _text(props.get("Systemklassifizierung"))


def _parameters(document: Document, entity) -> dict:
    flat = {"IfcGUID": entity.GlobalId}
    for pset, props in document.util.get_psets(entity).items():
        for key, value in props.items():
            if key == "id":
                continue
            text = _text(value)
            if text not in (None, ""):
                flat[f"{pset}.{key}"] = text
    return flat


def _asset(document: Document, entity, mesh, groups) -> dict:
    kind = entity.is_a()
    element_type = document.util.get_type(entity)
    predefined = getattr(entity, "PredefinedType", None)
    if predefined in (None, "NOTDEFINED", "USERDEFINED") and element_type is not None:
        predefined = getattr(element_type, "PredefinedType", None)
    family = kind + (f".{predefined}" if predefined not in (None, "NOTDEFINED", "USERDEFINED") else "")
    system_name, classification = _system_of(document, entity, groups)
    asset = {
        "uniqueId": entity.GlobalId,
        "elementId": document.element_id(entity),
        "name": entity.Name or kind[3:],
        "category": kind[3:],
        "builtInCategory": kind,
        "family": family,
        "type": (element_type.Name if element_type is not None else None) or entity.ObjectType or kind[3:],
        "level": document.storey(entity),
        "isCurve": kind in CURVES,
        "systemName": system_name,
        "systemClassification": classification,
        "parameters": _parameters(document, entity),
        "document": document.path.name,
    }
    if mesh is not None:
        asset["boundingBox"], asset["location"] = _box(mesh[0])
    return asset


def _groups(document: Document) -> dict[int, str]:
    """STEP id of an element -> the name of the IfcSystem it is assigned to."""
    out = {}
    for rel in document.ifc.by_type("IfcRelAssignsToGroup"):
        group = rel.RelatingGroup
        if group.is_a("IfcSystem"):
            for obj in rel.RelatedObjects:
                out.setdefault(obj.id(), group.Name)
    return out


def source_category(parameters: dict) -> str | None:
    """The category the authoring tool gave the element, when the IFC records it (Revit writes "Kategorie" or
    "Category" into a property set). The IFC class alone cannot tell a parking space from a desk: both are proxies."""
    for key, value in parameters.items():
        if key.rsplit(".", 1)[-1] in ("Kategorie", "Category") and value:
            return str(value)
    return None


def extract(documents: list[Document], title: str, with_edges: bool,
            exclude_categories: tuple[str, ...] = ()) -> tuple[dict, dict[tuple[int, int], tuple]]:
    """The extract of one model made of one or more IFC files, and the meshes of its elements.

    Elements whose source category is in `exclude_categories` (the site round a building: topography, parking,
    planting) are left out of both, and counted in quality.excludedByCategory."""
    import ifcopenshell.util.system as system_util
    assets, edges, systems, all_meshes = [], [], [], {}
    excluded = Counter()
    material_table: dict[int, dict] = {}
    with_connectors = connected = open_ports = 0
    for document in documents:
        groups = _groups(document)
        found = meshes(document, document.elements)
        by_id = {}
        for entity in document.elements:
            mesh = found.get(entity.id())
            asset = _asset(document, entity, mesh, groups)
            if mesh is not None:
                for style in mesh[3]:
                    material_table[style["id"]] = style
                asset["materialIds"] = [style["id"] for style in mesh[3]]
            category = source_category(asset["parameters"])
            if category in exclude_categories:
                excluded[category] += 1
                continue
            assets.append(asset)
            by_id[entity.id()] = asset
            if mesh is not None:
                all_meshes[(document.number, entity.id())] = mesh
        if not with_edges:
            continue
        owner, joined = {}, set()
        for entity in document.elements:
            if entity.id() not in by_id:
                continue
            ports = system_util.get_ports(entity)
            if ports:
                with_connectors += 1
            for port in ports:
                owner[port.id()] = entity.id()
        touched = set()
        for connection in document.ifc.by_type("IfcRelConnectsPorts"):
            first, second = connection.RelatingPort, connection.RelatedPort
            joined.update((first.id(), second.id()))
            a, b = owner.get(first.id()), owner.get(second.id())
            if a is None or b is None or a == b:
                continue
            directions = (getattr(first, "FlowDirection", None), getattr(second, "FlowDirection", None))
            flow = {("SOURCE", "SINK"): "Out", ("SINK", "SOURCE"): "In"}.get(directions, "Bidirectional")
            source, target = by_id[a], by_id[b]
            duct = any(x["builtInCategory"].startswith(("IfcDuct", "IfcAirTerminal", "IfcDamper", "IfcFan"))
                       for x in (source, target))
            edges.append({"fromElementId": source["elementId"], "toElementId": target["elementId"],
                          "fromUniqueId": source["uniqueId"], "toUniqueId": target["uniqueId"],
                          "domain": "DomainHvac" if duct else "DomainPiping",
                          "systemName": source["systemName"] or target["systemName"], "flowDirection": flow})
            touched.update((a, b))
        connected += len(touched)
        open_ports += sum(1 for port in owner if port not in joined)
        for system in document.ifc.by_type("IfcSystem"):
            members = [by_id[m.id()] for m in system_util.get_system_elements(system) if m.id() in by_id]
            kinds = Counter(m["systemClassification"] for m in members if m["systemClassification"])
            systems.append({"uniqueId": system.GlobalId, "elementId": document.element_id(system), "name": system.Name,
                            "category": system.is_a(), "classification": kinds.most_common(1)[0][0] if kinds else None,
                            "memberCount": len(members),
                            "members": [{"uniqueId": m["uniqueId"], "elementId": m["elementId"], "name": m["name"],
                                         "category": m["category"]} for m in members],
                            "membersTruncated": False, "baseEquipment": None})
    payload = {
        "document": _document(title, [d.path for d in documents], documents[0].ifc.by_type("IfcProject")[0]),
        "units": "millimetres (IFC length unit converted)",
        "filters": {"source": "IFC", "files": [d.path.name for d in documents]},
        "counts": {"assets": len(assets), "edges": len(edges), "systems": len(systems)},
        "systems": systems,
        "assets": assets,
        "edges": edges,
        # The surface styles the elements' geometry wears, shaped like the add-in's material table, so that build
        # gives the viewer its material palette and finds the glazing (transparency > 0).
        "materials": sorted(material_table.values(), key=lambda m: m["id"]),
        "quality": {
            "assetsExported": len(assets),
            "elementsWithConnectors": with_connectors,
            "elementsConnectedToSomething": connected,
            "isolatedElementCount": max(with_connectors - connected, 0),
            "openConnectors": open_ports,
            "assetsWithoutSystemName": sum(1 for a in assets if with_edges and not a["systemName"]),
            "excludedByCategory": dict(excluded.most_common()),
        },
    }
    return payload, all_meshes


def rooms(document: Document) -> dict:
    spaces = document.ifc.by_type("IfcSpace")
    found = meshes(document, spaces)
    out = []
    for space in spaces:
        mesh = found.get(space.id())
        quantities = document.util.get_psets(space).get("Qto_SpaceBaseQuantities", {})
        area = quantities.get("NetFloorArea") or quantities.get("GrossFloorArea")
        record = {"uniqueId": space.GlobalId, "elementId": document.element_id(space),
                  "name": space.LongName or space.Name, "number": space.Name,
                  "label": " ".join(x for x in (space.LongName, space.Name) if x),
                  "level": document.storey(space), "placed": mesh is not None,
                  "areaM2": round(float(area), 4) if area else None, "perimeterMm": None, "unboundedHeightMm": None,
                  "upperLimit": None, "limitOffsetMm": None, "volumeM3": None, "department": None, "occupancy": None}
        if mesh is not None:
            record["boundingBox"], record["location"] = _box(mesh[0])
            record["unboundedHeightMm"] = round(record["boundingBox"]["max"]["z"] - record["boundingBox"]["min"]["z"], 1)
        out.append(record)
    return {"document": _document(document.path.stem, [document.path], document.ifc.by_type("IfcProject")[0]),
            "units": "millimetres", "counts": {"rooms": len(out), "placed": sum(r["placed"] for r in out)},
            "rooms": out, "note": "IfcSpace; the area is the model's NetFloorArea where it gives one."}


def bands(storeys: list[tuple[str, float]]) -> list[dict]:
    """The storeys as bands (mm): from SLAB_ALLOWANCE_MM under a storey's floor to that far under the next one's."""
    storeys = sorted(storeys, key=lambda s: s[1])
    out = []
    for i, (name, level) in enumerate(storeys):
        out.append({"key": name, "median_mm": round(level, 3), "n": 0,
                    "edge_lo_mm": None if i == 0 else round(level - SLAB_ALLOWANCE_MM, 3),
                    "edge_hi_mm": None if i == len(storeys) - 1 else round(storeys[i + 1][1] - SLAB_ALLOWANCE_MM, 3)})
    return out


def band_of(z_mm: float, table: list[dict]) -> str:
    for band in table:
        if (band["edge_lo_mm"] is None or z_mm >= band["edge_lo_mm"]) and (band["edge_hi_mm"] is None or z_mm < band["edge_hi_mm"]):
            return band["key"]
    return table[-1]["key"]


def vertex_normals(verts, faces):
    """Area-weighted vertex normals, for a mesh that came without any."""
    import numpy
    tri = verts[faces]
    face_n = numpy.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    normals = numpy.zeros_like(verts)
    for corner in range(3):
        numpy.add.at(normals, faces[:, corner], face_n)
    length = numpy.linalg.norm(normals, axis=1, keepdims=True)
    return numpy.divide(normals, length, out=numpy.zeros_like(normals), where=length > 0)


def write_glb(path: Path, nodes: list[tuple], stamp: dict) -> dict:
    """One node and mesh per element: (extras, vertices in metres in model axes, triangles[, normals]). Y-up.

    Without normals a renderer lights every face the same and a building turns into a black silhouette, so they are
    always written: IfcOpenShell's when given, else worked out from the faces."""
    import numpy
    blob, views, accessors, meshes_out, nodes_out = bytearray(), [], [], [], []
    triangles = 0
    for extras, verts, faces, *rest in nodes:
        normals = rest[0] if rest and rest[0] is not None else vertex_normals(verts, faces)
        gltf_verts = numpy.stack([verts[:, 0], verts[:, 2], -verts[:, 1]], axis=1).astype(numpy.float32)
        gltf_normals = numpy.stack([normals[:, 0], normals[:, 2], -normals[:, 1]], axis=1).astype(numpy.float32)
        indices = faces.astype(numpy.uint32).reshape(-1)
        for data, target, kind, ctype, count, bounds in (
                (gltf_verts.tobytes(), 34962, "VEC3", 5126, len(gltf_verts), True),
                (gltf_normals.tobytes(), 34962, "VEC3", 5126, len(gltf_normals), False),
                (indices.tobytes(), 34963, "SCALAR", 5125, len(indices), False)):
            while len(blob) % 4:
                blob.append(0)
            views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), "target": target})
            blob.extend(data)
            accessor = {"bufferView": len(views) - 1, "componentType": ctype, "count": count, "type": kind}
            if bounds:
                accessor["min"] = [float(v) for v in gltf_verts.min(axis=0)]
                accessor["max"] = [float(v) for v in gltf_verts.max(axis=0)]
            accessors.append(accessor)
        meshes_out.append({"primitives": [{"attributes": {"POSITION": len(accessors) - 3, "NORMAL": len(accessors) - 2},
                                           "indices": len(accessors) - 1}]})
        nodes_out.append({"name": f"{extras['name']} [{extras['elementId']}]", "mesh": len(meshes_out) - 1,
                          "extras": {k: v for k, v in extras.items() if k != "name"}})
        triangles += len(faces)
    while len(blob) % 4:
        blob.append(0)
    gltf = {"asset": {"version": "2.0", "generator": "bimtwin_importer from-ifc", "extras": {"bimtwin": stamp}},
            "scene": 0, "scenes": [{"nodes": list(range(len(nodes_out)))}], "nodes": nodes_out, "meshes": meshes_out,
            "accessors": accessors, "bufferViews": views, "buffers": [{"byteLength": len(blob)}]}
    text = json.dumps(gltf, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    text += b" " * (-len(text) % 4)
    with path.open("wb") as fh:
        fh.write(struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(text) + 8 + len(blob)))
        fh.write(struct.pack("<II", len(text), 0x4E4F534A) + text)
        fh.write(struct.pack("<II", len(blob), 0x004E4942) + bytes(blob))
    return {"bytes": path.stat().st_size, "triangles": triangles, "nodes": len(nodes_out)}


def geometry_sets(out: Path, prefix: str, payload: dict, found: dict, table: list[dict], document: dict) -> list[str]:
    """One GLB per band for one model, each with its _ids.json sidecar. Returns the bands written."""
    by_band = defaultdict(list)
    for asset in payload["assets"]:
        key = (asset["elementId"] // ID_STRIDE, asset["elementId"] % ID_STRIDE)
        if key not in found:
            continue
        verts, faces, normals = found[key][:3]
        # The middle of its height decides the band. Not the vertices' median: a wall's vertices all lie on its bottom
        # or its top edge, and the median landed on the top one, which is the next storey's floor - every wall of a
        # storey was drawn with the storey above (seen in the viewer as rooms without walls).
        z_mm = float(verts[:, 2].min() + verts[:, 2].max()) / 2 * 1000.0
        extras = {"name": asset["name"], "elementId": asset["elementId"], "uniqueId": asset["uniqueId"],
                  "IfcGUID": asset["uniqueId"], "IfcClass": asset["builtInCategory"]}
        if asset.get("level"):
            extras["level"] = asset["level"]
        by_band[band_of(z_mm, table)].append((extras, verts, faces, normals))
    stamp = {"stampVersion": 2, "geometry": document, "data": document, "revisionMatch": True, "notes": [],
             "note": "extras.uniqueId on each node is the IFC GlobalId; extras.elementId is document x 10^7 + STEP id."}
    written = []
    for band in [b["key"] for b in table]:
        nodes = by_band.get(band)
        if not nodes:
            continue
        name = f"{prefix}{band.lower()}"
        info = write_glb(out / f"{name}.glb", nodes, stamp)
        ids = [n[0]["elementId"] for n in nodes]
        (out / f"{name}_ids.json").write_text(json.dumps({
            "elementIds": sorted(set(ids)), "uniqueIds": sorted({n[0]["uniqueId"] for n in nodes}), "stamp": stamp,
            "source": f"{name}.glb", **info}, ensure_ascii=False), encoding="utf-8")
        written.append(band)
    return written


def run(out: Path, title: str, services: list[Path], architecture: Path | None, label_services: str = "Services",
        exclude_categories: tuple[str, ...] = (),
        label_architecture: str = "Architecture") -> dict:
    (out / "extract").mkdir(parents=True, exist_ok=True)
    (out / "geometry").mkdir(parents=True, exist_ok=True)
    documents = [Document(i + 1, p) for i, p in enumerate(services)]
    arc = Document(len(documents) + 1, architecture) if architecture else None
    storey_source = arc or documents[0]
    table = bands([(s.Name, float(s.Elevation or 0.0) * storey_source.scale_mm)
                   for s in storey_source.ifc.by_type("IfcBuildingStorey")])

    mep, mep_meshes = extract(documents, f"{title} - {label_services.lower()}", with_edges=True,
                              exclude_categories=exclude_categories)
    (out / "extract" / "mep.json").write_text(json.dumps(mep, ensure_ascii=False), encoding="utf-8")
    mep_bands = geometry_sets(out / "geometry", "mep", mep, mep_meshes, table, mep["document"])
    models = [{"key": "MEP", "label": label_services, "kind": "mep", "role": "registry", "extract": "extract/mep.json",
               "geometryDir": "geometry", "setPrefix": "mep", "levelAliases": {b: b for b in mep_bands}}]
    summary = {"services": mep["counts"], "serviceBands": mep_bands}
    if arc:
        arc_payload, arc_meshes = extract([arc], f"{title} - {label_architecture.lower()}", with_edges=False,
                                          exclude_categories=exclude_categories)
        (out / "extract" / "arc.json").write_text(json.dumps(arc_payload, ensure_ascii=False), encoding="utf-8")
        room_payload = rooms(arc)
        (out / "extract" / "arc_rooms.json").write_text(json.dumps(room_payload, ensure_ascii=False), encoding="utf-8")
        arc_bands = geometry_sets(out / "geometry", "arc", arc_payload, arc_meshes, table, arc_payload["document"])
        models.append({"key": "ARC", "label": label_architecture, "kind": "architecture", "role": "context",
                       "extract": "extract/arc.json", "rooms": "extract/arc_rooms.json", "geometryDir": "geometry",
                       "setPrefix": "arc", "levelAliases": {b: b for b in arc_bands}})
        summary.update({"architecture": arc_payload["counts"], "rooms": room_payload["counts"], "architectureBands": arc_bands,
                        "architectureExcluded": arc_payload["quality"]["excludedByCategory"]})
    for band in table:
        band["n"] = sum(1 for a in mep["assets"] if a.get("level") == band["key"])
    (out / "geometry" / "_bands.json").write_text(json.dumps({
        "schemaVersion": "0.1.0", "derivedFrom": {"document": storey_source.path.name, "basis": "IfcBuildingStorey elevations"},
        "note": f"Storey elevations in millimetres; a band runs from {SLAB_ALLOWANCE_MM:.0f} mm under its floor to that far under the next.",
        "bands": table}, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "models.json").write_text(json.dumps({
        "schemaVersion": "0.1.0", "note": [f"{title}, from IFC by bimtwin_importer from-ifc."],
        "geometryMode": "spatial", "bandTable": "geometry/_bands.json", "models": models},
        ensure_ascii=False, indent=2), encoding="utf-8")
    return summary
