"""Print the vocabulary the current artefacts actually carry.

Not a test - a reporting tool. Run it before and after a mapping retarget and
diff the two outputs. The unit tests pin what the *mapping* says; this shows
what the 4,424 built assets ended up with, which is the thing a reviewer
actually wants to compare.

    python tests/snapshot_vocabulary.py > before.txt
    ...retarget...
    python tests/snapshot_vocabulary.py > after.txt
    diff before.txt after.txt
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TWIN = ROOT / "data" / "twin" / "twin_model.json"
BUNDLE = ROOT / "data" / "twin" / "viewer_model.json"


def main() -> int:
    if not TWIN.exists():
        print(f"no twin at {TWIN} - build one first", file=sys.stderr)
        return 2

    twin = json.loads(TWIN.read_text(encoding="utf-8"))
    assets = twin["assets"]

    print("== totals ==")
    print(f"  assets            {len(assets)}")
    print(f"  edges             {len(twin['edges'])}")
    print(f"  systems           {len(twin['systems'])}")
    print(f"  isolationDevices  {len(twin['isolationDevices'])}")
    print(f"  components        {len(twin['components'])}")

    print("\n== assets by system ==")
    by_system = Counter((a.get("system"), a.get("systemLabel")) for a in assets)
    for (code, label), n in sorted(by_system.items(), key=lambda kv: -kv[1]):
        print(f"  {n:5d}  {str(code):8s} {label}")

    print("\n== assets by role ==")
    by_role = Counter((a.get("role"), a.get("roleLabel")) for a in assets)
    for (role, label), n in sorted(by_role.items(), key=lambda kv: -kv[1]):
        print(f"  {n:5d}  {str(role):26s} {label}")

    print("\n== tag prefixes ==")
    prefixes = Counter(
        "-".join(a["tag"].split("-")[:-1]) for a in assets if a.get("tag")
    )
    for prefix, n in sorted(prefixes.items()):
        print(f"  {n:5d}  {prefix}")

    print("\n== equipment codes ==")
    codes = Counter(a.get("equipmentCode") for a in assets)
    for code, n in sorted(codes.items(), key=lambda kv: (kv[0] is None, kv[0] or "")):
        print(f"  {n:5d}  {code}")

    print("\n== media ==")
    for medium, n in Counter(a.get("medium") for a in assets).most_common():
        print(f"  {n:5d}  {medium}")

    print("\n== surrogate ==")
    print(f"  mapping.surrogate   {(twin.get('mapping') or {}).get('surrogate')}")
    print(f"  assets surrogate    {sum(1 for a in assets if a.get('surrogate'))}")

    print("\n== sources ==")
    sources = [a for a in assets if a.get("isSource")]
    print(f"  designated sources  {len(sources)}")
    for (code, role), n in Counter(
        (a.get("system"), a.get("role")) for a in sources
    ).most_common():
        print(f"    {n:4d}  {code} / {role}")

    if BUNDLE.exists():
        bundle = json.loads(BUNDLE.read_text(encoding="utf-8"))
        print("\n== viewer bundle legend ==")
        for system in bundle["systems"]:
            print(f"  {system['id']:8s} {system['color']}  {system['label']}"
                  f"   ({system['count']} assets, {system['withGeometry']} with geometry)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
