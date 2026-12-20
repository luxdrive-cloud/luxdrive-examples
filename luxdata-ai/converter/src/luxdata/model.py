"""The records a dataset holds, as plain dictionaries, and the helpers that build them.

Plain dictionaries on purpose: what is written is exactly what the JSON Schemas describe,
with no second model to keep in step with them.
"""
from __future__ import annotations

from typing import Any

FRAME = "map"

VALUE_SOURCES = (
    "measured", "manufacturer", "design", "sensor", "inferred", "synthetic", "assumed", "unknown",
)


def sourced(value: Any, value_source: str = "design", basis: str | None = None) -> dict:
    """A value with where it comes from. A missing value is always {null, unknown}."""
    if value is None:
        return {"value": None, "value_source": "unknown"}
    if value_source not in VALUE_SOURCES or value_source == "unknown":
        raise ValueError(f"not a source for a known value: {value_source}")
    record = {"value": value, "value_source": value_source}
    if basis:
        record["basis"] = basis
    return record


def source_ref(source_id: str, kind: str, source_class: str, key: str, name: str | None) -> dict:
    return {"source_id": source_id, "type": kind, "class": source_class, "key": key, "name": name}


def round_m(value: float) -> float:
    """Metres to the tenth of a millimetre: stable output without inventing precision."""
    rounded = round(float(value), 4)
    return 0.0 if rounded == 0 else rounded


def box(position, bbox_min, bbox_max, value_source: str = "design") -> dict:
    record: dict = {"frame_id": FRAME}
    if position is not None:
        record["position_m"] = [round_m(v) for v in position]
    record["bbox_min_m"] = [round_m(v) for v in bbox_min]
    record["bbox_max_m"] = [round_m(v) for v in bbox_max]
    record["value_source"] = value_source
    return record


def relation(kind: str, source: str, target: str, basis: str, value_source: str = "design") -> dict:
    return {"type": kind, "source": source, "target": target, "value_source": value_source, "basis": basis}
