"""Record the numbers the multi-model work must not disturb.

The MEP twin is about to stop being the only model in the pipeline. Everything
in this snapshot describes the MEP side, and all of it must still read the same
afterwards - if adding architecture and structure changes the asset count or
the edge count, something has leaked across the boundary that was supposed to
separate the twin from the context inventory.

Deliberately not a test: it is a report, diffed by hand between stages, the
same way `tests/snapshot_vocabulary.py` was used for the FAB->office retarget.

    python tools/snapshot_invariants.py > data/_snapshot/before-multimodel.txt
"""

import io
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TWIN = ROOT / "data" / "twin" / "twin_model.json"
BUNDLE = ROOT / "data" / "twin" / "viewer_model.json"


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    twin = load(TWIN)
    bundle = load(BUNDLE)
    assets = twin["assets"]
    out = sys.stdout

    print("== twin invariants ==", file=out)
    stats = twin.get("report", twin).get("counts", {})
    print(f"  assets            {len(assets)}", file=out)
    print(f"  edges             {len(twin['edges'])}", file=out)
    for key in ("components", "largestComponent", "singletonComponents",
                "isolationDevices", "assetsWithoutSystem", "assetsWithoutRole"):
        if key in stats:
            print(f"  {key:<17} {stats[key]}", file=out)

    print(file=out)
    print("== elementId range (the disjointness guard's input) ==", file=out)
    ids = [a["elementId"] for a in assets if isinstance(a.get("elementId"), int)]
    print(f"  count             {len(ids)}", file=out)
    print(f"  min               {min(ids)}", file=out)
    print(f"  max               {max(ids)}", file=out)

    print(file=out)
    print("== model extents, mm (the coordinate-alignment input) ==", file=out)
    boxes = [a["boundingBox"] for a in assets if a.get("boundingBox")]
    for axis in ("x", "y", "z"):
        lo = min(b["min"][axis] for b in boxes)
        hi = max(b["max"][axis] for b in boxes)
        print(f"  {axis}                 {lo:.0f} .. {hi:.0f}", file=out)

    print(file=out)
    print("== geometry sets ==", file=out)
    print(f"  {'id':<6} {'triangles':>10} {'MB':>7} {'nodes':>7} {'joinKey':<10} label", file=out)
    for entry in bundle["geometrySets"]:
        print(
            f"  {entry['id']:<6} {entry.get('triangles', 0):>10} "
            f"{entry.get('bytes', 0) / 1e6:>7.1f} {entry.get('elementIds', 0):>7} "
            f"{entry.get('joinKey', '-'):<10} {entry.get('label', '')}",
            file=out,
        )
    print(f"  sets              {len(bundle['geometrySets'])}", file=out)

    provenance = bundle.get("provenance") or {}
    print(file=out)
    print("== provenance ==", file=out)
    for key in ("joinKey", "revision"):
        print(f"  {key:<17} {provenance.get(key)}", file=out)
    for key in ("verifiedSets", "unverifiableSets", "mismatchedSets"):
        value = provenance.get(key)
        print(f"  {key:<17} {len(value) if isinstance(value, list) else value}", file=out)

    print(file=out)
    print("== systems in the bundle ==", file=out)
    for entry in bundle["systems"]:
        print(
            f"  {entry['id']:<6} {entry['label']:<8} {entry['count']:>6} assets, "
            f"{entry['withGeometry']:>6} with geometry",
            file=out,
        )

    print(file=out)
    print("== assets by discipline (dropped at the bundle boundary today) ==", file=out)
    for name, count in Counter(a.get("discipline") for a in assets).most_common():
        print(f"  {str(name):<17} {count}", file=out)

    return 0


if __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    raise SystemExit(main())
