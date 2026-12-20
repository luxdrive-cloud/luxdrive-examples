/**
 * A guard for the one failure mode `frameloop="demand"` introduces.
 *
 * The canvas only renders when something asks it to. Anything that writes to a
 * mesh or the camera outside React's reconciler must therefore call
 * `invalidate()`, or the change is computed and never drawn: state updates, the
 * panel updates, and the 3D view silently keeps showing the old picture. That
 * is invisible in a screenshot and invisible in every other test here, because
 * the data is all correct.
 *
 * This is a source check, not a behavioural one, and its limits are worth being
 * honest about: it works at file level, so it catches "a new file mutates the
 * scene and never invalidates" and "somebody deleted the invalidate calls", but
 * not "one effect out of three in an already-compliant file forgot". It is
 * cheap insurance against the regression that would otherwise reach production
 * looking fine.
 */

import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const SCENE_DIR = join(import.meta.dirname, ".");
const APP = join(import.meta.dirname, "..", "App.tsx");

/** Writes that bypass React and therefore do not schedule a frame. */
const MUTATIONS = [
  /\.visible\s*=/,
  /\.material\s*=/,
  /camera\.position\./,
  /\.updateProjectionMatrix\(/,
  /controls\.update\(/,
  // An animation driving material properties is the sharpest case: without a
  // self-sustaining invalidate it renders one frame and freezes mid-pulse.
  /\.emissiveIntensity\s*=/,
];

function sourceFiles(): { name: string; text: string }[] {
  return readdirSync(SCENE_DIR)
    .filter((f) => /\.tsx?$/.test(f) && !f.endsWith(".test.ts"))
    .map((name) => ({ name, text: readFileSync(join(SCENE_DIR, name), "utf8") }));
}

describe("demand-mode rendering", () => {
  it("keeps the canvas on frameloop=demand", () => {
    // Reverting this silently costs 15 of 20 cores in a headless browser and
    // real power on a control-room screen that is on all day.
    expect(readFileSync(APP, "utf8")).toMatch(/frameloop=["']demand["']/);
  });

  it("makes every scene file that mutates the scene also ask for a frame", () => {
    const offenders = sourceFiles()
      .filter(({ text }) => MUTATIONS.some((re) => re.test(text)))
      .filter(({ text }) => !/invalidate\s*\(/.test(text))
      .map(({ name }) => name);

    expect(
      offenders,
      `These files write to the scene outside React but never call invalidate(), ` +
        `so their changes will be computed and never drawn: ${offenders.join(", ")}`,
    ).toEqual([]);
  });

  it("keeps the alarm pulse self-driving", () => {
    // useFrame only runs when a frame renders. In demand mode an animation
    // that does not ask for its own next frame stops after one.
    const pulse = readFileSync(join(SCENE_DIR, "Pulse.tsx"), "utf8");
    expect(pulse).toMatch(/useFrame/);
    expect(pulse).toMatch(/invalidate\(\)/);
  });

  it("still has the mutation sites this guard is meant to cover", () => {
    // If this fails the rule above has gone vacuous - the patterns no longer
    // match anything, so it would pass no matter what anyone wrote.
    const mutating = sourceFiles().filter(({ text }) =>
      MUTATIONS.some((re) => re.test(text)),
    );
    expect(mutating.length).toBeGreaterThan(0);
  });
});
