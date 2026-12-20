"""Tests for the geometry <-> asset join and its revision guard.

The failure these exist for is not a crash. ElementIds are reassigned when a
Revit model is reworked, so pairing geometry from one revision with an asset
extract from another produces a twin where every id resolves, every mesh draws,
and some of them belong to a different asset. Counts look healthy. The only way
to catch it is to join on UniqueId and to check the revision, so both are
asserted here rather than eyeballed on the real 4,621-asset model.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bimtwin_importer import build as build_mod
from bimtwin_importer import mapping as mapping_mod

MAPPING = Path(__file__).resolve().parents[1] / "mapping" / "office_mapping.toml"

UID_A = "11111111-1111-1111-1111-111111111111-00000001"
UID_B = "22222222-2222-2222-2222-222222222222-00000002"


def stamp(version: str, saves: int = 1, modified: bool = False) -> dict:
    return {
        "title": "model",
        "projectInfoUniqueId": "PROJ-1",
        "versionGuid": version,
        "numberOfSaves": saves,
        "isModified": modified,
    }


def export(document: dict | None = None) -> dict:
    """Two mechanical-equipment assets, no connectors."""
    return {
        "document": document if document is not None else stamp("REV-1"),
        "assets": [
            {
                "uniqueId": UID_A,
                "elementId": 1001,
                "name": "pump A",
                "category": "기계 장비",
                "builtInCategory": "OST_MechanicalEquipment",
                "level": "1F",
                "isCurve": False,
            },
            {
                "uniqueId": UID_B,
                "elementId": 1002,
                "name": "pump B",
                "category": "기계 장비",
                "builtInCategory": "OST_MechanicalEquipment",
                "level": "1F",
                "isCurve": False,
            },
        ],
        "edges": [],
        "systems": [],
    }


def geometry_set(
    tmp_path: Path,
    set_id: str,
    element_ids: list[int],
    unique_ids: list[str] | None = None,
    stamp_block: dict | None = None,
) -> build_mod.GeometrySet:
    payload = {
        "elementIds": element_ids,
        "uniqueIds": unique_ids or [],
        "stamp": stamp_block,
        "bytes": 1,
        "triangles": 1,
        "nodes": len(element_ids),
    }
    path = tmp_path / f"{set_id}_ids.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return build_mod.load_geometry_set(f"{set_id}={path}")


def build(export_payload: dict, sets: list[build_mod.GeometrySet], **kwargs):
    return build_mod.build(
        export_payload, mapping_mod.load(MAPPING), sets, "level", **kwargs
    )


def asset_by_uid(twin: dict, uid: str) -> dict:
    return next(a for a in twin["assets"] if a["uid"] == uid)


# --- which identity the join uses ------------------------------------------


def test_stamped_set_joins_on_unique_id(tmp_path):
    sets = [geometry_set(tmp_path, "1F", [1001], [UID_A])]
    twin, _ = build(export(), sets)

    assert twin["source"]["geometry"]["joinKey"] == "uniqueId"
    assert asset_by_uid(twin, UID_A)["geometrySets"] == ["1F"]
    assert asset_by_uid(twin, UID_B)["geometrySets"] == []


def test_unstamped_set_falls_back_to_element_id(tmp_path):
    sets = [geometry_set(tmp_path, "1F", [1001])]
    twin, report = build(export(), sets)

    assert twin["source"]["geometry"]["joinKey"] == "elementId"
    assert asset_by_uid(twin, UID_A)["hasGeometry"] is True
    assert any("ran on elementId" in w for w in report.warnings)


def test_reassigned_element_id_does_not_match_a_stamped_set(tmp_path):
    """The whole point: a stale ElementId must NOT silently bind.

    The GLB was stamped when element 1001 was pump A. The model was then
    reworked and 1001 became pump B. Joining on ElementId would hand pump B
    pump A's geometry without a murmur; joining on UniqueId leaves it unmatched,
    which is visible.
    """
    reworked = export()
    reworked["assets"][1]["elementId"] = 1001   # B now carries A's old id
    reworked["assets"][0]["elementId"] = 9001   # A moved
    sets = [geometry_set(tmp_path, "1F", [1001], [UID_A])]

    twin, _ = build(reworked, sets)

    assert asset_by_uid(twin, UID_A)["geometrySets"] == ["1F"]
    assert asset_by_uid(twin, UID_B)["geometrySets"] == []


def test_mixed_stamping_is_reported_as_mixed(tmp_path):
    sets = [
        geometry_set(tmp_path, "1F", [1001], [UID_A]),
        geometry_set(tmp_path, "2F", [1002]),
    ]
    twin, _ = build(export(), sets)

    geometry = twin["source"]["geometry"]
    assert geometry["joinKey"] == "mixed"
    assert [s["joinKey"] for s in geometry["sets"]] == ["uniqueId", "elementId"]


def test_unstamped_elements_are_counted_not_matched(tmp_path):
    """Walls and slabs are drawn, carry an ElementId, and are not assets."""
    sets = [geometry_set(tmp_path, "1F", [1001, 5555], [UID_A])]
    twin, _ = build(export(), sets)

    entry = twin["source"]["geometry"]["sets"][0]
    assert entry["unstampedElements"] == 1
    assert entry["matchedAssets"] == 1


# --- the revision guard ----------------------------------------------------


def test_matching_revision_is_verified(tmp_path):
    sets = [geometry_set(
        tmp_path, "1F", [1001], [UID_A],
        {"geometry": stamp("REV-1"), "data": stamp("REV-1"), "revisionMatch": True},
    )]
    twin, report = build(export(stamp("REV-1")), sets)

    revision = twin["source"]["geometry"]["revision"]
    assert revision["verifiedSets"] == ["1F"]
    assert revision["mismatchedSets"] == []
    assert not any("do not match" in w for w in report.warnings)


def test_set_stamped_from_another_extract_is_flagged(tmp_path):
    sets = [geometry_set(
        tmp_path, "1F", [1001], [UID_A],
        {"geometry": stamp("REV-1"), "data": stamp("REV-1"), "revisionMatch": True},
    )]
    twin, report = build(export(stamp("REV-2", saves=2)), sets)

    revision = twin["source"]["geometry"]["revision"]
    assert [m["set"] for m in revision["mismatchedSets"]] == ["1F"]
    assert any("do not match this asset extract" in w for w in report.warnings)


def test_strict_revision_refuses_to_build(tmp_path):
    sets = [geometry_set(
        tmp_path, "1F", [1001], [UID_A],
        {"geometry": stamp("REV-1"), "data": stamp("REV-1"), "revisionMatch": True},
    )]
    with pytest.raises(build_mod.RevisionMismatch):
        build(export(stamp("REV-2")), sets, strict_revision=True)


def test_stampers_own_verdict_is_honoured(tmp_path):
    """A GLB the stamper already knew was mispaired stays flagged here."""
    sets = [geometry_set(
        tmp_path, "1F", [1001], [UID_A],
        {"geometry": stamp("REV-0"), "data": stamp("REV-1"), "revisionMatch": False},
    )]
    twin, _ = build(export(stamp("REV-1")), sets)

    reasons = [m["reason"] for m in twin["source"]["geometry"]["revision"]["mismatchedSets"]]
    assert reasons == ["geometry and id map are from different revisions"]


def test_unstamped_set_is_unverifiable_not_verified(tmp_path):
    """A check that cannot run must not report success."""
    sets = [geometry_set(tmp_path, "1F", [1001])]
    twin, report = build(export(), sets)

    revision = twin["source"]["geometry"]["revision"]
    assert revision["unverifiableSets"] == ["1F"]
    assert revision["verifiedSets"] == []
    assert any("no usable revision stamp" in w for w in report.warnings)


def test_unsaved_model_is_warned_about(tmp_path):
    sets = [geometry_set(
        tmp_path, "1F", [1001], [UID_A],
        {
            "geometry": stamp("REV-1", modified=True),
            "data": stamp("REV-1"),
            "revisionMatch": True,
        },
    )]
    _, report = build(export(stamp("REV-1")), sets)

    assert any("unsaved edits" in w for w in report.warnings)
