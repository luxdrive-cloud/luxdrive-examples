"""Derive the building's floor bands from an extract.

`data/geometry/_level_split.json` has been a hand-made artifact with no
generator - `docs/ARCHITECTURE.md` says so in as many words. That was tolerable
while one model was the only thing being cut. It stops being tolerable with
three, because the bands are about to become the shared vertical partition that
architecture and structure are filed against too, and nobody can answer "where
did 3388.305 come from" or "what happens when the MEP model is reworked" by
reading a number in a committed file.

The derivation, recovered by reproducing the committed values: **the median of
each level's assets' bounding-box centre Z**, grouped by the Revit level
property. Not the level elevation - the bridge cannot read that (see
MULTIFLOOR-PLAN) - and not the bbox min or max, which a tall riser skews.

The input is the built twin, not the raw extract, and that distinction is load
bearing: the importer excludes 197 elements - pipe sleeves, air-terminal
symbols, annotation - and feeding those back in moves 1F by 18 mm and 5F by
95 mm. A sleeve is not evidence about where a floor is. Reproducing the
committed table only works from the registered assets, which is how the
derivation was recovered in the first place.

Band edges sit midway between neighbouring medians, with the outermost two open
so nothing above the roof or below the pit is lost. That is `split_by_level.py`'s
rule, reproduced here only so the edges can be reported; the splitter still
computes its own.

    python tools/make_bands.py data/twin/twin_model.json -o data/geometry/_bands.json

Read-only. No Revit, no Blender.
"""

from __future__ import annotations

import argparse
import io
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path


def centre_z(asset: dict) -> float | None:
    box = asset.get("boundingBox")
    if not box:
        return None
    try:
        return (box["min"]["z"] + box["max"]["z"]) / 2.0
    except (KeyError, TypeError):
        return None


def derive(export: dict) -> dict:
    by_level: dict[str, list[float]] = defaultdict(list)
    for asset in export.get("assets", []):
        level = asset.get("level")
        z = centre_z(asset)
        if level and z is not None:
            by_level[level].append(z)

    bands = [
        {
            "key": level,
            "median_mm": round(statistics.median(zs), 3),
            "n": len(zs),
        }
        for level, zs in by_level.items()
    ]
    bands.sort(key=lambda b: b["median_mm"])

    # Midpoints between neighbours; the outermost edges are open because a
    # parapet above the top median and a sump below the bottom one are still
    # part of the building.
    for index, band in enumerate(bands):
        band["edge_lo_mm"] = (
            None if index == 0
            else round((bands[index - 1]["median_mm"] + band["median_mm"]) / 2, 3)
        )
        band["edge_hi_mm"] = (
            None if index == len(bands) - 1
            else round((band["median_mm"] + bands[index + 1]["median_mm"]) / 2, 3)
        )

    # The twin keeps the document stamp under `source`; a raw extract has it
    # at the top level.
    document = (
        (export.get("source") or {}).get("document")
        or export.get("document")
        or {}
    )
    return {
        "schemaVersion": "0.1.0",
        "derivedFrom": {
            "document": document.get("title"),
            "basis": "registered twin assets (excluded elements do not vote)",
            "versionGuid": document.get("versionGuid"),
            "projectInfoUniqueId": document.get("projectInfoUniqueId"),
            "assets": len(export.get("assets", [])),
        },
        "note": (
            "Median bounding-box centre Z per Revit level, in millimetres. "
            "Shared by every model in the building: the three .rvt files use "
            "different level names (1F vs 1FL vs ピット) but the same "
            "coordinates, so the only thing that can align them is elevation."
        ),
        "bands": bands,
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("twin", type=Path, help="twin_model.json from `importer build`")
    parser.add_argument("-o", "--out", type=Path, help="write here instead of stdout")
    parser.add_argument(
        "--compare",
        type=Path,
        help="an existing _level_split.json or _bands.json to diff against, "
             "reporting any band whose median moved",
    )
    args = parser.parse_args(argv)

    # Accepts the twin, or a raw extract with its JSON-RPC envelope intact,
    # so the same tool works before the first build exists. Prefer the twin -
    # see the note at the top about excluded elements.
    payload = json.loads(args.twin.read_text(encoding="utf-8"))
    if payload.get("error"):
        raise SystemExit(f"bridge reported an error: {payload['error']}")
    export = payload.get("result", payload)
    result = derive(export)

    for band in result["bands"]:
        print(
            f"  {band['key']:<5} {band['median_mm']:>11.3f} mm  n={band['n']:<5}",
            file=sys.stderr,
        )
    print(f"  {len(result['bands'])} bands", file=sys.stderr)

    if args.compare:
        previous = json.loads(args.compare.read_text(encoding="utf-8"))
        stored = previous.get("bands")
        if isinstance(stored, dict):
            stored = {k: v["median_mm"] for k, v in stored.items()}
        else:
            stored = {b["key"]: b["median_mm"] for b in (stored or [])}

        moved = []
        for band in result["bands"]:
            was = stored.get(band["key"])
            if was is None:
                moved.append(f"{band['key']}: new")
            elif abs(was - band["median_mm"]) > 0.001:
                moved.append(
                    f"{band['key']}: {was:.3f} -> {band['median_mm']:.3f} mm "
                    f"({band['median_mm'] - was:+.3f})"
                )
        for key in stored:
            if key not in {b["key"] for b in result["bands"]}:
                moved.append(f"{key}: gone")

        print(file=sys.stderr)
        if moved:
            print("  bands that moved:", file=sys.stderr)
            for line in moved:
                print(f"    {line}", file=sys.stderr)
        else:
            print("  identical to the stored table", file=sys.stderr)

    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        args.out.write_text(text, encoding="utf-8")
        print(f"  wrote {args.out}", file=sys.stderr)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8")
    raise SystemExit(main(sys.argv[1:]))
