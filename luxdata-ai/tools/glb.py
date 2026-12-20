"""GLB container read/write, plus Revit identity resolution over its nodes.

Shared by `glb_element_ids.py` (read) and `glb_stamp.py` (write) so there is
exactly one implementation of the chunk layout. A GLB is a 12-byte header
followed by length-prefixed chunks, and every chunk is padded to a 4-byte
boundary - JSON with spaces, BIN with zeros. Getting that padding wrong
produces a file that most viewers load anyway and three.js rejects, so it is
worth having in one place.

Standard library only.
"""

from __future__ import annotations

import json
import os
import re
import struct
from dataclasses import dataclass
from pathlib import Path

GLB_MAGIC = 0x46546C67
CHUNK_JSON = 0x4E4F534A
CHUNK_BIN = 0x004E4942

#: Revit writes the ElementId bracketed into the FBX and it survives the
#: Blender glTF export intact (`011_エルボ Common [17293320]`). three.js rewrites
#: it on load - GLTFLoader strips `[`, `]`, `.`, `/` and turns spaces into
#: underscores - so a name read back out of three.js reads `..._17293320`. Both
#: spellings are accepted. The 5-digit floor keeps family names that merely end
#: in a number (`..._9` for 9.0 kW) from being mistaken for ids.
ID_PATTERNS = (re.compile(r"\[(\d+)\]"), re.compile(r"[_\s](\d{5,})$"))


def element_id_from_name(name: str) -> int | None:
    for pattern in ID_PATTERNS:
        match = pattern.search(name)
        if match:
            return int(match.group(1))
    return None


@dataclass
class Glb:
    """A parsed GLB: its glTF JSON, and every chunk's raw bytes in file order."""

    gltf: dict
    chunks: list[tuple[int, bytes]]

    @property
    def nodes(self) -> list[dict]:
        return self.gltf.get("nodes", [])


def read(path: Path) -> Glb:
    with path.open("rb") as fh:
        head = fh.read(12)
        if len(head) < 12:
            raise SystemExit(f"{path} is too short to be a GLB")
        magic, _version, length = struct.unpack("<III", head)
        if magic != GLB_MAGIC:
            raise SystemExit(f"{path} is not a GLB (bad magic)")

        chunks: list[tuple[int, bytes]] = []
        gltf: dict | None = None
        while fh.tell() < length:
            header = fh.read(8)
            if len(header) < 8:
                break
            chunk_length, chunk_type = struct.unpack("<II", header)
            data = fh.read(chunk_length)
            # Chunks are padded to 4 bytes; the padding is not part of the data.
            padding = (4 - (chunk_length % 4)) % 4
            fh.read(padding)
            chunks.append((chunk_type, data))
            if chunk_type == CHUNK_JSON and gltf is None:
                gltf = json.loads(data.decode("utf-8"))

    if gltf is None:
        raise SystemExit(f"{path} has no JSON chunk")
    return Glb(gltf=gltf, chunks=chunks)


def write(path: Path, container: Glb) -> int:
    """Re-emit the GLB with the (possibly edited) glTF JSON.

    Written to a temporary file and moved into place, so an interrupted run
    cannot leave a half-written GLB where a valid one used to be - these files
    are the output of a 20-minute Revit export.

    Returns the byte size written.
    """
    body = bytearray()
    for chunk_type, data in container.chunks:
        if chunk_type == CHUNK_JSON:
            data = json.dumps(
                container.gltf, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
            pad_byte = b"\x20"
        else:
            pad_byte = b"\x00"

        padding = pad_byte * ((4 - (len(data) % 4)) % 4)
        body += struct.pack("<II", len(data) + len(padding), chunk_type)
        body += data + padding

    total = 12 + len(body)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("wb") as fh:
        fh.write(struct.pack("<III", GLB_MAGIC, 2, total))
        fh.write(body)
    os.replace(temporary, path)
    return total


def parents(nodes: list[dict]) -> dict[int, int]:
    """child index -> parent index. glTF stores only the forward direction."""
    result: dict[int, int] = {}
    for index, node in enumerate(nodes):
        for child in node.get("children", []):
            result[child] = index
    return result


def element_ids(nodes: list[dict]) -> list[int | None]:
    """The Revit ElementId behind each node, or None.

    Reads `extras.elementId` first: once `glb_stamp.py` has run it is
    authoritative, and it is immune to the name rewriting three.js and Blender
    both do. Falls back to the node name, then to the nearest ancestor that
    resolves - Blender nests the mesh under a named empty often enough that
    ignoring the parent chain silently loses elements.
    """
    parent_of = parents(nodes)
    direct: list[int | None] = []
    for node in nodes:
        found = node.get("extras", {}).get("elementId")
        if not isinstance(found, int):
            found = element_id_from_name(node.get("name", "") or "")
        direct.append(found)

    resolved: list[int | None] = []
    for index in range(len(nodes)):
        found = direct[index]
        seen = set()
        cursor = index
        while found is None and cursor in parent_of and cursor not in seen:
            seen.add(cursor)
            cursor = parent_of[cursor]
            found = direct[cursor]
        resolved.append(found)
    return resolved


def triangle_count(gltf: dict) -> int:
    """Triangles the scene will actually draw.

    Counted per NODE, not per mesh. glTF lets many nodes share one mesh, and
    this export does: the 1F set has 1,197 nodes over 650 meshes. Summing
    meshes under-reports the draw cost by that ratio - measured 237k against
    Blender's 409k for the same file - and a budget that reads low is worse
    than no budget.
    """
    accessors = gltf.get("accessors", [])

    per_mesh: list[int] = []
    for mesh in gltf.get("meshes", []):
        total = 0
        for primitive in mesh.get("primitives", []):
            # glTF mode 4 is TRIANGLES, and is the default when omitted.
            if primitive.get("mode", 4) != 4:
                continue
            indices = primitive.get("indices")
            if indices is not None and indices < len(accessors):
                total += accessors[indices].get("count", 0) // 3
            else:
                position = primitive.get("attributes", {}).get("POSITION")
                if position is not None and position < len(accessors):
                    total += accessors[position].get("count", 0) // 3
        per_mesh.append(total)

    drawn = 0
    for node in gltf.get("nodes", []):
        mesh_index = node.get("mesh")
        if mesh_index is not None and mesh_index < len(per_mesh):
            drawn += per_mesh[mesh_index]
    return drawn


# ---- the bimtwin stamp -----------------------------------------------------

#: Bumped when the shape of `asset.extras.bimtwin` changes incompatibly.
STAMP_VERSION = 1


def stamp_of(gltf: dict) -> dict | None:
    """The BimTwin stamp a GLB carries, if `glb_stamp.py` has run on it."""
    stamp = (gltf.get("asset", {}).get("extras") or {}).get("bimtwin")
    return stamp if isinstance(stamp, dict) else None


def load_export(path: Path) -> dict:
    """A bridge export payload, with or without its JSON-RPC envelope."""
    with path.open(encoding="utf-8") as fh:
        payload = json.load(fh)
    if payload.get("error"):
        raise SystemExit(f"bridge reported an error: {payload['error']}")
    return payload.get("result", payload)
