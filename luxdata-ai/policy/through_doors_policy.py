"""Let a trained policy drive the test runs in MuJoCo with every door shut: does it pull the doors open itself?

    python through_doors_policy.py <policy> scene.usdc <folder of test runs> [--report doors.json] [--episodes N]

The scene, the leaves, the robot, the grip and the time allowed are those of simulation/through_doors.py, which pulls
the doors by rule; here the policy decides every step. It sees what features.py describes, with the scan measured in
the engine (the leaves wherever they are), and the planner's way is planned once with the doors open, as in its
training. When the policy asks to grip and a handle is within reach, the engine joins the robot to the handle; when it
lets go, the joint goes. With --doors rule the policy only drives: the rule opens the pull-side doors. A run fails when the robot touches the outline of the scene (as `luxdata run-episodes`
judges), leaves the floor or runs out of time.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "simulation"))
import through_doors as T  # noqa: E402
from through_doors import E, P  # noqa: E402

import features as F  # noqa: E402
import safety as S  # noqa: E402
from release_head import ReleaseHead  # noqa: E402

REGRIP_AWAY_M = 1.5  # assumed: far enough from a doorway that the robot is clearly starting a new try

HAND_OVER_M = 1.5  # assumed: how far before a shut pull-side door, along the way, the rule takes over (--doors rule)

POLICY = {}


class PolicyDrive(T.Drive):
    """The engine run of through_doors.py, with the scan of the decision kept for the record."""

    by_rule = False  # while the rule of through_doors.py drives, it measures its own state and scan

    def record(self, wanted_v, wanted_w):
        if self.by_rule:
            super().record(wanted_v, wanted_w)
            return
        self.frames["state"].append(self.last_state)
        self.frames["action"].append((wanted_v, wanted_w, self.grip))
        self.frames["scan"].append(self.last_scan)

    def still(self):
        """The scan of what stands still, without the leaves: a door is there to be pushed, and touching one is no failure."""
        return E._scan(self.here, self.yaw, self.scan_a, self.scan_b)

    def speed(self):
        heading = numpy.array([math.cos(self.yaw), math.sin(self.yaw)])
        d = self.data
        return d.qvel[self.dq[0]] * heading[0] + d.qvel[self.dq[1]] * heading[1], d.qvel[self.dq[2]]

    def handle_in_reach(self):
        """The leaf whose handle is nearest the robot, if within its reach, and where that handle is now."""
        best = None
        for n, leaf in enumerate(self.case["leaves"]):
            pivot, along, swing, width, up = T.leaf_line(leaf)
            turn = math.radians(self.angle(n)) * up
            cos, sin = math.cos(turn), math.sin(turn)
            now = numpy.array([cos * along[0] - sin * along[1], sin * along[0] + cos * along[1]])
            handle = pivot + now * (width - T.DOORS["handle_from_edge_m"])
            gap = math.dist(self.here, handle) - self.robot["radius_m"]
            if gap <= T.DOORS["reach_m"] and (best is None or gap < best[0]):
                best = (gap, n, handle)
        return best

    def take(self, n, handle):
        m, d = self.model, self.data
        grip, leaf_body = m.equality(f"grip{n}").id, m.body(f"leaf{n}").id
        point = numpy.array([*handle, self.case["floor"] + T.DOORS["handle_height_m"]])
        m.eq_data[grip][0:3] = d.xmat[leaf_body].reshape(3, 3).T @ (point - d.xpos[leaf_body])
        m.eq_data[grip][3:6] = d.xmat[self.robot_body].reshape(3, 3).T @ (point - d.xpos[self.robot_body])
        d.eq_active[grip] = 1
        self.grip, self.holding = 1.0, n

    def let_go(self):
        self.data.eq_active[self.model.equality(f"grip{self.holding}").id] = 0
        self.grip, self.holding = 0.0, None


def drive_one(case: dict) -> dict:
    import torch
    torch.manual_seed(1000 * case.get("seed", 0) + case["episode"])
    policy = POLICY["policy"]
    policy.reset()
    run = PolicyDrive(case)
    run.holding = None
    release = ReleaseHead(case["release_head"]) if case.get("release_head") else None
    goal = numpy.asarray(case["goal"])
    planned = T.way_to(T.SHARED["world_open"], run.here, goal)
    way = F.Way(planned)
    sides = {n: side for _, n, side in T.crossings(planned, case["leaves"])}
    grips, asked_in_vain, refused, result = [], 0, 0, "timed_out"
    barred = {}  # leaf -> the side of its doorway the robot let go of it on (--no-regrip)
    gripped_on = None  # the side of the held leaf's doorway the robot took it on (--release-after past)
    held_back = 0  # let-go decisions overruled by --release-after
    safety_steps = 0
    rule_steps, by_rule, rule_drove = 0, {}, []  # --doors rule: steps the rule drove, what it did at each leaf, when

    def pull_doors(way_points):
        """The shut pull-side leaves ahead: (metres along the way, leaf), nearest first."""
        return [(metres, n) for metres, n, side in T.crossings(way_points, case["leaves"]) if side == "pull"]

    ahead = pull_doors(planned) if case.get("doors") == "rule" else []

    def through_by_rule(n):
        """The rule's pull and the way round the free edge; None when the robot is through, else why it stopped."""
        run.by_rule = True
        how, _ = run.pull(n)
        through = None
        if how in ("pulled_open", "pulled_partly", "pulled_a_little"):
            through = run.round_the_edge(n)
        run.by_rule = False
        by_rule[n] = how
        if through == "arrived":
            return None
        return "timed_out" if run.out_of_time() else "stopped_at_a_door"

    def doorway_side(n):
        pivot, along, _, _, _ = T.leaf_line(case["leaves"][n])
        return math.copysign(1.0, along[0] * (run.here[1] - pivot[1]) - along[1] * (run.here[0] - pivot[0]))

    def still_barred(n):
        """A released leaf stays barred until the robot has crossed its doorway or backed away from it."""
        if n not in barred:
            return False
        pivot = T.leaf_line(case["leaves"][n])[0]
        if doorway_side(n) != barred[n] or math.dist(run.here, pivot) > REGRIP_AWAY_M:
            del barred[n]
            return False
        return True

    def may_let_go(n):
        """--release-after: past = only once the robot has crossed the held leaf's doorway; open = only once the leaf
        is open as far as the rule driver pulls it (simulation/through_doors.py lets go there)."""
        rule = case.get("release_after")
        if rule == "past":
            return doorway_side(n) != gripped_on
        if rule == "open":
            return run.angle(n) >= T.DOORS["pull_to_deg"] - 2
        return True

    while not run.out_of_time():
        if run.walls:
            result = "collision"
            break
        if run.floor_lost():
            result = "off_floor"
            break
        if math.dist(run.here, goal) <= E.NEAR_GOAL_M:
            result = "arrived"
            break
        while ahead and (ahead[0][1] in by_rule or run.angle(ahead[0][1]) >= P.OPENED_DEG):
            ahead.pop(0)
        if ahead and ahead[0][0] - way.along[way.at] <= HAND_OVER_M:
            before = len(run.frames["state"])
            stopped = through_by_rule(ahead[0][1])
            rule_steps += len(run.frames["state"]) - before
            rule_drove.append([before, len(run.frames["state"])])
            planned = None if stopped else T.way_to(T.SHARED["world_open"], run.here, goal)
            if planned is None:
                result = "collision" if run.walls else stopped or "no_path"
                break
            # A new way from here, and a policy that remembers nothing of before the door.
            way, ahead = F.Way(planned), pull_doors(planned)
            policy.reset()
            continue
        v, w = run.speed()
        run.last_scan = run.scan()
        run.last_state = (*run.here, run.yaw, v, w, run.grip)
        state, seen = F.frame(run.last_state, run.last_scan, way, goal)
        wanted_v, wanted_w, wanted_grip = (float(a) for a in policy(state, seen))
        keep = F.holds(wanted_grip, run.holding is not None, case["grip_encoding"])
        if release is not None:
            # Grabbing stays with the policy; letting go is the release head's (release_head.py).
            let_go = release.let_go(state, seen, run.holding is not None)
            if run.holding is not None:
                keep = not let_go
        if case.get("doors") == "rule":
            keep = False  # the handles are the rule's
        if keep and run.holding is None:
            found = run.handle_in_reach()
            if found and case.get("no_regrip") and still_barred(found[1]):
                refused += 1
            elif found:
                run.take(found[1], found[2])
                gripped_on = doorway_side(found[1])
                grips.append({"leaf": found[1], "at_deg": round(run.angle(found[1]), 1), "steps": 0})
            else:
                asked_in_vain += 1
        elif not keep and run.holding is not None and not may_let_go(run.holding):
            held_back += 1
        elif not keep and run.holding is not None:
            if case.get("no_regrip"):
                barred[run.holding] = doorway_side(run.holding)
            run.let_go()
        if run.holding is not None:
            grips[-1]["steps"] += 1
        r = run.robot
        if case.get("safety"):
            wanted_v, wanted_w, changed = S.filtered(run.v, run.w, wanted_v, wanted_w, run.still(),
                                                     S.aim(way, *run.here, run.yaw), r, E.DT_S)
            safety_steps += changed
        run.step(max(-r["speed_m_s"], min(r["speed_m_s"], wanted_v)), max(-r["turn_rad_s"], min(r["turn_rad_s"], wanted_w)))
    doors = []
    for n, side in sides.items():
        mine = [g for g in grips if g["leaf"] == n]
        doors.append({"entity_id": case["leaves"][n]["entity_id"], "side": side, "gripped": len(mine), "by_rule": by_rule.get(n),
                      "widest_deg": round(run.angle(n), 1), "open_at_the_end": run.angle(n) >= P.OPENED_DEG})
    return {"episode": case["episode"], "result": result, "frames": len(run.frames["state"]), "doors": doors,
            "grips": [{**g, "leaf": case["leaves"][g["leaf"]]["entity_id"]} for g in grips], "grip_asked_out_of_reach": asked_in_vain, "regrip_refused": refused, "release_held_back": held_back,
            "safety_steps": safety_steps, "rule_steps": rule_steps, "rule_drove": rule_drove, "ended_at": [round(float(c), 2) for c in run.here],
            "walls_touched": sorted(case["names"][i] for who in run.walls.values() for i in who),
            "left_m": round(math.dist(run.here, goal), 2)}


def share(shared, policy_path):
    import torch
    torch.set_num_threads(2)
    T.share(shared)
    from evaluate import load
    POLICY["policy"] = load(policy_path)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("policy", type=Path)
    parser.add_argument("scene", type=Path)
    parser.add_argument("runs", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--episodes", type=int)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--grip", choices=("binary", "countdown"), default="binary",
                        help="how the policy's dataset gave the grip (prepare.py --grip)")
    parser.add_argument("--doors", choices=("policy", "rule"), default="policy",
                        help="who opens the pull-side doors: the policy, or the rule of simulation/through_doors.py, "
                             f"which takes over {HAND_OVER_M} m before one and hands back once through")
    parser.add_argument("--safety", action="store_true",
                        help="safety.py keeps the policy's commands off what stands still in the scan (not the leaves)")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--no-regrip", action="store_true",
                        help="a leaf the robot let go of is not taken again until it has crossed that doorway "
                             f"or is {REGRIP_AWAY_M} m from its hinge")
    parser.add_argument("--release-after", choices=("past", "open"),
                        help="let go only once the robot has crossed the doorway (past) or the leaf is open as far "
                             "as the rule driver pulls it (open)")
    parser.add_argument("--release-head", type=Path, help="release_head.py's network decides when to let go")
    parser.add_argument("--blender")
    args = parser.parse_args()
    if args.doors == "rule" and (args.release_head or args.release_after or args.no_regrip):
        parser.error("--doors rule leaves no handle to the policy: --release-head, --release-after and --no-regrip do nothing")
    report, records, cases, shared = T.prepare(args.scene, args.runs, "pull", args.episodes, args.blender)
    for case in cases:
        case["grip_encoding"] = args.grip
        case["release_head"] = str(args.release_head) if args.release_head else None
        case["no_regrip"] = args.no_regrip
        case["doors"] = args.doors
        case["safety"], case["seed"] = args.safety, args.seed
        case["release_after"] = args.release_after
    with ProcessPoolExecutor(max_workers=args.workers, initializer=share, initargs=(shared, args.policy)) as pool:
        runs = []
        for done in pool.map(drive_one, cases):
            runs.append(done)
            pulls = [d for d in done["doors"] if d["side"] == "pull"]
            print(f"run {done['episode']}: {done['result']} after {done['frames']} steps; pull-side doors "
                  f"{sum(d['open_at_the_end'] for d in pulls)}/{len(pulls)} open, {len(done['grips'])} grips", flush=True)
    counts = {}
    for r in runs:
        counts[r["result"]] = counts.get(r["result"], 0) + 1
    doors = [d for r in runs for d in r["doors"]]
    summary = {"policy": args.policy.name, "grip": args.grip, "doors": args.doors, "safety": args.safety, "seed": args.seed,
               "release_head": args.release_head.name if args.release_head else None, "no_regrip": args.no_regrip, "release_after": args.release_after, "runs": args.runs.name, "tried": len(runs), "results": counts,
               "steps": {"all": sum(r["frames"] for r in runs), "by_rule": sum(r["rule_steps"] for r in runs),
                         "safety_stepped_in": sum(r["safety_steps"] for r in runs)},
               "doors_met": {side: {"met": sum(d["side"] == side for d in doors),
                                    "gripped": sum(d["side"] == side and d["gripped"] > 0 for d in doors),
                                    "by_rule": sum(d["side"] == side and d["by_rule"] is not None for d in doors),
                                    "open_at_the_end": sum(d["side"] == side and d["open_at_the_end"] for d in doors)}
                             for side in ("pull", "push")},
               "assumed_values": {**P.ASSUMED, **T.DOORS}}
    print(json.dumps(summary, indent=2))
    if args.report:
        args.report.write_text(json.dumps({"summary": summary, "runs": runs}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
