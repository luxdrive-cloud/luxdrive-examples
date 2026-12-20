"""Worker <-> Blender protocol helpers, plus safe operator access.

Standard library + bpy only.

Progress and log structure travel on stdout as single lines prefixed with
``@@BW@@``; the authoritative outcome is written to ``result.json`` in the job
directory. Blender writes plenty of its own noise to stdout, which is why the
sentinel exists.
"""

from __future__ import annotations

import json
import sys
import traceback

import bpy

from .protocol import SENTINEL


def emit(kind, **payload):
    """Write one protocol line. Never raises - a broken pipe must not kill a job."""
    try:
        line = SENTINEL + json.dumps({"k": kind, **payload}, default=str)
    except Exception:
        line = SENTINEL + json.dumps({"k": "warn", "message": "unserialisable payload"})
    try:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()
    except Exception:
        pass


def progress(fraction=None, message=None, stage=None):
    emit("progress", fraction=fraction, message=message, stage=stage)


def info(message):
    emit("info", message=message)


def warn(message):
    emit("warn", message=message)


# --------------------------------------------------------------------------- #
# Operator introspection
#
# Neither of the obvious checks works:
#   hasattr(bpy.ops.wm, "anything")  -> always True (dynamic attribute lookup)
#   "fbx" in dir(bpy.ops.export_scene) -> False even when the operator exists
#                                         (dir() misses addon-registered ops)
# Calling poll() is the one probe that reflects reality: it raises
# AttributeError for an operator that is not registered.
# --------------------------------------------------------------------------- #


def _split(path):
    cat, _, name = path.partition(".")
    if not name:
        raise ValueError(f"operator path must be 'category.name', got {path!r}")
    return cat, name


def get_op(path):
    """Return the operator callable, or None if it is not registered."""
    cat, name = _split(path)
    sub = getattr(bpy.ops, cat, None)
    if sub is None:
        return None
    op = getattr(sub, name, None)
    if op is None:
        return None
    try:
        op.poll()
    except AttributeError:
        return None
    except Exception:
        # Registered, but poll() is unhappy in background context. That is fine;
        # the real call will report its own failure.
        pass
    return op


def op_exists(path):
    return get_op(path) is not None


def resolve_op(candidates):
    """First registered operator among `candidates`, as (path, callable)."""
    for path in candidates:
        op = get_op(path)
        if op is not None:
            return path, op
    return None, None


def op_properties(op):
    """Identifiers of the operator's RNA properties, or None if unavailable."""
    try:
        rna = op.get_rna_type()
    except Exception:
        return None
    try:
        return {p.identifier for p in rna.properties if p.identifier != "rna_type"}
    except Exception:
        return None


def _enum_identifiers(op, prop_name):
    try:
        rna = op.get_rna_type()
        prop = rna.properties[prop_name]
        return [i.identifier for i in prop.enum_items]
    except Exception:
        return []


def prepare_kwargs(op, kwargs):
    """Filter kwargs to what this operator really accepts.

    Returns (accepted, dropped, retyped). `dropped` names keys the operator has
    no property for; `retyped` records enum values that had to be discarded
    because this Blender build does not offer them.
    """
    valid = op_properties(op)
    accepted, dropped, retyped = {}, [], {}
    for key, value in kwargs.items():
        if valid is not None and key not in valid:
            dropped.append(key)
            continue
        if isinstance(value, str):
            choices = _enum_identifiers(op, key)
            if choices and value not in choices:
                retyped[key] = {"requested": value, "available": choices}
                continue
        accepted[key] = value
    return accepted, dropped, retyped


def call_op(op, kwargs):
    """Invoke an operator, raising RuntimeError on a non-FINISHED result."""
    result = op(**kwargs)
    status = set(result)
    if "FINISHED" not in status:
        raise RuntimeError(f"operator returned {sorted(status)}")
    return sorted(status)


def format_exc(exc):
    return "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
