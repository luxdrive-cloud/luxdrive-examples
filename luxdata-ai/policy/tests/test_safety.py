"""safety.py: what it lets through, what it stops, and that a robot driven at a wall never touches it."""
import math
import sys
from pathlib import Path

import numpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import safety as S  # noqa: E402

ROBOT = {"radius_m": 0.25, "speed_m_s": 0.6, "turn_rad_s": 1.5, "accel_m_s2": 0.5, "turn_accel_rad_s2": 3.0}
DT = 0.1


def wall_scan(x, yaw, wall_x=2.0, beams=72):
    """The scan of a robot at x that looks along yaw at an endless wall across x = wall_x."""
    ahead = numpy.cos(yaw + numpy.arange(beams) * 2 * math.pi / beams)
    return numpy.where(ahead > 1e-6, numpy.minimum((wall_x - x) / numpy.maximum(ahead, 1e-6), 10.0), 10.0)


def test_a_command_in_free_space_goes_through_unchanged():
    assert S.filtered(0.6, 0.0, 0.6, 0.2, numpy.full(72, 10.0), numpy.array([0.5, 0.0]), ROBOT, DT) == (0.6, 0.2, False)


def test_a_policy_that_only_drives_ahead_never_touches_the_wall():
    x = y = yaw = v = w = 0.0
    stepped_in = 0
    for _ in range(300):
        target = numpy.array([math.cos(yaw) * 0.5, -math.sin(yaw) * 0.5])  # the way leads into the wall as well
        go_v, go_w, changed = S.filtered(v, w, 0.6, 0.0, wall_scan(x, yaw), target, ROBOT, DT)
        stepped_in += changed
        v += numpy.clip(go_v - v, -0.05, 0.05)
        w += numpy.clip(go_w - w, -0.3, 0.3)
        half = yaw + w * DT / 2
        x, y, yaw = x + v * math.cos(half) * DT, y + v * math.sin(half) * DT, yaw + w * DT
        assert 2.0 - x >= ROBOT["radius_m"]
    assert stepped_in and x > 1.5


def test_too_close_already_it_may_leave_but_not_go_nearer():
    scan = wall_scan(2.0 - 0.26, 0.0)
    assert S.filtered(0.0, 0.0, 0.3, 0.0, scan, numpy.array([0.5, 0.0]), ROBOT, DT)[2]
    assert S.filtered(0.0, 0.0, -0.3, 0.0, scan, numpy.array([-0.5, 0.0]), ROBOT, DT) == (-0.3, 0.0, False)
