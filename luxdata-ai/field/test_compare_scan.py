"""A made-up room whose answers are known. Run inside Blender:

    blender --background --factory-startup --python-exit-code 1 --python test_compare_scan.py
"""
import sys
from pathlib import Path

import numpy

sys.path.insert(0, str(Path(__file__).parent))
from compare_scan import compare  # noqa: E402

random = numpy.random.default_rng(1)


def box(low, high):
    v = numpy.array([[x, y, z] for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])], dtype=float)
    return v[numpy.array([(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)])]


def plane(count, low, high, axis, at):
    points = random.uniform(low, high, (count, 3))
    points[:, axis] = at
    return points


# A room of 6 x 4 m. In the scan its west wall stands 3 cm further in, and there is a crate of 1 x 0.5 x 0.8 m.
room = numpy.concatenate([box((-.1, -.1, -.2), (6.1, 4.1, 0)), box((-.2, -.1, 0), (0, 4.1, 2.5)), box((6, -.1, 0), (6.2, 4.1, 2.5)),
                          box((-.1, -.2, 0), (6.1, 0, 2.5)), box((-.1, 4, 0), (6.1, 4.2, 2.5))])
floor = plane(200_000, (0, 0, 0), (6, 4, 0), 2, 0)
walls = [plane(150_000, (.03, 0, 0), (6, 4, 2.5), axis, at) for axis, at in ((0, .03), (0, 6), (1, 0), (1, 4))]
crate = [plane(40_000, (2, 1, 0), (3, 1.5, .8), axis, at) for axis, at in ((0, 2), (0, 3), (1, 1), (1, 1.5), (2, .8))]
points = numpy.concatenate([floor, *walls, *crate])
points += random.normal(0, 0.002, points.shape)
label = numpy.repeat([2, 3, 14], [len(floor), sum(map(len, walls)), sum(map(len, crate))])

turn = numpy.radians(3)
matrix = numpy.array([[numpy.cos(turn), -numpy.sin(turn), 0, 5], [numpy.sin(turn), numpy.cos(turn), 0, -2], [0, 0, 1, .4], [0, 0, 0, 1]])
moved = (points - matrix[:3, 3]) @ matrix[:3, :3]
for cloud, given in ((points, None), (moved, matrix.tolist())):
    found = compare(room, cloud, label, {"names": {"2": "floor", "3": "wall", "14": "box"}, "floor": 2, "building": ["floor", "wall"], "matrix": given})
    wall, low, high = found["surfaces"]["wall"], *found["lidar"]
    assert found["surfaces"]["floor"]["within_1_cm"] == 1 and abs(wall["within_1_cm"] - 0.75) < 0.02 and abs(wall["p90_mm"] - 30) < 2, wall
    assert found["surfaces"]["box"]["median_mm"] > 300
    assert 0.5 <= found["occupied"]["not_in_model_m2"] <= 0.75 and found["occupied"]["not_in_scan_m2"] < 0.1, found["occupied"]
    # The low lidar meets the crate, the high one looks over it.
    assert low["scan_nearer_by_20_cm"] > 0.05 and high["scan_nearer_by_20_cm"] < 0.01 and high["median_size_mm"] < 10, found["lidar"]
    assert low["met_first"]["things"]["share"] > 0.05 and high["met_first"]["building"]["share"] == 1, found["lidar"]
    assert low["met_first"]["building"]["within_5_cm"] > 0.95, found["lidar"]  # what is behind the crate is the wall, as modelled
print("PASSED")
