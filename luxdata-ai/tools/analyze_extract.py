"""Summarise a bimtwin_export_model payload.

Answers the questions Phase 2 of the PRD needs before FAB utility mapping can
be fixed: which MEP systems exist, what equipment is in them, where the
isolation devices are, and whether the connectivity graph is one network or
many disconnected islands.

Standard library only. Usage:
    python analyze_extract.py <path to export json> [--top N]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path


def load(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        payload = json.load(fh)
    if "error" in payload and payload["error"]:
        sys.exit(f"export reported an error: {payload['error']}")
    return payload.get("result", payload)


def components(assets: list[dict], edges: list[dict]) -> list[list[int]]:
    """Connected components over element ids, via union-find."""
    parent: dict[int, int] = {}

    def find(x: int) -> int:
        parent.setdefault(x, x)
        root = x
        while parent[root] != root:
            root = parent[root]
        while parent[x] != root:  # path compression
            parent[x], x = root, parent[x]
        return root

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for asset in assets:
        find(asset["elementId"])
    for edge in edges:
        union(edge["fromElementId"], edge["toElementId"])

    groups: dict[int, list[int]] = defaultdict(list)
    for node in parent:
        groups[find(node)].append(node)
    return sorted(groups.values(), key=len, reverse=True)


def section(title: str) -> None:
    print()
    print("=" * 78)
    print(title)
    print("=" * 78)


def table(rows: list[tuple[str, object]], top: int | None = None) -> None:
    shown = rows[:top] if top else rows
    width = max((len(str(r[0])) for r in shown), default=10)
    width = min(width, 62)
    for name, value in shown:
        label = str(name)
        if len(label) > width:
            label = label[: width - 1] + "…"
        print(f"  {label.ljust(width)}  {value}")
    if top and len(rows) > top:
        print(f"  ... and {len(rows) - top} more")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("path", type=Path)
    ap.add_argument("--top", type=int, default=25)
    args = ap.parse_args()

    result = load(args.path)
    assets: list[dict] = result.get("assets", [])
    edges: list[dict] = result.get("edges", [])
    systems: list[dict] = result.get("systems", [])

    section("TOTALS")
    print(f"  assets  {len(assets)}")
    print(f"  edges   {len(edges)}")
    print(f"  systems {len(systems)}")
    print(f"  units   {result.get('units')}")

    # ---- systems, grouped by classification -------------------------------
    section("MEP SYSTEMS BY CLASSIFICATION")
    by_class: dict[str, list[dict]] = defaultdict(list)
    for s in systems:
        by_class[s.get("classification") or "(none)"].append(s)
    rows = sorted(
        ((k, f"{len(v)} systems, {sum(x.get('memberCount') or 0 for x in v)} members")
         for k, v in by_class.items()),
        key=lambda r: -len(by_class[r[0]]),
    )
    table(rows)

    section("LARGEST SYSTEMS (candidates for FAB utility mapping)")
    biggest = sorted(systems, key=lambda s: -(s.get("memberCount") or 0))
    table(
        [(f"[{s.get('classification') or '-'}] {s.get('name')}", s.get("memberCount"))
         for s in biggest],
        top=args.top,
    )

    # ---- assets ------------------------------------------------------------
    section("ASSETS BY CATEGORY")
    table(Counter(a.get("category") or "(none)" for a in assets).most_common())

    section("ASSETS BY LEVEL")
    table(Counter(a.get("level") or "(no level)" for a in assets).most_common())

    section("EQUIPMENT INVENTORY (non-curve assets, family :: type)")
    equipment = [a for a in assets if not a.get("isCurve")]
    equip_by_cat: dict[str, Counter] = defaultdict(Counter)
    for a in equipment:
        key = f"{a.get('family') or '(system)'} :: {a.get('type') or '-'}"
        equip_by_cat[a.get("category") or "(none)"][key] += 1

    interesting = [
        "기계 장비", "Mechanical Equipment",
        "배관 밸브류", "Pipe Accessories",
        "덕트 액세서리", "Duct Accessories",
        "전기 장비", "Electrical Equipment",
        "위생기구", "Plumbing Fixtures",
        "공기 터미널", "Air Terminals",
        "특수 시설물", "Specialty Equipment",
    ]
    for cat in interesting:
        if cat in equip_by_cat:
            print(f"\n  --- {cat} ({sum(equip_by_cat[cat].values())}) ---")
            table(equip_by_cat[cat].most_common(), top=args.top)

    # ---- isolation devices -------------------------------------------------
    section("ISOLATION DEVICE CANDIDATES (valves / dampers)")
    valve_words = ("valve", "バルブ", "밸브", "damper", "ダンパ", "댐퍼", "弁", "cock", "gate")
    valves = [
        a for a in assets
        if any(w in (str(a.get("family", "")) + str(a.get("type", "")) + str(a.get("name", ""))).lower()
               for w in valve_words)
    ]
    print(f"  matched {len(valves)} assets by name heuristic")
    table(Counter(f"{v.get('category')} | {v.get('family')} :: {v.get('type')}"
                  for v in valves).most_common(), top=args.top)

    # ---- graph -------------------------------------------------------------
    section("CONNECTIVITY GRAPH")
    comps = components(assets, edges)
    print(f"  connected components : {len(comps)}")
    print(f"  largest component    : {len(comps[0]) if comps else 0} nodes")
    sizes = Counter(len(c) for c in comps)
    print("  component size histogram (size: count):")
    table(sorted(sizes.items(), key=lambda kv: -kv[0])[:15])
    singletons = sum(1 for c in comps if len(c) == 1)
    print(f"  isolated single nodes: {singletons}")

    degree = Counter()
    for e in edges:
        degree[e["fromElementId"]] += 1
        degree[e["toElementId"]] += 1
    if degree:
        print(f"\n  max degree: {max(degree.values())}")
        by_id = {a["elementId"]: a for a in assets}
        print("  highest-degree nodes (likely headers/manifolds):")
        table(
            [(f"{by_id.get(nid, {}).get('category', '?')} | "
              f"{by_id.get(nid, {}).get('family') or by_id.get(nid, {}).get('name') or nid}", d)
             for nid, d in degree.most_common(12)]
        )

    section("EDGES BY DOMAIN")
    table(Counter(e.get("domain") or "(none)" for e in edges).most_common())

    section("EDGES BY SYSTEM (top)")
    table(Counter(e.get("systemName") or "(none)" for e in edges).most_common(), top=args.top)

    quality = result.get("quality", {})
    section("TOPOLOGY QUALITY")
    for key in (
        "assetsExported", "elementsWithConnectors", "elementsConnectedToSomething",
        "isolatedElementCount", "openConnectorCount", "assetsWithoutSystemName",
    ):
        print(f"  {key:32} {quality.get(key)}")


if __name__ == "__main__":
    main()
