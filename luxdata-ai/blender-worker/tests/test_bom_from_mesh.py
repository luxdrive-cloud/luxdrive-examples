"""tools/bom_from_mesh.py on boxes whose number is known, in a real Blender."""
import json
import subprocess
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[2] / "tools" / "bom_from_mesh.py"

# Flat-shaded boxes: glTF stores each face of them with vertices of its own.
SCENE = """
import bpy, sys
bpy.ops.wm.read_homefile(use_empty=True)
for location, size in {boxes}:
    bpy.ops.mesh.primitive_cube_add(size=1, location=location)
    bpy.context.object.scale = size
bpy.ops.export_scene.gltf(filepath=sys.argv[-1], export_format="GLB")
"""


def bom(blender: Path, folder: Path, boxes: list) -> dict:
    scene, source = folder / "scene.py", folder / "scene.glb"
    scene.write_text(SCENE.format(boxes=boxes), encoding="utf-8")
    args = folder / "args.json"
    args.write_text(json.dumps({"source": str(source), "outGlb": str(folder / "out.glb"),
                                "outBom": str(folder / "bom.json")}), encoding="utf-8")
    for script, argument in ((scene, source), (TOOL, args)):
        subprocess.run([str(blender), "-b", "--factory-startup", "--python-exit-code", "1", "--python", str(script),
                        "--", str(argument)], check=True, capture_output=True, timeout=120)
    return json.loads((folder / "bom.json").read_text(encoding="utf-8"))


@pytest.mark.integration
def test_a_flat_shaded_box_is_one_member_and_not_six(real_blender, tmp_path):
    result = bom(real_blender, tmp_path, [((i * 2, 0, 0), (0.1, 0.1, 4)) for i in range(3)] + [((0, 5, 0), (4, 4, 0.1))])
    assert result["totals"]["members"] == 4
    assert result["totals"]["ambiguousEdges"] == 0
    assert sorted((t["class"], t["count"], t["dims_m"]) for t in result["types"]) == [
        ("linear", 3, [4.0, 0.1, 0.1]), ("planar", 1, [4.0, 4.0, 0.1])]


@pytest.mark.integration
def test_boxes_that_meet_at_a_corner_stay_two(real_blender, tmp_path):
    assert bom(real_blender, tmp_path, [((0, 0, 0), (1, 1, 1)), ((1, 1, 1), (1, 1, 1))])["totals"]["members"] == 2


@pytest.mark.integration
def test_boxes_that_meet_along_an_edge_are_reported(real_blender, tmp_path):
    result = bom(real_blender, tmp_path, [((0, 0, 0), (1, 1, 1)), ((1, 1, 0), (1, 1, 1))])
    assert result["totals"]["members"] == 2
    assert result["totals"]["ambiguousEdges"] == 1
