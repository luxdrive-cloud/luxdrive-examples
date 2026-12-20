"""luxdata: convert a BIM model into a dataset, and check a dataset.

    luxdata convert-ifc -o out/digital-hub --name "Digital Hub" arc.ifc heating.ifc
    luxdata validate out/digital-hub --report out/digital-hub/report.json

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

    args = parser.parse_args(argv)
    return args.run(args)
