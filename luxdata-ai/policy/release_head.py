"""A separate yes/no output that tells a driving policy when to let go of a door handle.

    python release_head.py train <dataset> -o release_head.pt      (a dataset prepare.py wrote with --grip countdown)
    python through_doors_policy.py <policy> ... --release-head release_head.pt

Why it exists. In the recorded runs the grip in a frame's action equals the grip in that frame's state: the frame
that lets go is already a frame that does not hold. So no frame shows "holding, and now let go", and a policy that
outputs the grip as one more action learns to copy what it holds - the first diffusion policy held every handle to
the end. Giving the grip as a countdown to the release (features.countdown) marked the last frames, but inside the
diffusion's actions a value near zero is one step of noise from "let go", and the second policy let go at once.

So the decision is taken out of the driving: while the robot holds a handle, this small network says whether to let go
now. It is trained only on the frames that hold, with the last RELEASE_FRAMES before each recorded release as "yes".
It sees what the policy sees (state and environment), how that environment changed since the frame before, and how
long the robot has been holding. Grabbing stays with the policy, which got it right on every door it met.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy

RELEASE_FRAMES = 3          # the last frames before a recorded release that count as "let go now"
HELD_SCALE = 100.0          # steps of holding, divided by this, as one more input


def inputs(state, seen, seen_before, held_steps) -> numpy.ndarray:
    """One frame's input: state, environment, its change since the frame before, how long it has held."""
    return numpy.concatenate([state, seen, seen - seen_before, [held_steps / HELD_SCALE]]).astype(numpy.float32)


def load_frames(dataset: Path):
    """The holding frames of the dataset's own episodes (not the door stretches prepare.py repeated)."""
    import pandas
    meta = json.loads((dataset / "luxdata.json").read_text(encoding="utf-8"))
    if meta.get("grip") != "countdown":
        raise SystemExit("needs a dataset written with prepare.py --grip countdown: only that one marks the release")
    original = {i for i, e in enumerate(meta["episodes"]) if "copy" not in e}
    table = pandas.concat([pandas.read_parquet(p) for p in sorted((dataset / "data").rglob("*.parquet"))])
    episode = table["episode_index"].to_numpy()
    state = numpy.stack(table["observation.state"].to_numpy())
    seen = numpy.stack(table["observation.environment_state"].to_numpy())
    countdown = numpy.stack(table["action"].to_numpy())[:, 2]
    x, y, group = [], [], []
    for ep in sorted(original):
        rows = numpy.flatnonzero(episode == ep)
        held = 0
        for k, i in enumerate(rows):
            if state[i, 2] < 0.5:
                held = 0
                continue
            held += 1
            before = seen[rows[k - 1]] if k else seen[i]
            x.append(inputs(state[i], seen[i], before, held))
            # countdown = steps left to the release / 30; 0 on the last holding frame.
            y.append(float(countdown[i] <= (RELEASE_FRAMES - 1) / 30 + 1e-6))
            group.append(ep)
    return numpy.stack(x), numpy.asarray(y, dtype=numpy.float32), numpy.asarray(group)


def make(width: int):
    import torch
    return torch.nn.Sequential(torch.nn.Linear(width, 128), torch.nn.ReLU(), torch.nn.Linear(128, 64),
                               torch.nn.ReLU(), torch.nn.Linear(64, 1))


def stretches(y, group):
    """(start, end) of every held stretch, as index ranges into the frame arrays; a release ends each one."""
    out, start = [], 0
    for i in range(1, len(y) + 1):
        if i == len(y) or group[i] != group[i - 1] or (y[i - 1] == 1 and y[i] == 0):
            out.append((start, i))
            start = i
    return out


def first_fire(p, y, spans, threshold):
    """Per stretch: frames between the first 'let go' and the recorded release (positive = early), or None."""
    leads = []
    for s, e in spans:
        if y[s:e].max() < 1:
            continue  # a stretch that never let go in the recording (the run ended holding)
        release = s + int(numpy.flatnonzero(y[s:e])[-1])
        fired = numpy.flatnonzero(p[s:e] >= threshold)
        leads.append(None if not len(fired) else release - (s + int(fired[0])))
    return leads


def train(dataset: Path, output: Path, seed: int = 0, steps: int = 3000) -> dict:
    import torch
    torch.manual_seed(seed)
    x, y, group = load_frames(dataset)
    episodes = numpy.unique(group)
    rng = numpy.random.default_rng(seed)
    held_out = set(rng.choice(episodes, size=max(len(episodes) // 5, 1), replace=False).tolist())
    test = numpy.isin(group, list(held_out))
    mean, std = x[~test].mean(0), x[~test].std(0) + 1e-6
    xt = torch.tensor((x - mean) / std)
    yt = torch.tensor(y)
    net = make(x.shape[1])
    positive = float(y[~test].sum())
    loss_fn = torch.nn.BCEWithLogitsLoss(pos_weight=torch.tensor((len(y[~test]) - positive) / max(positive, 1.0)))
    opt = torch.optim.Adam(net.parameters(), lr=1e-3, weight_decay=1e-4)
    train_rows = torch.tensor(numpy.flatnonzero(~test))
    for step in range(steps):
        batch = train_rows[torch.randint(len(train_rows), (512,))]
        loss = loss_fn(net(xt[batch]).squeeze(1), yt[batch])
        opt.zero_grad()
        loss.backward()
        opt.step()
    with torch.no_grad():
        p = torch.sigmoid(net(xt).squeeze(1)).numpy()
    spans = [(s, e) for s, e in stretches(y, group) if test[s]]
    # The threshold that lets go within RELEASE_FRAMES + 5 of the recorded release in the most held-out stretches.
    best = None
    for threshold in numpy.linspace(0.3, 0.99, 70):
        leads = first_fire(p, y, spans, threshold)
        good = sum(1 for d in leads if d is not None and -5 <= d <= RELEASE_FRAMES + 5)
        if best is None or good > best[1]:
            best = (float(threshold), good, leads)
    threshold, good, leads = best
    report = {
        "frames_holding": int(len(y)), "releases": int(sum(1 for s, e in stretches(y, group) if y[s:e].max() > 0)),
        "held_out_episodes": len(held_out), "held_out_stretches": len(leads), "threshold": round(threshold, 3),
        "let_go_on_time": good, "let_go_early": sum(1 for d in leads if d is not None and d > RELEASE_FRAMES + 5),
        "let_go_late": sum(1 for d in leads if d is not None and d < -5), "never_let_go": sum(1 for d in leads if d is None),
        "note": "on time = from 5 frames after to RELEASE_FRAMES + 5 before the recorded release, on held-out episodes",
    }
    torch.save({"weights": net.state_dict(), "mean": mean, "std": std, "width": x.shape[1],
                "threshold": threshold, "report": report}, output)
    return report


class ReleaseHead:
    """At run time: feed it every frame; while holding, `let_go()` answers."""

    def __init__(self, path: Path):
        import torch
        saved = torch.load(path, weights_only=False)
        self.net = make(saved["width"])
        self.net.load_state_dict(saved["weights"])
        self.net.eval()
        self.mean, self.std, self.threshold = saved["mean"], saved["std"], saved["threshold"]
        self.before = None
        self.held = 0

    def let_go(self, state, seen, holding: bool) -> bool:
        import torch
        before = seen if self.before is None else self.before
        self.before = numpy.asarray(seen)
        self.held = self.held + 1 if holding else 0
        if not holding:
            return False
        x = (inputs(numpy.asarray(state), numpy.asarray(seen), before, self.held) - self.mean) / self.std
        with torch.no_grad():
            p = float(torch.sigmoid(self.net(torch.tensor(x, dtype=torch.float32)[None])).item())
        return p >= self.threshold


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    t = sub.add_parser("train")
    t.add_argument("dataset", type=Path)
    t.add_argument("-o", "--output", type=Path, required=True)
    t.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    print(json.dumps(train(args.dataset, args.output, args.seed), indent=2))


if __name__ == "__main__":
    main()
