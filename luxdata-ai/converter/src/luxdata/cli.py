"""luxdata: convert a BIM model into a dataset, and check a dataset.

    luxdata convert-ifc -o out/digital-hub --name "Digital Hub" arc.ifc heating.ifc
    luxdata validate out/digital-hub --report out/digital-hub/report.json
    luxdata route out/digital-hub 0-8 2-13
    luxdata plan out/digital-hub E01_OKRD -o e01.svg

Exit codes: 0 done (validate: no errors), 1 the dataset has errors, 2 bad input.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from . import __version__


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "dataset"


def _convert_ifc(args: argparse.Namespace) -> int:
    from .dataset import merge, write
    from .ifc_source import read_ifc

    rights = {"license": args.license, "rights_holder": args.rights_holder, "origin_url": args.origin_url}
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
        sources.append(read_ifc(path, source_id, with_geometry=not args.no_geometry, rights=rights))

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
    convert.add_argument("--license", help="the license the source model is under, recorded per source")
    convert.add_argument("--rights-holder", help="who holds the rights to the source model")
    convert.add_argument("--origin-url", help="where the source model was obtained")
    convert.set_defaults(run=_convert_ifc)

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

    against = commands.add_parser("compare", help="compare the door-to-room connections with a reference file")
    against.add_argument("folder")
    against.add_argument("reference", help="JSON: {\"doors\": {door id: [room names]}}")
    against.set_defaults(run=_compare)

    args = parser.parse_args(argv)
    return args.run(args)
