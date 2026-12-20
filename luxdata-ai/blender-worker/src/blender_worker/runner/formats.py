"""Format table for import/export.

Operator names move between Blender releases (Blender 5.2 ships a new C++ FBX
importer at ``wm.fbx_import`` while FBX export is still the Python addon's
``export_scene.fbx``), so every format lists *candidates* and the runner picks
the first one that actually exists at runtime.

Standard library only - this module is imported inside Blender.
"""

from __future__ import annotations

# ``-Z`` style (FBX addon) vs ``NEGATIVE_Z`` style (the C++ importers/exporters).
AXIS_SHORT = {"X": "X", "Y": "Y", "Z": "Z", "-X": "-X", "-Y": "-Y", "-Z": "-Z"}
AXIS_LONG = {
    "X": "X",
    "Y": "Y",
    "Z": "Z",
    "-X": "NEGATIVE_X",
    "-Y": "NEGATIVE_Y",
    "-Z": "NEGATIVE_Z",
}


class Format:
    def __init__(self, name, extensions, import_ops=(), export_ops=(), note=""):
        self.name = name
        self.extensions = list(extensions)
        self.import_ops = list(import_ops)
        self.export_ops = list(export_ops)
        self.note = note

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"<Format {self.name}>"


FORMATS = [
    # .blend is handled by wm.open_mainfile / wm.save_as_mainfile, not operators
    # with a filepath-import shape, so it carries no candidates.
    Format("blend", [".blend"], note="opened and saved directly, not imported"),
    Format(
        "fbx",
        [".fbx"],
        import_ops=["wm.fbx_import", "import_scene.fbx"],
        export_ops=["export_scene.fbx"],
    ),
    Format(
        "gltf",
        [".gltf", ".glb"],
        import_ops=["import_scene.gltf"],
        export_ops=["export_scene.gltf"],
    ),
    Format("obj", [".obj"], import_ops=["wm.obj_import"], export_ops=["wm.obj_export"]),
    Format("stl", [".stl"], import_ops=["wm.stl_import"], export_ops=["wm.stl_export"]),
    Format("ply", [".ply"], import_ops=["wm.ply_import"], export_ops=["wm.ply_export"]),
    Format(
        "usd",
        [".usd", ".usda", ".usdc", ".usdz"],
        import_ops=["wm.usd_import"],
        export_ops=["wm.usd_export"],
    ),
    Format(
        "abc",
        [".abc"],
        import_ops=["wm.alembic_import"],
        export_ops=["wm.alembic_export"],
    ),
    Format("dae", [".dae"], import_ops=["wm.collada_import"], export_ops=["wm.collada_export"],
           note="removed in Blender 5.x; listed so the error names the format"),
]

BY_NAME = {f.name: f for f in FORMATS}
BY_EXT = {ext: f for f in FORMATS for ext in f.extensions}


def detect(path, override=None):
    """Return the Format for `path`, or None."""
    if override:
        return BY_NAME.get(override.lower().lstrip("."))
    lowered = str(path).lower()
    for ext, fmt in sorted(BY_EXT.items(), key=lambda kv: -len(kv[0])):
        if lowered.endswith(ext):
            return fmt
    return None


def export_kwargs(fmt_name, target_path, opts):
    """Candidate export keyword arguments.

    Deliberately a superset: the runner filters these against the operator's
    real RNA properties, so a key that a given Blender version does not have is
    dropped (and reported) instead of raising TypeError.

    `scale` is intentionally absent - the runner scales the scene itself so that
    every format behaves the same way.
    """
    selected = bool(opts.get("selected_only"))
    apply_mods = bool(opts.get("apply_modifiers", True))
    materials = bool(opts.get("export_materials", True))
    embed = bool(opts.get("embed_textures"))
    ascii_out = bool(opts.get("ascii"))
    fwd = opts.get("forward_axis", "-Z")
    up = opts.get("up_axis", "Y")

    if fmt_name == "fbx":
        return {
            "axis_forward": AXIS_SHORT.get(fwd, "-Z"),
            "axis_up": AXIS_SHORT.get(up, "Y"),
            "use_selection": selected,
            "use_mesh_modifiers": apply_mods,
            "path_mode": "COPY" if embed else "AUTO",
            "embed_textures": embed,
        }
    if fmt_name == "gltf":
        return {
            "export_format": "GLB" if str(target_path).lower().endswith(".glb") else "GLTF_SEPARATE",
            "use_selection": selected,
            "export_apply": apply_mods,
            "export_materials": "EXPORT" if materials else "NONE",
            "export_yup": up.upper().endswith("Y"),
        }
    if fmt_name == "obj":
        return {
            "forward_axis": AXIS_LONG.get(fwd, "NEGATIVE_Z"),
            "up_axis": AXIS_LONG.get(up, "Y"),
            "apply_modifiers": apply_mods,
            "export_selected_objects": selected,
            "export_materials": materials,
        }
    if fmt_name in ("stl", "ply"):
        return {
            "forward_axis": AXIS_LONG.get(fwd, "NEGATIVE_Z"),
            "up_axis": AXIS_LONG.get(up, "Y"),
            "apply_modifiers": apply_mods,
            "export_selected_objects": selected,
            "ascii_format": ascii_out,
        }
    if fmt_name == "usd":
        return {
            "selected_objects_only": selected,
            "export_materials": materials,
            "export_textures": embed,
        }
    if fmt_name == "abc":
        return {"selected": selected, "apply_subdiv": apply_mods}
    return {}


def import_kwargs(fmt_name, opts):
    fwd = opts.get("forward_axis", "-Z")
    up = opts.get("up_axis", "Y")
    if fmt_name == "fbx":
        # wm.fbx_import (C++) and import_scene.fbx (addon) disagree on names;
        # both sets are offered and filtered per operator.
        return {
            "axis_forward": AXIS_SHORT.get(fwd, "-Z"),
            "axis_up": AXIS_SHORT.get(up, "Y"),
            "forward_axis": AXIS_LONG.get(fwd, "NEGATIVE_Z"),
            "up_axis": AXIS_LONG.get(up, "Y"),
        }
    if fmt_name in ("obj", "stl", "ply"):
        return {
            "forward_axis": AXIS_LONG.get(fwd, "NEGATIVE_Z"),
            "up_axis": AXIS_LONG.get(up, "Y"),
        }
    return {}
