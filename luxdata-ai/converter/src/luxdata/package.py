"""Put a dataset, its scenes and its robot runs into one folder that can be published and downloaded as a whole.

A package is a folder with a fixed layout and a `package.json` that lists every file with its size and SHA-256:

    package.json
    dataset/   the dataset folder: dataset.json, spaces.jsonl, entities.jsonl, relations.jsonl
    scenes/    each scene (.usdc, .usda, .usd) with the report its command wrote beside it (<scene>.report.json),
               and <scene>.mapping.jsonl: which prim each object of the dataset became (when the report tells)
    runs/      each folder run-episodes wrote, under its own name

Nothing is converted: the files are copied as they are. The package only refuses what would mislead whoever
downloads it: a dataset with errors, a scene or a run made from another dataset, a scene without its report (the
report counts the values that were assumed), and two parts with the same name.

The manifest carries what a reader needs before downloading: the dataset's identity, record counts and each
source's license as the dataset recorded it (null when it was not recorded, which is a reason to ask before reuse).
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from . import __version__

FORMAT = "luxdata-package"
FORMAT_VERSION = 1
MANIFEST = "package.json"
SCENE_SUFFIXES = (".usdc", ".usda", ".usd")
#: A package id names the folder it is published to, so it is kept to what every file system and URL accepts.
PACKAGE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


class PackageError(Exception):
    """Something the person running the command has to fix; nothing was written."""


def report_of(scene: Path) -> Path:
    """The report export-scene and furnish write beside a scene: e01.usdc -> e01.report.json."""
    return scene.with_suffix(".report.json")


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise PackageError(f"cannot read {path.name}: {error}") from error


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _same_dataset(what: str, report: dict, dataset_id: str) -> None:
    found = report.get("dataset_id")
    if found != dataset_id:
        raise PackageError(f"{what} was made from dataset '{found}', not '{dataset_id}'")


def plan(dataset_folder: Path, scenes: list[Path], runs: list[Path]) -> tuple[dict, list[tuple[Path, str, str]]]:
    """The dataset's description and the (source, path in the package, role) of every file; checks, writes nothing."""
    from .validate import validate_folder

    if not (dataset_folder / "dataset.json").is_file():
        raise PackageError(f"{dataset_folder} has no dataset.json")
    dataset, report = validate_folder(dataset_folder)
    result = report.as_dict(dataset)
    if not result["ok"]:
        raise PackageError(f"the dataset has {result['errors']} errors; run 'luxdata validate' on it")
    meta = _read_json(dataset_folder / "dataset.json")
    dataset_id = meta["dataset_id"]

    copies: list[tuple[Path, str, str]] = [(dataset_folder / "dataset.json", "dataset/dataset.json", "dataset")]
    for name in sorted(set((meta.get("files") or {}).values())):
        source = dataset_folder / name
        if not source.is_file():
            raise PackageError(f"dataset.json names {name}, which is not in {dataset_folder}")
        copies.append((source, f"dataset/{name}", "dataset"))

    for scene in scenes:
        if scene.suffix.lower() not in SCENE_SUFFIXES or not scene.is_file():
            raise PackageError(f"{scene} is not a .usdc, .usda or .usd file")
        report_file = report_of(scene)
        if not report_file.is_file():
            raise PackageError(f"{scene.name} has no {report_file.name} beside it; the report says which values were assumed")
        _same_dataset(f"scene {scene.name}", _read_json(report_file), dataset_id)
        copies.append((scene, f"scenes/{scene.name}", "scene"))
        copies.append((report_file, f"scenes/{report_file.name}", "scene-report"))

    for run in runs:
        report_file = run / "report.json"
        if not report_file.is_file():
            raise PackageError(f"{run} has no report.json; give the folder run-episodes wrote")
        _same_dataset(f"run {run.name}", _read_json(report_file), dataset_id)
        for file in sorted(p for p in run.rglob("*") if p.is_file()):
            inside = file.relative_to(run).as_posix()
            copies.append((file, f"runs/{run.name}/{inside}", "run"))

    paths = [path for _, path, _ in copies]
    taken = sorted({path for path in paths if paths.count(path) > 1})
    if taken:
        raise PackageError("two parts would land on the same file: " + ", ".join(taken))
    empty = [path for source, path, _ in copies if source.stat().st_size == 0]
    if empty:
        raise PackageError("empty files are not packaged: " + ", ".join(empty))

    described = {
        "dataset_id": dataset_id,
        "name": meta.get("name"),
        "schema_version": meta.get("schema_version"),
        "state": meta.get("state"),
        "created_at": meta.get("created_at"),
        "counts": meta.get("counts") or {},
        "sources": [
            {key: source.get(key) for key in ("source_id", "type", "file", "license", "rights_holder", "origin_url")}
            for source in meta.get("sources") or []
        ],
    }
    return described, copies


def _storey_names(dataset_folder: Path) -> dict[str, str]:
    meta = _read_json(dataset_folder / "dataset.json")
    names = {}
    with (dataset_folder / (meta.get("files") or {}).get("spaces", "spaces.jsonl")).open(encoding="utf-8") as lines:
        for line in lines:
            space = json.loads(line)
            if space.get("kind") == "storey":
                names[space["space_id"]] = space.get("name")
    return names


def write(output: Path, package_id: str, name: str | None, dataset_folder: Path,
          scenes: list[Path], runs: list[Path]) -> dict:
    """Copy the parts into `output` and write its package.json; returns the manifest."""
    if not PACKAGE_ID.match(package_id):
        raise PackageError(f"'{package_id}' is not a package id: lower-case letters, digits and '-', at most 64")
    if output.exists() and any(output.iterdir()):
        raise PackageError(f"{output} is not empty")
    dataset, copies = plan(dataset_folder, scenes, runs)

    files = []
    for source, inside, role in copies:
        target = output / inside
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        files.append({"path": inside, "role": role, "size": target.stat().st_size, "sha256": _sha256(target)})

    storeys = _storey_names(dataset_folder)

    def mapping_of(scene: Path) -> str | None:
        """scenes/<scene>.mapping.jsonl, one line a prim: the way from a simulator's prim back to the dataset."""
        rows = (_read_json(report_of(scene)).get("scene") or {}).get("mapping")
        if not rows:
            return None
        inside = f"scenes/{scene.stem}.mapping.jsonl"
        target = output / inside
        with target.open("w", encoding="utf-8", newline="\n") as lines:
            for row in rows:
                lines.write(json.dumps({"scene": f"scenes/{scene.name}", "dataset_id": dataset["dataset_id"], **row},
                                       ensure_ascii=False) + "\n")
        files.append({"path": inside, "role": "scene-mapping", "size": target.stat().st_size, "sha256": _sha256(target)})
        return inside

    def static_status(report: dict) -> str:
        """What the writer found when it read its own file back; no simulator has opened the scene."""
        scene = report.get("scene")
        if not scene:
            return "not_checked"
        clean = not (scene["validation"]["problems"] or scene["objects_missing"] or scene["objects_twice"]
                     or scene["joint_problems"])
        return "passed" if clean else "failed"

    def described_scene(scene: Path) -> dict:
        report = _read_json(report_of(scene))
        pieces = report.get("pieces")
        return {
            "path": f"scenes/{scene.name}",
            "report": f"scenes/{report_of(scene).name}",
            "mapping": mapping_of(scene),
            "static_status": static_status(report),
            "storey": report.get("storey"),
            "storey_name": storeys.get(report.get("storey")),
            "objects": report.get("objects"),
            # Only furnish writes pieces: the furniture it added, none of it from the model.
            "furniture": len(pieces) if isinstance(pieces, list) else None,
            "seed": report.get("seed"),
        }

    def described_run(run: Path) -> dict:
        report = _read_json(run / "report.json")
        return {key: report.get(key) for key in ("storey", "split", "episodes", "frames", "seed")} | {
            "storey_name": storeys.get(report.get("storey")), "folder": f"runs/{run.name}"}

    manifest = {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "package_id": package_id,
        "name": name or dataset["name"] or package_id,
        "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "generator": {"name": "luxdata", "version": __version__},
        "dataset": dataset,
        "scenes": [described_scene(scene) for scene in scenes],
        "runs": [described_run(run) for run in runs],
        "files": files,
        "total_bytes": sum(f["size"] for f in files),
    }
    (output / MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return manifest
