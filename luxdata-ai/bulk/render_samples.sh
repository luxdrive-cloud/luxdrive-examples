#!/usr/bin/env bash
# Render the sample buildings in bulk on a rented Linux GPU. Everything it needs is public: it fetches the models and
# Blender itself, so nothing has to be uploaded.
#
#   OUT=/data/run-1 MAX_SECONDS=14400 bash render_samples.sh
#
# It first renders a few views of every storey, works out how long the rest will take, and stops when that is more than
# MAX_SECONDS. Image: python:3.12-bookworm. Use a GPU with ray-tracing cores and NVIDIA_DRIVER_CAPABILITIES=all.
set -euo pipefail
: "${OUT:?the folder for the results}"
MAX_SECONDS=${MAX_SECONDS:-14400} TRIAL=${TRIAL:-12} SAMPLES=${SAMPLES:-16} AT_ONCE=${AT_ONCE:-3}
BLENDER=5.2.6 BLENDER_SHA256=cb46b4a3f2cb033e4a1813d024ca5b184bd8738194e5aca8e6d313cd8a4cde4e
# split, sample, storey, views. A building is in one split only.
STOREYS=${STOREYS:-"train digital_hub E01_OKRD 800
train digital_hub E00_OKRD 700
train digital_hub B01_OKRD 500
eval fantasy_office_building_1 EG 340
eval fantasy_office_building_1 OG2 330
eval fantasy_office_building_1 OG3 330"}

began=$(date +%s)
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
mkdir -p "$OUT"
nvidia-smi --query-gpu=name,driver_version --format=csv,noheader
export DEBIAN_FRONTEND=noninteractive PYTHONUTF8=1
apt-get update -qq
apt-get install -y -qq curl xz-utils libx11-6 libxrender1 libxxf86vm1 libxfixes3 libxi6 libxkbcommon0 libsm6 libgl1 libegl1 libgomp1 > /dev/null
curl -fsSL -o "$work/blender.tar.xz" "https://download.blender.org/release/Blender${BLENDER%.*}/blender-$BLENDER-linux-x64.tar.xz"
echo "$BLENDER_SHA256  $work/blender.tar.xz" | sha256sum -c -
mkdir "$work/blender" && tar -xJf "$work/blender.tar.xz" -C "$work/blender" --strip-components=1
export BW_BLENDER_EXE="$work/blender/blender"
pip install -q -e "$here/converter" numpy
python "$here/samples/fetch.py"
for sample in $(echo "$STOREYS" | awk '{print $2}' | sort -u); do
  luxdata convert-ifc -o "$work/$sample" --name "$sample" --license MIT "$here/samples/$sample/arc.ifc"
done

render() { # kind split sample storey views
  local name="$3-$4" folder="$work/$1/$3-$4"
  [ -f "$work/$name.usdc" ] || luxdata export-scene "$work/$3" "$4" "$here/samples/$3/arc.ifc" -o "$work/$name.usdc" > "$work/$name.scene.log"
  luxdata render-views "$work/$3" "$4" "$work/$name.usdc" -o "$folder" --views "$5" --samples "$SAMPLES" --device gpu > "$folder.log" 2>&1 \
    || { cat "$folder.log"; return 1; }
  sed "s|^|[$name] |" "$folder.log"
  [ "$1" = trial ] || { cp "$here/samples/$3/LICENSE.txt" "$work/$name.scene.log" "$folder/"; echo "$2" > "$folder/split.txt"
    mkdir -p "$OUT/$2"; tar -cf "$work/$name.tar" -C "$work/$1" "$name"; cp "$work/$name.tar" "$OUT/$2/$name.tar"; rm "$work/$name.tar"; }
}
export -f render; export work here OUT SAMPLES
all() { mkdir -p "$work/$1"; xargs -P "$AT_ONCE" -L 1 bash -euo pipefail -c 'render "$@"' _ "$1"; }

ready=$(date +%s)
echo "$STOREYS" | awk -v n="$TRIAL" '{$4 = n; print}' | all trial
python - "$work/trial" "$AT_ONCE" "$MAX_SECONDS" "$((ready - began))" "$STOREYS" <<'P'
import json, sys
from pathlib import Path
folder, at_once, limit, setup, storeys = Path(sys.argv[1]), int(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4]), sys.argv[5]
work = []
for line in storeys.splitlines():
    _, sample, storey, views = line.split()
    report = json.loads((folder / f"{sample}-{storey}" / "report.json").read_text())
    each = (sum(report["seconds"].values()) - report["seconds"]["prepare"]) / report["views"]
    work.append(each * int(views))
    print(f"trial {sample} {storey}: {each:.2f} s a view on {report['device']}")
    if not report["device"].startswith("OPTIX"):
        sys.exit("the ray-tracing cores are not used; stopping")
# Storeys run side by side, so it takes their sum shared out, and at least the longest one.
expected = setup + max(sum(work) / at_once, max(work)) * 1.15
print(f"expected for all: {expected:.0f} s, limit {limit:.0f} s", flush=True)
sys.exit("too long; stopping" if expected > limit else 0)
P
started=$(date +%s)
echo "$STOREYS" | all full
ended=$(date +%s)
python - "$OUT" "$((ready - began))" "$((started - ready))" "$((ended - started))" "$(nvidia-smi --query-gpu=name --format=csv,noheader)" "$STOREYS" <<'P'
import json, sys
out, setup, trial, full, gpu, storeys = sys.argv[1:]
views = sum(int(line.split()[3]) for line in storeys.splitlines())
summary = {"gpu": gpu, "setup_s": int(setup), "trial_s": int(trial), "render_s": int(full), "views_asked": views}
open(f"{out}/summary.json", "w").write(json.dumps(summary, indent=2) + "\n")
print("DONE", summary)
P
