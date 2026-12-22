"""through_doors_policy.py --pull-again: when the rule pulls a leaf once more."""
import sys
from pathlib import Path

import pytest

pytest.importorskip("mujoco")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import through_doors_policy as D  # noqa: E402


def test_only_a_leaf_that_swung_back_in_front_of_a_robot_that_could_not_get_round():
    assert D.pull_again("stuck", 2.0, False, False)
    assert D.pull_again("stopped", D.PULL_AGAIN_DEG - 1, False, False)
    assert not D.pull_again("stuck", D.PULL_AGAIN_DEG, False, False)  # still open: pulling again would not help
    assert not D.pull_again("arrived", 2.0, False, False)
    assert not D.pull_again("timed_out", 2.0, False, False)
    assert not D.pull_again("off_floor", 2.0, False, False)
    assert not D.pull_again("stuck", 2.0, True, False)   # no time left
    assert not D.pull_again("stuck", 2.0, False, True)   # it touched the outline: the run has failed
