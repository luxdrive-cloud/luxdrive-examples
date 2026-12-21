"""CLI: bridge export -> normalized twin model.

    python -m bimtwin_importer build <export.json> -o <twin_model.json>
    python -m bimtwin_importer isolate <twin_model.json> --tag 1F-V-003
    python -m bimtwin_importer impact <twin_model.json> --tag 1F-CH-001
    python -m bimtwin_importer publish <data folder> --project <name or id>
    python -m bimtwin_importer publish-package <package folder> --project <name or id>
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import build as build_mod
from . import manifest as manifest_mod
from . import mapping as mapping_mod
from .graph import Graph


def _out(text: str = "") -> None:
    print(text)


def _find(twin: dict, tag_or_uid: str) -> dict:
    for asset in twin["assets"]:
        if asset.get("tag") == tag_or_uid or asset["uid"] == tag_or_uid:
            return asset
    raise SystemExit(f"no asset with tag or uid '{tag_or_uid}'")


def _graph(twin: dict) -> Graph:
    uids = [a["uid"] for a in twin["assets"]]
    uids += [e["uid"] for e in twin.get("excluded", []) if e.get("uid")]
    # Excluded nodes (sleeves etc.) stay in the graph but carry no system, so
    # they are transparent to a system-confined walk rather than blocking it.
    node_system = {a["uid"]: a.get("system") for a in twin["assets"]}
    return Graph.build(sorted(set(uids)), twin["edges"], node_system)


def cmd_build(args: argparse.Namespace) -> int:
    mapping = mapping_mod.load(args.mapping)

    # Two entry shapes, one code path below here: the legacy
    # `extract + -g SET=path` form resolves to a one-model manifest rather
    # than to a second branch through `build`.
    if args.manifest:
        if args.export:
            raise SystemExit(
                "pass either --manifest or a positional extract, not both"
            )
        try:
            plan = manifest_mod.load(args.manifest)
        except manifest_mod.ManifestError as problem:
            raise SystemExit(f"refusing to build: {problem}")
        geometry_mode = plan.geometry_mode
    else:
        if not args.export:
            raise SystemExit("pass an extract, or --manifest for a multi-model build")
        plan = manifest_mod.one_model(
            args.export,
            [build_mod.split_set_arg(spec) for spec in args.geometry_ids],
            geometry_mode=args.geometry_mode,
        )
        geometry_mode = args.geometry_mode

    registry = plan.registry
    export = build_mod.load_export(registry.extract)
    geometry_sets = [
        build_mod.geometry_set_from(spec, model)
        for model in plan.models
        for spec in model.sets
    ]

    documents: dict[str, object] = {}
    context: list[dict] = []
    for model in plan.models:
        payload = export if model.is_registry else build_mod.load_export(model.extract)
        documents[model.key] = payload.get("document") or {}
        if model.is_registry:
            continue
        context.append({
            "model": model,
            "export": payload,
            "rooms": (
                json.loads(model.rooms.read_text(encoding="utf-8"))
                if model.rooms else None
            ),
        })

    try:
        twin, report = build_mod.build(
            export, mapping, geometry_sets, geometry_mode, args.strict_revision,
            context=context or None,
            documents=documents if len(plan.models) > 1 else None,
            allow_id_collision=args.allow_id_collision,
            registry_key=registry.key,
            band_order=plan.band_order,
        )
    except build_mod.RevisionMismatch as mismatch:
        raise SystemExit(f"refusing to build: {mismatch}")
    except build_mod.IdentityCollision as clash:
        raise SystemExit(f"refusing to build: {clash}")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as fh:
        json.dump(twin, fh, ensure_ascii=False, indent=2 if args.pretty else None)

    size_kb = args.output.stat().st_size / 1024
    _out(f"wrote {args.output}  ({size_kb:,.0f} KB)")
    _out()
    _out("counts")
    for key, value in report.counts.items():
        if isinstance(value, dict):
            _out(f"  {key}:")
            for k, v in sorted(value.items(), key=lambda kv: -kv[1] if isinstance(kv[1], int) else 0):
                # Nested structures (the geometry report's revision block and
                # per-set list) print as one unreadable line here; they get
                # their own blocks below.
                if isinstance(v, (dict, list)):
                    continue
                _out(f"      {str(k):28} {v}")
        else:
            _out(f"  {key:28} {value}")

    # Provenance gets its own block rather than being buried in the counts: it
    # is the one thing that decides whether the geometry/asset pairing in this
    # file can be trusted at all.
    geometry = (twin.get("source") or {}).get("geometry") or {}
    if geometry:
        revision = geometry.get("revision") or {}
        expected = revision.get("expected") or {}
        _out()
        _out("geometry identity")
        _out(f"  {'join key':28} {geometry.get('joinKey')}")
        _out(f"  {'extract revision':28} "
             f"{expected.get('versionGuid') or '(extract carries no stamp)'}")
        _out(f"  {'sets verified':28} {len(revision.get('verifiedSets') or [])}")
        _out(f"  {'sets unverifiable':28} {len(revision.get('unverifiableSets') or [])}")
        _out(f"  {'sets mismatched':28} {len(revision.get('mismatchedSets') or [])}")
        for mismatch in revision.get("mismatchedSets") or []:
            _out(f"      ! {mismatch.get('set')}: {mismatch.get('reason')}")

        _out()
        _out(f"  {'set':6} {'join':10} {'nodes':>7} {'uniqueIds':>10} "
             f"{'assets':>7} {'own level':>10}")
        for entry in geometry.get("sets") or []:
            coverage = entry.get("ownLevelCoverage")
            _out(
                f"  {entry['id']:6} {entry.get('joinKey', '?'):10} "
                f"{entry.get('elementIds', 0):>7} {entry.get('uniqueIds', 0):>10} "
                f"{entry.get('matchedAssets', 0):>7} "
                f"{(f'{coverage:.0f}%' if coverage is not None else '-'):>10}"
            )

    if report.warnings:
        _out()
        _out("warnings")
        for warning in report.warnings:
            _out(f"  ! {warning}")
    else:
        _out()
        _out("no warnings")

    mapping_meta = twin.get("mapping", {})
    return 0


def cmd_from_ifc(args: argparse.Namespace) -> int:
    from . import ifc_extract  # IfcOpenShell and numpy are needed here only
    summary = ifc_extract.run(args.output, args.title, args.services, args.architecture,
                              exclude_categories=tuple(args.exclude_category))
    _out(json.dumps(summary, ensure_ascii=False, indent=2))
    _out(f"next: build --manifest {args.output / 'models.json'}")
    return 0


def cmd_viewer(args: argparse.Namespace) -> int:
    from . import viewer as viewer_mod

    bundle = viewer_mod.write(args.twin, args.output, args.geometry_file, args.default_band)
    size_kb = args.output.stat().st_size / 1024
    _out(f"wrote {args.output}  ({size_kb:,.0f} KB)")
    _out()
    stats = bundle["stats"]
    _out(f"  assets              {stats['assets']}")
    _out(f"  with geometry       {stats['assetsWithGeometry']}")
    _out(f"  edges               {stats['edges']}")
    _out(f"  isolation devices   {stats['isolationDevices']}")
    _out()
    _out("  systems in the bundle:")
    for system in bundle["systems"]:
        _out(f"    {system['id']:6} {system['label']:14} {system['color']}  "
             f"{system['count']:5} assets, {system['withGeometry']:5} with geometry")
    return 0


def cmd_publish(args: argparse.Namespace) -> int:
    from . import publish as publish_mod

    try:
        files = publish_mod.plan(args.data)
        total_mb = sum(file.size for file in files) / 1024 / 1024
        _out(f"{len(files)} files, {total_mb:,.1f} MB -> {publish_mod.TARGET_FOLDER}/")
        client = publish_mod.Client(args.server, os.environ.get("LUXDRIVE_TOKEN", ""))
        project = publish_mod.find_project(client, args.project)
        _out(f"project: {project['name']}  ({project['projectId']})  on {args.server}")
        if args.dry_run:
            for file in files:
                _out(f"  {file.path}  ({file.size / 1024:,.0f} KB)")
            _out("dry run: nothing was sent")
            return 0
        result = publish_mod.publish(client, project, files, _out)
    except publish_mod.PublishError as problem:
        raise SystemExit(f"not published: {problem}")
    _out(f"published: {len(result.uploaded)} uploaded, {len(result.unchanged)} unchanged")
    return 0


def cmd_publish_package(args: argparse.Namespace) -> int:
    from . import publish as publish_mod

    try:
        package_id, files = publish_mod.plan_package(args.package)
        target = f"{publish_mod.PACKAGES_FOLDER}/{package_id}"
        total_mb = sum(file.size for file in files) / 1024 / 1024
        _out(f"{len(files)} files, {total_mb:,.1f} MB -> {target}/")
        client = publish_mod.Client(args.server, os.environ.get("LUXDRIVE_TOKEN", ""))
        project = publish_mod.find_project(client, args.project)
        _out(f"project: {project['name']}  ({project['projectId']})  on {args.server}")
        if args.dry_run:
            for file in files:
                _out(f"  {file.path}  ({file.size / 1024:,.0f} KB)")
            _out("dry run: nothing was sent")
            return 0
        result = publish_mod.publish(client, project, files, _out, target=target)
    except publish_mod.PublishError as problem:
        raise SystemExit(f"not published: {problem}")
    _out(f"published: {len(result.uploaded)} uploaded, {len(result.unchanged)} unchanged")
    return 0


def cmd_isolate(args: argparse.Namespace) -> int:
    twin = json.loads(args.twin.read_text(encoding="utf-8"))
    target = _find(twin, args.tag)
    graph = _graph(twin)
    devices = set(twin["isolationDevices"])
    index = {a["uid"]: a for a in twin["assets"]}

    confine = not args.cross_systems
    isolation = graph.isolating_set(target["uid"], devices, confine_to_system=confine)
    collateral = graph.collateral(target["uid"], isolation, confine_to_system=confine)

    _out(f"target: {target.get('tag')}  {target['revit'].get('family')} "
         f"[{target.get('systemLabel') or target.get('system') or '-'}]")
    _out(f"  level {target.get('level')}  degree {target.get('degree')}  "
         f"component {target.get('component')}")
    _out()
    _out(f"isolation devices to close ({len(isolation)}):")
    if not isolation:
        _out("  NONE FOUND - this asset cannot be isolated with the devices in this model.")
    for uid in sorted(isolation):
        device = index.get(uid, {})
        _out(f"  {device.get('tag', uid):16} {device.get('roleLabel') or '-':20} "
             f"{device['revit'].get('family') if device.get('revit') else ''}")
    _out()
    _out(f"collateral loss ({len(collateral)} assets also cut off):")
    by_role: dict[str, int] = {}
    for uid in collateral:
        role = index.get(uid, {}).get("roleLabel") or index.get(uid, {}).get("role") or "(pipe/duct)"
        by_role[role] = by_role.get(role, 0) + 1
    for role, count in sorted(by_role.items(), key=lambda kv: -kv[1]):
        _out(f"  {role:28} {count}")
    return 0


def cmd_impact(args: argparse.Namespace) -> int:
    twin = json.loads(args.twin.read_text(encoding="utf-8"))
    target = _find(twin, args.tag)
    graph = _graph(twin)
    index = {a["uid"]: a for a in twin["assets"]}

    confine = not args.cross_systems

    if getattr(args, "supply", False):
        if not target.get("isSource"):
            _out(f"{target.get('tag')} is not a designated supply source.")
            _out("Sources are declared per system in the mapping's [[source]] rules.")
            return 1
        sources = {a["uid"] for a in twin["assets"] if a.get("isSource")}
        territory = graph.source_territory(sources, confine_to_system=confine)
        starved, held = graph.supply_loss(target["uid"], territory)
        _out(f"source: {target.get('tag')}  [{target.get('systemLabel') or '-'}]")
        _out()
        _out(f"loses supply: {len(starved)}")
        _out(f"held by another source: {len(held)}")
        _out()
        _out("NOTE: reachability from the source, not a downstream walk. Sources in one"
             " connected sub-network share all of it, so redundancy here means"
             " 'more than one source in this region', not a verified N+1.")
        by_role: dict[str, int] = {}
        for uid in starved:
            asset = index.get(uid)
            if not asset:
                continue
            role = asset.get("roleLabel") or asset.get("role") or "(pipe/duct)"
            by_role[role] = by_role.get(role, 0) + 1
        if by_role:
            _out()
            _out("starved by role:")
            for role, count in sorted(by_role.items(), key=lambda kv: -kv[1]):
                _out(f"  {role:28} {count}")
        return 0

    direction = getattr(args, "direction", None)
    trace = graph.trace(
        target["uid"], confine_to_system=confine, direction=direction
    )
    affected = trace.nodes - {target["uid"]}
    _out(f"target: {target.get('tag')}  {target['revit'].get('family')} "
         f"[{target.get('systemLabel') or '-'}]")
    _out()
    label = f"{direction} assets" if direction else "connected assets (undirected)"
    _out(f"{label}: {len(affected)}")
    if direction:
        pct = round(trace.confidence * 100)
        _out(
            f"  direction governed {pct}% of the traversed edges "
            f"({trace.directed_steps} directed / {trace.undirected_steps} unknown), "
            f"{trace.pruned} branch(es) pruned as reverse-flow"
        )
        if trace.confidence == 0:
            _out(
                "  WARNING: no edge in this region declares a direction, so this is "
                "the connected region. Do not read it as downstream."
            )

    by_role: dict[str, int] = {}
    by_system: dict[str, int] = {}
    for uid in affected:
        asset = index.get(uid)
        if not asset:
            continue
        role = asset.get("roleLabel") or asset.get("role") or "(pipe/duct)"
        by_role[role] = by_role.get(role, 0) + 1
        system = asset.get("systemLabel") or asset.get("system") or "(unmapped)"
        by_system[system] = by_system.get(system, 0) + 1

    _out()
    _out("by system:")
    for system, count in sorted(by_system.items(), key=lambda kv: -kv[1]):
        _out(f"  {system:28} {count}")
    _out()
    _out("by role (top 15):")
    for role, count in sorted(by_role.items(), key=lambda kv: -kv[1])[:15]:
        _out(f"  {role:28} {count}")

    _out()
    _out("NOTE: the connector graph is undirected - Revit records that two things "
         "are joined, not flow direction. These are assets in the same connected "
         "region, not strictly downstream consumers.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bimtwin_importer")
    sub = parser.add_subparsers(dest="command", required=True)

    p_build = sub.add_parser("build", help="transform a bridge export")
    p_build.add_argument("export", type=Path, nargs="?", default=None)
    p_build.add_argument(
        "--manifest", type=Path, default=None,
        help="a multi-model build plan (see data/models.json). Declares each "
             "Revit document, its extract, its geometry sets and whether it "
             "feeds the asset registry or the context inventory. Mutually "
             "exclusive with the positional extract.",
    )
    p_build.add_argument(
        "--allow-id-collision", action="store_true",
        help="downgrade an ElementId collision between documents from a refusal "
             "to a warning. ElementIds are unique only within one Revit "
             "document; when two share one, the viewer draws a single copy and "
             "the other model's geometry silently disappears.",
    )
    p_build.add_argument("-o", "--output", type=Path, required=True)
    p_build.add_argument("-m", "--mapping", type=Path, default=None)
    p_build.add_argument(
        "-g", "--geometry-ids", action="append", default=[], metavar="SET=PATH",
        help="Geometry set produced by tools/glb_element_ids.py, as SET=path "
             "(a bare path becomes the set 'default'). Repeatable - one per "
             "floor, plus an 'ALL' set for complete coverage.",
    )
    p_build.add_argument(
        "--geometry-mode", choices=["view", "level", "spatial"], default="view",
        help="how the geometry sets were produced. 'view': one Revit 3D view per "
             "floor (a shortfall means a section box). 'level': the complete export "
             "split by Revit level. 'spatial': split by the floor band each element "
             "physically occupies, so membership differs from level assignment by design.",
    )
    p_build.add_argument(
        "--strict-revision", action="store_true",
        help="fail instead of warning when a geometry set was stamped from a "
             "different document revision than this extract. Worth switching on "
             "for anything that ships: the resulting twin looks complete either "
             "way, it just binds some geometry to the wrong asset.",
    )
    p_build.add_argument("--pretty", action="store_true")
    p_build.set_defaults(func=cmd_build)

    p_view = sub.add_parser("viewer", help="emit the compact browser bundle")
    p_view.add_argument("twin", type=Path)
    p_view.add_argument("-o", "--output", type=Path, required=True)
    p_view.add_argument(
        "--geometry-file", default=None,
        help="path the viewer should fetch the GLB from, e.g. /data/geometry/fab1f.glb",
    )
    p_view.add_argument("--default-band", default=None,
                        help="the storey band to open on, when the model's names do not tell (e.g. E00_OKRD)")
    p_view.set_defaults(func=cmd_viewer)

    p_ifc = sub.add_parser("from-ifc", help="IFC files to extracts, rooms, stamped GLBs and a build plan")
    p_ifc.add_argument("-o", "--output", type=Path, required=True)
    p_ifc.add_argument("--title", required=True)
    p_ifc.add_argument("--services", type=Path, nargs="+", required=True,
                       help="the building-services IFC files: they make the asset registry and its network")
    p_ifc.add_argument("--architecture", type=Path, help="the architecture IFC file: context and rooms")
    p_ifc.add_argument("--exclude-category", action="append", default=[], metavar="NAME",
                       help="leave out elements of this source category (the authoring tool's, as the IFC records it), "
                            "e.g. the site round the building; repeatable, counted in quality.excludedByCategory")
    p_ifc.set_defaults(func=cmd_from_ifc)

    cross_help = (
        "do not confine the walk to the asset's own system. Off by default: "
        "physically joined networks (cooling water and condensate drainage) are "
        "not operationally joined, and crossing them floods the answer."
    )

    p_iso = sub.add_parser("isolate", help="S3: isolation plan for one asset")
    p_iso.add_argument("twin", type=Path)
    p_iso.add_argument("--tag", required=True, help="asset tag or uid")
    p_iso.add_argument("--cross-systems", action="store_true", help=cross_help)
    p_iso.set_defaults(func=cmd_isolate)

    p_imp = sub.add_parser("impact", help="S2: connected region for one asset")
    p_imp.add_argument("twin", type=Path)
    p_imp.add_argument("--tag", required=True, help="asset tag or uid")
    p_imp.add_argument("--cross-systems", action="store_true", help=cross_help)
    p_imp.add_argument(
        "--supply", action="store_true",
        help="treat the target as a designated supply source and report what loses "
             "supply if it trips, split from what another source also reaches. Works "
             "on systems with no flow direction, which is most of the water side.",
    )
    p_imp.add_argument(
        "--direction", choices=["downstream", "upstream"], default=None,
        help="follow declared flow direction instead of walking undirected. "
             "Coverage is per system (recirculated air 100%%, cooling water 4.2%%), "
             "so the output reports how much of the walk direction actually "
             "governed - at 0%% the result is the connected region under another name.",
    )
    p_imp.set_defaults(func=cmd_impact)

    p_pub = sub.add_parser(
        "publish",
        help="upload the bundle into a LUXDrive project's .twin/_fm folder, where the "
             "Digital twin page reads it. The token comes from LUXDRIVE_TOKEN.",
    )
    p_pub.add_argument("data", type=Path, help="the data folder holding twin/ and geometry/")
    p_pub.add_argument("--project", required=True, help="project id, or its exact name")
    p_pub.add_argument("--server", default="https://app.luxdrive.cloud")
    p_pub.add_argument("--dry-run", action="store_true",
                       help="check the files, the token and the project; send nothing")
    p_pub.set_defaults(func=cmd_publish)

    p_pkg = sub.add_parser(
        "publish-package",
        help="upload a package 'luxdata package' wrote into a LUXDrive project's .twin/_luxdata/<id> folder, "
             "where CAFM > Robot datasets lists it. The token comes from LUXDRIVE_TOKEN.",
    )
    p_pkg.add_argument("package", type=Path, help="the package folder holding package.json")
    p_pkg.add_argument("--project", required=True, help="project id, or its exact name")
    p_pkg.add_argument("--server", default="https://app.luxdrive.cloud")
    p_pkg.add_argument("--dry-run", action="store_true",
                       help="check the files, the token and the project; send nothing")
    p_pkg.set_defaults(func=cmd_publish_package)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Revit models carry CJK names
    raise SystemExit(main())
