"""luxdata: convert a BIM model into a dataset, and check a dataset.

    luxdata convert-ifc -o out/digital-hub --name "Digital Hub" arc.ifc heating.ifc
    luxdata convert-revit -o out/my-building exports/arc.extract.json exports/arc.rooms.json
    luxdata validate out/digital-hub --report out/digital-hub/report.json
    luxdata route out/digital-hub 0-8 2-13
    luxdata plan out/digital-hub E01_OKRD -o e01.svg
    luxdata export-scene out/digital-hub E01_OKRD arc.ifc -o e01.usdc
    luxdata render-views out/digital-hub E01_OKRD e01.usdc -o out/e01-views
    luxdata run-episodes out/digital-hub E01_OKRD e01.usdc -o out/e01-runs
    luxdata furnish out/digital-hub E01_OKRD e01.usdc -o e01-furnished-0.usdc --seed 0
    luxdata package out/digital-hub -o out/e01-package --id digital-hub-e01 --scene e01.usdc --runs out/e01-runs
    luxdata isolate out/digital-hub ifc:<a radiator's id>
    luxdata supports out/digital-hub ifc:<a slab's id>

Exit codes: 0 done (validate: no errors), 1 the dataset has errors, 2 bad input.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from . import __version__

#: Entity ids of furniture added by `furnish` start with this (luxdata.furnish.PREFIX); they are not in the dataset.
FURNITURE = "furniture/"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "dataset"


def _convert_ifc(args: argparse.Namespace) -> int:
    from .ifc_source import read_ifc

    sources, used = [], set()
    for item in args.files:
        # FILE or SOURCE_ID=FILE; the id defaults to the file name.
        source_id, _, file_name = item.rpartition("=") if "=" in item and not Path(item).exists() else ("", "", item)
        path = Path(file_name)
        if not path.is_file():
            print(f"luxdata: no such file: {path}", file=sys.stderr)
            return 2
        source_id = _slug(source_id or path.stem)
        if source_id in used:
            print(f"luxdata: two sources would be called {source_id!r}; name them with ID=FILE", file=sys.stderr)
            return 2
        used.add(source_id)
        print(f"reading {path.name} as {source_id} ...", file=sys.stderr)
        sources.append(read_ifc(path, source_id, with_geometry=not args.no_geometry, rights=_rights(args)))
    return _write(args, sources)


def _convert_revit(args: argparse.Namespace) -> int:
    from .revit_source import NotAnExport, files_of, read_revit

    files: list[tuple[str, Path]] = []
    for item in args.files:
        source_id, _, file_name = item.rpartition("=") if "=" in item and not Path(item).exists() else ("", "", item)
        path = Path(file_name)
        found = files_of(path) if path.exists() else []
        if not found:
            print(f"luxdata: no Revit export at {path}", file=sys.stderr)
            return 2
        if source_id and len(found) > 1:
            print(f"luxdata: {path} holds {len(found)} exports; ID= names one file", file=sys.stderr)
            return 2
        for export in found:
            name = _slug(source_id or export.name.removesuffix(".json"))
            if name in {used for used, _ in files}:
                print(f"luxdata: two sources would be called {name!r}; name them with ID=FILE", file=sys.stderr)
                return 2
            files.append((name, export))
    try:
        sources = read_revit(files, _rights(args))
    except (NotAnExport, json.JSONDecodeError) as problem:
        print(f"luxdata: {problem}", file=sys.stderr)
        return 2
    return _write(args, sources)


def _rights(args: argparse.Namespace) -> dict:
    return {"license": args.license, "rights_holder": args.rights_holder, "origin_url": args.origin_url}


def _write(args: argparse.Namespace, sources: list) -> int:
    from .dataset import merge, write

    name = args.name or Path(args.files[0]).stem
    dataset = merge(sources, args.id or _slug(name), name)
    write(dataset, Path(args.output))
    counts = dataset["manifest"]["counts"]
    print(f"wrote {args.output}: {counts['spaces']} spaces, {counts['entities']} entities, {counts['relations']} relations")
    for note in dataset["manifest"].get("notes", []):
        print(f"note: {note}")
    return 0


def _validate(args: argparse.Namespace) -> int:
    from .validate import validate_folder

    folder = Path(args.folder)
    if not (folder / "dataset.json").is_file():
        print(f"luxdata: {folder} has no dataset.json", file=sys.stderr)
        return 2
    dataset, report = validate_folder(folder)
    result = report.as_dict(dataset)
    if args.report:
        Path(args.report).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"{result['records']} records: {result['errors']} errors, {result['warnings']} warnings")
    for key, count in result["by_code"].items():
        print(f"  {key}: {count}")
    for problem in result["first_errors"][:10]:
        print(f"  error {problem['code']} at {problem['where']}: {problem['message']}")
    return 0 if result["ok"] else 1


def _package(args: argparse.Namespace) -> int:
    from .package import PackageError, write

    try:
        manifest = write(Path(args.output), args.id, args.name, Path(args.folder),
                         [Path(scene) for scene in args.scene], [Path(run) for run in args.runs])
    except PackageError as problem:
        print(f"luxdata: not packaged: {problem}", file=sys.stderr)
        return 2
    print(f"{manifest['package_id']}: {len(manifest['files'])} files, {manifest['total_bytes'] / 1024 / 1024:,.1f} MB "
          f"({len(manifest['scenes'])} scenes, {len(manifest['runs'])} runs) -> {args.output}")
    unlicensed = [s["source_id"] for s in manifest["dataset"]["sources"] if not s.get("license")]
    if unlicensed:
        print(f"  no license recorded for: {', '.join(unlicensed)} (convert with --license to record it)")
    return 0


def _find_space(dataset: dict, text: str, kinds: tuple[str, ...]) -> dict | None:
    """A space by identifier, or by name when exactly one space of those kinds has it."""
    spaces = [s for s in dataset["spaces"] if s["kind"] in kinds]
    for space in spaces:
        if space["space_id"] == text:
            return space
    named = [s for s in spaces if text in (s["name"], s.get("long_name"))]
    return named[0] if len(named) == 1 else None


def _route(args: argparse.Namespace) -> int:
    from .dataset import read
    from .space_graph import route

    dataset = read(Path(args.folder))
    start, goal = (_find_space(dataset, text, ("room",)) for text in (args.start, args.goal))
    for text, found in ((args.start, start), (args.goal, goal)):
        if found is None:
            print(f"luxdata: no single room is called {text!r}; use its space_id", file=sys.stderr)
            return 2
    steps = route(dataset, start["space_id"], goal["space_id"])
    if steps is None:
        print(f"no way from {start['name']} to {goal['name']} in this dataset")
        return 1
    spaces = {s["space_id"]: s for s in dataset["spaces"]}
    entities = {e["entity_id"]: e for e in dataset["entities"]}
    if args.json:
        print(json.dumps(steps, ensure_ascii=False, indent=2))
        return 0
    for step in steps:
        room = spaces[step["room"]]
        label = f"{room['name']}" + (f" ({room['long_name']})" if room.get("long_name") else "")
        if step["via"] is None and step is not steps[0]:
            print(f"  -> {label}   by an open passage")
        elif step["via"] is None:
            print(f"start {label}")
        else:
            via = entities[step["via"]]
            print(f"  -> {label}   through {via['semantic']['class']} {step['via']}")
    return 0


def _plan(args: argparse.Namespace) -> int:
    from .dataset import read
    from .plan import storey_plan

    dataset = read(Path(args.folder))
    storey = _find_space(dataset, args.storey, ("storey",))
    if storey is None:
        names = ", ".join(sorted(s["name"] or s["space_id"] for s in dataset["spaces"] if s["kind"] == "storey"))
        print(f"luxdata: no single storey is called {args.storey!r}; there is: {names}", file=sys.stderr)
        return 2
    Path(args.output).write_text(storey_plan(dataset, storey["space_id"], scale=args.scale), encoding="utf-8", newline="\n")
    print(f"wrote {args.output}")
    return 0


def _export_scene(args: argparse.Namespace) -> int:
    import tempfile

    from .dataset import read
    from .scene import SceneError, collect, find_blender, save_package, write_usd

    output = Path(args.output)
    if output.suffix not in (".usd", ".usda", ".usdc"):
        print("luxdata: the output must be a .usdc, .usda or .usd file", file=sys.stderr)
        return 2
    dataset = read(Path(args.folder))
    storey = _find_space(dataset, args.storey, ("storey",))
    if storey is None:
        names = ", ".join(sorted(s["name"] or s["space_id"] for s in dataset["spaces"] if s["kind"] == "storey"))
        print(f"luxdata: no single storey is called {args.storey!r}; there is: {names}", file=sys.stderr)
        return 2
    try:
        blender = find_blender(args.blender)  # before the slow part
        parts, report = collect(dataset, storey["space_id"], [Path(f) for f in args.files])
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="luxdata-") as folder:
            package, written = Path(folder) / "parts.npz", Path(folder) / f"scene{output.suffix}"
            save_package(parts, f"{dataset['manifest']['name']}, {storey['name']}", package, storey)
            report["scene"] = write_usd(package, written, blender)
            output.write_bytes(written.read_bytes())
    except (SceneError, OSError) as problem:
        print(f"luxdata: {problem}", file=sys.stderr)
        return 2
    report_path = Path(args.report) if args.report else output.with_suffix(".report.json")
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    scene = report["scene"]
    print(f"wrote {output}: {scene['objects']} objects, {scene['joints']} door hinges")
    for result, count in report["doors_by_result"].items():
        print(f"  doors {result}: {count}")
    blocked = sum(1 for door in report["doors"] for leaf in door["leaves"] if leaf["blocked_by"])
    print(f"  leaves that run into something before they are fully open: {blocked}")
    if report["objects_without_shape"]:
        print(f"  objects without a shape, left out: {len(report['objects_without_shape'])}")
    print(f"  problems found by OpenUSD's validators: {scene['validation']['problems']}")
    print(f"report: {report_path}")
    broken = scene["objects_missing"] or scene["objects_twice"] or scene["joint_problems"] or scene["validation"]["problems"]
    return 1 if broken else 0


def _render_views(args: argparse.Namespace) -> int:
    from .dataset import read
    from .pinhole import intrinsics
    from .scene import SceneError
    from .views import lights_of, openlabel, render, way_of

    size = re.fullmatch(r"(\d+)x(\d+)", args.size)
    if not size or not (10 <= args.fov <= 150) or args.views < 1 or args.samples < 2:
        print("luxdata: --size is like 640x480, --fov 10 to 150 degrees, --views at least 1, --samples at least 2", file=sys.stderr)
        return 2
    output = Path(args.output)
    if output.exists() and any(output.iterdir()):
        print(f"luxdata: {output} is not empty; give a new folder", file=sys.stderr)
        return 2
    dataset = read(Path(args.folder))
    storey = _find_space(dataset, args.storey, ("storey",))
    if storey is None:
        print(f"luxdata: no single storey is called {args.storey!r}", file=sys.stderr)
        return 2
    lidar = None if args.no_lidar else {"rings": 16, "columns": 900, "lowest_deg": -15.0, "highest_deg": 15.0, "range_m": 50.0}
    job = {"camera": intrinsics(int(size[1]), int(size[2]), args.fov), "views": args.views, "samples": args.samples,
           "height_m": args.height, "clearance_m": 0.3, "open_doors": not args.doors_shut, "device": args.device,
           "lidar": lidar, "places": way_of(dataset, storey["space_id"]), "lamps": lights_of(dataset, storey["space_id"])}
    try:
        if not job["places"]:
            raise SceneError("no room of this storey is joined to another, so there is no way for a camera")
        seen = render(Path(args.scene), job, output, args.blender)
        if not seen["views"]:
            raise SceneError("no place on the way has room for the camera at this height")
        unknown = {o["entity_id"] for o in seen["objects"] if not o["entity_id"].startswith(FURNITURE)} - {e["entity_id"] for e in dataset["entities"]}
        if unknown:
            raise SceneError(f"{len(unknown)} objects of the scene are not in the dataset: was it made from this one?")
    except (SceneError, OSError) as problem:
        print(f"luxdata: {problem}", file=sys.stderr)
        return 2
    labels = openlabel(dataset, storey, seen)
    (output / "labels.json").write_text(json.dumps(labels, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    check = seen["check"]
    report = {
        "generator": f"luxdata {__version__}", "dataset_id": dataset["manifest"]["dataset_id"], "storey": storey["space_id"],
        "views": len(seen["views"]), "rooms_seen_from": len({v["room"] for v in seen["views"]}), "places": seen["places"],
        "objects_labelled": len(labels["openlabel"]["objects"]), "camera": seen["camera"], "lidar": lidar,
        "assumed": ["lamps", "surface colours by class", "camera height", "doors open to their limit" if not args.doors_shut else "doors shut"],
        "ideal": ["no lens distortion", "no sensor noise", "glass is opaque to the camera, the depth and the lidar"],
        "check": check, "seconds": seen["seconds"], "device": seen["device"], "blender": seen["blender"],
    }
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    off = check["depth_point_to_surface_m"]
    print(f"wrote {output}: {report['views']} views from {report['rooms_seen_from']} rooms, {report['objects_labelled']} objects labelled")
    print(f"  checked against separate rays: {check['index_differs']} of {check['pixels_checked']} pixels name another object")
    if off:
        print(f"  depth to the object's surface: median {off['median'] * 1000:.2f} mm, 99 % within {off['p99'] * 1000:.2f} mm, worst {off['max'] * 1000:.2f} mm")
    print(f"  {sum(seen['seconds'].values()):.0f} s on {seen['device']}")
    # Pixels on the edge between two objects may fall either way; more than a few are an error in the camera.
    broken = check["index_differs"] > 0.01 * check["pixels_checked"] or (off and off["p99"] > 0.01)
    return 1 if broken else 0


def _run_episodes(args: argparse.Namespace) -> int:
    import hashlib
    import tempfile
    from collections import Counter

    from .dataset import read
    from .episodes import BEAMS, DT_S, MARGIN_M, RESULTS, ROBOT, SCAN_M, STEP_OVER_M, World, floor_level, rooms_of, run, triangles_of
    from .scene import SceneError

    output = Path(args.output)
    if output.exists() and any(output.iterdir()):
        print(f"luxdata: {output} is not empty; give a new folder", file=sys.stderr)
        return 2
    if args.episodes < 1 or args.radius <= 0 or args.robot_height <= STEP_OVER_M or args.disturbance < 0:
        print("luxdata: --episodes at least 1, --radius and --robot-height above 0, --disturbance not below 0", file=sys.stderr)
        return 2
    dataset = read(Path(args.folder))
    storey = _find_space(dataset, args.storey, ("storey",))
    if storey is None:
        print(f"luxdata: no single storey is called {args.storey!r}", file=sys.stderr)
        return 2
    robot = {**ROBOT, "radius_m": args.radius, "height_m": args.robot_height}
    rooms = rooms_of(dataset, storey["space_id"])
    try:
        if not rooms:
            raise SceneError("this storey has no rooms with an outline")
        with tempfile.TemporaryDirectory(prefix="luxdata-") as folder:
            triangles, names, owner = triangles_of(Path(args.scene), Path(folder) / "triangles.npz", not args.doors_shut, args.blender)
        if {n for n in names if not n.startswith(FURNITURE)} - {e["entity_id"] for e in dataset["entities"]}:
            raise SceneError("the scene has objects that are not in the dataset: was it made from this one?")
        floor = floor_level(triangles, rooms)
        world = World(triangles, owner, floor, robot)
        records, without_place = run(world, rooms, names, args.episodes, args.seed, args.disturbance, output)
    except (SceneError, OSError) as problem:
        print(f"luxdata: {problem}", file=sys.stderr)
        return 2
    with (output / "episodes.jsonl").open("w", encoding="utf-8", newline="\n") as lines:
        for record in records:
            lines.write(json.dumps(record, ensure_ascii=False) + "\n")
    counts = Counter(r["result"] for r in records)
    report = {
        "generator": f"luxdata {__version__}", "dataset_id": dataset["manifest"]["dataset_id"], "storey": storey["space_id"],
        "zone": f"{dataset['manifest']['dataset_id']}/{storey['space_id']}", "split": args.split, "seed": args.seed,
        "scene_sha256": hashlib.sha256(Path(args.scene).read_bytes()).hexdigest(),
        "episodes": len(records), "results": {r: counts.get(r, 0) for r in RESULTS}, "frames": sum(r["frames"] for r in records),
        "floor_m": floor, "robot": robot, "dt_s": DT_S, "planning_margin_m": MARGIN_M, "steps_over_m": STEP_OVER_M,
        "scan": {"beams": BEAMS, "range_m": SCAN_M, "first": "ahead", "turn": "to the left"},
        "state": ["x_m", "y_m", "yaw_rad", "speed_m_s", "turn_rad_s"], "action": ["wanted_speed_m_s", "wanted_turn_rad_s"],
        "disturbance": args.disturbance, "doors": "shut" if args.doors_shut else "open to their limit",
        "rooms_without_a_place": without_place,
        "assumed": ["the robot's size, speeds and accelerations", "doors open" if not args.doors_shut else "doors shut"],
        "ideal": ["no slip, no weight, no physics engine", "the robot knows where it is", "nothing else moves"],
    }
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {output}: {len(records)} runs, {report['frames']} frames, split {args.split}")
    for result in RESULTS:
        print(f"  {result}: {counts.get(result, 0)}")
    if without_place:
        print(f"  rooms with no place for the robot, never drawn: {len(without_place)} of {len(rooms)}")
    return 0


def _furnish(args: argparse.Namespace) -> int:
    import tempfile
    from collections import Counter

    import numpy

    from .dataset import read
    from .episodes import ROBOT, World, floor_level, rooms_of, triangles_of
    from .furnish import KINDS, either, scatter, write
    from .scene import SceneError

    output = Path(args.output)
    if output.suffix not in (".usd", ".usda", ".usdc") or not (0 < args.share < 0.6):
        print("luxdata: the output must be a .usdc, .usda or .usd file, and --share between 0 and 0.6", file=sys.stderr)
        return 2
    dataset = read(Path(args.folder))
    storey = _find_space(dataset, args.storey, ("storey",))
    if storey is None:
        print(f"luxdata: no single storey is called {args.storey!r}", file=sys.stderr)
        return 2
    try:
        with tempfile.TemporaryDirectory(prefix="luxdata-") as folder:
            # Doors both shut and open: a piece must not close a way with the leaf standing either way.
            triangles, names, owner = triangles_of(Path(args.scene), Path(folder) / "shut.npz", False, args.blender)
            opened, _, opened_owner = triangles_of(Path(args.scene), Path(folder) / "open.npz", True, args.blender)
            if any(n.startswith(FURNITURE) for n in names):
                raise SceneError("this scene has furniture already; furnish the scene export-scene wrote")
            entities = {e["entity_id"]: e for e in dataset["entities"]}
            if set(names) - set(entities):
                raise SceneError("the scene has objects that are not in the dataset: was it made from this one?")
            rooms = rooms_of(dataset, storey["space_id"])
            floor = floor_level(triangles, rooms) if rooms else (storey.get("elevation_m") or {}).get("value")
            if floor is None:
                raise SceneError("this storey has neither rooms nor an elevation, so its floor is unknown")
            robot = {**ROBOT, "radius_m": args.radius}
            ways = [World(triangles, owner, float(floor), robot), World(opened, opened_owner, float(floor), robot)]
            world = either(*ways)
            classes = numpy.array([entities[n]["semantic"]["class"] for n in names])
            pieces, summary = scatter(world, classes, args.share, args.seed, ways=ways)
            output.parent.mkdir(parents=True, exist_ok=True)
            scene = write(Path(args.scene), pieces, output, Path(folder) / "pieces.npz", args.blender)
    except (SceneError, OSError) as problem:
        print(f"luxdata: {problem}", file=sys.stderr)
        return 2
    report = {
        "generator": f"luxdata {__version__}", "dataset_id": dataset["manifest"]["dataset_id"], "storey": storey["space_id"],
        "seed": args.seed, "floor_m": float(floor), "robot_radius_m": args.radius, **summary,
        "by_kind": dict(Counter(p["kind"] for p in pieces)),
        "kinds": {k: {"against_wall": v["against_wall"], "size_m": v["size"], "weight": v["weight"], "value_source": "assumed"} for k, v in KINDS.items()},
        "rules": ["nothing in a wall or another piece", "1.0 m kept clear of doors, shut and open, and 0.6 m of stairs",
                  "no piece cuts the robot's free floor in two or closes off a part of it", "only where the model has a floor"],
        "pieces": [{k: p[k] for k in ("entity_id", "kind", "origin", "turn_rad", "size_m")} for p in pieces],
        "scene": scene,
    }
    report_path = output.with_suffix(".report.json")
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {output}: {len(pieces)} pieces on {summary['covered_m2']} of {summary['open_floor_m2']} m² open floor "
          f"({summary['covered_share']:.1%}, wanted {args.share:.0%})")
    print("  " + ", ".join(f"{k} {n}" for k, n in report["by_kind"].items()))
    print(f"report: {report_path}")
    broken = scene["objects_missing"] or scene["objects_twice"] or scene["validation"]["problems"]
    return 1 if broken else 0


def _check_splits(args: argparse.Namespace) -> int:
    from .episodes import shared_zones

    shared = shared_zones([Path(f) for f in args.folders])
    for zone in shared:
        print(f"in more than one split: {zone}")
    print(f"{len(args.folders)} folders, {len(shared)} storeys in more than one split")
    return 1 if shared else 0


def _label(entity: dict, spaces: dict) -> str:
    storey = spaces.get(entity.get("storey") or "", {}).get("name")
    kind = entity["semantic"].get("predefined_type")
    return (
        f"{entity['semantic']['class']}{' ' + kind if kind else ''} {entity['entity_id']}"
        + (f"  {entity['name']}" if entity.get("name") else "")
        + (f"  [{storey}]" if storey else "")
    )


def _isolate(args: argparse.Namespace) -> int:
    from collections import Counter

    from .dataset import read
    from .services import isolate

    dataset = read(Path(args.folder))
    result = isolate(dataset, args.entity)
    if result is None:
        print(f"luxdata: {args.entity} is not a connected building-services object of this dataset", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    entities = {e["entity_id"]: e for e in dataset["entities"]}
    spaces = {s["space_id"]: s for s in dataset["spaces"]}
    print(f"to shut off {_label(entities[result['target']], spaces)}")
    print(f"close {len(result['valves'])} valves:")
    for valve in result["valves"]:
        note = "" if valve["type_stated"] else "   (type not stated in the model: check that it shuts)"
        print(f"  {_label(entities[valve['entity_id']], spaces)}{note}")
    classes = Counter(entities[e]["semantic"]["class"] for e in result["section"])
    print(f"shut off with it: {len(result['section'])} objects ({', '.join(f'{n} {c}' for c, n in classes.most_common())})")
    for entity_id in result["section"]:
        entity = entities[entity_id]
        if entity["semantic"]["class"] not in ("PipeSegment", "PipeFitting", "DuctSegment", "DuctFitting") and entity_id != result["target"]:
            print(f"  {_label(entity, spaces)}")
    if result["open_ends"]:
        print(f"{len(result['open_ends'])} objects in the section have a port joined to nothing: the section may be open there")
    return 0


def _supports(args: argparse.Namespace) -> int:
    from .dataset import read
    from .structure import load_path

    dataset = read(Path(args.folder))
    entities = {e["entity_id"]: e for e in dataset["entities"]}
    if args.entity not in entities:
        print(f"luxdata: {args.entity} is not an entity of this dataset", file=sys.stderr)
        return 2
    spaces = {s["space_id"]: s for s in dataset["spaces"]}
    levels = load_path(dataset, args.entity)
    print(_label(entities[args.entity], spaces))
    if not levels:
        print("  rests on nothing that was found")
        return 1
    for depth, level in enumerate(levels, start=1):
        print(f"{'  ' * depth}rests on:" if depth == 1 else f"{'  ' * depth}which rest on:")
        for entity_id in level:
            print(f"{'  ' * depth}  {_label(entities[entity_id], spaces)}")
    return 0


def _compare(args: argparse.Namespace) -> int:
    from .dataset import read
    from .reference import compare

    result = compare(read(Path(args.folder)), json.loads(Path(args.reference).read_text(encoding="utf-8")))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not result["missing"] and not result["unexpected"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="luxdata", description=__doc__.splitlines()[0])
    parser.add_argument("--version", action="version", version=f"luxdata {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    convert = commands.add_parser("convert-ifc", help="write a dataset from one or more IFC files of one building")
    convert.add_argument("files", nargs="+", metavar="FILE", help="IFC file, or ID=FILE to name the source; the first is primary")
    convert.add_argument("-o", "--output", required=True, help="folder to write the dataset into")
    convert.add_argument("--name", help="the dataset's name (default: the first file's name)")
    convert.add_argument("--id", help="the dataset's id (default: from the name)")
    convert.add_argument("--no-geometry", action="store_true", help="skip bounding boxes; much faster, geometry is null")
    convert.set_defaults(run=_convert_ifc)

    revit = commands.add_parser("convert-revit", help="write a dataset from the Revit add-in's exports of one building")
    revit.add_argument("files", nargs="+", metavar="FILE",
                       help="an extract, a room schedule or a .twin/<model> folder, or ID=FILE; the first is primary")
    revit.add_argument("-o", "--output", required=True, help="folder to write the dataset into")
    revit.add_argument("--name", help="the dataset's name (default: the first file's name)")
    revit.add_argument("--id", help="the dataset's id (default: from the name)")
    revit.set_defaults(run=_convert_revit)
    for command in (convert, revit):
        command.add_argument("--license", help="the license the source model is under, recorded per source")
        command.add_argument("--rights-holder", help="who holds the rights to the source model")
        command.add_argument("--origin-url", help="where the source model was obtained")

    check = commands.add_parser("validate", help="check a dataset folder against the schemas and its own references")
    check.add_argument("folder")
    check.add_argument("--report", help="write the full report as JSON to this file")
    check.set_defaults(run=_validate)

    way = commands.add_parser("route", help="the rooms and doors from one room to another")
    way.add_argument("folder")
    way.add_argument("start", help="a room's name or space_id")
    way.add_argument("goal", help="a room's name or space_id")
    way.add_argument("--json", action="store_true", help="print the steps as JSON")
    way.set_defaults(run=_route)

    drawing = commands.add_parser("plan", help="draw one storey as SVG: rooms, doors and what each door joins")
    drawing.add_argument("folder")
    drawing.add_argument("storey", help="a storey's name or space_id")
    drawing.add_argument("-o", "--output", required=True)
    drawing.add_argument("--scale", type=float, default=14.0, help="pixels per metre (default 14)")
    drawing.set_defaults(run=_plan)

    scene = commands.add_parser("export-scene", help="write one storey as an OpenUSD scene with collision shapes and door hinges")
    scene.add_argument("folder")
    scene.add_argument("storey", help="a storey's name or space_id")
    scene.add_argument("files", nargs="+", metavar="IFC", help="the IFC files the dataset was made from; it holds no meshes itself")
    scene.add_argument("-o", "--output", required=True, help="the .usdc, .usda or .usd file to write")
    scene.add_argument("--report", help="where to write the report (default: beside the scene)")
    scene.add_argument("--blender", help="Blender, whose USD library writes the file (default: BW_BLENDER_EXE, then the PATH)")
    scene.set_defaults(run=_export_scene)

    pictures = commands.add_parser("render-views", help="colour, depth, object index, lidar and labels along a walk through a storey's scene")
    pictures.add_argument("folder")
    pictures.add_argument("storey", help="a storey's name or space_id")
    pictures.add_argument("scene", help="the scene export-scene wrote for this storey")
    pictures.add_argument("-o", "--output", required=True, help="a new folder")
    pictures.add_argument("--views", type=int, default=100, help="how many, shared out equally among the rooms (default 100)")
    pictures.add_argument("--size", default="640x480", help="pixels (default 640x480)")
    pictures.add_argument("--fov", type=float, default=80.0, help="horizontal field of view in degrees (default 80)")
    pictures.add_argument("--height", type=float, default=1.2, help="the camera's height above the floor in metres (default 1.2)")
    pictures.add_argument("--samples", type=int, default=16, help="samples a pixel of the colour image (default 16)")
    pictures.add_argument("--doors-shut", action="store_true", help="leave the hinged doors shut (default: open to their limit)")
    pictures.add_argument("--no-lidar", action="store_true")
    pictures.add_argument("--device", choices=("auto", "gpu", "cpu"), default="auto", help="gpu: stop when Blender finds none, instead of using the processor")
    pictures.add_argument("--blender", help="as for export-scene")
    pictures.set_defaults(run=_render_views)

    runs = commands.add_parser("run-episodes", help="drive a simple robot from room to room through a storey's scene and record it")
    runs.add_argument("folder")
    runs.add_argument("storey", help="a storey's name or space_id")
    runs.add_argument("scene", help="the scene export-scene wrote for this storey")
    runs.add_argument("-o", "--output", required=True, help="a new folder")
    runs.add_argument("--episodes", type=int, default=50, help="how many runs (default 50)")
    runs.add_argument("--seed", type=int, default=0, help="the same seed gives the same runs (default 0)")
    runs.add_argument("--split", choices=("train", "eval", "test"), default="train", help="what the runs are for (default train)")
    runs.add_argument("--radius", type=float, default=0.25, help="the robot's radius in metres (default 0.25)")
    runs.add_argument("--robot-height", type=float, default=1.2, help="its height in metres (default 1.2)")
    runs.add_argument("--disturbance", type=float, default=0.0, help="random error of the speeds, for instance 0.1 (default 0)")
    runs.add_argument("--doors-shut", action="store_true", help="leave the hinged doors shut (default: open to their limit)")
    runs.add_argument("--blender", help="as for export-scene")
    runs.set_defaults(run=_run_episodes)

    splits = commands.add_parser("check-splits", help="whether any storey is in more than one split of these runs")
    splits.add_argument("folders", nargs="+")
    splits.set_defaults(run=_check_splits)

    against = commands.add_parser("compare", help="compare the door-to-room connections with a reference file")
    against.add_argument("folder")
    against.add_argument("reference", help="JSON: {\"doors\": {door id: [room names]}}")
    against.set_defaults(run=_compare)

    shut = commands.add_parser("isolate", help="the valves to close around a building-services object, and what goes off with it")
    shut.add_argument("folder")
    shut.add_argument("entity", help="an entity_id")
    shut.add_argument("--json", action="store_true")
    shut.set_defaults(run=_isolate)

    under = commands.add_parser("supports", help="what an object rests on, level by level")
    under.add_argument("folder")
    under.add_argument("entity", help="an entity_id")
    under.set_defaults(run=_supports)

    furniture = commands.add_parser("furnish", help="a copy of a storey's scene with desks, chairs, shelves and boxes put in at random")
    furniture.add_argument("folder")
    furniture.add_argument("storey", help="a storey's name or space_id")
    furniture.add_argument("scene", help="the scene export-scene wrote for this storey")
    furniture.add_argument("-o", "--output", required=True, help="the .usdc, .usda or .usd file to write")
    furniture.add_argument("--seed", type=int, default=0, help="draws the pieces and their places (default 0)")
    furniture.add_argument("--share", type=float, default=0.13,
                           help="share of the open floor to cover (default 0.13, measured in one scanned laboratory)")
    furniture.add_argument("--radius", type=float, default=0.25, help="the robot whose ways stay open, in metres (default 0.25)")
    furniture.add_argument("--blender", help="Blender (default: BW_BLENDER_EXE, then the PATH)")
    furniture.set_defaults(run=_furnish)

    bundle = commands.add_parser("package", help="one folder with a dataset, its scenes and its runs, ready to publish")
    bundle.add_argument("folder", help="the dataset folder")
    bundle.add_argument("-o", "--output", required=True, help="the folder to write (new or empty)")
    bundle.add_argument("--id", required=True, help="the package id: lower-case letters, digits and '-'")
    bundle.add_argument("--name", help="a readable name (default: the dataset's)")
    bundle.add_argument("--scene", action="append", default=[], help="a scene of this dataset; its .report.json must be beside it")
    bundle.add_argument("--runs", action="append", default=[], help="a folder run-episodes wrote for this dataset")
    bundle.set_defaults(run=_package)

    args = parser.parse_args(argv)
    return args.run(args)
