"""Transform a bridge export into the normalized twin model.

Input  : bimtwin_export_model payload (see revit-bridge/README.md)
Output : twin_model.json consumed by the backend and the viewer

Standard library only.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import glazing
from . import mapping as mapping_mod
from . import materials as materials_mod
from .graph import Graph, propagate_flow

SCHEMA_VERSION = "0.1.0"

#: Roles that count as a load when recording what a supply source `serves`.
#:
#: Module level rather than buried in `build()` because it is a domain decision,
#: not an implementation detail: it names the terminus of every impact trace. A
#: mapping change that renames one of these roles silently empties `serves` on
#: every source, and a constant hidden inside a function is one nobody finds.
LOAD_ROLES = {"terminal_unit", "air_terminal_supply", "air_terminal_return"}


@dataclass
class BuildReport:
    """Everything the operator needs to judge whether to trust the model."""

    warnings: list[str] = field(default_factory=list)
    counts: dict[str, Any] = field(default_factory=dict)

    def warn(self, message: str) -> None:
        self.warnings.append(message)


def load_export(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        payload = json.load(fh)
    if payload.get("error"):
        raise ValueError(f"bridge reported an error: {payload['error']}")
    return payload.get("result", payload)


@dataclass
class GeometrySet:
    """One exported GLB: which assets it draws, and what it costs."""

    id: str
    path: Path
    element_ids: set[int]
    #: Which Revit document this set came from, and what kind of model that is.
    #: Three .rvt files share one scene here, so "which floor" is no longer
    #: enough to place a set - `id` must stay opaque and the facts live in
    #: fields. Reading meaning out of the id is what made `floor_order` the
    #: only thing deciding whether a set was a floor.
    model: str = ""
    model_label: str = ""
    model_kind: str = ""
    #: Shared band key (`1F`), or None for a complete set. The band table is
    #: building-wide; `level` below is this model's own name for the same slab.
    band: str | None = None
    level: str | None = None
    #: `extras.uniqueId` per node, present once `tools/glb_stamp.py` has run.
    unique_ids: set[str] = field(default_factory=set)
    #: `asset.extras.bimtwin` - which document revision this GLB came from.
    stamp: dict | None = None
    bytes: int = 0
    triangles: int = 0
    nodes: int = 0

    @property
    def url(self) -> str:
        return f"/data/geometry/{self.path.stem.removesuffix('_ids')}.glb"

    @property
    def kind(self) -> str:
        """`band` for a floor set, `complete` for a whole-model set."""
        return "band" if self.band else "complete"

    @property
    def join_key(self) -> str:
        """Which identity this set is joined on, and why.

        UniqueId whenever the GLB carries it. ElementId only as a fallback for
        an unstamped file: it is reassigned when a model is reworked, so a join
        on it is correct for exactly one document revision and silently wrong
        afterwards.
        """
        return "uniqueId" if self.unique_ids else "elementId"

    def keys(self) -> set[str]:
        """Node identities, namespaced so the two key spaces cannot collide.

        Deliberately one space or the other, never both: mixing them would let
        a stale ElementId match sneak past a GLB that carries UniqueIds.
        """
        if self.unique_ids:
            return {f"u:{u}" for u in self.unique_ids}
        return {f"e:{i}" for i in self.element_ids}


def asset_keys(asset: dict) -> set[str]:
    """Both identities an asset can be matched on, in the same namespacing."""
    keys = {f"u:{asset['uid']}"}
    element_id = asset.get("elementId")
    if isinstance(element_id, int):
        keys.add(f"e:{element_id}")
    return keys


def read_sidecar(path: Path) -> dict:
    """One `*_ids.json`, produced by `tools/glb_element_ids.py`.

    That tool reads the GLB's JSON chunk directly rather than re-opening the
    model in Blender: both identities are already in the file.
    """
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def geometry_set_from(spec: Any, model: Any = None) -> GeometrySet:
    """A `manifest.SetSpec` plus its sidecar, as a GeometrySet."""
    payload = read_sidecar(spec.path)
    stamp = payload.get("stamp")
    return GeometrySet(
        id=spec.id,
        path=spec.path,
        element_ids={int(i) for i in payload.get("elementIds", [])},
        unique_ids={str(u) for u in payload.get("uniqueIds", []) if u},
        stamp=stamp if isinstance(stamp, dict) else None,
        bytes=int(payload.get("bytes", 0)),
        triangles=int(payload.get("triangles", 0)),
        nodes=int(payload.get("nodes", 0)),
        model=getattr(model, "key", "") or "",
        model_label=getattr(model, "label", "") or "",
        model_kind=getattr(model, "kind", "") or "",
        band=spec.band,
        level=spec.level,
    )


def split_set_arg(spec: str) -> tuple[str, Path]:
    """`SET=path`, or a bare path meaning the set `default`."""
    name, _, raw_path = spec.partition("=")
    if not raw_path:
        name, raw_path = "default", spec
    return name, Path(raw_path)


def load_geometry_set(spec: str) -> GeometrySet:
    """Parse a `SET=path` (or bare `path`) geometry argument.

    The legacy single-model form. Kept because every documented command and
    every existing test uses it; it resolves to a one-entry manifest so there
    is still exactly one code path below argument parsing.
    """
    name, _, raw_path = spec.partition("=")
    if not raw_path:
        name, raw_path = "default", spec

    from . import manifest as manifest_mod

    return geometry_set_from(
        manifest_mod.SetSpec(id=name, path=Path(raw_path), band=name, level=name)
    )


class RevisionMismatch(Exception):
    """Geometry and asset data that do not come from the same document revision."""


class IdentityCollision(Exception):
    """Two Revit documents using the same ElementId for different elements."""


def verify_disjoint_ids(
    per_model: dict[str, set[int]],
    report: BuildReport,
    allow: bool = False,
) -> dict[str, Any]:
    """Refuse to merge documents whose ElementId spaces overlap.

    ElementIds are unique within a document and nowhere else. The viewer keys
    its draw registry on them and draws one copy per id, so two documents
    sharing id 12345 means one of them silently loses its geometry - with
    nothing on screen looking wrong. The bundle has the same problem one level
    up: `assets` is keyed by elementId as a string, so one record would
    overwrite the other.

    Measured on this building, the three documents are comfortably disjoint
    (STR 4.3-4.8M, MEP 17.3-19.3M, ARC 52.6-56.2M). That is luck, not a
    guarantee, which is why this is checked at every build rather than assumed
    once. Refusing matches how the revision guard behaves: better to stop than
    to join the wrong things confidently.
    """
    ranges = {
        key: {"count": len(ids), "min": min(ids), "max": max(ids)}
        for key, ids in per_model.items() if ids
    }

    collisions: list[dict[str, Any]] = []
    keys = sorted(per_model)
    for i, left in enumerate(keys):
        for right in keys[i + 1:]:
            shared = per_model[left] & per_model[right]
            if shared:
                collisions.append({
                    "models": [left, right],
                    "count": len(shared),
                    "sample": sorted(shared)[:10],
                })

    if collisions:
        detail = "; ".join(
            f"{c['models'][0]} and {c['models'][1]} share {c['count']} id(s), "
            f"e.g. {', '.join(str(i) for i in c['sample'][:3])}"
            for c in collisions
        )
        message = (
            f"ElementId collision across documents: {detail}. The viewer draws "
            f"one copy per ElementId, so one document's geometry would vanish "
            f"with nothing on screen looking wrong, and the bundle would bind "
            f"one document's asset record to the other's mesh."
        )
        if not allow:
            raise IdentityCollision(message)
        report.warn(message)

    return {"ranges": ranges, "collisions": collisions, "enforced": not allow}


def verify_revision(
    document: Any,
    geometry_sets: list[GeometrySet],
    report: BuildReport,
    strict: bool = False,
    documents: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Check that every GLB was stamped from the extract being built now.

    This is the check that catches the failure nothing else can see. ElementIds
    are unique only within a document revision, so a GLB exported before a
    model rework joined against an extract taken after it produces a twin where
    some assets own the wrong geometry - correct-looking, fully populated, and
    wrong. Matching counts do not reveal it; only the revision does.

    `strict` turns a mismatch into an exception. Off by default because a
    version change is not proof of harm: once a GLB carries UniqueIds the join
    itself is revision-proof, and insisting on identical versionGuids would
    force a full re-export after any unrelated save.

    `documents` maps a model key to that model's document stamp. With three
    .rvt files in one twin each set must be checked against **its own**
    document - checking them all against one would flag every architectural
    set as "a different document", which is true and useless. Without it the
    single `document` applies to everything, which is the one-model case.
    """
    stamp = document if isinstance(document, dict) else {}
    per_model = documents or {}

    def expected_for(geometry: GeometrySet) -> dict:
        own = per_model.get(geometry.model) if geometry.model else None
        return own if isinstance(own, dict) else stamp

    verified: list[str] = []
    unverifiable: list[str] = []
    mismatched: list[dict[str, Any]] = []

    for geometry in geometry_sets:
        if not geometry.stamp:
            unverifiable.append(geometry.id)
            continue

        data = geometry.stamp.get("data") or {}
        geo = geometry.stamp.get("geometry") or {}
        expected = expected_for(geometry)
        expected_version = expected.get("versionGuid")
        expected_project = expected.get("projectInfoUniqueId")

        # The GLB records which extract supplied its uniqueIds. If that is not
        # the extract being built from, the ids in it came from somewhere else.
        if expected_version and data.get("versionGuid") \
                and data.get("versionGuid") != expected_version:
            mismatched.append({
                "set": geometry.id,
                "reason": "stamped from a different extract revision",
                "stampedFrom": data.get("versionGuid"),
                "buildingFrom": expected_version,
            })
            continue

        if expected_project and data.get("projectInfoUniqueId") \
                and data.get("projectInfoUniqueId") != expected_project:
            mismatched.append({
                "set": geometry.id,
                "reason": "stamped from a different document",
                "stampedFrom": data.get("title"),
                "buildingFrom": expected.get("title"),
            })
            continue

        # The stamper's own verdict: did the FBX export and the id map agree?
        if geometry.stamp.get("revisionMatch") is False:
            mismatched.append({
                "set": geometry.id,
                "reason": "geometry and id map are from different revisions",
                "notes": geometry.stamp.get("notes") or [],
            })
            continue

        if geometry.stamp.get("revisionMatch") is True and expected_version:
            verified.append(geometry.id)
        else:
            unverifiable.append(geometry.id)
        if geo.get("isModified") or data.get("isModified"):
            report.warn(
                f"geometry set '{geometry.id}' was exported from a model with "
                f"unsaved edits, so its revision stamp names the previous save."
            )

    if mismatched:
        detail = "; ".join(
            f"{m['set']}: {m['reason']}" for m in mismatched
        )
        message = (
            f"{len(mismatched)} geometry set(s) do not match this asset extract "
            f"({detail}). ElementIds are reassigned when a model is reworked, so "
            f"this pairing can bind geometry to the wrong asset. Re-export both "
            f"sides from one revision."
        )
        if strict:
            raise RevisionMismatch(message)
        report.warn(message)

    if unverifiable:
        report.warn(
            f"{len(unverifiable)} geometry set(s) carry no usable revision stamp "
            f"({', '.join(sorted(unverifiable)[:8])}"
            f"{', ...' if len(unverifiable) > 8 else ''}). Run "
            f"tools/glb_stamp.py on them with --geometry-stamp to make the "
            f"geometry/data pairing checkable."
        )

    def summarise(d: dict) -> dict:
        return {
            "document": d.get("title"),
            "versionGuid": d.get("versionGuid"),
            "numberOfSaves": d.get("numberOfSaves"),
            "projectInfoUniqueId": d.get("projectInfoUniqueId"),
            "isModified": d.get("isModified"),
        }

    return {
        "expected": summarise(stamp),
        "expectedByModel": (
            {key: summarise(d) for key, d in per_model.items()} if per_model else None
        ),
        "verifiedSets": sorted(verified),
        "unverifiableSets": sorted(unverifiable),
        "mismatchedSets": mismatched,
        "strict": strict,
        "note": "A GLB stamped by tools/glb_stamp.py records which extract its "
                "uniqueIds came from. Sets listed as unverifiable were joined "
                "without that proof.",
    }


#: How the geometry sets were produced. Changes what a set containing
#: something other than exactly its level's assets *means*.
#:   view    - one Revit 3D view per floor; a shortfall means a section box
#:   level   - the complete export split by Revit level; a shortfall is a bug
#:   spatial - split by the floor band each element physically occupies, so
#:             membership deliberately differs from level assignment
GeometryMode = str


def build(
    export: dict,
    mapping: mapping_mod.Mapping,
    geometry_sets: list[GeometrySet] | None = None,
    geometry_mode: GeometryMode = "view",
    strict_revision: bool = False,
    context: list[dict] | None = None,
    documents: dict[str, Any] | None = None,
    allow_id_collision: bool = False,
    registry_key: str = "",
    band_order: list[str] | None = None,
) -> tuple[dict, BuildReport]:
    """Build the twin from the registry model, plus any context models.

    `context` entries are `{"model": ModelSpec-ish, "export": dict}` for the
    architecture and structure documents. Their elements become a separate
    inventory - drawn, named, selectable - and deliberately never enter
    `assets`, the graph, the tags or the alarms: a wall has no connectors and
    no system, and folding them in would move every number the twin reports
    and renumber every tag.
    """
    report = BuildReport()

    # Before anything joins: do these documents even have disjoint identities?
    # Runs here rather than in the CLI so the warning raised by
    # --allow-id-collision reaches the report, the twin and the viewer, instead
    # of a throwaway object nobody reads.
    identity_report: dict[str, Any] | None = None
    if context:
        identity_report = verify_disjoint_ids(
            {
                (registry_key or "registry"): {
                    a["elementId"] for a in export.get("assets", [])
                    if isinstance(a.get("elementId"), int)
                },
                **{
                    entry["model"].key: {
                        a["elementId"] for a in entry["export"].get("assets", [])
                        if isinstance(a.get("elementId"), int)
                    }
                    for entry in context
                },
            },
            report,
            allow=allow_id_collision,
        )

    raw_assets: list[dict] = export.get("assets", [])
    raw_edges: list[dict] = export.get("edges", [])
    raw_systems: list[dict] = export.get("systems", [])

    # ---- uniqueId is identity --------------------------------------------
    # The bridge emits both. elementId is what edges reference and what an
    # unstamped GLB carries; uniqueId is the persistent key, because elementIds
    # are reassigned when a model is reworked. An asset with no uniqueId has no
    # identity and is dropped.
    missing_uid = sum(1 for a in raw_assets if not a.get("uniqueId"))
    if missing_uid:
        report.warn(f"{missing_uid} asset(s) had no uniqueId and were dropped")

    # ---- classify ---------------------------------------------------------
    assets: list[dict] = []
    excluded: list[dict] = []
    graph_only: set[str] = set()      # uids kept for topology but not registered
    uid_by_element: dict[int, str] = {}

    for raw in sorted(raw_assets, key=lambda a: a.get("uniqueId") or ""):
        uid = raw.get("uniqueId")
        if not uid:
            continue
        element_id = raw.get("elementId")
        if isinstance(element_id, int):
            uid_by_element[element_id] = uid

        family = raw.get("family")
        type_name = raw.get("type")
        name = raw.get("name")
        category = raw.get("category")

        exclusion = mapping.exclusion_for(family, type_name, name)
        if exclusion is not None:
            excluded.append({
                "uid": uid,
                "elementId": element_id,
                "category": category,
                "family": family,
                "type": type_name,
                "reason": exclusion.reason,
            })
            # Still a graph node: dropping it would sever real connections.
            graph_only.add(uid)
            continue

        system_rules = mapping.system_for(raw.get("systemClassification"))
        primary = mapping.primary_system(system_rules)
        equipment = mapping.equipment_for(family, type_name, name)

        asset = {
            "uid": uid,
            "elementId": element_id,
            "revit": {
                "category": category,
                "builtInCategory": raw.get("builtInCategory"),
                "family": family,
                "type": type_name,
                "name": name,
                "systemName": raw.get("systemName"),
                "systemClassification": raw.get("systemClassification"),
                "outsideFilter": raw.get("outsideFilter", False),
            },
            "level": raw.get("level"),
            "isCurve": raw.get("isCurve", False),
            "location": raw.get("location"),
            "boundingBox": raw.get("boundingBox"),
            "system": primary.code if primary else None,
            "systemLabel": primary.label if primary else None,
            "systemCodes": [r.code for r in system_rules],
            "medium": primary.medium if primary else None,
            "discipline": (
                primary.discipline if primary
                else mapping.discipline_for_category(category)
            ),
            "role": equipment.role if equipment else ("conduit" if raw.get("isCurve") else None),
            "roleLabel": equipment.role_label if equipment else None,
            "equipmentCode": equipment.equipment_code if equipment else None,
            "isolation": bool(equipment.isolation) if equipment else False,
            "normallyOpen": equipment.normally_open if equipment else None,
        }
        assets.append(asset)

    registered = {a["uid"] for a in assets}
    all_nodes = registered | graph_only

    # ---- tags -------------------------------------------------------------
    # Display labels only. uid is identity; see docs/PRD.md section 5.3.
    # Numbered over uid-sorted order so a given export is reproducible.
    seq: Counter[str] = Counter()
    for asset in assets:
        code = asset["equipmentCode"] or ("PIPE" if asset["isCurve"] else "EQ")
        level = asset["level"] or "XX"
        key = f"{level}-{code}"
        seq[key] += 1
        asset["tag"] = f"{key}-{seq[key]:03d}"

    # ---- edges ------------------------------------------------------------
    edges: list[dict] = []
    dangling = 0
    seen_pairs: set[tuple[str, str]] = set()

    edge_by_pair: dict[tuple[str, str], dict] = {}
    direction_conflicts = 0

    for raw in raw_edges:
        a_id, b_id = raw.get("fromElementId"), raw.get("toElementId")
        a_uid = raw.get("fromUniqueId") or uid_by_element.get(a_id)  # type: ignore[arg-type]
        b_uid = raw.get("toUniqueId") or uid_by_element.get(b_id)  # type: ignore[arg-type]

        # Defensive even though the bridge now closes the graph itself: an
        # importer that trusts its input is one exporter bug away from a
        # silently truncated traversal.
        if not a_uid or not b_uid or a_uid not in all_nodes or b_uid not in all_nodes:
            dangling += 1
            continue

        # `flowDirection` is the direction of the connector on the *from* element
        # (Revit's Connector.Direction), so it is only meaningful before the pair
        # is sorted. Out: fluid leaves `from`. In: fluid enters `from`, i.e. it
        # came from `to`. Bidirectional/None: the run does not declare one, which
        # is the honest answer for most pipe and duct segments.
        flow_direction = raw.get("flowDirection")
        if flow_direction == "Out":
            flow_from = a_uid
        elif flow_direction == "In":
            flow_from = b_uid
        else:
            flow_from = None

        pair = (a_uid, b_uid) if a_uid < b_uid else (b_uid, a_uid)
        existing = edge_by_pair.get(pair)
        if existing is not None:
            # The same connection recorded from both owners. Keep whichever side
            # declares a direction; if they declare opposite ones, trust neither.
            if flow_from and existing["flowFrom"] and existing["flowFrom"] != flow_from:
                existing["flowFrom"] = None
                direction_conflicts += 1
            elif flow_from and not existing["flowFrom"]:
                existing["flowFrom"] = flow_from
            continue

        edge_by_pair[pair] = {
            "from": pair[0],
            "to": pair[1],
            "domain": raw.get("domain"),
            "systemName": raw.get("systemName"),
            "medium": None,  # filled from the endpoints below
            # Which endpoint the fluid leaves, or null when the model does not
            # say. Never inferred from `from`/`to`: those are sorted for a stable
            # dedup key and carry no direction of their own.
            "flowFrom": flow_from,
            "flowInferred": False,
        }

    edges = list(edge_by_pair.values())
    seen_pairs = set(edge_by_pair)

    if direction_conflicts:
        report.warn(
            f"{direction_conflicts} edge(s) had both endpoints declaring opposite "
            f"flow directions; direction was dropped for those rather than guessed."
        )

    if dangling:
        report.warn(
            f"{dangling} edge(s) referenced elements absent from the asset set and "
            f"were dropped. A traversal through them would have stopped silently. "
            f"If this is non-zero, re-export with a bridge that closes the graph."
        )

    # Fill edge medium from the endpoints (cheap index, avoids the O(n^2) scan).
    asset_index = {a["uid"]: a for a in assets}
    for edge in edges:
        for uid in (edge["from"], edge["to"]):
            node = asset_index.get(uid)
            if node and node.get("medium"):
                edge["medium"] = node["medium"]
                break

    # ---- flow direction ---------------------------------------------------
    # Declared direction only covers a quarter of the graph and is concentrated
    # in the air and drainage systems, so extend it along linear runs and then
    # measure the result per system. The measurement is the point: a trace on a
    # system with no direction is an undirected trace wearing a directed label,
    # and the operator has to be able to tell which one they are looking at.
    declared_flow = sum(1 for e in edges if e["flowFrom"])
    flow_stats = propagate_flow(edges)
    total_flow = sum(1 for e in edges if e["flowFrom"])

    # Not warned about: a source or sink with two connections is normal (a return
    # grille discharging into two branches), it just means nothing propagates
    # through it. Reported as a count so the number is visible without implying
    # the model is wrong.

    flow_by_system: dict[str, dict[str, Any]] = {}
    for edge in edges:
        system = None
        for uid in (edge["from"], edge["to"]):
            node = asset_index.get(uid)
            if node and node.get("system"):
                system = node["system"]
                break
        bucket = flow_by_system.setdefault(
            system or "(unmapped)", {"edges": 0, "directed": 0}
        )
        bucket["edges"] += 1
        if edge["flowFrom"]:
            bucket["directed"] += 1
    for bucket in flow_by_system.values():
        bucket["coveragePct"] = round(100.0 * bucket["directed"] / bucket["edges"], 1)

    flow_report = {
        "declaredEdges": declared_flow,
        "inferredEdges": flow_stats["inferred"],
        "directedEdges": total_flow,
        "totalEdges": len(edges),
        "coveragePct": round(100.0 * total_flow / len(edges), 1) if edges else 0.0,
        "nonConduits": flow_stats["nonConduits"],
        "bySystem": flow_by_system,
        "note": (
            "Direction comes from Revit's Connector.Direction, which the model "
            "declares only where the system type implies one. It is propagated "
            "along runs of pass-through elements but never guessed at junctions. "
            "Systems showing 0% are traced undirected no matter what the caller asks."
        ),
    }

    # ---- graph ------------------------------------------------------------
    graph = Graph.build(sorted(all_nodes), edges)
    components = graph.components()
    isolation_uids = {a["uid"] for a in assets if a["isolation"]}

    for asset in assets:
        asset["degree"] = graph.degree(asset["uid"])

    component_of: dict[str, int] = {}
    for index, members in enumerate(components):
        for uid in members:
            component_of[uid] = index
    for asset in assets:
        asset["component"] = component_of.get(asset["uid"])

    # ---- supply sources ---------------------------------------------------
    # Which assets originate supply, and what each of them reaches. This is the
    # answer to "the chiller tripped, what loses cooling" on systems where Revit
    # declares no flow direction - most of the water side. See the [[source]]
    # block in the mapping for why territory rather than edge orientation.
    graph_with_systems = Graph.build(
        sorted(all_nodes),
        edges,
        {a["uid"]: a.get("system") for a in assets},
    )
    source_uids = {
        a["uid"] for a in assets if mapping.is_source(a.get("system"), a.get("role"))
    }
    territory = graph_with_systems.source_territory(source_uids)

    # Roles whose loss is measurable downstream. Ride-through is computed from
    # what a source actually serves, so the backend needs the list - but only
    # for instrumented loads, or every source would carry a few hundred pipe
    # uids nobody reads. LOAD_ROLES is module level - see its comment.

    for asset in assets:
        feeders = territory.get(asset["uid"], set())
        asset["isSource"] = asset["uid"] in source_uids
        #: how many designated sources can supply this asset. 0 means no source
        #: reaches it, which is a gap in the model or the designation, not proof
        #: that the asset is unpowered.
        asset["sourceCount"] = len(feeders)

    served: dict[str, list[str]] = {uid: [] for uid in source_uids}
    for asset in assets:
        if asset.get("role") not in LOAD_ROLES:
            continue
        for source in territory.get(asset["uid"], set()):
            served[source].append(asset["uid"])
    for asset in assets:
        if asset["isSource"]:
            asset["serves"] = sorted(served.get(asset["uid"], ()))

    sources_summary = []
    for uid in sorted(source_uids):
        asset = asset_index.get(uid)
        starved, held = graph_with_systems.supply_loss(uid, territory)
        sources_summary.append({
            "uid": uid,
            "tag": (asset or {}).get("tag"),
            "system": (asset or {}).get("system"),
            "role": (asset or {}).get("role"),
            "feeds": len(starved) + len(held),
            "exclusive": len(starved),
            "shared": len(held),
        })

    by_system_sources: dict[str, dict[str, int]] = {}
    for asset in assets:
        system = asset.get("system") or "(unmapped)"
        bucket = by_system_sources.setdefault(
            system, {"assets": 0, "sources": 0, "covered": 0, "redundantlyFed": 0}
        )
        bucket["assets"] += 1
        if asset["isSource"]:
            bucket["sources"] += 1
        if asset["sourceCount"] > 0:
            bucket["covered"] += 1
        if asset["sourceCount"] > 1:
            bucket["redundantlyFed"] += 1
    for bucket in by_system_sources.values():
        bucket["coveragePct"] = round(100.0 * bucket["covered"] / bucket["assets"], 1)

    # A rule that matches nothing is either a typo or a documented gap, and the
    # two are indistinguishable unless it is surfaced. The POWER rule is live
    # and matches zero assets on purpose - the panels carry no system.
    unmatched_rules = [
        {"system": rule.system, "role": rule.role}
        for rule in mapping.sources
        if not any(
            a.get("system") == rule.system and a.get("role") == rule.role
            for a in assets
        )
    ]
    if unmatched_rules:
        report.warn(
            "source rule(s) matched no asset: "
            + ", ".join(f"{r['system']}/{r['role']}" for r in unmatched_rules)
            + ". Either the role mapping changed or that system has no modelled source."
        )

    # Only worth flagging for systems that actually have a source designated;
    # drainage and fire protection have none by design, and warning about them
    # every build trains the reader to ignore the warning block.
    systems_with_sources = {
        a.get("system") for a in assets if a["isSource"] and a.get("system")
    }
    uncovered = sum(
        1
        for a in assets
        if a.get("system") in systems_with_sources and a["sourceCount"] == 0
    )
    if uncovered:
        report.warn(
            f"{uncovered} asset(s) in a system that HAS a designated source are not "
            f"reached by any of them - a disconnected sub-network or a missing source. "
            f"Impact analysis still traces their connected region but cannot attribute supply."
        )

    source_report = {
        "designated": len(source_uids),
        "roles": {k: sorted(v) for k, v in mapping.source_roles().items()},
        "bySystem": by_system_sources,
        "unmatchedRules": unmatched_rules,
        "sources": sources_summary,
        "note": (
            "Territory is undirected reachability from a designated source, not a "
            "downstream walk: the water systems here are looped and carry no "
            "supply/return labelling, so orienting edges outward from a source "
            "would run the return leg backwards. An asset reached by more than one "
            "source is dual-fed and does not starve when one of them trips."
        ),
    }

    # ---- systems ----------------------------------------------------------
    systems: list[dict] = []
    for raw in raw_systems:
        rules = mapping.system_for(raw.get("classification"))
        primary = mapping.primary_system(rules)
        systems.append({
            "uid": raw.get("uniqueId"),
            "elementId": raw.get("elementId"),
            "name": raw.get("name"),
            "revitClassification": raw.get("classification"),
            "memberCount": raw.get("memberCount"),
            "system": primary.code if primary else None,
            "systemLabel": primary.label if primary else None,
        })

    # ---- geometry join ----------------------------------------------------
    geometry_report: dict[str, Any] | None = None
    if geometry_sets:
        revision = verify_revision(
            export.get("document"), geometry_sets, report, strict_revision,
            documents=documents,
        )

        # Joined on uniqueId wherever the GLB carries it, elementId otherwise.
        # Per set rather than globally: stamped and unstamped sets can coexist
        # while a pipeline is migrating, and each should be joined on the best
        # identity it actually has.
        registry_keys: set[str] = set()
        for asset in assets:
            registry_keys |= asset_keys(asset)

        # "Geometry with no asset record" is a statement about the REGISTRY
        # model: a node drawn from the MEP document that the registry does not
        # know. Context sets are architecture and structure, whose nodes have
        # no asset by design, so counting them here would turn a defect
        # measure into a model-count - 175 became 5,106 the moment three
        # documents were loaded, and the number stopped meaning anything.
        registry_sets = [
            g for g in geometry_sets if not g.model or g.model == registry_key
        ]
        context_sets = [g for g in geometry_sets if g not in registry_sets]

        union: set[str] = set()
        for geometry in registry_sets:
            union |= geometry.keys()

        set_keys = [(g, g.keys()) for g in geometry_sets]
        for asset in assets:
            keys = asset_keys(asset)
            # An element can appear in several sets - a riser shows up in every
            # floor view it passes through - so membership is a list, and the
            # viewer uses whichever set it has already loaded.
            member_of = [g.id for g, available in set_keys if keys & available]
            asset["geometrySets"] = member_of
            asset["hasGeometry"] = bool(member_of)

        per_set = []
        for geometry in geometry_sets:
            in_set = [a for a in assets if geometry.id in a["geometrySets"]]
            # Coverage compares against the set's own model's level NAME, not
            # against its id. Those were the same string while one model and
            # one level vocabulary existed; with `MEP-2F` and `ARC-2F` both
            # present and the architectural model calling that floor `2FL`,
            # the id is no longer a level and must not be read as one.
            level_name = geometry.level
            own_level = sum(
                1 for a in in_set if level_name and (a.get("level") or "") == level_name
            )
            level_total = sum(
                1 for a in assets if level_name and (a.get("level") or "") == level_name
            )
            per_set.append({
                "id": geometry.id,
                "url": geometry.url,
                "model": geometry.model or None,
                "modelLabel": geometry.model_label or None,
                "modelKind": geometry.model_kind or None,
                "band": geometry.band,
                "level": geometry.level,
                "kind": geometry.kind,
                "bytes": geometry.bytes,
                "triangles": geometry.triangles,
                "elementIds": len(geometry.element_ids),
                "uniqueIds": len(geometry.unique_ids),
                "joinKey": geometry.join_key,
                # Nodes carrying an ElementId but no UniqueId: architectural
                # context (walls, slabs) that is drawn but is not an asset.
                "unstampedElements": max(
                    len(geometry.element_ids) - len(geometry.unique_ids), 0
                ) if geometry.unique_ids else None,
                "matchedAssets": len(in_set),
                "ownLevelAssets": own_level,
                "ownLevelTotal": level_total,
                # A floor view can be section-boxed to a fraction of its floor.
                # Measured: the 7F view holds 38% of the level's assets. Hiding
                # that makes the picker lie about what it will show.
                "ownLevelCoverage": round(100 * own_level / level_total, 1) if level_total else None,
            })

        matched_total = union & registry_keys
        stamped_sets = [g for g in geometry_sets if g.unique_ids]
        geometry_report = {
            "mode": geometry_mode,
            #: Bands lowest-first, from the band table. The viewer reads a
            #: section top-down, so it walks this backwards.
            "bandOrder": band_order or [],
            "joinKey": (
                "uniqueId" if len(stamped_sets) == len(geometry_sets)
                else "mixed" if stamped_sets
                else "elementId"
            ),
            "revision": revision,
            "sets": per_set,
            "geometryNodeIds": len(union),
            "matchedWithAssets": len(matched_total),
            "geometryWithoutAsset": len(union - registry_keys),
            "scope": (
                f"node counts above cover the registry model "
                f"('{registry_key}') only"
            ) if context_sets else None,
            "context": {
                "sets": len(context_sets),
                "nodes": sum(len(g.keys()) for g in context_sets),
                "byModel": {
                    key: sum(len(g.keys()) for g in context_sets if g.model == key)
                    for key in sorted({g.model for g in context_sets})
                },
                "note": "Architecture and structure geometry. Drawn and "
                        "selectable, with no asset record by design.",
            } if context_sets else None,
            "assetsWithoutGeometry": sum(1 for a in assets if not a["hasGeometry"]),
            "note": "Geometry comes from Revit 3D views, which may be section-boxed, "
                    "while the asset registry spans the whole model. An asset in no set "
                    "cannot be selected in 3D.",
            "identityNote": "Sets joined on uniqueId are immune to the ElementId "
                            "reassignment a model rework causes; sets joined on "
                            "elementId are valid for one revision only.",
        }

        if not stamped_sets:
            report.warn(
                "no geometry set carries uniqueIds, so the join ran on elementId. "
                "That is correct only for the revision this extract came from - run "
                "tools/glb_stamp.py over the GLBs to make it revision-proof."
            )

        without_geometry = [a for a in assets if not a["hasGeometry"]]
        if not matched_total:
            report.warn(
                "no asset matched any geometry node. The 3D views and the asset "
                "extract are describing different things - check that both came from "
                "the same document."
            )
        elif without_geometry:
            report.warn(
                f"{len(without_geometry)} asset(s) are in no geometry set and will "
                f"not be clickable in 3D."
            )

        # A set holding fewer than its level's assets means something different
        # in each mode, so only warn where it is actually a defect.
        if geometry_mode in ("view", "level"):
            cause = (
                "that Revit view is section-boxed"
                if geometry_mode == "view"
                else "the split dropped elements, which should not happen"
            )
            for entry in per_set:
                coverage = entry["ownLevelCoverage"]
                if coverage is not None and coverage < 95:
                    report.warn(
                        f"geometry set '{entry['id']}' holds only {coverage:.0f}% of the "
                        f"assets on that level ({entry['ownLevelAssets']}/"
                        f"{entry['ownLevelTotal']}) - {cause}."
                    )
        elif geometry_mode == "spatial":
            # Membership follows geometry, not Revit's level property, and the
            # two genuinely disagree: a riser assigned to RF passes through
            # eight floors, and some assets assigned to a level sit elsewhere.
            # Band sets only. A complete set contains every element by
            # definition, so counting it would make every asset look like it
            # spans floors. This used to exclude the literal "ALL"; with three
            # models there are three complete sets and their ids are opaque,
            # so the question is asked of the set's `kind` instead.
            band_set_ids = {g.id for g in geometry_sets if g.kind == "band"}
            spanning = sum(
                1
                for a in assets
                if len(band_set_ids & set(a.get("geometrySets") or [])) > 1
            )
            geometry_report["spanningAssets"] = spanning
            geometry_report["note"] = (
                "Sets follow the floor band each element physically occupies, not "
                "Revit's level property. A riser appears in every floor it passes "
                "through, so a set's membership deliberately differs from its "
                "level's asset list."
            )

    # ---- report -----------------------------------------------------------
    unmapped = [a for a in assets if a["system"] is None]
    no_role = [a for a in assets if a["role"] is None]
    singletons = [c for c in components if len(c) == 1]

    report.counts = {
        "assetsRegistered": len(assets),
        "assetsExcluded": len(excluded),
        "graphNodes": len(all_nodes),
        "edges": len(edges),
        "edgesDropped": dangling,
        "flow": flow_report,
        "supply": source_report,
        "systems": len(systems),
        "isolationDevices": len(isolation_uids),
        "components": len(components),
        "largestComponent": len(components[0]) if components else 0,
        "singletonComponents": len(singletons),
        "assetsWithoutSystem": len(unmapped),
        "assetsWithoutRole": len(no_role),
        "bySystem": dict(Counter(a["system"] or "(unmapped)" for a in assets)),
        "byRole": dict(Counter(a["role"] or "(none)" for a in assets)),
        "byLevel": dict(Counter(a["level"] or "(no level)" for a in assets)),
        "byDiscipline": dict(Counter(a["discipline"] for a in assets)),
    }
    if geometry_report is not None:
        report.counts["geometry"] = geometry_report

    if unmapped:
        top = Counter(
            a["revit"]["systemClassification"] or "(none)" for a in unmapped
        ).most_common(5)
        report.warn(
            f"{len(unmapped)} asset(s) have no mapped system. Top unmapped "
            f"classifications: {top}. Impact tracing cannot attribute these."
        )
    if not isolation_uids:
        report.warn("no isolation devices identified - S3 isolation planning will not work")
    # ---- context inventory ------------------------------------------------
    # Architecture and structure, kept strictly beside the registry. These
    # elements are drawn and selectable and carry a name; they are NOT assets.
    # The separation is structural, not stylistic: tag numbers are assigned
    # over uid-sorted order, so an element entering `assets` shifts every tag
    # after it and silently invalidates alarm history and every tag an
    # operator has memorised.
    context_elements: list[dict] = []
    context_by_model: dict[str, dict[str, Any]] = {}
    for entry in (context or []):
        spec = entry["model"]
        payload = entry["export"]
        kept = 0
        for raw in sorted(payload.get("assets", []), key=lambda a: a.get("uniqueId") or ""):
            uid = raw.get("uniqueId")
            if not uid:
                continue
            context_elements.append({
                "uid": uid,
                "elementId": raw.get("elementId"),
                "model": spec.key,
                "modelKind": spec.kind,
                "category": raw.get("category"),
                "family": raw.get("family"),
                "type": raw.get("type"),
                "name": raw.get("name"),
                "level": raw.get("level"),
                "boundingBox": raw.get("boundingBox"),
            })
            kept += 1
        doc = payload.get("document") or {}
        context_by_model[spec.key] = {
            "label": spec.label,
            "kind": spec.kind,
            "document": doc.get("title"),
            "versionGuid": doc.get("versionGuid"),
            "elements": kept,
            "categories": dict(
                Counter(
                    e["category"] for e in context_elements if e["model"] == spec.key
                ).most_common()
            ),
            # Decided here, not in the viewer: "what is this element" is the
            # importer's job, and the rule needs the extract's materials and
            # builtInCategory, neither of which survives into the GLB.
            "glazing": glazing.find(
                payload.get("assets", []), payload.get("materials")
            ),
            "doors": glazing.doors(payload.get("assets", [])),
            # The palette the viewer paints reference geometry with, when the
            # reader asks for material colour instead of discipline colour.
            "materials": materials_mod.build(
                payload.get("assets", []), payload.get("materials")
            ),
            "rooms": None,
        }
        if kept:
            report.counts.setdefault("context", {})[spec.key] = kept

    # ---- rooms ------------------------------------------------------------
    rooms_block: dict[str, Any] | None = None
    for entry in (context or []):
        payload = entry.get("rooms")
        if not payload:
            continue
        spec = entry["model"]
        rooms = payload.get("rooms", [])
        # Band is this twin's vocabulary, not Revit's: the architectural model
        # calls the second floor `2FL`. Translating here rather than in the
        # bridge keeps BimTwin's words out of the thing that reports Revit's.
        inverse = {level: band for band, level in (spec.level_aliases or {}).items()}
        for room in rooms:
            room["band"] = inverse.get(room.get("level"))
        rooms_block = {
            "model": spec.key,
            "document": (payload.get("document") or {}).get("title"),
            "counts": payload.get("counts"),
            "rooms": rooms,
            "unbanded": sorted({
                r.get("level") for r in rooms if not r.get("band") and r.get("level")
            }),
        }
        context_by_model[spec.key]["rooms"] = (payload.get("counts") or {}).get("rooms")
        if rooms_block["unbanded"]:
            report.warn(
                f"{len(rooms_block['unbanded'])} room level(s) in '{spec.key}' have no "
                f"band alias ({', '.join(rooms_block['unbanded'][:6])}), so those rooms "
                f"cannot be grouped with the floors the rest of the twin uses."
            )

    models_block = {
        "registry": {
            "document": (export.get("document") or {}).get("title"),
            "assets": len(assets),
        },
        "context": context_by_model or None,
    }
    context_block = {
        "elements": context_elements,
        "rooms": rooms_block,
    } if (context_elements or rooms_block) else None

    if len(singletons) > len(all_nodes) * 0.2:
        report.warn(
            f"{len(singletons)} of {len(all_nodes)} nodes are isolated singletons "
            f"({100 * len(singletons) / max(len(all_nodes), 1):.0f}%). The topology is "
            f"highly fragmented; impact tracing will reach very little."
        )

    twin = {
        "schemaVersion": SCHEMA_VERSION,
        "source": {
            "document": export.get("document"),
            "units": export.get("units"),
            "bridgeFilters": export.get("filters"),
            "bridgeQuality": export.get("quality"),
            "geometry": geometry_report,
        },
        "mapping": mapping.meta,
        "models": models_block,
        "identity": identity_report,
        "assets": assets,
        "context": context_block,
        "edges": edges,
        "systems": systems,
        "isolationDevices": sorted(isolation_uids),
        "components": [
            {"index": i, "size": len(members), "members": members}
            for i, members in enumerate(components)
        ],
        "excluded": excluded,
        "report": {"counts": report.counts, "warnings": report.warnings},
    }
    return twin, report
