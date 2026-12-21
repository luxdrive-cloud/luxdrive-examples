#!/usr/bin/env bash
# Train LeRobot's diffusion policy on a dataset written by prepare.py, on a Linux machine with an NVIDIA GPU, then
# let it and the baseline drive the test runs.
#
#   WORK=/data/s8 STEPS=30000 bash train_diffusion.sh
#
# WORK holds: train/ (prepare.py), baseline.pt (baseline.py, optional), and for each test set <name>-test/ (luxdata run-episodes)
# with <name>.open.npz (scene_triangles.py, doors open). Results go to WORK/out.
#
# The chunk is shorter than LeRobot's default (16 steps planned, 8 carried out, at 10 a second), because a robot
# finding its way must look again more often than one pushing a block. DDIM with 10 steps keeps one decision quick.
# Training stops at TRAIN_LIMIT_S whatever STEPS says, and keeps a checkpoint every SAVE_EVERY steps, so that a
# rented machine is never paid for longer than planned. Nothing is sent to the Hugging Face Hub or to Trackio.
set -euo pipefail
: "${WORK:?the folder with train/, baseline.pt and the test sets}"
STEPS="${STEPS:-30000}"
SAVE_EVERY="${SAVE_EVERY:-5000}"
TRAIN_LIMIT_S="${TRAIN_LIMIT_S:-4500}"
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="$WORK/out"
mkdir -p "$OUT"

python -m pip install --quiet "lerobot[training,diffusion]==0.7.1"
python -c "import torch; print('torch', torch.__version__, 'cuda', torch.cuda.is_available(), torch.cuda.get_device_name(0))"
start=$(date +%s)
timeout "$TRAIN_LIMIT_S" lerobot-train \
  --dataset.repo_id=local/train --dataset.root="$WORK/train" \
  --policy.type=diffusion --policy.device=cuda --policy.push_to_hub=false \
  --policy.n_obs_steps=2 --policy.horizon=16 --policy.n_action_steps=8 \
  --policy.down_dims='[256,512,1024]' \
  --policy.noise_scheduler_type=DDIM --policy.num_inference_steps=10 \
  --steps="$STEPS" --batch_size=256 --num_workers=8 --seed=1 \
  --save_freq="$SAVE_EVERY" --log_freq=500 --env_eval_freq=0 \
  --trackio.enable=false --output_dir="$OUT/diffusion" 2>&1 | tee "$OUT/train.log" || echo "training stopped: exit $?"
echo "training took $(( $(date +%s) - start )) s" | tee -a "$OUT/train.log"

model="$(ls -d "$OUT"/diffusion/checkpoints/*/pretrained_model | sort | tail -n 1)"
echo "evaluating $model"
for scene in "$WORK"/*.open.npz; do
  name="$(basename "$scene" .open.npz)"
  [ -d "$WORK/$name-test" ] || continue
  python "$HERE/evaluate.py" "$model" "$scene" "$WORK/$name-test" --triangles --report "$OUT/diffusion-$name.json" | tail -n 20
  if [ -f "$WORK/baseline.pt" ]; then
    python "$HERE/evaluate.py" "$WORK/baseline.pt" "$scene" "$WORK/$name-test" --triangles --report "$OUT/baseline-$name.json" | tail -n 20
  fi
done
echo "all done in $(( $(date +%s) - start )) s"
