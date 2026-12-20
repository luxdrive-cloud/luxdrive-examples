import copy

import pytest

from luxdata.dataset import merge
from luxdata.ifc_source import read_ifc
from luxdata.validate import validate


@pytest.fixture
def dataset(architecture):
    path, _ = architecture
    return merge([read_ifc(path, "arc", with_geometry=False)], "test", "Test", created_at="2026-12-20T00:00:00+00:00")


def codes(report, level="error"):
    return {key.split(":", 1)[1] for key in report.counts if key.startswith(level)}


def test_a_converted_dataset_has_no_errors(dataset):
    report = validate(dataset)
    assert report.error_count == 0, report.errors
    # No geometry was read in these tests, and the bike stand has no class: both are said.
    assert {"no_geometry", "unclassified"} <= codes(report, "warning")


def test_an_identifier_used_twice_is_an_error(dataset):
    dataset["entities"].append(copy.deepcopy(dataset["entities"][0]))
    dataset["manifest"]["counts"]["entities"] += 1
    assert "duplicate_id" in codes(validate(dataset))


def test_a_relation_to_something_missing_is_an_error(dataset):
    dataset["relations"][0]["target"] = "ifc:0000000000000000000000"
    assert "missing_reference" in codes(validate(dataset))


def test_a_storey_reference_must_be_a_storey(dataset):
    room = next(s for s in dataset["spaces"] if s["kind"] == "room")
    dataset["entities"][0]["storey"] = room["space_id"]
    assert "missing_reference" in codes(validate(dataset))


def test_null_must_say_unknown_and_a_value_must_not(dataset):
    room = next(s for s in dataset["spaces"] if s["kind"] == "room")
    room["area_m2"] = {"value": None, "value_source": "design"}
    assert "schema" in codes(validate(dataset))
    room["area_m2"] = {"value": 12.5, "value_source": "unknown"}
    assert "schema" in codes(validate(dataset))
    room["area_m2"] = {"value": None, "value_source": "unknown"}
    report = validate(dataset)
    assert report.error_count == 0 and "no_area" in codes(report, "warning")


def test_an_unlisted_field_is_refused(dataset):
    dataset["entities"][0]["colour"] = "red"
    assert "schema" in codes(validate(dataset))


def test_counts_must_match_the_files(dataset):
    dataset["manifest"]["counts"]["relations"] += 1
    assert "count" in codes(validate(dataset))


def test_a_door_wider_than_high_is_reported_not_refused(dataset):
    door = next(e for e in dataset["entities"] if e["semantic"]["class"] == "Door")
    door["dimensions"]["width_m"]["value"], door["dimensions"]["height_m"]["value"] = 2.1, 0.9
    report = validate(dataset)
    assert report.error_count == 0 and "door_proportions" in codes(report, "warning")


def test_an_upside_down_box_is_an_error(dataset):
    dataset["entities"][0]["geometry"] = {
        "frame_id": "map", "bbox_min_m": [0, 0, 3], "bbox_max_m": [1, 1, 0], "value_source": "design",
    }
    assert "geometry" in codes(validate(dataset))


def test_a_disputed_door_opening_is_reported_and_must_not_carry_a_joint(dataset):
    door = next(e for e in dataset["entities"] if e["semantic"]["class"] == "Door")
    door["opening"] = {
        "operation": {"value": "SINGLE_SWING_LEFT", "value_source": "design"}, "handle_check": "disagrees", "joints": [],
    }
    report = validate(dataset)
    assert report.error_count == 0
    assert "door_opening_disputed" in codes(report, "warning")
    turn = {"value": [0, 0, 1], "value_source": "design"}
    angle = {"value": 0.0, "value_source": "assumed"}
    door["opening"]["joints"] = [{"type": "revolute", "axis": turn, "pivot_m": turn, "lower_rad": angle, "upper_rad": angle}]
    assert "schema" in codes(validate(dataset))
