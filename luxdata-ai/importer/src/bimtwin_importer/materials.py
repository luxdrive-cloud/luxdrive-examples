"""The material palette for reference geometry.

Context models are drawn in one flat colour per discipline. That answers
"which document is this from" and nothing else: a concrete wall, a plaster
ceiling and a steel stair are the same grey. The bridge now exports
``Material.Color``, so they can be drawn as what they are made of.

Shipped as a palette plus membership lists rather than a colour per element:
8,407 context elements share **152** materials, so grouping is both smaller on
the wire and the shape the viewer wants - one three.js material per colour,
not one per element.

**Which material represents an element.** ``GetMaterialIds`` returns every
material the element's geometry uses - for a wall that is each layer of the
compound structure, and for a luminaire the housing and the lens. There is no
way to tell from here which mesh is which, because the GLB carries no material
indices (Revit's FBX export writes none). So one is chosen: the first that
carries a colour. ``multiMaterial`` reports how often that choice was a guess,
rather than leaving the reader to assume it never was.
"""

from __future__ import annotations

from typing import Any, Iterable

#: Materials whose colour says nothing. Revit's default category materials are
#: prefixed `#` and are mostly flat white or mid grey - painting a wall with
#: one is no more informative than the discipline colour it replaces.
_DEFAULT_PREFIX = "#"


def _colour(material: dict[str, Any] | None) -> dict[str, int] | None:
    colour = (material or {}).get("color")
    if not isinstance(colour, dict):
        return None
    try:
        return {"r": int(colour["r"]), "g": int(colour["g"]), "b": int(colour["b"])}
    except (KeyError, TypeError, ValueError):
        return None


def build(
    assets: Iterable[dict[str, Any]],
    materials: Iterable[dict[str, Any]] | None,
) -> dict[str, Any] | None:
    """Palette + which elements wear each material, for one document.

    Returns None when the extract carried no material table - "not asked",
    which the viewer must not read as "this document has no materials".
    """
    table = {m["id"]: m for m in (materials or []) if m.get("id") is not None}
    if not table:
        return None

    by_material: dict[int, list[int]] = {}
    used: set[int] = set()
    multi = 0
    without = 0

    for asset in assets:
        element_id = asset.get("elementId")
        if element_id is None:
            continue
        ids = [i for i in (asset.get("materialIds") or []) if i in table]
        if not ids:
            without += 1
            continue
        if len(ids) > 1:
            multi += 1

        chosen = next((i for i in ids if _colour(table[i])), None)
        if chosen is None:
            without += 1
            continue

        by_material.setdefault(chosen, []).append(int(element_id))
        used.add(chosen)

    palette: dict[str, Any] = {}
    for material_id in sorted(used):
        material = table[material_id]
        name = material.get("name") or ""
        palette[str(material_id)] = {
            "name": name or None,
            "class": material.get("class"),
            "color": _colour(material),
            "transparency": material.get("transparency") or 0,
            # Revit's own default category materials, flagged rather than
            # dropped: the viewer can prefer the discipline colour for these
            # and the reader can see how much of the building is defaulted.
            "isDefault": name.startswith(_DEFAULT_PREFIX),
        }

    return {
        "count": len(palette),
        "palette": palette,
        "byMaterial": {str(k): sorted(v) for k, v in sorted(by_material.items())},
        "elementsColoured": sum(len(v) for v in by_material.values()),
        "elementsWithoutColour": without,
        "multiMaterial": multi,
        "defaults": sum(1 for v in palette.values() if v["isDefault"]),
        "note": NOTE,
    }


NOTE = (
    "요소 하나가 재질 여러 개를 가질 수 있고(벽은 층마다, 조명은 본체와 렌즈), "
    "GLB에 재질 인덱스가 없어 어느 메시가 어느 재질인지 알 수 없습니다. "
    "그래서 색을 가진 첫 재질을 대표로 씁니다 — multiMaterial 이 그 선택이 "
    "추측이었던 횟수입니다."
)
