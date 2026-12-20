import { useFrame, useThree } from "@react-three/fiber";
import { useRef } from "react";
import * as THREE from "three";

/**
 * Makes unacknowledged alarms breathe, so the eye finds them.
 *
 * PRD S1 step 3 asks for a pulse on the alarmed equipment. A static red mesh in
 * a scene of five thousand objects does not catch attention the way movement
 * does, which is the entire reason control rooms use flashing.
 *
 * **It drives its own frames.** The canvas runs `frameloop="demand"`, so a
 * `useFrame` here would only tick when something else happened to request a
 * render. Calling `invalidate()` each frame keeps the loop alive - and only
 * while there is an unacknowledged alarm to pulse. That bounds the cost to
 * exactly the situation where a live screen is what you want: an idle plant
 * renders about once a second, an alarmed one renders continuously until
 * somebody acknowledges it.
 */
const PERIOD_SEC = 1.1;
const MIN = 0.25;
const MAX = 1.0;

export function Pulse({
  materials,
  active,
}: {
  /** The alarm materials to animate; emissive intensity is what moves. */
  materials: THREE.MeshStandardMaterial[];
  /** Whether anything is currently unacknowledged. */
  active: boolean;
}) {
  const invalidate = useThree((state) => state.invalidate);
  const restored = useRef(false);

  useFrame(({ clock }) => {
    if (!active) {
      // Settle back to full brightness once, then stop asking for frames.
      if (!restored.current) {
        for (const material of materials) material.emissiveIntensity = MAX;
        restored.current = true;
        invalidate();
      }
      return;
    }
    restored.current = false;

    const phase = (Math.sin((clock.elapsedTime / PERIOD_SEC) * Math.PI * 2) + 1) / 2;
    const intensity = MIN + (MAX - MIN) * phase;
    for (const material of materials) material.emissiveIntensity = intensity;

    // Demand mode: ask for the next frame, or this is the last one.
    invalidate();
  });

  return null;
}
