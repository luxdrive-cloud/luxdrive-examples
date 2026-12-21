"""Which reference elements are glazed, decided from the model's own materials.

This replaces a heuristic. Until the bridge exported materials, the viewer
inferred glazing from the Japanese family name - matching ``ガラス`` while
refusing ``ガラリ`` (a louver, one character apart, 83 of them), and counting
``外倒`` and ``框`` panels as vision glass on my reading rather than the
model's. It worked on this model and was a guess everywhere else.

``Material.Transparency`` is the model saying it. Measured on 2_サンプル意匠,
the two rules agree on **all 260** drawn glazing elements, with zero
disagreement - which is the evidence that the heuristic was right AND the
reason it is no longer needed.

**Category gates, material answers.** Transparency alone is not enough: all
1,040 lighting fixtures carry exactly one material at transparency 80
(``# 照明器具``, Revit's default category material for a luminaire), so a bare
``transparency > 0`` turns every ceiling light into window glass. A luminaire
is not glazing in the sense the viewer means - "can you see the building
through it" - so the category decides whether the question is even asked.

Deliberately NOT using "all materials transparent" instead: 41 of the 260 are
frame-plus-glass assemblies carrying both an opaque and a transparent
material, and that rule drops every one of them.
"""

from __future__ import annotations

from typing import Any, Iterable

#: Categories whose elements can reasonably be glazed. A mullion is the frame
#: that HOLDS glass and is drawn as frame, so it is deliberately absent.
GLAZING_CATEGORIES: frozenset[str] = frozenset({
    "OST_Windows",
    "OST_CurtainWallPanels",
    "OST_Doors",
    # The same from an IFC model (bimtwin_importer from-ifc puts the IFC class in builtInCategory); curtain-wall
    # panels are IfcPlate there, and IfcMember is the mullion, deliberately absent as above.
    "IfcWindow",
    "IfcDoor",
    "IfcPlate",
})


def _transparency(material: dict[str, Any] | None) -> int:
    if not material:
        return 0
    value = material.get("transparency")
    return int(value) if isinstance(value, (int, float)) else 0


def find(
    assets: Iterable[dict[str, Any]],
    materials: Iterable[dict[str, Any]] | None,
) -> dict[str, Any] | None:
    """Glazed elementIds for one document, plus what the model said about them.

    Returns None when the extract carries no material table at all - an older
    export, or one taken with ``includeMaterials: false``. None means "not
    asked", which the viewer must not read as "no glazing here".
    """
    table = {m["id"]: m for m in (materials or []) if m.get("id") is not None}
    if not table:
        return None

    ids: list[int] = []
    transparencies: list[int] = []
    colours: dict[tuple[int, int, int], int] = {}

    for asset in assets:
        if asset.get("builtInCategory") not in GLAZING_CATEGORIES:
            continue
        element_id = asset.get("elementId")
        if element_id is None:
            continue

        best = 0
        colour = None
        for material_id in asset.get("materialIds") or []:
            material = table.get(material_id)
            value = _transparency(material)
            # The most transparent material wins: a frame-plus-glass panel
            # reads as glass, which is what it looks like.
            if value > best:
                best = value
                colour = (material or {}).get("color")

        if best <= 0:
            continue

        ids.append(int(element_id))
        transparencies.append(best)
        if colour:
            key = (int(colour.get("r", 0)), int(colour.get("g", 0)), int(colour.get("b", 0)))
            colours[key] = colours.get(key, 0) + 1

    if not ids:
        return {"elementIds": [], "count": 0, "source": "material", "note": NOTE_EMPTY}

    ids.sort()
    dominant = max(colours.items(), key=lambda kv: kv[1])[0] if colours else None
    return {
        "elementIds": ids,
        "count": len(ids),
        "source": "material",
        # The model's own numbers, carried for reference. The viewer does NOT
        # use `transparency` as its alpha: Revit says 18 for the main glass,
        # which drawn literally puts the facade back to looking solid. It is a
        # material property for a renderer, not a legibility choice for a
        # schematic 3D view.
        "transparency": {
            "min": min(transparencies),
            "max": max(transparencies),
        },
        "color": (
            {"r": dominant[0], "g": dominant[1], "b": dominant[2]}
            if dominant else None
        ),
        "categories": sorted(GLAZING_CATEGORIES),
        "note": NOTE,
    }


NOTE = (
    "카테고리가 묻고 재질이 답합니다. 투명도만 쓰면 조명기구 1,040개가 "
    "전부 유리가 됩니다 — 재질 하나짜리인데 그 재질이 투명도 80입니다."
)
NOTE_EMPTY = (
    "재질 표는 있으나 유리로 판정된 요소가 없습니다. 추출 범위에 창·커튼월이 "
    "없거나, 이 문서의 재질이 전부 불투명합니다."
)


DOOR_CATEGORIES: frozenset[str] = frozenset({"OST_Doors", "IfcDoor"})


def doors(assets: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """The document's doors, so the viewer can paint them as doors.

    A door is told by its category alone, whatever it is made of: the viewer draws a door in one door colour even
    when it has a glass panel, so that a corridor reads as walls with doors in them rather than walls with holes.
    """
    ids = sorted(int(a["elementId"]) for a in assets
                 if a.get("builtInCategory") in DOOR_CATEGORIES and a.get("elementId") is not None)
    return {"elementIds": ids, "count": len(ids)}
