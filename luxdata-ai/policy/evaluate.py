"""Let a trained policy drive the runs of a test folder, judged as `luxdata run-episodes` judges its own runs.

    python evaluate.py <policy> <scene.usdc> <folder of test runs> [--report evaluation.json] [--episodes N]

<policy> is either a folder LeRobot saved (`.../checkpoints/last/pretrained_model`) or a file baseline.py saved.
Every run starts where the test run started and heads for its goal along the way the planner gives (the policy is
shown the point of it 1.5 m ahead); the policy sees what features.py describes, and
its speed and turn are limited the way the recorded robot's are. A run ends when the robot arrives, touches the outline
of the scene (or leaves the floor), or runs out of time: three times the planned length at full speed, plus 20 s.
The doors stand open, as in the test runs. The robot moves by its speeds alone; drive_physics.py showed that the
physics engine changes these runs by a few centimetres.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy
import torch

import features as F
import recover as R
import safety as S

try:
    from luxdata import episodes as E
except ImportError:  # run from a checkout, without installing the converter
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "converter" / "src"))
    from luxdata import episodes as E


class Baseline:
    def __init__(self, path: Path):
        from baseline import make
        saved = torch.load(path, weights_only=False)
        self.net = make()
        self.net.load_state_dict(saved["weights"])
        self.net.eval()
        self.stats = {k: torch.tensor(v) for k, v in saved["stats"].items()}
        self.name = "baseline"

    def reset(self):
        pass

    @torch.no_grad()
    def __call__(self, state, seen):
        s = self.stats
        x = (torch.from_numpy(numpy.concatenate([state, seen]))[None] - s["in_mean"]) / s["in_std"]
        return (self.net(x)[0] * s["out_std"] + s["out_mean"]).numpy()


def diffusion_config(path: Path, device: str):
    """The saved configuration, read without LeRobot's command-line parser, which fails on Python 3.14."""
    import dataclasses
    from lerobot.configs.types import FeatureType, NormalizationMode, PolicyFeature
    from lerobot.policies.diffusion.configuration_diffusion import DiffusionConfig
    raw = json.loads((path / "config.json").read_text(encoding="utf-8"))
    known = {f.name for f in dataclasses.fields(DiffusionConfig) if f.init}
    given = {k: tuple(v) if isinstance(v, list) else v for k, v in raw.items() if k in known}
    for k in ("input_features", "output_features"):
        given[k] = {n: PolicyFeature(type=FeatureType[f["type"]], shape=tuple(f["shape"])) for n, f in raw[k].items()}
    given["normalization_mapping"] = {k: NormalizationMode[v] for k, v in raw["normalization_mapping"].items()}
    given["device"] = device
    return DiffusionConfig(**given)


class LeRobotPolicy:
    def __init__(self, path: Path):
        from safetensors.torch import load_file
        from lerobot.policies.diffusion.modeling_diffusion import DiffusionPolicy
        from lerobot.policies.factory import make_pre_post_processors
        device = "cuda" if torch.cuda.is_available() else "cpu"
        config = diffusion_config(path, device)
        self.policy = DiffusionPolicy(config)
        self.policy.load_state_dict(load_file(path / "model.safetensors"))
        self.policy.to(device).eval()
        self.pre, self.post = make_pre_post_processors(config, pretrained_path=str(path),
                                                       preprocessor_overrides={"device_processor": {"device": device}},
                                                       postprocessor_overrides={"device_processor": {"device": "cpu"}})
        self.name = "diffusion"

    def reset(self):
        self.policy.reset()
        for processor in (self.pre, self.post):
            if hasattr(processor, "reset"):
                processor.reset()

    @torch.no_grad()
    def __call__(self, state, seen):
        batch = self.pre({"observation.state": torch.from_numpy(state)[None],
                          "observation.environment_state": torch.from_numpy(seen)[None], "task": ["Drive to the goal."]})
        return self.post(self.policy.select_action(batch))[0].cpu().numpy()


def load(path: Path):
    return LeRobotPolicy(path) if path.is_dir() else Baseline(path)


def drive(world, policy, start, yaw, goal, way, limit, safe=False, recover=False) -> dict:
    robot = world.robot
    x, y = start
    v = w = 0.0
    policy.reset()
    way = F.Way(way)
    result, closest, around_from, stepped_in = "timed_out", math.inf, None, 0
    recovery = R.Recovery(world, goal) if recover else None
    recovering = False
    for step in range(limit):
        here = numpy.array([x, y])
        if around_from is None or math.dist(here, around_from) > 1.0:
            around, beside, around_from = world.near(here, E.SCAN_M + 1.0), world.near(here, 2.5), here
        away = E._distances(here, world.a[beside], world.b[beside])
        if len(away):
            closest = min(closest, float(away.min()))
            if away.min() < robot["radius_m"]:
                result = "collision"
                break
        cell = world.cell(x, y)
        if not (0 <= cell[0] < world.shape[0] and 0 <= cell[1] < world.shape[1]) or not world.has_floor[cell]:
            result = "collision"
            break
        if math.dist(here, goal) <= E.NEAR_GOAL_M:
            result = "arrived"
            break
        scan = E._scan(here, yaw, world.a[around], world.b[around]).astype(numpy.float32)
        taken = recovery.wants(here, yaw, robot) if recover else None
        if recovering and taken is None:  # back to the policy, on a way from here, with nothing remembered
            again = R.way_from(world, here, goal)
            way = way if again is None else F.Way(again)
            policy.reset()
        recovering = taken is not None
        if recovering:
            wanted_v, wanted_w, target = taken
        else:
            state, seen = F.frame((x, y, yaw, v, w, 0.0), scan, way, goal)
            wanted_v, wanted_w, _ = (float(a) for a in policy(state, seen))
            target = S.aim(way, x, y, yaw)
        if safe:
            wanted_v, wanted_w, changed = S.filtered(v, w, wanted_v, wanted_w, scan, target, robot, E.DT_S)
            stepped_in += changed
        wanted_v = max(-robot["speed_m_s"], min(robot["speed_m_s"], wanted_v))
        wanted_w = max(-robot["turn_rad_s"], min(robot["turn_rad_s"], wanted_w))
        v += max(-robot["accel_m_s2"] * E.DT_S, min(robot["accel_m_s2"] * E.DT_S, wanted_v - v))
        w += max(-robot["turn_accel_rad_s2"] * E.DT_S, min(robot["turn_accel_rad_s2"] * E.DT_S, wanted_w - w))
        half = yaw + w * E.DT_S / 2
        x, y = x + v * math.cos(half) * E.DT_S, y + v * math.sin(half) * E.DT_S
        yaw = (yaw + w * E.DT_S + math.pi) % (2 * math.pi) - math.pi
    return {"result": result, "frames": step + 1, "closest_m": None if math.isinf(closest) else round(closest, 3),
            "left_m": round(math.dist((x, y), goal), 2), "safety_steps": stepped_in,
            "recoveries": recovery.tries if recover else 0, "recovery_steps": recovery.steps if recover else 0}


WORKER = {}


def share(world, policy_path, safe, recover, seed):
    torch.set_num_threads(2)
    WORKER.update(world=world, policy=load(policy_path), safe=safe, recover=recover, seed=seed)


def drive_case(case):
    """One run in a worker, with a random start of its own, so that runs do not depend on the ones before them."""
    torch.manual_seed(1000 * WORKER["seed"] + case[0])
    return drive(WORKER["world"], WORKER["policy"], *case[1:], WORKER["safe"], WORKER["recover"])


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("policy", type=Path)
    parser.add_argument("scene", type=Path)
    parser.add_argument("runs", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--episodes", type=int)
    parser.add_argument("--triangles", action="store_true",
                        help="the scene is the .npz scene_triangles.py wrote with the doors open, for a machine without Blender")
    parser.add_argument("--safety", action="store_true", help="safety.py keeps the policy's commands off what the scan shows")
    parser.add_argument("--recover", action="store_true", help="recover.py gets the robot going when it is stuck; needs --safety")
    parser.add_argument("--seed", type=int, help="seed every run by itself; needed for --workers. Without it the runs "
                                                 "share one random stream, as the first results in the README did")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--blender")
    args = parser.parse_args()
    if args.workers > 1 and args.seed is None:
        parser.error("--workers needs --seed")
    if args.recover and not args.safety:
        parser.error("--recover needs --safety")
    report, records = E.read_runs(args.runs)
    if args.triangles:
        saved = numpy.load(args.scene, allow_pickle=False)
        triangles, owner = saved["triangles"], saved["owner"]
    else:
        with tempfile.TemporaryDirectory() as work:
            triangles, _, owner = E.triangles_of(args.scene, Path(work) / "open.npz", True, args.blender)
    world = E.World(triangles, owner, report["floor_m"], report["robot"])
    runs, cases, chosen = [], [], []
    for record in [r for r in records if r.get("file")][:args.episodes]:
        recorded = numpy.load(args.runs / record["file"])
        start, goal = recorded["state"][0], numpy.asarray(recorded["goal"], dtype=float)
        way = E.plan(world, start[:2].astype(float), goal)
        length = float(numpy.hypot(*numpy.diff(way, axis=0).T).sum())
        limit = math.ceil((length / report["robot"]["speed_m_s"] * 3 + 20) / E.DT_S)
        chosen.append(record)
        cases.append((record["episode"], start[:2].astype(float), float(start[2]), goal, way, limit))
    if args.seed is None:
        policy = load(args.policy)
        torch.manual_seed(0)
        results = (drive(world, policy, *case[1:], args.safety, args.recover) for case in cases)
    else:
        pool = ProcessPoolExecutor(args.workers, initializer=share, initargs=(world, args.policy, args.safety, args.recover, args.seed))
        results = pool.map(drive_case, cases)
    for record, done in zip(chosen, results):
        runs.append({"episode": record["episode"], "planner": record["result"], "planner_frames": record["frames"], **done})
        print(f"run {record['episode']}: {done['result']} after {done['frames']} steps (planner {record['frames']})", flush=True)
    counts = {}
    for r in runs:
        counts[r["result"]] = counts.get(r["result"], 0) + 1
    arrived = [r for r in runs if r["result"] == "arrived"]
    summary = {"policy": "diffusion" if args.policy.is_dir() else "baseline", "safety": args.safety, "recover": args.recover, "seed": args.seed, "path": str(args.policy.name), "runs": args.runs.name, "dataset": report["dataset_id"],
               "storey": report["storey"], "tried": len(runs), "planner_arrived": sum(r["planner"] == "arrived" for r in runs),
               "results": counts,
               "steps": {"all": sum(r["frames"] for r in runs), "safety_stepped_in": sum(r["safety_steps"] for r in runs),
                         "recovering": sum(r["recovery_steps"] for r in runs)},
               "time_against_planner_median": round(float(numpy.median([r["frames"] / r["planner_frames"] for r in arrived])), 2) if arrived else None}
    print(json.dumps(summary, indent=2))
    if args.report:
        args.report.write_text(json.dumps({"summary": summary, "runs": runs}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
