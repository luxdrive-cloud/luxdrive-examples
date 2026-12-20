"""Which Revit models go into one twin, and which geometry belongs to each.

A building is normally designed as several .rvt files. This one is three:
architecture, structure and MEP, each its own Revit document with its own
revision, its own level names, and its own ElementId space. They share only
coordinates - which is exactly enough to show them in one scene, and nowhere
near enough to merge their data.

The manifest is what says so out loud. Before it, the build took one extract as
a positional argument and a pile of `-g SET=path` flags, which could express
"these GLBs belong to this one document" and nothing else. Three documents need
three (extract, stamp, sets) groupings, and the revision guard has to check each
set against **its own** document rather than against a single global one.

It is a committed file rather than a shell invocation for the same reason
`_bands.json` is: what goes wrong in this pipeline is a stale pairing, and a
diff on a committed manifest shows "the ARC extract path changed but the ARC
sets did not" at review time. Shell history shows nothing.

Two fields carry weight beyond bookkeeping:

  role    - exactly one model may be `registry`. That model feeds the asset
            registry, the topology graph, the tags and every documented
            invariant. The others are `context`: drawn, selectable, named, and
            deliberately absent from impact, isolation, energy and alarms,
            because a wall has no connectors and no system. More than one
            `registry` is refused, not warned about - see the note in `load`.

  levelAliases - band key to that model's own Revit level name. Required
            because the vocabularies differ: `1F` here is `1FL` in the
            architectural model and `ピット` is `PIT`. Nothing can align them
            but elevation, and the band table is the elevation.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


#: The set name the legacy `-g` form uses for a model's complete export. Only
#: the compatibility adapter at the bottom of this file knows about it.
COMPLETE_SET_NAME = "ALL"


class ManifestError(Exception):
    """The manifest does not describe a buildable twin."""


@dataclass
class SetSpec:
    """One GLB's sidecar, and what it is a set *of*."""

    id: str
    path: Path
    #: Shared band key (`1F`), or None for a model's complete set.
    band: str | None
    #: That model's own Revit level name for this band, when it declares one.
    level: str | None


@dataclass
class ModelSpec:
    key: str
    label: str
    kind: str
    role: str
    extract: Path
    sets: list[SetSpec] = field(default_factory=list)
    rooms: Path | None = None
    level_aliases: dict[str, str] = field(default_factory=dict)

    @property
    def is_registry(self) -> bool:
        return self.role == "registry"


@dataclass
class Manifest:
    path: Path
    geometry_mode: str
    band_table: Path | None
    models: list[ModelSpec]
    #: Band keys ordered by elevation, lowest first, straight from the band
    #: table. Carried explicitly because every consumer needs "which floor is
    #: the ground floor" and "which order does a section read in", and
    #: recovering that from the order sets happen to appear in is the kind of
    #: incidental coupling that breaks without a symptom.
    band_order: list[str] = field(default_factory=list)

    @property
    def registry(self) -> ModelSpec:
        return next(m for m in self.models if m.is_registry)

    @property
    def context(self) -> list[ModelSpec]:
        return [m for m in self.models if not m.is_registry]


def _band_keys(band_table: Path | None) -> list[str]:
    if not band_table or not band_table.exists():
        return []
    doc = json.loads(band_table.read_text(encoding="utf-8"))
    bands = doc.get("bands") or []
    if isinstance(bands, dict):
        return sorted(bands, key=lambda k: bands[k]["median_mm"])
    return [b["key"] for b in bands]


def load(path: Path) -> Manifest:
    raw = json.loads(path.read_text(encoding="utf-8"))
    root = path.parent

    def resolve(value: str) -> Path:
        candidate = Path(value)
        return candidate if candidate.is_absolute() else (root / candidate)

    band_table = resolve(raw["bandTable"]) if raw.get("bandTable") else None
    bands = _band_keys(band_table)

    models: list[ModelSpec] = []
    for entry in raw.get("models", []):
        key = entry["key"]
        geometry_dir = resolve(entry.get("geometryDir", "geometry"))
        aliases: dict[str, str] = entry.get("levelAliases") or {}

        sets: list[SetSpec] = []
        explicit = entry.get("sets")
        if explicit:
            for band, rel in explicit.items():
                sets.append(SetSpec(
                    id=f"{key}-{band}", path=resolve(rel),
                    band=band, level=aliases.get(band),
                ))
        elif entry.get("setPrefix"):
            # The prefix convention `split_by_level.py` writes: one GLB per
            # band named `{prefix}{band}`, lowercased. Bands come from the
            # shared table, so adding a band to the building does not mean
            # editing three lists.
            prefix = entry["setPrefix"]
            for band in bands:
                sidecar = geometry_dir / f"{prefix}{band.lower()}_ids.json"
                if not sidecar.exists():
                    # Not every model reaches every band - a model with no
                    # penthouse simply has no PHF set. Silence here would hide
                    # a typo, so the build reports what it resolved.
                    continue
                sets.append(SetSpec(
                    id=f"{key}-{band}", path=sidecar,
                    band=band, level=aliases.get(band),
                ))

        complete = entry.get("completeSet")
        if complete:
            sets.append(SetSpec(
                id=f"{key}-ALL",
                path=geometry_dir / f"{complete}_ids.json",
                band=None, level=None,
            ))

        models.append(ModelSpec(
            key=key,
            label=entry.get("label", key),
            kind=entry.get("kind", "other"),
            role=entry.get("role", "context"),
            extract=resolve(entry["extract"]),
            sets=sets,
            rooms=resolve(entry["rooms"]) if entry.get("rooms") else None,
            level_aliases=aliases,
        ))

    _validate(path, models)

    return Manifest(
        path=path,
        geometry_mode=raw.get("geometryMode", "spatial"),
        band_table=band_table,
        models=models,
        band_order=bands,
    )


def _validate(path: Path, models: list[ModelSpec]) -> None:
    if not models:
        raise ManifestError(f"{path}: no models declared")

    registries = [m.key for m in models if m.is_registry]
    if len(registries) != 1:
        # A hard refusal, not a warning. The registry model's asset count, edge
        # count and component count are pinned in the docs and the tests; a
        # second model feeding that registry would move all three and renumber
        # every tag (tags are assigned over uid-sorted order, so inserting
        # assets shifts every tag after them and silently breaks alarm history).
        raise ManifestError(
            f"{path}: exactly one model must have role 'registry', found "
            f"{len(registries)} ({', '.join(registries) or 'none'}). The "
            f"registry model feeds the asset graph, tags and alarms; the others "
            f"are context inventory."
        )

    seen_keys: set[str] = set()
    seen_ids: set[str] = set()
    for model in models:
        if model.key in seen_keys:
            raise ManifestError(f"{path}: duplicate model key '{model.key}'")
        seen_keys.add(model.key)

        if not model.extract.exists():
            raise ManifestError(
                f"{path}: model '{model.key}' extract not found: {model.extract}"
            )
        if model.rooms and not model.rooms.exists():
            raise ManifestError(
                f"{path}: model '{model.key}' rooms file not found: {model.rooms}"
            )

        for spec in model.sets:
            if spec.id in seen_ids:
                raise ManifestError(f"{path}: duplicate set id '{spec.id}'")
            seen_ids.add(spec.id)
            if not spec.path.exists():
                raise ManifestError(
                    f"{path}: set '{spec.id}' sidecar not found: {spec.path}"
                )


def one_model(
    extract: Path,
    sets: list[tuple[str, Path]],
    geometry_mode: str = "view",
    key: str = "MEP",
) -> Manifest:
    """A manifest for the legacy `extract + -g SET=path` form.

    Keeps exactly one code path below argument parsing: the single-model
    invocation that every existing test and every documented command uses turns
    into a one-entry manifest here rather than into a second branch in `build`.
    Set ids stay verbatim so those tests keep asserting the names they always
    did.

    The `ALL` convention lives here and only here. In the legacy form a set is
    a floor because it is named after one, and the complete set is the one
    called `ALL` - which is why the old spanning count excluded that literal.
    Translating it into `band=None` at the boundary lets everything downstream
    ask `kind` instead of matching a magic string, and a manifest build never
    sees the convention at all.
    """
    return Manifest(
        path=extract,
        geometry_mode=geometry_mode,
        band_table=None,
        band_order=[name for name, _ in sets if name != COMPLETE_SET_NAME],
        models=[ModelSpec(
            key=key,
            label=key,
            kind="mep",
            role="registry",
            extract=extract,
            sets=[
                SetSpec(
                    id=name,
                    path=p,
                    band=None if name == COMPLETE_SET_NAME else name,
                    level=None if name == COMPLETE_SET_NAME else name,
                )
                for name, p in sets
            ],
        )],
    )
