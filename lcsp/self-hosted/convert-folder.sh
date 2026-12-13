#!/usr/bin/env bash
# Converts every DWG and DXF under a folder with lcspc, next to the source, and reports each result.
#   ./convert-folder.sh /data/drawings
# lcspc must be activated on this machine first: lcspc license activate LXD-XXXX-XXXX-XXXX-XXXX
set -uo pipefail
dir="${1:?usage: convert-folder.sh <folder>}"
ok=0; failed=0

while IFS= read -r -d '' src; do
  out="${src%.*}.lcsp"
  [[ "$out" -nt "$src" ]] && continue          # already converted and up to date
  lcspc compile "$src" -o "$out" --json > "$out.json"
  code=$?
  case $code in
    0) ok=$((ok+1)); echo "ok      $src" ;;
    2) failed=$((failed+1)); echo "skip    $src (not a drawing this version reads)" ;;
    3) failed=$((failed+1)); echo "failed  $src (damaged, or not really a DWG)" ;;
    4) failed=$((failed+1)); echo "timeout $src" ;;
    6) echo "lcspc is not licensed on this machine: run 'lcspc license status'"; exit 6 ;;
    *) failed=$((failed+1)); echo "error   $src (exit $code, see $out.json)" ;;
  esac
done < <(find "$dir" -type f \( -iname '*.dwg' -o -iname '*.dxf' \) -print0)

echo "$ok converted, $failed not converted"
