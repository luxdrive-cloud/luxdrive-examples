"""Revit -> building semantic mapping, driven by `mapping/office_mapping.toml`.

The table lives in TOML rather than in code because it is a domain artefact
that an engineer should be able to review and amend without touching Python,
and because the whole mapping is replaced wholesale when a different building
arrives. Nothing in this package knows what kind of building it is - except
`SYSTEM_PRIORITY` below, which is the one place a code list is hardcoded.

Standard library only (tomllib is stdlib from 3.11).
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_MAPPING = Path(__file__).resolve().parents[2] / "mapping" / "office_mapping.toml"

# Which system wins when an element belongs to several at once.
#
# Conditioned media rank above water services, and both above power, because an
# operator asking "what is this?" wants the thermal answer first on a pipe that
# also carries a power classification; the electrical dependency shows up
# separately in the topology.
#
# EA ABOVE SA IS DELIBERATE, and it is the one entry worth explaining. The 40
# heat recovery ventilators carry both classifications - an ERV supplies and
# exhausts by definition - and whichever ranks higher becomes their system. They
# are the designated driver of the exhaust network, so they must land in EA or
# the `EA/heat_recovery_ventilator` source rule matches nothing and 40 sources
# silently disappear. Measured: putting SA first did exactly that, and raised
# the unattributed-asset count from 1,251 to 1,465.
#
# A code missing from this list sorts last silently, so
# `test_mapping_vocabulary.py` asserts the list covers every code the mapping
# mints, and pins the ERV case above.
SYSTEM_PRIORITY = ["HYD", "EA", "SA", "RA", "DCW", "DHW", "SAN", "VENT", "FP", "PWR"]


@dataclass(frozen=True)
class SystemRule:
    revit_classification: str
    code: str
    label: str
    medium: str
    discipline: str
    rationale: str = ""


@dataclass(frozen=True)
class EquipmentRule:
    match: str
    role: str
    role_label: str
    equipment_code: str
    isolation: bool = False
    normally_open: bool | None = None
    rationale: str = ""


@dataclass(frozen=True)
class ExcludeRule:
    match: str
    reason: str


@dataclass
class SourceRule:
    """A role that originates supply for one system.

    Used to answer "what does this source feed" on networks where Revit declares
    no flow direction. Deliberately not used to orient edges: the water systems
    here are looped, so a walk outward from a source would run the return leg
    backwards (see the mapping file for the measurement).
    """

    system: str
    role: str
    rationale: str = ""


@dataclass
class Mapping:
    meta: dict
    systems: list[SystemRule] = field(default_factory=list)
    equipment: list[EquipmentRule] = field(default_factory=list)
    excludes: list[ExcludeRule] = field(default_factory=list)
    category_discipline: dict[str, str] = field(default_factory=dict)
    sources: list[SourceRule] = field(default_factory=list)

    def source_roles(self) -> dict[str, set[str]]:
        """System code -> roles that originate supply for it."""
        out: dict[str, set[str]] = {}
        for rule in self.sources:
            out.setdefault(rule.system, set()).add(rule.role)
        return out

    def is_source(self, system: str | None, role: str | None) -> bool:
        if not system or not role:
            return False
        return any(r.system == system and r.role == role for r in self.sources)

    # --- lookups ----------------------------------------------------------

    def system_for(self, classification: str | None) -> list[SystemRule]:
        """Resolve a Revit classification string to operating systems.

        Revit joins multiple classifications with commas when an element
        belongs to several systems at once (measured: "전력,순환수 공급,위생,주택용 냉수"),
        so this returns a list rather than one rule.
        """
        if not classification:
            return []
        parts = [p.strip() for p in classification.split(",") if p.strip()]
        found: list[SystemRule] = []
        for part in parts:
            for rule in self.systems:
                if rule.revit_classification == part and rule not in found:
                    found.append(rule)
        return found

    def primary_system(self, rules: list[SystemRule]) -> SystemRule | None:
        if not rules:
            return None
        ranked = sorted(
            rules,
            key=lambda r: SYSTEM_PRIORITY.index(r.code)
            if r.code in SYSTEM_PRIORITY
            else len(SYSTEM_PRIORITY),
        )
        return ranked[0]

    def equipment_for(self, *texts: str | None) -> EquipmentRule | None:
        """First matching equipment rule. Order in the TOML is significant."""
        haystack = " ".join(t for t in texts if t).lower()
        if not haystack:
            return None
        for rule in self.equipment:
            if rule.match.lower() in haystack:
                return rule
        return None

    def exclusion_for(self, *texts: str | None) -> ExcludeRule | None:
        haystack = " ".join(t for t in texts if t).lower()
        if not haystack:
            return None
        for rule in self.excludes:
            if rule.match.lower() in haystack:
                return rule
        return None

    def discipline_for_category(self, category: str | None) -> str:
        return self.category_discipline.get(category or "", "other")


def load(path: Path | None = None) -> Mapping:
    path = path or DEFAULT_MAPPING
    with path.open("rb") as fh:
        raw = tomllib.load(fh)

    return Mapping(
        meta=raw.get("meta", {}),
        systems=[SystemRule(**entry) for entry in raw.get("system", [])],
        equipment=[EquipmentRule(**entry) for entry in raw.get("equipment", [])],
        excludes=[ExcludeRule(**entry) for entry in raw.get("exclude_from_registry", [])],
        category_discipline=raw.get("category_discipline", {}),
        sources=[SourceRule(**entry) for entry in raw.get("source", [])],
    )
