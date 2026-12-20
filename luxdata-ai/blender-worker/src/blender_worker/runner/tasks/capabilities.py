"""Report what this Blender build can actually do.

Everything here is probed at runtime - nothing about operator names, render
engines or file formats is assumed, because all three have moved between
releases.
"""

from __future__ import annotations

import sys

import bpy

from .. import bridge, formats


def _render_engines():
    """The accepted values, read from the error the enum raises."""
    scene = bpy.context.scene
    current = scene.render.engine
    try:
        scene.render.engine = "\x00invalid\x00"
    except TypeError as exc:
        text = str(exc)
        if "(" in text and ")" in text:
            inner = text[text.rfind("(") + 1 : text.rfind(")")]
            engines = [p.strip().strip("'\"") for p in inner.split(",") if p.strip()]
            if engines:
                return engines
    except Exception:
        pass
    finally:
        try:
            scene.render.engine = current
        except Exception:
            pass
    return [current]


def _image_formats():
    try:
        prop = bpy.types.ImageFormatSettings.bl_rna.properties["file_format"]
        return [i.identifier for i in prop.enum_items]
    except Exception:
        return []


def run(params, ctx):
    fmt_report = {}
    for fmt in formats.FORMATS:
        entry = {"extensions": fmt.extensions}
        if fmt.name == "blend":
            entry.update(import_op="wm.open_mainfile", export_op="wm.save_as_mainfile")
        else:
            imp, _ = bridge.resolve_op(fmt.import_ops)
            exp, _ = bridge.resolve_op(fmt.export_ops)
            entry.update(
                import_op=imp,
                export_op=exp,
                import_candidates=fmt.import_ops,
                export_candidates=fmt.export_ops,
            )
        entry["can_import"] = bool(entry.get("import_op"))
        entry["can_export"] = bool(entry.get("export_op"))
        if fmt.note:
            entry["note"] = fmt.note
        fmt_report[fmt.name] = entry

    return {
        "blender_version": bpy.app.version_string,
        "blender_version_tuple": list(bpy.app.version),
        "blender_binary": bpy.app.binary_path,
        "python_version": sys.version.split()[0],
        "formats": fmt_report,
        "importable": sorted(k for k, v in fmt_report.items() if v["can_import"]),
        "exportable": sorted(k for k, v in fmt_report.items() if v["can_export"]),
        "render_engines": _render_engines(),
        "image_formats": _image_formats(),
    }
