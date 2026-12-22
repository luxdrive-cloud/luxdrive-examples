"""luxdata package: one folder with a dataset, its scenes and its runs, and a manifest that lists every file."""
import hashlib
import json

import pytest

from luxdata.cli import main
from luxdata.package import MANIFEST, PackageError, write


@pytest.fixture
def dataset(tmp_path, architecture):
    source, _ = architecture
    folder = tmp_path / "ds"
    assert main(["convert-ifc", str(source), "-o", str(folder), "--license", "MIT", "--rights-holder", "Someone"]) == 0
    return folder


def dataset_id(folder):
    return json.loads((folder / "dataset.json").read_text(encoding="utf-8"))["dataset_id"]


def scene(tmp_path, name, of, **report):
    path = tmp_path / name
    path.write_bytes(b"PXR-USDC fake scene")
    path.with_suffix(".report.json").write_text(json.dumps({"dataset_id": of, **report}), encoding="utf-8")
    return path


def runs(tmp_path, name, of):
    folder = tmp_path / name
    (folder / "frames").mkdir(parents=True)
    (folder / "report.json").write_text(json.dumps({"dataset_id": of, "episodes": 2, "frames": 30, "split": "train"}))
    (folder / "episodes.jsonl").write_text('{"episode": 0}\n{"episode": 1}\n')
    (folder / "frames" / "00000.npz").write_bytes(b"npz")
    return folder


def test_a_package_holds_every_part_and_lists_each_file_with_its_hash(tmp_path, dataset):
    own = dataset_id(dataset)
    out = tmp_path / "pkg"
    shut = scene(tmp_path, "e01.usdc", own, objects=12)
    furnished = scene(tmp_path, "e01-f0.usdc", own, seed=0, pieces=[{}, {}, {}])
    manifest = write(out, "test-e01", None, dataset, [shut, furnished], [runs(tmp_path, "ep", own)])

    on_disk = json.loads((out / MANIFEST).read_text(encoding="utf-8"))
    assert on_disk == manifest
    paths = {f["path"]: f for f in manifest["files"]}
    assert {"dataset/dataset.json", "dataset/spaces.jsonl", "dataset/entities.jsonl", "dataset/relations.jsonl",
            "scenes/e01.usdc", "scenes/e01.report.json", "scenes/e01-f0.usdc", "scenes/e01-f0.report.json",
            "runs/ep/report.json", "runs/ep/episodes.jsonl", "runs/ep/frames/00000.npz"} == set(paths)
    for path, entry in paths.items():
        data = (out / path).read_bytes()
        assert entry["size"] == len(data) and entry["sha256"] == hashlib.sha256(data).hexdigest()
    assert manifest["total_bytes"] == sum(f["size"] for f in manifest["files"])
    assert [s["furniture"] for s in manifest["scenes"]] == [None, 3]
    assert manifest["runs"] == [{"storey": None, "split": "train", "episodes": 2, "frames": 30, "seed": None,
                                 "storey_name": None, "folder": "runs/ep"}]
    assert manifest["dataset"]["dataset_id"] == own
    assert manifest["dataset"]["sources"][0]["license"] == "MIT"


def test_a_scene_brings_the_way_back_from_its_prims_and_says_what_was_checked(tmp_path, dataset):
    own = dataset_id(dataset)
    out = tmp_path / "pkg"
    checked = {"objects": 2, "joints": 1, "objects_missing": [], "objects_twice": [], "joint_problems": [],
               "validation": {"validators": 9, "problems": 0},
               "mapping": [{"entity_id": "ifc:door", "part_key": None, "prim_path": "/World/Site/Building/Storeys/E01/Elements/Door/Door_1"},
                           {"entity_id": "ifc:door", "part_key": "Leaf1", "prim_path": "/World/Site/Building/Storeys/E01/Elements/Door/Door_1/Leaf1"}]}
    good = scene(tmp_path, "e01.usdc", own, scene=checked)
    bad = scene(tmp_path, "e02.usdc", own, scene={**checked, "mapping": [], "joint_problems": ["its two ends are apart"]})
    old = scene(tmp_path, "e03.usdc", own, pieces=[{}])
    manifest = write(out, "test-e01", None, dataset, [good, bad, old], [])

    assert [(s["mapping"], s["static_status"]) for s in manifest["scenes"]] == [
        ("scenes/e01.mapping.jsonl", "passed"), (None, "failed"), (None, "not_checked")]
    assert all("isaac_status" not in s for s in manifest["scenes"])  # a published package is never rewritten
    rows = [json.loads(line) for line in (out / "scenes/e01.mapping.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rows == [{"scene": "scenes/e01.usdc", "dataset_id": own, **row} for row in checked["mapping"]]
    listed = {f["path"]: f for f in manifest["files"]}["scenes/e01.mapping.jsonl"]
    data = (out / "scenes/e01.mapping.jsonl").read_bytes()
    assert (listed["role"], listed["size"], listed["sha256"]) == ("scene-mapping", len(data), hashlib.sha256(data).hexdigest())
    assert manifest["total_bytes"] == sum(f["size"] for f in manifest["files"])


def test_a_scene_of_another_dataset_is_refused(tmp_path, dataset):
    with pytest.raises(PackageError, match="made from dataset 'other'"):
        write(tmp_path / "pkg", "x", None, dataset, [scene(tmp_path, "e01.usdc", "other")], [])
    assert not (tmp_path / "pkg").exists()


def test_a_run_of_another_dataset_is_refused(tmp_path, dataset):
    with pytest.raises(PackageError, match="run ep was made from dataset 'other'"):
        write(tmp_path / "pkg", "x", None, dataset, [], [runs(tmp_path, "ep", "other")])


def test_a_scene_without_its_report_is_refused(tmp_path, dataset):
    bare = tmp_path / "e01.usdc"
    bare.write_bytes(b"scene")
    with pytest.raises(PackageError, match="no e01.report.json"):
        write(tmp_path / "pkg", "x", None, dataset, [bare], [])


def test_two_scenes_with_one_name_are_refused(tmp_path, dataset):
    own = dataset_id(dataset)
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    with pytest.raises(PackageError, match="same file"):
        write(tmp_path / "pkg", "x", None, dataset, [scene(tmp_path / "a", "e01.usdc", own),
                                                     scene(tmp_path / "b", "e01.usdc", own)], [])


@pytest.mark.parametrize("bad", ["", "Upper", "-lead", "has space", "a/b", "x" * 65])
def test_a_package_id_that_cannot_name_a_folder_is_refused(tmp_path, dataset, bad):
    with pytest.raises(PackageError, match="not a package id"):
        write(tmp_path / "pkg", bad, None, dataset, [], [])


def test_a_folder_that_is_not_empty_is_not_written_into(tmp_path, dataset):
    out = tmp_path / "pkg"
    out.mkdir()
    (out / "keep.txt").write_text("mine")
    with pytest.raises(PackageError, match="not empty"):
        write(out, "x", None, dataset, [], [])
    assert [p.name for p in out.iterdir()] == ["keep.txt"]


def test_a_dataset_with_errors_is_refused(tmp_path, dataset):
    meta = json.loads((dataset / "dataset.json").read_text(encoding="utf-8"))
    meta["schema_version"] = "not a version"
    (dataset / "dataset.json").write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(PackageError, match="errors"):
        write(tmp_path / "pkg", "x", None, dataset, [], [])


def test_the_command_reports_bad_input_with_exit_code_2(tmp_path, dataset, capsys):
    assert main(["package", str(dataset), "-o", str(tmp_path / "pkg"), "--id", "Bad Id"]) == 2
    assert "not a package id" in capsys.readouterr().err
    assert main(["package", str(dataset), "-o", str(tmp_path / "pkg"), "--id", "ok"]) == 0
