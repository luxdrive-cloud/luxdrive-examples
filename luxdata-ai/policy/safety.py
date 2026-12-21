"""Keep a policy's driving off the walls: a filter between what it wants and what the robot is told.

It uses the robot's own scan and its limits, nothing of the building. Every step it asks: if the robot did what the
policy wants for one step and then braked, would it stay clear of everything the scan shows? If so the policy's command
goes through unchanged. If not, the filter tries a grid of speeds and turns for ROLL_STEPS and takes the safe one that
gets nearest to a point of the planned way AIM_M ahead. With none safe it brakes and turns towards that point; the
robot is round, so turning on the spot touches nothing.

It assumes that what the scan shows stands still.
"""
import math

import numpy

MARGIN_M = 0.03    # assumed: kept beyond the robot's radius; the planner's ways keep 0.07
AIM_M = 0.5        # assumed: the point of the way the filter heads for when it steps in
ROLL_STEPS = 10    # assumed: how long a command of its own is looked at, before braking
SPEEDS = numpy.array([-0.25, 0.0, 0.15, 0.3, 0.5, 0.75, 1.0])   # shares of the top speed
TURNS = numpy.linspace(-1.0, 1.0, 13)                            # shares of the top turn rate


def points_of(scan, reach_m: float) -> numpy.ndarray:
    """What the scan hit within reach, in the robot's frame (x ahead, y to the left)."""
    scan = numpy.asarray(scan, dtype=float)
    bearings = numpy.arange(len(scan)) * 2 * math.pi / len(scan)
    near = scan < reach_m
    return numpy.stack([scan[near] * numpy.cos(bearings[near]), scan[near] * numpy.sin(bearings[near])], axis=1)


def roll(v, w, wanted_v, wanted_w, steps, robot, dt):
    """Where the robot goes for each wanted pair, held for `steps` and then braked: positions and the pose after `steps`."""
    wanted_v, wanted_w = numpy.asarray(wanted_v, dtype=float), numpy.asarray(wanted_w, dtype=float)
    v, w = numpy.full(wanted_v.shape, float(v)), numpy.full(wanted_v.shape, float(w))
    x, y, yaw = numpy.zeros_like(v), numpy.zeros_like(v), numpy.zeros_like(v)
    dv, dw = robot["accel_m_s2"] * dt, robot["turn_accel_rad_s2"] * dt
    braking = math.ceil(robot["speed_m_s"] / dv)
    track, held = [], None
    for k in range(steps + braking):
        go_v, go_w = (wanted_v, wanted_w) if k < steps else (0.0, 0.0)
        v = v + numpy.clip(go_v - v, -dv, dv)
        w = w + numpy.clip(go_w - w, -dw, dw)
        half = yaw + w * dt / 2
        x, y, yaw = x + v * numpy.cos(half) * dt, y + v * numpy.sin(half) * dt, yaw + w * dt
        track.append((x, y))
        if k == steps - 1:
            held = x, y, yaw
    return numpy.array(track).transpose(2, 0, 1), held


def clearance(track, points) -> numpy.ndarray:
    """The nearest each track comes to any point."""
    if not len(points):
        return numpy.full(len(track), math.inf)
    return numpy.sqrt(((track[:, :, None, :] - points) ** 2).sum(-1)).min(axis=(1, 2))


def aim(way, x, y, yaw) -> numpy.ndarray:
    """The point of a features.Way AIM_M beyond where the robot is on it, in the robot's frame."""
    target = min(way.along[way.at] + AIM_M, way.along[-1])
    px, py = numpy.interp(target, way.along, way.points[:, 0]), numpy.interp(target, way.along, way.points[:, 1])
    dx, dy = px - x, py - y
    return numpy.array([math.cos(yaw) * dx + math.sin(yaw) * dy, -math.sin(yaw) * dx + math.cos(yaw) * dy])


def filtered(v, w, wanted_v, wanted_w, scan, target, robot, dt) -> tuple[float, float, bool]:
    """The command to give, and whether the filter stepped in."""
    top_v, top_w = robot["speed_m_s"], robot["turn_rad_s"]
    wanted_v, wanted_w = max(-top_v, min(top_v, wanted_v)), max(-top_w, min(top_w, wanted_w))
    points = points_of(scan, robot["radius_m"] + MARGIN_M + 2.0)
    # Already closer than the margin: it may leave, not go nearer.
    now = float(clearance(numpy.zeros((1, 1, 2)), points)[0])
    keep = min(robot["radius_m"] + MARGIN_M, now - 1e-3)
    if clearance(roll(v, w, [wanted_v], [wanted_w], 1, robot, dt)[0], points)[0] >= keep:
        return wanted_v, wanted_w, False
    try_v, try_w = (g.ravel() for g in numpy.meshgrid(SPEEDS * top_v, TURNS * top_w, indexing="ij"))
    track, (x, y, yaw) = roll(v, w, try_v, try_w, ROLL_STEPS, robot, dt)
    safe = clearance(track, points) >= keep
    ahead = numpy.arctan2(target[1], target[0])
    if not safe.any():
        return 0.0, max(-top_w, min(top_w, 2.5 * ahead)), True
    left = numpy.hypot(target[0] - x, target[1] - y)
    off = numpy.arctan2(target[1] - y, target[0] - x) - yaw
    off = numpy.abs((off + math.pi) % (2 * math.pi) - math.pi) * numpy.minimum(left / 0.2, 1.0)
    cost = left + 0.3 * off + 0.05 * (numpy.abs(try_v - wanted_v) / top_v + numpy.abs(try_w - wanted_w) / top_w)
    best = int(numpy.where(safe, cost, math.inf).argmin())
    return float(try_v[best]), float(try_w[best]), True
