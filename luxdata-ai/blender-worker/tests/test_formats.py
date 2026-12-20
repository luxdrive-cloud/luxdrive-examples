"""The format table is plain data, so it is testable without Blender."""

from __future__ import annotations

import pytest

from blender_worker.runner import formats


@pytest.mark.parametrize(
    "path,expected",
    [
        ("model.fbx", "fbx"),
        ("MODEL.FBX", "fbx"),
        ("scene.glb", "gltf"),
        ("scene.gltf", "gltf"),
        ("a.usdc", "usd"),
        ("a.usdz", "usd"),
        ("file.blend", "blend"),
        (r"C:\dir with spaces\thing.obj", "obj"),
        ("nope.xyz", None),
    ],
)
def test_detect(path, expected):
    fmt = formats.detect(path)
    assert (fmt.name if fmt else None) == expected


def test_detect_override_wins_over_the_extension():
    assert formats.detect("mystery.dat", "obj").name == "obj"
    assert formats.detect("a.fbx", ".stl").name == "stl"
    assert formats.detect("a.fbx", "garbage") is None


def test_blend_has_no_operator_candidates():
    blend = formats.BY_NAME["blend"]
    assert blend.import_ops == []
    assert blend.export_ops == []


def test_fbx_lists_both_importers_newest_first():
    fbx = formats.BY_NAME["fbx"]
    assert fbx.import_ops[0] == "wm.fbx_import"
    assert "import_scene.fbx" in fbx.import_ops


def test_export_kwargs_are_per_format():
    opts = {"selected_only": True, "apply_modifiers": False, "forward_axis": "-Z", "up_axis": "Y"}

    fbx = formats.export_kwargs("fbx", "out.fbx", opts)
    assert fbx["axis_forward"] == "-Z"
    assert fbx["use_selection"] is True
    assert fbx["use_mesh_modifiers"] is False

    obj = formats.export_kwargs("obj", "out.obj", opts)
    assert obj["forward_axis"] == "NEGATIVE_Z"
    assert obj["export_selected_objects"] is True


def test_gltf_export_format_follows_the_extension():
    assert formats.export_kwargs("gltf", "a.glb", {})["export_format"] == "GLB"
    assert formats.export_kwargs("gltf", "a.gltf", {})["export_format"] == "GLTF_SEPARATE"
    assert formats.export_kwargs("gltf", "A.GLB", {})["export_format"] == "GLB"


def test_scale_is_never_an_exporter_option():
    # The runner scales the scene instead, so every format behaves the same.
    for name in ("fbx", "gltf", "obj", "stl", "ply", "usd", "abc"):
        kwargs = formats.export_kwargs(name, f"a.{name}", {"scale": 3.0})
        assert "global_scale" not in kwargs
        assert "scale" not in kwargs


def test_unknown_format_yields_no_kwargs():
    assert formats.export_kwargs("nonsense", "a.x", {}) == {}


def test_axis_maps_cover_every_axis_value():
    for axis in ("X", "Y", "Z", "-X", "-Y", "-Z"):
        assert axis in formats.AXIS_SHORT
        assert axis in formats.AXIS_LONG
    assert formats.AXIS_LONG["-Z"] == "NEGATIVE_Z"
    assert formats.AXIS_SHORT["-Z"] == "-Z"
