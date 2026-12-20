"""Read the Revit identities out of a GLB, into a sidecar the importer joins on.

Parses the container directly: the ids are already in the file, so re-opening
the model in Blender just to read them back would be wasted work.

Two identities come out, and the difference matters:

  uniqueIds   - `extras.uniqueId`, written by `glb_stamp.py`. Revit's
                Element.UniqueId, stable across model rework. The asset identity.
  elementIds  - `extras.elementId`, or `[17293320]` parsed out of the node name
                for a GLB that has not been stamped. Valid only within the
                document revision named in the stamp.

Run `glb_stamp.py` first. Without it only elementIds are available, and the
importer has to fall back to a join that a model rework can silently break.

    python glb_element_ids.py <model.glb> [out.json]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import glb


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2

    path = Path(sys.argv[1])
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else path.with_name(path.stem + "_ids.json")

    container = glb.read(path)
    nodes = container.nodes
    resolved = glb.element_ids(nodes)

    ids: set[int] = set()
    unique_ids: set[str] = set()
    without: list[str] = []

    for node, element_id in zip(nodes, resolved):
        if element_id is None:
            without.append(node.get("name", "") or "(unnamed)")
        else:
            ids.add(element_id)
        unique = (node.get("extras") or {}).get("uniqueId")
        if isinstance(unique, str) and unique:
            unique_ids.add(unique)

    stamp = glb.stamp_of(container.gltf)
    size = path.stat().st_size
    triangles = glb.triangle_count(container.gltf)

    out.write_text(
        json.dumps(
            {
                "elementIds": sorted(ids),
                "uniqueIds": sorted(unique_ids),
                # Carried through so the importer can check the geometry and the
                # asset extract against each other without re-reading the GLB.
                "stamp": stamp,
                "source": path.name,
                "bytes": size,
                "triangles": triangles,
                "nodes": len(nodes),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    print(
        f"  {path.name}: {len(nodes)} nodes, {len(ids)} distinct elementIds, "
        f"{len(unique_ids)} uniqueIds, {len(without)} without an id, "
        f"{triangles:,} triangles, {size / 1024 / 1024:.1f} MB -> {out.name}"
    )
    if not unique_ids:
        print("      ! no uniqueIds in this GLB - run glb_stamp.py on it, or the "
              "importer must fall back to joining on elementId")
    if without[:3]:
        print(f"      no-id samples: {without[:3]}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
