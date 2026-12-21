"""What a policy sees and does, in the robot's own frame, so that it cannot learn the coordinates of one building.

Shared by prepare.py (which writes the training set), the baseline and the evaluation.

A policy that sees only its scan and the goal cannot know which door leads there when the goal lies behind a wall;
the recorded actions follow a way planned over the whole storey. So, as on most mobile robots, the planner gives the
way and the policy is shown the point of it LOOKAHEAD_M ahead, besides the goal. What it learns is to follow a way
among what stands around it, and to deal with the doors on it.
"""
import math

import numpy

GOAL_CLIP_M = 10.0
LOOKAHEAD_M = 1.5
STATE = ["speed_m_s", "turn_rad_s", "gripping"]
ACTION = ["wanted_speed_m_s", "wanted_turn_rad_s", "grip"]
# The grip as a countdown: -1 while the robot holds nothing; while it holds a handle, how many steps are left before it
# lets go, over COUNTDOWN_STEPS (0 on the last step it holds, at most 1). Given as 0 or 1, a policy learns to keep doing
# what it does: in the runs, a step that grips is followed by one that grips in all but one step per door. As a
# countdown, every step it holds says something about when to let go.
ACTION_COUNTDOWN = ["wanted_speed_m_s", "wanted_turn_rad_s", "grip_countdown"]
COUNTDOWN_STEPS = 30


def environment_names(beams: int) -> list[str]:
    return ([f"scan_{i}_m" for i in range(beams)] + ["way_ahead_distance_m", "way_ahead_cos", "way_ahead_sin"]
            + ["goal_distance_m", "goal_cos", "goal_sin"])


def seen_from(x: float, y: float, yaw: float, point) -> numpy.ndarray:
    """A point as the robot sees it: how far (cut at GOAL_CLIP_M) and in which direction, ahead being (1, 0)."""
    dx, dy = point[0] - x, point[1] - y
    bearing = math.atan2(dy, dx) - yaw
    return numpy.array([min(math.hypot(dx, dy), GOAL_CLIP_M), math.cos(bearing), math.sin(bearing)], dtype=numpy.float32)


class Way:
    """A planned way, and how far along it the robot has come. Progress only moves forward, a few points at a time."""

    def __init__(self, points):
        self.points = numpy.asarray(points, dtype=float)
        self.along = numpy.concatenate([[0.0], numpy.cumsum(numpy.hypot(*numpy.diff(self.points, axis=0).T))])
        self.at = 0

    def ahead(self, x: float, y: float) -> numpy.ndarray:
        window = self.points[self.at:self.at + 30]
        self.at += int(numpy.hypot(window[:, 0] - x, window[:, 1] - y).argmin())
        target = self.along[self.at] + LOOKAHEAD_M
        if target >= self.along[-1]:
            return self.points[-1]
        k = int(numpy.searchsorted(self.along, target))
        share = (target - self.along[k - 1]) / (self.along[k] - self.along[k - 1])
        return self.points[k - 1] + share * (self.points[k] - self.points[k - 1])


def frame(state_row, scan_row, way: Way, goal) -> tuple[numpy.ndarray, numpy.ndarray]:
    """observation.state and observation.environment_state of one frame. Call it frame by frame: the way keeps progress."""
    x, y, yaw, speed, turn = (float(v) for v in state_row[:5])
    gripping = float(state_row[5]) if len(state_row) > 5 else 0.0
    return (numpy.array([speed, turn, gripping], dtype=numpy.float32),
            numpy.concatenate([numpy.asarray(scan_row, dtype=numpy.float32), seen_from(x, y, yaw, way.ahead(x, y)),
                               seen_from(x, y, yaw, goal)]))


def action(action_row) -> numpy.ndarray:
    grip = float(action_row[2]) if len(action_row) > 2 else 0.0
    return numpy.array([float(action_row[0]), float(action_row[1]), grip], dtype=numpy.float32)


def countdown(grips) -> numpy.ndarray:
    """The grip of every step of a run (0 or 1) as the countdown described at ACTION_COUNTDOWN."""
    grips = numpy.asarray(grips) > 0.5
    out = numpy.full(len(grips), -1.0, dtype=numpy.float32)
    release = len(grips)
    for i in range(len(grips) - 1, -1, -1):
        if not grips[i]:
            release = i
        else:
            out[i] = min(release - i - 1, COUNTDOWN_STEPS) / COUNTDOWN_STEPS
    return out


def holds(value: float, holding: bool, encoding: str) -> bool:
    """Whether the robot should hold a handle after this step, from the policy's grip output."""
    if encoding == "binary":
        return value > 0.5
    return value >= 0.5 / COUNTDOWN_STEPS if holding else value > -0.5
