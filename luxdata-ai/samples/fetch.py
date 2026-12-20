"""Download the sample models. They are not kept in this repository.

    python fetch.py                # every file of every sample
    python fetch.py digital_hub    # one sample

Each file is checked against the SHA-256 recorded below, so a sample that changed upstream
is reported instead of silently used. Standard library only.
"""
from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

# Pinned to one revision of the IFC-Bench dataset, so the checksums keep matching.
IFC_BENCH = "https://huggingface.co/datasets/ifc-bench/ifc-bench/resolve/2cf7ed638dda9e2e5ab8ffbf235d66c938ad6bc1/projects"

SAMPLES = {
    "digital_hub": {
        "base": f"{IFC_BENCH}/digital_hub",
        "files": {
            "arc.ifc": "19d7d02d53c2b88e86890ee236297b12bbb0f7748030cd32ff6a22762e9966bb",
            "heating.ifc": "a5603e8f6aa4cbf63aece92f92f503e9a578702d8fe96a6d4661490f1843710d",
            "plumbing.ifc": "0b1d6b0abd8d4cc3f5f798c7581bed2b39b40110ba6348d5470bbef646cfed79",
            "ventilation.ifc": "c0a1807875957c4154d45d14a3b5ed480dd3178a5bdc3262302a7eccf76d5cb1",
        },
    },
    "fantasy_office_building_1": {
        "base": f"{IFC_BENCH}/fantasy_office_building_1",
        "files": {
            "arc.ifc": "2b0fcd8f8abc9000043ea575b22a9153f75219edc3437c157348cbfcc4358569",
        },
    },
}


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(name: str) -> bool:
    sample = SAMPLES[name]
    folder = Path(__file__).resolve().parent / name
    folder.mkdir(exist_ok=True)
    ok = True
    for file_name, expected in sample["files"].items():
        target = folder / file_name
        if not (target.is_file() and sha256_of(target) == expected):
            print(f"{name}/{file_name}: downloading ...")
            partial = target.with_suffix(target.suffix + ".part")
            with urllib.request.urlopen(f"{sample['base']}/{file_name}", timeout=120) as response, partial.open("wb") as out:
                while chunk := response.read(1 << 20):
                    out.write(chunk)
            partial.replace(target)
        actual = sha256_of(target)
        if actual == expected:
            print(f"{name}/{file_name}: ok")
        else:
            ok = False
            print(f"{name}/{file_name}: CHECKSUM MISMATCH, expected {expected}, got {actual}", file=sys.stderr)
    return ok


def main(argv: list[str]) -> int:
    names = argv or list(SAMPLES)
    unknown = [name for name in names if name not in SAMPLES]
    if unknown:
        print(f"unknown sample: {', '.join(unknown)}; there is: {', '.join(SAMPLES)}", file=sys.stderr)
        return 2
    return 0 if all([fetch(name) for name in names]) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
