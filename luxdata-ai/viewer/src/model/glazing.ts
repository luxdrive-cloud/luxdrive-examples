/**
 * Which context meshes are glazing — taken from the model, not guessed.
 *
 * This file used to match Japanese family names: `ガラス` meant glass, `ガラリ`
 * (a louver, one character apart, 83 of them) did not, and `外倒`/`框` panels
 * counted as vision glass on my reading. It worked on this model and was a
 * guess everywhere else.
 *
 * The bridge now exports `Material.Transparency`, so the importer decides and
 * ships the answer as element ids. Measured on 2_サンプル意匠, the two rules
 * agreed on **all 260** drawn glazing elements with zero disagreement — which
 * is both the evidence that the heuristic was right and the reason it is gone.
 *
 * The rule itself lives in `importer/glazing.py`, with the reason it is
 * category-gated: all 1,040 lighting fixtures carry one material at
 * transparency 80, so a bare `transparency > 0` glazes every ceiling light.
 */

import { registryKey } from "../scene/visibility";
import type { ViewerBundle } from "./types";

/**
 * Registry keys (`model:elementId`) to draw as glass.
 *
 * Keyed by model, not by bare ElementId: ids repeat across documents, and an
 * MEP pipe sharing a number with an architectural panel must not inherit its
 * glass.
 */
export function glazingKeys(bundle: ViewerBundle): Set<string> {
  const keys = new Set<string>();
  for (const [model, info] of Object.entries(bundle.models?.context ?? {})) {
    for (const elementId of info.glazing?.elementIds ?? []) {
      keys.add(registryKey(model, elementId));
    }
  }
  return keys;
}

/**
 * What the model said about its glass, for the panel to quote.
 *
 * `null` from the importer means **not asked** — an extract taken before the
 * bridge exported materials, or with `includeMaterials: false`. That is not
 * the same as "this building has no glass", so it is reported separately
 * rather than collapsed into an empty set.
 */
export function glazingSource(bundle: ViewerBundle): {
  total: number;
  measured: boolean;
  modelsWithout: string[];
  color: { r: number; g: number; b: number } | null;
} {
  let total = 0;
  let color: { r: number; g: number; b: number } | null = null;
  const modelsWithout: string[] = [];

  for (const [model, info] of Object.entries(bundle.models?.context ?? {})) {
    if (!info.glazing) {
      modelsWithout.push(model);
      continue;
    }
    total += info.glazing.count ?? info.glazing.elementIds.length;
    color ??= info.glazing.color ?? null;
  }

  return { total, measured: modelsWithout.length === 0, modelsWithout, color };
}
