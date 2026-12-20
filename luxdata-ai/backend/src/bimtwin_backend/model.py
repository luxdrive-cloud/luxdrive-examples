"""Load the twin model and bind measurement points to assets.

Reads `twin_model.json` produced by the importer. No graph is rebuilt here:
the importer already recorded each asset's connected `component`, which is what
alarm grouping needs, and a third copy of the traversal code would be a third
place for it to drift.

Standard library only.
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .tags import PointSpec, points_for, rated_flow_m3h, rated_kw


@dataclass(frozen=True)
class Tag:
    id: str
    spec: PointSpec
    asset_uid: str
    asset_tag: str
    element_id: int | None
    role: str
    system: str | None
    system_label: str | None
    level: str | None
    component: int | None
    has_geometry: bool
    family: str | None
    type_name: str | None
    rated_kw: float | None
    rated_flow: float | None

    @property
    def kind(self) -> str:
        return self.spec.kind


@dataclass
class RedundancyGroup:
    """Equipment that shares a duty, so losing one may not matter but losing N does."""

    id: str
    label: str
    role: str
    system: str | None
    members: list[str]                      # asset uids
    required: int                           # how many must run

    @property
    def spare_count(self) -> int:
        return len(self.members) - self.required


@dataclass
class TwinModel:
    path: Path
    raw: dict[str, Any]
    assets_by_uid: dict[str, dict]
    assets_by_tag: dict[str, dict]
    assets_by_element: dict[int, dict]
    tags: dict[str, Tag]
    tags_by_asset: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    groups: dict[str, RedundancyGroup] = field(default_factory=dict)
    group_of_asset: dict[str, str] = field(default_factory=dict)

    @property
    def document(self) -> str | None:
        source = self.raw.get("source") or {}
        document = source.get("document") or {}
        return document.get("title")

    @property
    def rooms(self) -> dict[str, Any] | None:
        """The architectural model's room schedule, when one was built in."""
        return ((self.raw.get("context") or {}).get("rooms")) or None

    @property
    def floor_area_m2(self) -> float | None:
        """Gross floor area, summed from the room schedule.

        None when no architectural model was part of the build - which was the
        case for every build before three documents existed, and is why
        `D-6` recorded EUI as unobtainable. It is the sum of placed rooms only:
        an unplaced room is a schedule row with no extent, and counting it
        would inflate the denominator of every intensity figure.
        """
        rooms = self.rooms
        if not rooms:
            return None
        total = sum(
            room.get("areaM2") or 0.0
            for room in rooms.get("rooms", [])
            if room.get("placed")
        )
        return round(total, 2) or None


def load(path: Path) -> TwinModel:
    raw = json.loads(path.read_text(encoding="utf-8"))
    assets: list[dict] = raw["assets"]

    by_uid = {a["uid"]: a for a in assets}
    by_tag = {a["tag"]: a for a in assets if a.get("tag")}
    by_element = {
        a["elementId"]: a for a in assets if isinstance(a.get("elementId"), int)
    }

    tags: dict[str, Tag] = {}
    tags_by_asset: dict[str, list[str]] = defaultdict(list)

    for asset in assets:
        role = asset.get("role")
        revit = asset.get("revit", {})
        type_name = revit.get("type")
        specs = points_for(role, type_name)
        if not specs:
            continue

        asset_tag = asset.get("tag") or asset["uid"][:8]
        for spec in specs:
            tag_id = f"{asset_tag}-{spec.suffix}"
            # Duplicate suffixes would silently overwrite each other.
            if tag_id in tags:
                suffix = 2
                while f"{tag_id}{suffix}" in tags:
                    suffix += 1
                tag_id = f"{tag_id}{suffix}"

            tags[tag_id] = Tag(
                id=tag_id,
                spec=spec,
                asset_uid=asset["uid"],
                asset_tag=asset_tag,
                element_id=asset.get("elementId"),
                role=role or "unknown",
                system=asset.get("system"),
                system_label=asset.get("systemLabel"),
                level=asset.get("level"),
                component=asset.get("component"),
                has_geometry=bool(asset.get("hasGeometry")),
                family=revit.get("family"),
                type_name=type_name,
                rated_kw=rated_kw(type_name, 0.0) or None,
                rated_flow=rated_flow_m3h(type_name, 0.0) or None,
            )
            tags_by_asset[asset["uid"]].append(tag_id)

    model = TwinModel(
        path=path,
        raw=raw,
        assets_by_uid=by_uid,
        assets_by_tag=by_tag,
        assets_by_element=by_element,
        tags=tags,
        tags_by_asset=tags_by_asset,
    )
    _build_redundancy(model)
    return model


#: Roles that run as a duty pool, with how much of the pool is spare.
#:
#: EMPTY ON PURPOSE, and this is the most consequential assumption in the file.
#:
#: It used to assume 20% spare on heat sources and 15% on fans - an N+1 process
#: plant posture. This building is not that. Its 14 VRF outdoor units each serve
#: their own zones on their own refrigerant circuits: measured, those circuits
#: are disjoint, so no outdoor unit can take over another's load. The toilet and
#: inline extract fans are likewise one-per-duty. There is no designed spare
#: anywhere in the model.
#:
#: Inventing one was not a harmless simplification, because every consumer reads
#: it in the reassuring direction: `forecast.ride_through` reported `covered`
#: instead of `no_spare`, and isolation's redundancy check passed a cut that
#: actually strands the only unit serving a floor. A twin that overstates
#: redundancy tells an operator it is safe to take something out of service.
#:
#: Adding a role here is a claim that losing one member is survivable. Make it
#: only where the design basis says so - a duty/standby pump set, a generator,
#: a UPS - not merely because several identical units exist.
_POOLED: dict[str, float] = {}


def _build_redundancy(model: TwinModel) -> None:
    buckets: dict[tuple[str, str | None], list[dict]] = defaultdict(list)
    for asset in model.assets_by_uid.values():
        role = asset.get("role")
        if role in _POOLED:
            buckets[(role, asset.get("system"))].append(asset)

    for (role, system), members in buckets.items():
        if len(members) < 2:
            continue
        spare_ratio = _POOLED[role]
        required = max(1, round(len(members) * (1 - spare_ratio)))
        group_id = f"{role}:{system or 'none'}"
        label = f"{members[0].get('roleLabel') or role} 풀 ({system or '계통 미지정'})"
        model.groups[group_id] = RedundancyGroup(
            id=group_id,
            label=label,
            role=role,
            system=system,
            members=sorted(a["uid"] for a in members),
            required=required,
        )
        for asset in members:
            model.group_of_asset[asset["uid"]] = group_id
