"""Thin a laser scan given as text (X Y Z R G B intensity class, tab separated) to one point in each small cube.

    python thin_scan.py scan.zip scan.npz [cube in metres, default 0.01]

Reads the zip as a stream, so the hundreds of millions of points are never on the disk or in memory at once. A cube keeps
its first point as measured (no averaging, which would hide noise) and the number of points it stood for.
"""
import sys
import zipfile

import numpy
import pyarrow
import pyarrow.csv as csv

source, target, cube = sys.argv[1], sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else 0.01
pyarrow.set_cpu_count(4)  # leave the computer usable
names = ["x", "y", "z", "r", "g", "b", "intensity", "label"]
kept_key, kept, total = numpy.zeros(0, dtype=numpy.int64), None, 0


def thin(key, rows, count):
    key, first, group = numpy.unique(key, return_index=True, return_inverse=True)
    return key, rows[first], numpy.bincount(group, weights=count).astype(numpy.int64)


with zipfile.ZipFile(source) as archive, archive.open(archive.namelist()[0]) as stream:
    stream.readline()
    stated = int(stream.readline())
    reader = csv.open_csv(stream, csv.ReadOptions(column_names=names, block_size=64 << 20), csv.ParseOptions(delimiter="\t"),
                          csv.ConvertOptions(column_types={n: pyarrow.float32() for n in names}, include_columns=["x", "y", "z", "label"]))
    parts, waiting = [], 0

    def settle():
        global kept_key, kept, parts, waiting
        keys, rows, counts = (numpy.concatenate([p[i] for p in parts]) for i in range(3))
        if kept is not None:
            keys, rows, counts = numpy.concatenate([kept_key, keys]), numpy.concatenate([kept[0], rows]), numpy.concatenate([kept[1], counts])
        kept_key, rows, counts = thin(keys, rows, counts)
        kept, parts, waiting = (rows, counts), [], 0

    for batch in reader:
        rows = numpy.column_stack([c.to_numpy(zero_copy_only=False) for c in batch.columns])
        total += len(rows)
        cell = numpy.floor(rows[:, :3] / cube).astype(numpy.int64) + (1 << 20)
        key = cell[:, 0] << 42 | cell[:, 1] << 21 | cell[:, 2]
        parts.append(thin(key, rows, numpy.ones(len(rows))))
        waiting += len(parts[-1][0])
        if waiting > 20_000_000:
            settle()
    settle()
if total != stated:
    raise SystemExit(f"read {total} points, the file states {stated}")
numpy.savez(target, points=kept[0][:, :3], label=numpy.rint(kept[0][:, 3]).astype(numpy.uint8), count=kept[1], cube_m=cube, points_read=total)
print(f"{total:,} points read, {len(kept[0]):,} kept; from {kept[0][:, :3].min(axis=0)} to {kept[0][:, :3].max(axis=0)}")
