"""Pin the multi-model contract.

Three Revit documents in one twin only works because of a handful of rules
that are invisible at a glance and silent when broken:

  * exactly one model feeds the asset registry
  * ElementId spaces must not overlap
  * each geometry set is checked against ITS OWN document's revision
  * a set's id carries no meaning; `band`, `level` and `kind` do

Every one of these produces a twin that builds, renders and looks complete
when it is violated. That is what makes them worth a test.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bimtwin_importer import build as build_mod
from bimtwin_importer import manifest as manifest_mod


def write(path: Path, payload: dict) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def sidecar(path: Path, element_ids: list[int], stamp: dict | None = None) -> Path:
    return write(path, {
        "elementIds": element_ids,
        "uniqueIds": [f"u{i}" for i in element_ids],
        "nodes": len(element_ids),
        "bytes": 100,
        "triangles": 10,
        **({"stamp": stamp} if stamp else {}),
    })


def manifest_file(tmp_path: Path, models: list[dict], bands: list[str] | None = None) -> Path:
    if bands:
        write(tmp_path / "_bands.json", {
            "bands": [{"key": b, "median_mm": i * 1000.0, "n": 1}
                      for i, b in enumerate(bands)],
        })
    return write(tmp_path / "models.json", {
        "bandTable": "_bands.json" if bands else None,
        "geometryMode": "spatial",
        "models": models,
    })


# --- role -------------------------------------------------------------------

def test_exactly_one_model_may_feed_the_asset_registry(tmp_path: Path) -> None:
    """Two registries would move every documented invariant and renumber tags.

    Tag numbers are assigned over uid-sorted order, so one extra asset shifts
    every tag after it - invalidating alarm history and every tag an operator
    has memorised. A warning would not be enough.
    """
    extract = write(tmp_path / "a.json", {"assets": [], "document": {}})
    models = [
        {"key": "A", "role": "registry", "extract": str(extract)},
        {"key": "B", "role": "registry", "extract": str(extract)},
    ]
    with pytest.raises(manifest_mod.ManifestError, match="exactly one model"):
        manifest_mod.load(manifest_file(tmp_path, models))


def test_a_manifest_with_no_registry_is_refused(tmp_path: Path) -> None:
    extract = write(tmp_path / "a.json", {"assets": [], "document": {}})
    models = [{"key": "A", "role": "context", "extract": str(extract)}]
    with pytest.raises(manifest_mod.ManifestError, match="exactly one model"):
        manifest_mod.load(manifest_file(tmp_path, models))


# --- identity ---------------------------------------------------------------

def test_overlapping_element_ids_are_refused() -> None:
    """The failure this prevents is invisible: the viewer draws one copy per
    ElementId, so the loser's geometry simply is not there."""
    report = build_mod.BuildReport()
    with pytest.raises(build_mod.IdentityCollision, match="MEP and STR"):
        build_mod.verify_disjoint_ids(
            {"MEP": {1, 2, 3}, "STR": {3, 4, 5}}, report
        )


def test_the_collision_message_names_the_models_and_shows_ids() -> None:
    report = build_mod.BuildReport()
    with pytest.raises(build_mod.IdentityCollision) as caught:
        build_mod.verify_disjoint_ids({"A": {7, 8}, "B": {8, 9}}, report)
    assert "8" in str(caught.value)


def test_the_override_warns_instead_of_refusing() -> None:
    report = build_mod.BuildReport()
    result = build_mod.verify_disjoint_ids(
        {"A": {1, 2}, "B": {2, 3}}, report, allow=True
    )
    assert result["collisions"]
    assert result["enforced"] is False
    # The warning has to reach the report, not a throwaway object: an override
    # whose warning nobody sees is the same as no check.
    assert any("collision" in w.lower() for w in report.warnings)


def test_disjoint_ids_pass_and_report_their_ranges() -> None:
    report = build_mod.BuildReport()
    result = build_mod.verify_disjoint_ids(
        {"STR": {4, 5}, "MEP": {17, 19}}, report
    )
    assert result["collisions"] == []
    assert result["ranges"]["STR"] == {"count": 2, "min": 4, "max": 5}
    assert not report.warnings


# --- revision, per model ----------------------------------------------------

def stamped(doc_guid: str, project: str) -> dict:
    return {
        "revisionMatch": True,
        "data": {"versionGuid": doc_guid, "projectInfoUniqueId": project},
        "geometry": {"versionGuid": doc_guid},
    }


def test_each_set_is_checked_against_its_own_document() -> None:
    """Checking every set against one document would flag all of the
    architectural sets as "a different document" - true, and useless."""
    sets = [
        build_mod.GeometrySet(
            id="MEP-1F", path=Path("x"), element_ids={1},
            stamp=stamped("v-mep", "p-mep"), model="MEP",
        ),
        build_mod.GeometrySet(
            id="ARC-1F", path=Path("y"), element_ids={2},
            stamp=stamped("v-arc", "p-arc"), model="ARC",
        ),
    ]
    report = build_mod.BuildReport()
    result = build_mod.verify_revision(
        {"versionGuid": "v-mep", "projectInfoUniqueId": "p-mep"},
        sets, report, strict=True,
        documents={
            "MEP": {"versionGuid": "v-mep", "projectInfoUniqueId": "p-mep"},
            "ARC": {"versionGuid": "v-arc", "projectInfoUniqueId": "p-arc"},
        },
    )
    assert sorted(result["verifiedSets"]) == ["ARC-1F", "MEP-1F"]
    assert result["mismatchedSets"] == []


def test_a_set_stamped_from_the_wrong_document_still_fails() -> None:
    """Per-model checking must not become no checking."""
    sets = [
        build_mod.GeometrySet(
            id="ARC-1F", path=Path("y"), element_ids={2},
            stamp=stamped("v-mep", "p-mep"), model="ARC",
        ),
    ]
    with pytest.raises(build_mod.RevisionMismatch):
        build_mod.verify_revision(
            {}, sets, build_mod.BuildReport(), strict=True,
            documents={"ARC": {"versionGuid": "v-arc", "projectInfoUniqueId": "p-arc"}},
        )


# --- set identity -----------------------------------------------------------

def test_a_set_id_carries_no_meaning() -> None:
    """`kind` comes from whether the set has a band, not from its name.

    The previous design read the id: coverage compared it to a level name and
    the spanning count excluded the literal "ALL". Both are wrong the moment
    two models have a set for the same floor.
    """
    band = build_mod.GeometrySet(
        id="ARC-2F", path=Path("x"), element_ids=set(), band="2F", level="2FL"
    )
    complete = build_mod.GeometrySet(
        id="ARC-ALL", path=Path("x"), element_ids=set(), band=None
    )
    assert band.kind == "band"
    assert complete.kind == "complete"
    # The level is the model's own name for the floor, which differs from the
    # band key - that is the whole reason both fields exist.
    assert band.band == "2F"
    assert band.level == "2FL"


def test_the_legacy_form_still_marks_ALL_as_the_complete_set(tmp_path: Path) -> None:
    """The `-g ALL=...` convention must keep working, and must keep meaning
    "complete" rather than "a floor called ALL" - otherwise every asset looks
    like it spans floors."""
    plan = manifest_mod.one_model(
        tmp_path / "e.json",
        [("1F", tmp_path / "a_ids.json"), ("ALL", tmp_path / "b_ids.json")],
    )
    by_id = {s.id: s for s in plan.models[0].sets}
    assert by_id["1F"].band == "1F"
    assert by_id["ALL"].band is None
    assert plan.band_order == ["1F"]


def test_band_order_comes_from_the_band_table(tmp_path: Path) -> None:
    extract = write(tmp_path / "a.json", {"assets": [], "document": {}})
    sidecar(tmp_path / "sp1f_ids.json", [1])
    sidecar(tmp_path / "sppit_ids.json", [2])
    plan = manifest_mod.load(manifest_file(
        tmp_path,
        [{
            "key": "MEP", "role": "registry", "extract": str(extract),
            "geometryDir": ".", "setPrefix": "sp",
        }],
        bands=["PIT", "1F"],
    ))
    # Lowest first, straight from the table - not the order the files happened
    # to be globbed in.
    assert plan.band_order == ["PIT", "1F"]
    assert [s.id for s in plan.models[0].sets] == ["MEP-PIT", "MEP-1F"]


def test_level_aliases_translate_the_band_to_each_models_own_name(tmp_path: Path) -> None:
    extract = write(tmp_path / "a.json", {"assets": [], "document": {}})
    sidecar(tmp_path / "arc1f_ids.json", [1])
    plan = manifest_mod.load(manifest_file(
        tmp_path,
        [
            {"key": "MEP", "role": "registry", "extract": str(extract)},
            {
                "key": "ARC", "role": "context", "extract": str(extract),
                "geometryDir": ".", "setPrefix": "arc",
                "levelAliases": {"1F": "1FL"},
            },
        ],
        bands=["1F"],
    ))
    arc = next(m for m in plan.models if m.key == "ARC")
    assert arc.sets[0].band == "1F"
    assert arc.sets[0].level == "1FL"


def test_a_missing_sidecar_is_refused_not_skipped(tmp_path: Path) -> None:
    extract = write(tmp_path / "a.json", {"assets": [], "document": {}})
    plan_path = manifest_file(
        tmp_path,
        [{
            "key": "MEP", "role": "registry", "extract": str(extract),
            "geometryDir": ".", "sets": {"1F": "nope_ids.json"},
        }],
        bands=["1F"],
    )
    with pytest.raises(manifest_mod.ManifestError, match="sidecar not found"):
        manifest_mod.load(plan_path)
