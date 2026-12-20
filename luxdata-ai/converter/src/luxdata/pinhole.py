"""The geometry of the pictures: a pinhole camera, outlines and boxes. Only numpy, as it also runs inside Blender.

The camera looks along +Z, with X to the right and Y down. Pixel (0, 0) is the centre of the top left pixel, so a
point lands on column fx * x / z + cx.
"""
import math

import numpy

NEAR_M = 0.05


def intrinsics(width, height, fov_deg):
    """`fov_deg` is the horizontal angle between the outer edges of the image."""
    f = width / 2 / math.tan(math.radians(fov_deg) / 2)
    return {"width": width, "height": height, "fx": f, "fy": f, "cx": (width - 1) / 2, "cy": (height - 1) / 2}


def camera_to_map(x, y, z, yaw, pitch=0.0):
    """4 x 4. Yaw turns from the map's X towards its Y; a positive pitch looks up."""
    c, s, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
    forward, right = numpy.array([c * cp, s * cp, sp]), numpy.array([s, -c, 0.0])
    matrix = numpy.eye(4)
    matrix[:3, 0], matrix[:3, 1], matrix[:3, 2], matrix[:3, 3] = right, numpy.cross(forward, right), forward, (x, y, z)
    return matrix


def project(points, camera):
    """Camera-frame points in front of the camera to columns and rows."""
    return numpy.stack([camera["fx"] * points[:, 0] / points[:, 2] + camera["cx"],
                        camera["fy"] * points[:, 1] / points[:, 2] + camera["cy"]], axis=1)


def unproject(columns, rows, depth, camera):
    """Depth is the distance along Z, not along the ray."""
    return numpy.stack([(columns - camera["cx"]) / camera["fx"] * depth, (rows - camera["cy"]) / camera["fy"] * depth, depth], axis=1)


def spread(places, count):
    """As many places as asked for, shared out as equally as the rooms allow and evenly along each room's own."""
    rooms = {}
    for place in places:
        rooms.setdefault(place["room"], []).append(place)
    share, left = dict.fromkeys(rooms, 0), min(count, len(places))
    while left:
        for room in sorted(rooms):
            if left and share[room] < len(rooms[room]):
                share[room] += 1
                left -= 1
    return [rooms[room][int((i + 0.5) * len(rooms[room]) / n)] for room, n in share.items() for i in range(n)]


def outline(triangles, camera):
    """The pixels whose centre a set of camera-frame triangles (n, 3, 3) covers, whatever stands before them."""
    mask = numpy.zeros((camera["height"], camera["width"]), dtype=bool)
    deep = triangles[:, :, 2]
    before = triangles[(deep >= NEAR_M).all(axis=1)]
    # Most triangles of a railing cover no pixel centre; they are set aside together.
    flat = project(before.reshape(-1, 3), camera).reshape(-1, 3, 2)
    low = numpy.maximum(numpy.ceil(flat.min(axis=1) - 1e-6), 0)
    high = numpy.minimum(numpy.floor(flat.max(axis=1) + 1e-6), [camera["width"] - 1, camera["height"] - 1])
    for polygon in [*before[(low <= high).all(axis=1)], *_clipped(triangles[(deep < NEAR_M).any(axis=1) & (deep > NEAR_M).any(axis=1)])]:
        flat = project(polygon, camera)
        low = numpy.maximum(numpy.ceil(flat.min(axis=0) - 1e-6), 0).astype(int)
        high = numpy.minimum(numpy.floor(flat.max(axis=0) + 1e-6), [camera["width"] - 1, camera["height"] - 1]).astype(int)
        if (low > high).any():
            continue
        columns, rows = numpy.meshgrid(numpy.arange(low[0], high[0] + 1), numpy.arange(low[1], high[1] + 1))
        sides = [(b[0] - a[0]) * (rows - a[1]) - (b[1] - a[1]) * (columns - a[0]) for a, b in zip(flat, numpy.roll(flat, -1, axis=0))]
        slack = 1e-6 * (1 + abs(flat).max())
        covered = numpy.all([s >= -slack for s in sides], axis=0) | numpy.all([s <= slack for s in sides], axis=0)
        mask[low[1]:high[1] + 1, low[0]:high[0] + 1] |= covered
    return mask


def _clipped(triangles):
    """The part of each triangle beyond the near plane: three or four corners."""
    for triangle in triangles:
        corners = []
        for a, b in zip(triangle, numpy.roll(triangle, -1, axis=0)):
            if a[2] >= NEAR_M:
                corners.append(a)
            if (a[2] >= NEAR_M) != (b[2] >= NEAR_M):
                corners.append(a + (b - a) * (NEAR_M - a[2]) / (b[2] - a[2]))
        yield numpy.array(corners)


def box_of(mask):
    """Centre column, centre row, width and height of the pixels that are set."""
    rows, columns = numpy.flatnonzero(mask.any(axis=1)), numpy.flatnonzero(mask.any(axis=0))
    return [float(columns[0] + columns[-1]) / 2, float(rows[0] + rows[-1]) / 2,
            int(columns[-1] - columns[0] + 1), int(rows[-1] - rows[0] + 1)]


def upright_cuboid(points):
    """The smallest upright box: x, y, z of its centre, a quaternion (x, y, z, w) about Z, and its three sizes.

    The turn is between -45 and 45 degrees. It fits the box to the shape and is not the way the object faces.
    """
    flat = _hull(points[:, :2])
    best = None
    for a, b in zip(flat, numpy.roll(flat, -1, axis=0)):
        angle = (math.atan2(b[1] - a[1], b[0] - a[0]) + math.pi / 4) % (math.pi / 2) - math.pi / 4
        turn = numpy.array([[math.cos(angle), -math.sin(angle)], [math.sin(angle), math.cos(angle)]])
        turned = flat @ turn
        low, high = turned.min(axis=0), turned.max(axis=0)
        area = float(numpy.prod(high - low))
        if best is None or area < best[0] - 1e-9:
            best = (area, angle, turn @ ((low + high) / 2), high - low)
    _, angle, centre, size = best
    low, high = float(points[:, 2].min()), float(points[:, 2].max())
    return [float(centre[0]), float(centre[1]), (low + high) / 2, 0.0, 0.0, math.sin(angle / 2), math.cos(angle / 2),
            float(size[0]), float(size[1]), high - low]


def _hull(points):
    points = numpy.unique(numpy.round(points, 6), axis=0)
    if len(points) < 3:
        return points

    def half(ordered):
        chain = []
        for p in ordered:
            while len(chain) > 1 and (chain[-1][0] - chain[-2][0]) * (p[1] - chain[-2][1]) - (chain[-1][1] - chain[-2][1]) * (p[0] - chain[-2][0]) <= 0:
                chain.pop()
            chain.append(p)
        return chain[:-1]

    return numpy.array(half(points) + half(points[::-1]))
