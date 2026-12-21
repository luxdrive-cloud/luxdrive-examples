"""A small network that copies the recorded actions frame by frame: the yardstick a diffusion policy has to beat.

    python baseline.py <dataset written by prepare.py> <baseline.pt> [--epochs 30]

It sees one frame and gives one action, with no memory, and trains on the processor in a few minutes.
"""
import argparse
import time
from pathlib import Path

import numpy
import torch
from lerobot.datasets.lerobot_dataset import LeRobotDataset


def make():
    return torch.nn.Sequential(torch.nn.Linear(81, 256), torch.nn.ReLU(), torch.nn.Linear(256, 256), torch.nn.ReLU(),
                               torch.nn.Linear(256, 3))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("dataset", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--epochs", type=int, default=30)
    args = parser.parse_args()
    torch.manual_seed(0)
    table = LeRobotDataset(f"local/{args.dataset.name}", root=args.dataset).hf_dataset.with_format("numpy")[:]
    inputs = numpy.hstack([numpy.stack(table["observation.state"]), numpy.stack(table["observation.environment_state"])])
    outputs = numpy.stack(table["action"])
    episode = numpy.ravel(table["episode_index"])
    # Whole runs are held out, so that the loss is measured on runs the network has not seen.
    held = numpy.isin(episode, numpy.unique(episode)[::10])
    stats = {"in_mean": inputs[~held].mean(0), "in_std": inputs[~held].std(0) + 1e-6,
             "out_mean": outputs[~held].mean(0), "out_std": outputs[~held].std(0) + 1e-6}
    x = torch.from_numpy((inputs - stats["in_mean"]) / stats["in_std"]).float()
    y = torch.from_numpy((outputs - stats["out_mean"]) / stats["out_std"]).float()
    train, test = torch.from_numpy(~held), torch.from_numpy(held)
    net = make()
    optimiser = torch.optim.Adam(net.parameters(), lr=1e-3)
    started = time.time()
    for epoch in range(args.epochs):
        order = torch.randperm(int(train.sum()))
        tx, ty = x[train][order], y[train][order]
        for i in range(0, len(tx), 512):
            loss = torch.nn.functional.mse_loss(net(tx[i:i + 512]), ty[i:i + 512])
            optimiser.zero_grad()
            loss.backward()
            optimiser.step()
        with torch.no_grad():
            held_loss = torch.nn.functional.mse_loss(net(x[test]), y[test]).item()
        print(f"epoch {epoch + 1}: held-out loss {held_loss:.4f}", flush=True)
    torch.save({"weights": net.state_dict(), "stats": {k: v.astype(numpy.float32) for k, v in stats.items()},
                "held_out_loss": held_loss, "frames": int(train.sum()), "seconds": round(time.time() - started)}, args.output)
    print(f"saved {args.output}: {int(train.sum())} frames to train on, {int(test.sum())} held out, {time.time() - started:.0f} s")


if __name__ == "__main__":
    main()
