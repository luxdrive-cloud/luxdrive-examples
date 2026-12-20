"""Entry point executed by Blender: ``blender -b -P entry.py -- --job <job.json>``.

Run as ``__main__`` with no package context, so it bootstraps ``sys.path`` from
the ``--src-root`` the worker passes before importing anything of its own.

The authoritative outcome is ``result.json`` next to ``job.json``. The exit code
is a secondary signal, because Blender can also exit non-zero for reasons that
have nothing to do with the task.
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback

EXIT_OK = 0
EXIT_TASK_FAILED = 1
EXIT_BAD_INVOCATION = 3


def _args_after_separator(argv):
    if "--" not in argv:
        return []
    return argv[argv.index("--") + 1 :]


def _parse(args):
    out = {}
    i = 0
    while i < len(args):
        token = args[i]
        if token.startswith("--") and i + 1 < len(args):
            out[token[2:].replace("-", "_")] = args[i + 1]
            i += 2
        else:
            i += 1
    return out


class Context:
    """Paths a task handler may need."""

    def __init__(self, job_dir, script_file=None):
        self.job_dir = job_dir
        self.out_dir = os.path.join(job_dir, "out")
        self.script_file = script_file
        os.makedirs(self.out_dir, exist_ok=True)


def main():
    opts = _parse(_args_after_separator(sys.argv))

    job_path = opts.get("job")
    src_root = opts.get("src_root")
    if not job_path or not src_root:
        sys.stderr.write("entry.py requires --job <job.json> and --src-root <path>\n")
        return EXIT_BAD_INVOCATION

    if src_root not in sys.path:
        sys.path.insert(0, src_root)

    from blender_worker.runner import bridge, tasks  # noqa: E402

    job_dir = os.path.dirname(os.path.abspath(job_path))
    result_path = os.path.join(job_dir, "result.json")
    started = time.time()

    payload = {
        "ok": False,
        "job_id": None,
        "type": None,
        "result": None,
        "error": None,
        "traceback": None,
        "duration_sec": None,
        "artifacts": [],
    }

    try:
        # utf-8-sig so a hand-written job.json saved by an editor (or PowerShell's
        # Out-File) with a BOM still parses.
        with open(job_path, "r", encoding="utf-8-sig") as fh:
            job = json.load(fh)
        payload["job_id"] = job.get("id")
        payload["type"] = job.get("type")

        _enable_addons(job.get("addons") or [], bridge)

        ctx = Context(job_dir, script_file=job.get("script_file"))
        handler = tasks.get(job["type"])

        bridge.progress(0.0, "starting", stage="start")
        payload["result"] = handler(job.get("params") or {}, ctx)
        payload["ok"] = True
    except Exception as exc:  # noqa: BLE001 - the worker needs every failure reported
        payload["error"] = f"{type(exc).__name__}: {exc}"
        payload["traceback"] = traceback.format_exc()
        sys.stderr.write(payload["traceback"])
    finally:
        payload["duration_sec"] = round(time.time() - started, 3)
        payload["artifacts"] = _list_artifacts(os.path.join(job_dir, "out"))
        _write_json(result_path, payload)
        try:
            from blender_worker.runner import bridge as b

            b.emit("result", ok=payload["ok"], error=payload["error"])
        except Exception:
            pass

    return EXIT_OK if payload["ok"] else EXIT_TASK_FAILED


def _enable_addons(names, bridge):
    if not names:
        return
    import addon_utils

    for name in names:
        try:
            addon_utils.enable(name, default_set=False, persistent=False)
            bridge.info(f"enabled addon {name}")
        except Exception as exc:
            # Already-registered is the common, harmless case when the addon is
            # bundled and loaded at startup.
            bridge.warn(f"could not enable addon {name}: {type(exc).__name__}: {exc}")


def _list_artifacts(out_dir):
    collected = []
    if not os.path.isdir(out_dir):
        return collected
    for root, _dirs, files in os.walk(out_dir):
        for name in files:
            full = os.path.join(root, name)
            collected.append(
                {
                    "path": os.path.relpath(full, out_dir).replace("\\", "/"),
                    "bytes": os.path.getsize(full),
                }
            )
    return sorted(collected, key=lambda a: a["path"])


def _write_json(path, payload):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, default=str)
    os.replace(tmp, path)


if __name__ == "__main__":
    sys.exit(main())
