"""Write Revit UniqueIds and a document revision stamp into a GLB.

Why this exists
---------------
Revit's FBX exporter writes `[ElementId]` into every object name and offers no
hook for anything else, so geometry arrives carrying ElementIds only. But
**ElementIds are reassigned when a model is reworked**: joining a GLB exported
from one revision to an asset extract taken from another can bind geometry to
the wrong asset, and nothing about the result looks wrong. UniqueId does not
move, which is why it - not ElementId - is the asset identity everywhere
downstream (PRD §5.3).

This tool closes the gap in the only place it can be closed: after the fact,
using the one artefact where both ids appear together - the
`bimtwin_export_model` extract.

What it writes
--------------
Per node, merged into `extras` (glTF's sanctioned place for application data,
and the one thing that survives both Blender's round trip and three.js's node
name rewriting - GLTFLoader hands it straight to `object.userData`):

    "extras": {"elementId": 17293320, "uniqueId": "706c1fe4-...-0107e016"}

Once per file, in `asset.extras.bimtwin`: which document revision the geometry
and the id map each came from, and whether they agree. A GLB is then
self-describing - you can tell what it is without the bundle that shipped it.

Run it on the FINAL GLBs, after any split step. Blender only round-trips glTF
extras when the exporter is asked to (`export_extras=True`), and the
`asset.extras` stamp never survives an import/export at all, so stamping last
is both simpler and the only reliable order.

    python glb_stamp.py <model.glb> --extract <export.json>
    python glb_stamp.py <model.glb> --extract <export.json> \
        --geometry-stamp <model.stamp.json>      # written by the Revit bridge
    python glb_stamp.py data/geometry/*.glb --extract <export.json>
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import glb


def unique_id_map(export: dict) -> dict[int, str]:
    """elementId -> uniqueId, over everything the extract describes.

    Includes `systems` as well as `assets`: an MEP system is not drawn, but
    costs nothing to carry and makes the map complete with respect to the
    extract.
    """
    mapping: dict[int, str] = {}
    for group in ("assets", "systems"):
        for item in export.get(group, []) or []:
            element_id = item.get("elementId")
            unique = item.get("uniqueId")
            if isinstance(element_id, int) and isinstance(unique, str) and unique:
                mapping[element_id] = unique
    return mapping


def revision_match(geometry: dict | None, data: dict | None) -> tuple[bool | None, list[str]]:
    """Do the geometry export and the id map come from the same revision?

    None means unknowable - the geometry stamp is missing (any GLB produced
    before this tool existed) or the document was never saved, so there is no
    versionGuid to compare. That is reported as unknown rather than as a pass:
    a check that silently succeeds when it cannot run is worse than no check.
    """
    notes: list[str] = []
    if not geometry or not data:
        notes.append(
            "no geometry stamp supplied, so the geometry revision is unknown. "
            "Pass --geometry-stamp <name>.stamp.json from the Revit export to "
            "make this verifiable."
        )
        return None, notes

    project_geometry = geometry.get("projectInfoUniqueId")
    project_data = data.get("projectInfoUniqueId")
    if project_geometry and project_data and project_geometry != project_data:
        notes.append(
            f"DIFFERENT DOCUMENTS: geometry is from '{geometry.get('title')}' and the "
            f"id map from '{data.get('title')}'. The ElementIds mean different things "
            f"in each; this stamping is not meaningful."
        )
        return False, notes

    version_geometry = geometry.get("versionGuid")
    version_data = data.get("versionGuid")
    if not version_geometry or not version_data:
        notes.append("one side has no versionGuid (unsaved document), so the revision "
                     "cannot be compared.")
        return None, notes

    if version_geometry != version_data:
        notes.append(
            f"REVISION MISMATCH: geometry was exported from revision "
            f"{version_geometry} (save #{geometry.get('numberOfSaves')}) and the id map "
            f"from {version_data} (save #{data.get('numberOfSaves')}). ElementIds are "
            f"only unique within a revision, so some uniqueIds written here may be "
            f"wrong. Re-export both from one revision."
        )
        return False, notes

    for side, stamp in (("geometry export", geometry), ("id map", data)):
        if stamp.get("isModified"):
            notes.append(
                f"the {side} was taken with unsaved edits in the model, so its "
                f"versionGuid names the previous save. The match above is only as "
                f"good as those edits were harmless."
            )
    return True, notes


def stamp_file(
    path: Path,
    mapping: dict[int, str],
    data_stamp: dict | None,
    geometry_stamp: dict | None,
    dry_run: bool = False,
) -> dict[str, Any]:
    container = glb.read(path)
    nodes = container.nodes
    ids = glb.element_ids(nodes)

    stamped = 0
    unmatched: list[int] = []     # has an ElementId the extract does not know
    without_id: list[str] = []    # no ElementId at all (view container, context)

    for node, element_id in zip(nodes, ids):
        if element_id is None:
            without_id.append(node.get("name", "") or "(unnamed)")
            continue

        extras = node.get("extras")
        if not isinstance(extras, dict):
            extras = {}
        extras["elementId"] = element_id

        unique = mapping.get(element_id)
        if unique:
            extras["uniqueId"] = unique
            stamped += 1
        else:
            # Architectural context (walls, slabs) is in the geometry but
            # outside the extract's MEP categories, so it legitimately has no
            # asset. Leave uniqueId absent rather than inventing one.
            extras.pop("uniqueId", None)
            unmatched.append(element_id)

        node["extras"] = extras

    match, notes = revision_match(geometry_stamp, data_stamp)

    distinct = {i for i in ids if i is not None}
    summary = {
        "file": path.name,
        "nodes": len(nodes),
        "distinctElementIds": len(distinct),
        "nodesStamped": stamped,
        "nodesWithoutId": len(without_id),
        "elementsWithoutAsset": len(set(unmatched)),
        "revisionMatch": match,
        "notes": notes,
    }

    asset = container.gltf.setdefault("asset", {})
    extras = asset.get("extras")
    if not isinstance(extras, dict):
        extras = {}
    # A GLB stamped before the FabTwin -> BimTwin rename carries the stamp under
    # the old key. Leaving it would put two stamps in one file, and the stale one
    # looks every bit as authoritative as the live one.
    extras.pop("fabtwin", None)
    extras["bimtwin"] = {
        "stampVersion": glb.STAMP_VERSION,
        # Which revision the geometry came from, and which the id map came
        # from. Kept separate on purpose: they are two different exports and
        # the whole point of the stamp is that they can disagree.
        "geometry": geometry_stamp,
        "data": data_stamp,
        "revisionMatch": match,
        "notes": notes,
        "counts": {
            "nodes": len(nodes),
            "distinctElementIds": len(distinct),
            "nodesWithUniqueId": stamped,
            "nodesWithoutElementId": len(without_id),
            "elementIdsWithoutAsset": len(set(unmatched)),
        },
        "note": "extras.uniqueId on each node is the persistent asset id "
                "(Revit Element.UniqueId). extras.elementId is valid only "
                "within the revision named above.",
    }
    asset["extras"] = extras

    if not dry_run:
        summary["bytes"] = glb.write(path, container)
    summary["sampleWithoutId"] = without_id[:3]
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="glb_stamp.py",
        description="Inject Revit UniqueIds and a revision stamp into GLB nodes.",
    )
    parser.add_argument("glb", type=Path, nargs="+", help="GLB file(s), edited in place")
    parser.add_argument(
        "--extract", type=Path, required=True,
        help="bimtwin_export_model payload - the only artefact carrying both "
             "elementId and uniqueId",
    )
    parser.add_argument(
        "--geometry-stamp", type=Path, default=None,
        help="<name>.stamp.json written beside the FBX by the Revit bridge. "
             "Without it the revision check cannot run.",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="report what would be written without touching the files",
    )
    parser.add_argument(
        "--allow-revision-mismatch", action="store_true",
        help="stamp anyway when the two sides are from different revisions. "
             "Off by default: the uniqueIds would be silently wrong.",
    )
    args = parser.parse_args()

    export = glb.load_export(args.extract)
    mapping = unique_id_map(export)
    if not mapping:
        print(f"! {args.extract} carries no elementId/uniqueId pairs - nothing to map")
        return 2

    data_stamp = export.get("document")
    if not isinstance(data_stamp, dict):
        data_stamp = None
    elif "versionGuid" not in data_stamp:
        print(f"  note: {args.extract.name} predates revision stamping "
              f"(document block has title/path only), so the revision is unknown.")

    geometry_stamp = None
    if args.geometry_stamp:
        geometry_stamp = json.loads(args.geometry_stamp.read_text(encoding="utf-8"))

    print(f"  id map: {len(mapping):,} elementId -> uniqueId pairs "
          f"from {args.extract.name}")

    failures = 0
    for path in args.glb:
        if not path.exists():
            print(f"! {path} does not exist")
            failures += 1
            continue

        probe = stamp_file(path, mapping, data_stamp, geometry_stamp, dry_run=True)
        if probe["revisionMatch"] is False and not args.allow_revision_mismatch:
            print(f"! {path.name}: refusing to stamp -")
            for note in probe["notes"]:
                print(f"      {note}")
            print("      pass --allow-revision-mismatch to override")
            failures += 1
            continue

        result = stamp_file(path, mapping, data_stamp, geometry_stamp, dry_run=args.dry_run)
        verdict = {True: "same revision", False: "MISMATCH", None: "revision unknown"}[
            result["revisionMatch"]
        ]
        print(
            f"  {result['file']}: {result['nodes']} nodes, "
            f"{result['nodesStamped']} stamped with uniqueId, "
            f"{result['elementsWithoutAsset']} elements with no asset, "
            f"{result['nodesWithoutId']} with no id  [{verdict}]"
            + ("  (dry run)" if args.dry_run else "")
        )
        for note in result["notes"]:
            print(f"      ! {note}")
        if result["nodesStamped"] == 0:
            print("      ! nothing was stamped - the extract and this GLB do not "
                  "describe the same model")
            failures += 1
        if result["sampleWithoutId"]:
            print(f"      no-id samples: {result['sampleWithoutId']}")

    return 1 if failures else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Revit models carry CJK names
    raise SystemExit(main())
