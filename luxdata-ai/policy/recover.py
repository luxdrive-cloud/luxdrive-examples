"""Get a robot that stands still going again, and take it round a leaf it has pulled open.

safety.py keeps the robot off the walls, but where the policy keeps asking for what the filter refuses, it stands there
until the time is up. After STUCK_S on one spot, Recovery takes over: it plans a way from where the robot is, first
back to the nearest place with the planner's clearance, follows it for AGAIN_M (twice that the second time, and so on)
and hands back to the policy. It uses the planner and the map the planned way came from, not only the scan.

round_a_leaf() plans the way from a pulled leaf round its free edge and through the doorway, with the leaf as it
stands and the furniture as obstacles.
"""
import copy
import math

import numpy

try:
    from luxdata import episodes as E
except ImportError:
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "converter" / "src"))
    from luxdata import episodes as E

STUCK_S = 5.0     # assumed: this long ...
STUCK_M = 0.1     # assumed: ... within this distance is stuck
AGAIN_M = 1.0     # assumed: how far the planner's way is followed before the policy drives again
POINT_M = 0.15    # assumed: a point of the way is reached this near; nearer than the planner's 0.4, so corners are not cut
TIGHT_M = 0.04    # assumed: the clearance planned with round a leaf when the planner's 0.07 leaves no way
AROUND_M = 3.0    # assumed: the part of the map looked at round a door


def nearest_free(world, point, reach=0.5):
    """The middle of the free cell nearest to a point, within reach; None if there is none."""
    i, j = world.cell(*point)
    k = math.ceil(reach / E.CELL_M)
    i0, j0 = max(i - k, 0), max(j - k, 0)
    cells = numpy.argwhere(world.free[i0:i + k + 1, j0:j + k + 1]) + (i0, j0)
    if not len(cells):
        return None
    centres = world.low + (cells + 0.5) * E.CELL_M
    gaps = numpy.hypot(*(centres - point).T)
    return centres[gaps.argmin()] if gaps.min() <= reach else None


def way_from(world, here, goal):
    """A way to the goal whose first point is the nearest place with room, so that the robot backs out first."""
    start = nearest_free(world, here)
    end = numpy.asarray(goal, dtype=float)
    if not world.free[world.cell(*end)]:
        end = nearest_free(world, end)
    if start is None or end is None:
        return None
    way = E.plan(world, start, end)
    return None if way is None else numpy.vstack([way[:-1], [goal]])


def steer(way, at, here, yaw, robot):
    """Point by point along a way, turning on the spot when the next one lies to the side."""
    while at < len(way) - 1 and math.dist(here, way[at]) < POINT_M:
        at += 1
    off = (math.atan2(way[at][1] - here[1], way[at][0] - here[0]) - yaw + math.pi) % (2 * math.pi) - math.pi
    left = math.dist(here, way[-1])
    v = 0.0 if abs(off) > 0.5 else min(robot["speed_m_s"] / 2, math.sqrt(1.6 * robot["accel_m_s2"] * left)) * math.cos(off)
    return at, v, max(-robot["turn_rad_s"], min(robot["turn_rad_s"], 2.5 * off))


def in_front(point, here, yaw):
    """A point in the robot's frame, x ahead and y to the left, as safety.filtered takes it."""
    dx, dy = point[0] - here[0], point[1] - here[1]
    return numpy.array([math.cos(yaw) * dx + math.sin(yaw) * dy, -math.sin(yaw) * dx + math.cos(yaw) * dy])


class Still:
    """Has the robot been on one spot for STUCK_S?"""

    def __init__(self):
        self.trail = []

    def __call__(self, here) -> bool:
        self.trail = [*self.trail[-round(STUCK_S / E.DT_S):], numpy.array(here)]
        return len(self.trail) > STUCK_S / E.DT_S and max(math.dist(p, here) for p in self.trail) < STUCK_M


class Recovery:
    def __init__(self, world, goal):
        self.world, self.goal = world, goal
        self.still, self.way, self.tries, self.steps = Still(), None, 0, 0

    def wants(self, here, yaw, robot):
        """(v, w, the point it heads for) while it drives, else None."""
        stuck = self.still(here)
        if self.way is None:
            if not stuck:
                return None
            self.still, stuck = Still(), False
            self.tries += 1
            self.way, self.at, self.left = way_from(self.world, here, self.goal), 0, AGAIN_M * self.tries
            self.last = here
            if self.way is None:
                return None
        self.left -= math.dist(here, self.last)
        self.last = here
        if stuck or self.left <= 0 or math.dist(here, self.way[-1]) <= POINT_M:
            self.still, self.way = Still(), None
            return None
        self.at, v, w = steer(self.way, self.at, here, yaw, robot)
        self.steps += 1
        return v, w, in_front(self.way[self.at], here, yaw)


def round_a_leaf(world, a, b, leaf_from, leaf_to, here, goal):
    """The way from beside an open leaf to the far side of its doorway, or None. a, b: the outline without the leaves."""
    middle = numpy.asarray(leaf_from)
    near = ((numpy.minimum(a, b) - AROUND_M <= middle) & (middle <= numpy.maximum(a, b) + AROUND_M)).all(axis=1)
    local = copy.copy(world)
    local.a = numpy.vstack([a[near], [leaf_from]])
    local.b = numpy.vstack([b[near], [leaf_to]])
    local.clear = local._clearance(limit=world.robot["radius_m"] + 0.5)
    i, j = world.cell(*middle)
    k = int(AROUND_M / E.CELL_M) - 5  # beyond it, edges that were left out could stand
    inside = numpy.zeros_like(local.free)
    inside[max(i - k, 0):i + k + 1, max(j - k, 0):j + k + 1] = True
    for margin in (E.MARGIN_M, TIGHT_M):
        local.free = local.has_floor & inside & (local.clear >= world.robot["radius_m"] + margin)
        local.area = E._areas(local.free)
        way = way_from(local, here, goal)
        if way is not None:
            return way
    return None
