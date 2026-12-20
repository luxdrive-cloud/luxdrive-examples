"""Diff the Python and C# GLB stampers' output over the same input.

Compares semantics, not bytes. The two JSON serialisers differ in separator
spacing and the C# side writes one extra key, so the files are not identical and
should not be. What must match is every node's `extras` and the whole
`asset.extras.bimtwin` block, because those are what the importer and the viewer
join on.

Usage:  python compare.py <workdir>
where <workdir> holds py_in.glb, cs_in.glb, py_ids.json, cs_ids.json as produced
by run.ps1.

Exit 0 conformant, 1 on any difference that is not expected.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import glb  # noqa: E402

#: The C# stamper writes stampVersion 2 and adds a manifest of which BIM
#: parameters it baked. Both are intentional; everything else must match.
EXPECTED_DIFF = {"stampVersion", "bakedParameters"}


def main(workdir: Path) -> int:
    py = glb.read(workdir / "py_in.glb")
    cs = glb.read(workdir / "cs_in.glb")
    problems: list[str] = []

    # ---- per-node extras --------------------------------------------------
    if len(py.nodes) != len(cs.nodes):
        problems.append(f"node count {len(py.nodes)} vs {len(cs.nodes)}")
    else:
        differing = 0
        first = None
        for index, (a, b) in enumerate(zip(py.nodes, cs.nodes)):
            ea, eb = a.get("extras") or {}, b.get("extras") or {}
            if ea != eb:
                differing += 1
                if first is None:
                    first = (index, a.get("name"), ea, eb)
        if differing:
            problems.append(f"{differing} of {len(py.nodes)} nodes have differing extras")
            problems.append(f"  first: node {first[0]} {first[1]!r}")
            problems.append(f"    python: {first[2]}")
            problems.append(f"    csharp: {first[3]}")

    # ---- the file-level stamp --------------------------------------------
    sa = glb.stamp_of(py.gltf) or {}
    sb = glb.stamp_of(cs.gltf) or {}
    keys = set(sa) | set(sb)

    for key in sorted(keys - EXPECTED_DIFF):
        if sa.get(key) != sb.get(key):
            problems.append(f"stamp['{key}'] differs")
            problems.append(f"    python: {json.dumps(sa.get(key), ensure_ascii=False)[:300]}")
            problems.append(f"    csharp: {json.dumps(sb.get(key), ensure_ascii=False)[:300]}")

    if "bakedParameters" not in sb:
        problems.append("C# stamp is missing bakedParameters")
    if sa.get("stampVersion") != 1:
        problems.append(f"python stampVersion unexpectedly {sa.get('stampVersion')}")
    if sb.get("stampVersion") != 2:
        problems.append(f"csharp stampVersion unexpectedly {sb.get('stampVersion')}")

    # ---- the sidecars ------------------------------------------------------
    pa = json.loads((workdir / "py_ids.json").read_text(encoding="utf-8"))
    pb = json.loads((workdir / "cs_ids.json").read_text(encoding="utf-8"))

    # `source` is the input file name and `bytes` its size; both differ because
    # the two runs need separate copies. Comparing them would only test the
    # harness, not the stampers.
    for key in ("elementIds", "uniqueIds", "triangles", "nodes"):
        if pa[key] != pb[key]:
            problems.append(
                f"sidecar['{key}'] differs: {str(pa[key])[:80]} vs {str(pb[key])[:80]}")

    for key in sorted((set(pa["stamp"]) | set(pb["stamp"])) - EXPECTED_DIFF):
        if pa["stamp"].get(key) != pb["stamp"].get(key):
            problems.append(f"sidecar stamp['{key}'] differs")

    print(f"nodes compared        : {len(py.nodes)}")
    print(f"stamp keys compared   : {sorted(keys - EXPECTED_DIFF)}")
    print(f"sidecar elementIds    : {len(pa['elementIds'])} both")
    print(f"sidecar uniqueIds     : {len(pa['uniqueIds'])} both")
    print(f"glb size python/csharp: {pa['bytes']:,} / {pb['bytes']:,} "
          f"(delta {pb['bytes'] - pa['bytes']:+,} bytes = the bakedParameters key)")
    print()

    if problems:
        print("CONFORMANCE FAILURES:")
        for problem in problems:
            print("  ! " + problem)
        return 1

    print("CONFORMANT: every node's extras and the whole stamp block match, "
          "apart from stampVersion and the new bakedParameters.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    raise SystemExit(main(Path(sys.argv[1])))
