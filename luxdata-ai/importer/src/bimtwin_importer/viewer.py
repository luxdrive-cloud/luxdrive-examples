"""Compact bundle for the browser.

The full twin model is ~6.7 MB, most of it connectivity bookkeeping the viewer
never reads. This emits only what the UI needs, keyed by **elementId** - the
value embedded in every glTF node name - so the browser can join geometry to
data with a dictionary lookup instead of a scan.

Edges are included as elementId pairs so impact tracing can run client-side
without a backend round trip; at ~4k edges that costs very little and keeps the
viewer useful before the FastAPI layer exists.

Standard library only.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

# One colour per system. COLOUR ONLY - the label belongs to the mapping.
#
# This used to carry labels too, which made it a second definition of the
# vocabulary that had to be kept in step with the TOML by hand. It was already
# out of step: the legend was built by iterating this dict, so any system the
# mapping minted but this dict did not list was silently absent from the legend
# entirely. Two systems were being dropped that way.
#
# Now the legend is built from the assets, which carry the mapping's own label,
# and this is consulted only for a colour.
SYSTEM_COLORS: dict[str, str] = {
    "HYD":  "#3b82f6",   # 냉온수 - the thermal loop
    "SA":   "#22c55e",   # 급기
    "RA":   "#84cc16",   # 환기
    "EA":   "#f97316",   # 배기
    "DCW":  "#06b6d4",   # 급수
    "DHW":  "#ec4899",   # 급탕 (hot water) - from IFC models that declare it apart from cold water
    "SAN":  "#a855f7",   # 오배수
    "VENT": "#c084fc",   # 통기 - drainage's sibling, so a lighter purple
    "FP":   "#ef4444",   # 소방
    "PWR":  "#eab308",   # 전력
}

#: Used for a system the colour table does not know. Deterministic by code so a
#: new system gets a stable colour across rebuilds rather than vanishing.
FALLBACK_COLORS = ["#64748b", "#78716c", "#71717a", "#0ea5e9", "#14b8a6"]

UNMAPPED_COLOR = "#6b7280"


def color_for(system: str) -> str:
    if system in SYSTEM_COLORS:
        return SYSTEM_COLORS[system]
    return FALLBACK_COLORS[sum(system.encode()) % len(FALLBACK_COLORS)]


def build_viewer_bundle(twin: dict, geometry_file: str | None = None) -> dict[str, Any]:
    assets_by_element: dict[str, Any] = {}
    uid_to_element: dict[str, int] = {}

    for asset in twin["assets"]:
        element_id = asset.get("elementId")
        if not isinstance(element_id, int):
            continue
        uid_to_element[asset["uid"]] = element_id
        revit = asset.get("revit", {})
        assets_by_element[str(element_id)] = {
            "uid": asset["uid"],
            "tag": asset.get("tag"),
            "sys": asset.get("system"),
            "sysLabel": asset.get("systemLabel"),
            "role": asset.get("role"),
            "roleLabel": asset.get("roleLabel"),
            "level": asset.get("level"),
            "cat": revit.get("category"),
            "family": revit.get("family"),
            "type": revit.get("type"),
            "sysName": revit.get("systemName"),
            #: mechanical / piping / electrical / other. Computed by the
            #: importer since the beginning and silently dropped at this
            #: boundary, so the browser has never been able to group by it.
            #: Note this is the MEP sub-discipline, NOT the 건축/구조/설비 axis -
            #: that one is `modelKind` on the geometry sets.
            "disc": asset.get("discipline"),
            "iso": bool(asset.get("isolation")),
            "curve": bool(asset.get("isCurve")),
            "deg": asset.get("degree"),
            "comp": asset.get("component"),
            #: designated supply origin for its system
            "src": bool(asset.get("isSource")),
            #: how many designated sources reach it; >1 means losing one does
            #: not starve it, 0 means supply cannot be attributed at all
            "srcN": asset.get("sourceCount") or 0,
            "geo": bool(asset.get("hasGeometry")),
            "sets": asset.get("geometrySets") or [],
            "bbox": asset.get("boundingBox"),
        }

    # Edges as elementId pairs plus a flow marker: [a, b, dir] where dir is
    # 0 unknown, 1 for a->b, -1 for b->a. A third number rather than a uid
    # keeps 4,178 edges small on the wire; `from`/`to` order carries no
    # direction of its own, so the marker has to be explicit.
    # Unresolvable endpoints are dropped rather than emitted as nulls, so the
    # browser never has to guard for them.
    edges: list[list[int]] = []
    directed_edges = 0
    for edge in twin["edges"]:
        a = uid_to_element.get(edge["from"])
        b = uid_to_element.get(edge["to"])
        if a is None or b is None:
            continue
        source = edge.get("flowFrom")
        if source == edge["from"]:
            direction = 1
        elif source == edge["to"]:
            direction = -1
        else:
            direction = 0
        if direction:
            directed_edges += 1
        edges.append([a, b, direction])

    present = Counter(
        a["sys"] for a in assets_by_element.values() if a["sys"]
    )
    # Built from the systems the assets actually carry, so nothing the mapping
    # minted can be missing from the legend. The label comes from the asset -
    # i.e. from the mapping - rather than from a parallel table here.
    # Most common label wins, not first-seen. Two Revit classifications can map
    # to one code (power circuits and the cable tray carrying them), and if they
    # disagree on the label the legend would otherwise show whichever asset the
    # iteration happened to reach first. The mapping should give them one label;
    # this makes the outcome deterministic even when it does not.
    label_votes: dict[str, Counter[str]] = {}
    for asset in assets_by_element.values():
        if asset["sys"]:
            label_votes.setdefault(asset["sys"], Counter())[
                asset["sysLabel"] or asset["sys"]
            ] += 1
    labels = {
        code: votes.most_common(1)[0][0] for code, votes in label_votes.items()
    }

    systems = [
        {
            "id": key,
            "label": labels.get(key, key),
            "color": color_for(key),
            "count": count,
            "withGeometry": sum(
                1 for a in assets_by_element.values()
                if a["sys"] == key and a["geo"]
            ),
        }
        # Ordered by the colour table where known, so the legend keeps a stable
        # reading order, then any newcomer alphabetically.
        for key, count in sorted(
            present.items(),
            key=lambda kv: (
                list(SYSTEM_COLORS).index(kv[0]) if kv[0] in SYSTEM_COLORS
                else len(SYSTEM_COLORS),
                kv[0],
            ),
        )
        if count > 0
    ]

    geometry_info = (twin.get("source") or {}).get("geometry") or {}
    mapping = twin.get("mapping", {})

    # Band order, read from the sets themselves rather than from a list of this
    # building's floor names.
    #
    # This used to be `floor_order = ["PHF", "RF", "7F", ... ]` and membership
    # in it was the ONLY thing deciding whether a set was a floor. Anything
    # else - a second model's sets, a band this building does not have - was
    # silently relabelled "X (전체)" and lost its coverage statistic. With three
    # models and ~33 sets that failure mode is the common case, so the question
    # is asked of the set's own `kind` and `band`, which the importer now
    # records.
    raw_sets = geometry_info.get("sets", [])
    # Lowest first, from the band table via the manifest. Falls back to
    # first-seen order for the legacy single-model build, which has no table.
    band_order = list(geometry_info.get("bandOrder") or []) or list(
        dict.fromkeys(e.get("band") for e in raw_sets if e.get("band"))
    )
    model_order = list(dict.fromkeys(
        e.get("model") for e in raw_sets if e.get("model")
    ))

    def sort_key(entry: dict) -> tuple[int, int, int, str]:
        model = entry.get("model")
        model_rank = model_order.index(model) if model in model_order else len(model_order)
        band = entry.get("band")
        if band in band_order:
            # Top-down, the way a building section reads: the band table is
            # ordered by elevation, so walking it backwards puts the roof first.
            return (model_rank, 0, len(band_order) - band_order.index(band), band)
        return (model_rank, 1, 0, entry["id"])

    geometry_sets = []
    for entry in sorted(raw_sets, key=sort_key):
        is_floor = entry.get("kind") == "band" or (
            # The legacy single-model build has no `kind`; there, a set with a
            # band is a floor and the complete set is the one called ALL.
            entry.get("kind") is None and bool(entry.get("band"))
        )
        label = entry.get("band") or entry["id"]
        if not is_floor:
            model_label = entry.get("modelLabel")
            label = f"{model_label} 전체" if model_label else f"{entry['id']} (전체)"
        geometry_sets.append({
            **entry,
            "label": label,
            "isFloor": is_floor,
            # Assets this set can show once loaded, after the system filter is
            # applied separately in the UI.
            "assetCount": entry.get("matchedAssets", 0),
        })

    # Which band the viewer should open on, instead of a hardcoded "1F".
    # `band_order` is lowest-first, so the first band that is not the pit is
    # the ground floor - without this file needing to know it is called "1F".
    above_pit = [b for b in band_order if b.upper() not in {"PIT", "B1", "B2"}]
    default_band = above_pit[0] if above_pit else (band_order[0] if band_order else None)

    context = twin.get("context") or {}
    rooms = context.get("rooms") or None

    return {
        "schemaVersion": "0.2.0",
        "geometryFile": geometry_file,
        "geometrySets": geometry_sets,
        "defaultBand": default_band,
        "models": twin.get("models"),
        "identity": twin.get("identity"),
        #: Architecture and structure: drawn, named and selectable, and
        #: deliberately outside the asset registry. Kept as a summary here -
        #: the elements themselves are large and are fetched separately.
        "context": {
            "byModel": (twin.get("models") or {}).get("context"),
            "elements": len(context.get("elements") or []),
            "rooms": (rooms or {}).get("counts"),
        } if context else None,
        "geometryMode": geometry_info.get("mode", "view"),
        "geometryNote": geometry_info.get("note"),
        # Which identity the geometry was joined on, and whether that pairing
        # was provable. Carried into the browser so the UI can say "this scene's
        # asset ids are unverified" instead of looking equally confident either
        # way - the failure mode is a twin that renders perfectly and attributes
        # some geometry to the wrong asset.
        "provenance": {
            "joinKey": geometry_info.get("joinKey"),
            "revision": (geometry_info.get("revision") or {}).get("expected"),
            "verifiedSets": (geometry_info.get("revision") or {}).get("verifiedSets") or [],
            "unverifiableSets": (geometry_info.get("revision") or {}).get("unverifiableSets") or [],
            "mismatchedSets": (geometry_info.get("revision") or {}).get("mismatchedSets") or [],
        },
        "unmappedColor": UNMAPPED_COLOR,
        "source": {
            "document": (twin.get("source") or {}).get("document"),
            "units": (twin.get("source") or {}).get("units"),
        },
        # What kind of building the mapping describes, so the UI can say which
        # model it is reading. No surrogate flag any more - the mapping names
        # this building's own systems, so every asset is genuine.
        "mapping": {
            "sourceKind": mapping.get("source_kind"),
            "note": mapping.get("note"),
        },
        "systems": systems,
        "assets": assets_by_element,
        "edges": edges,
        "isolationElementIds": sorted(
            int(k) for k, v in assets_by_element.items() if v["iso"]
        ),
        "stats": {
            "assets": len(assets_by_element),
            "assetsWithGeometry": sum(1 for a in assets_by_element.values() if a["geo"]),
            "edges": len(edges),
            "isolationDevices": sum(1 for a in assets_by_element.values() if a["iso"]),
            "byLevel": dict(Counter(a["level"] or "(none)" for a in assets_by_element.values())),
            "geometry": geometry_info,
            "flow": _flow_summary(twin, directed_edges, len(edges)),
            "supply": _supply_summary(twin),
        },
    }


def _supply_summary(twin: dict) -> dict:
    """Designated supply sources and how much of each system they attribute.

    Per system, like flow coverage, and for the same reason: cooling water is
    88.3% attributed while drainage has no source at all, and one global number
    would be true of neither.
    """
    source = (twin.get("report", {}).get("counts", {}) or {}).get("supply", {}) or {}
    by_system = {
        key: {
            "sources": value["sources"],
            "coveragePct": value["coveragePct"],
            "redundantlyFed": value["redundantlyFed"],
        }
        for key, value in (source.get("bySystem") or {}).items()
    }
    return {
        "designated": source.get("designated", 0),
        "bySystem": by_system,
        "unmatchedRules": source.get("unmatchedRules") or [],
        "note": source.get("note", ""),
    }


def _flow_summary(twin: dict, directed: int, total: int) -> dict:
    """What a directed trace can and cannot do on this model.

    Carried into the bundle because the answer is per-system, not global: the
    viewer must be able to say "this trace was direction-constrained" on exhaust
    and "this one was not" on cooling water, instead of showing one label that
    is true half the time.
    """
    source = (twin.get("report", {}).get("counts", {}) or {}).get("flow", {}) or {}
    by_system = {
        key: value["coveragePct"]
        for key, value in (source.get("bySystem") or {}).items()
    }
    return {
        "directedEdges": directed,
        "totalEdges": total,
        "coveragePct": round(100.0 * directed / total, 1) if total else 0.0,
        "declaredEdges": source.get("declaredEdges", 0),
        "inferredEdges": source.get("inferredEdges", 0),
        "coverageBySystem": by_system,
        "note": (
            "Revit declares connector direction only where the system type implies "
            "one, so coverage differs per system. A trace on a system at 0% is an "
            "undirected trace regardless of what was asked for."
        ),
    }


def build_rooms_bundle(twin: dict) -> dict[str, Any] | None:
    """The room schedule, as its own document.

    Separate from the main bundle on purpose. `viewer_model.json` is 2 MB and
    is fetched before anything renders; rooms are not needed for first paint.
    More to the point, the standalone room window needs the schedule and
    nothing else - making it download the MEP graph, the 4,178 edges and every
    asset record to render a table would be absurd.
    """
    rooms = ((twin.get("context") or {}).get("rooms")) or None
    if not rooms:
        return None

    by_band: dict[str, dict[str, Any]] = {}
    for room in rooms.get("rooms", []):
        band = room.get("band") or room.get("level") or "(미지정)"
        entry = by_band.setdefault(band, {"band": band, "rooms": 0, "areaM2": 0.0})
        entry["rooms"] += 1
        entry["areaM2"] = round(entry["areaM2"] + (room.get("areaM2") or 0), 2)

    # Band order follows the building, not the alphabet; the geometry report
    # already carries it.
    order = ((twin.get("source") or {}).get("geometry") or {}).get("bandOrder") or []
    rank = {band: index for index, band in enumerate(order)}
    bands = sorted(by_band.values(), key=lambda b: rank.get(b["band"], len(rank)))

    return {
        "schemaVersion": "0.1.0",
        "model": rooms.get("model"),
        "document": rooms.get("document"),
        "counts": rooms.get("counts"),
        "bands": bands,
        "unbanded": rooms.get("unbanded") or [],
        "rooms": rooms.get("rooms", []),
        "note": "Areas are square metres as Revit computes them. A room with "
                "placed=false has no location in the model and therefore no "
                "bounding box - it is kept because it is a real schedule row.",
    }


def write(twin_path: Path, output: Path, geometry_file: str | None = None, default_band: str | None = None) -> dict:
    twin = json.loads(twin_path.read_text(encoding="utf-8"))
    bundle = build_viewer_bundle(twin, geometry_file)
    if default_band is not None:
        # The rule above knows basements only as PIT/B1/B2; a model that names its storeys otherwise says which
        # band to open on. A band with no geometry set would open on an empty scene, so it is refused.
        bands = {s.get("band") for s in bundle.get("geometrySets", [])}
        if default_band not in bands:
            raise ValueError(f"--default-band {default_band!r} is not one of the bands: {sorted(b for b in bands if b)}")
        bundle["defaultBand"] = default_band
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(bundle, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )

    rooms = build_rooms_bundle(twin)
    if rooms:
        (output.parent / "rooms_model.json").write_text(
            json.dumps(rooms, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
    return bundle
