"""Boxes to build test doors and walls from."""
import math

import numpy

FACES = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
LEAF = ((0.0, 0.10, 0.0), (0.9, 0.15, 2.1))
HANDLE_HIGH = ((0.70, 0.15, 1.04), (0.83, 0.20, 1.06))
HANDLE_LOW = ((0.07, 0.15, 1.04), (0.20, 0.20, 1.06))
HINGES_LOW = ((-0.01, 0.14, 0.95), (0.01, 0.16, 1.05))


def mesh(*boxes):
    verts, faces = [], []
    for low, high in boxes:
        start = len(verts)
        verts += [(x, y, z) for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])]
        faces += [tuple(start + i for i in face) for face in FACES]
    return numpy.array(verts), numpy.array(faces)


def placed(angle_deg=0.0, origin=(0.0, 0.0, 0.0)):
    c, s = math.cos(math.radians(angle_deg)), math.sin(math.radians(angle_deg))
    matrix = numpy.eye(4)
    matrix[:3, :3] = [[c, -s, 0], [s, c, 0], [0, 0, 1]]
    matrix[:3, 3] = origin
    return matrix
