import { useEffect, useRef } from "react";
import { useThree } from "@react-three/fiber";
import * as THREE from "three";
import type { SceneStats } from "./Model";

export interface CameraRequest {
  bounds: NonNullable<SceneStats["bounds"]>;
  /** Framing margin. ~1.6 for an overview, ~3 to sit back from a small object. */
  margin: number;
  /** Bumped by the caller. The fit runs on this, never on bounds changing. */
  token: number;
}

/**
 * Moves the camera when asked, and only then.
 *
 * Driven by a token rather than by the bounds, because bounds change on every
 * visibility pass: re-framing whenever they moved would wrestle the camera
 * away from somebody who is mid-orbit.
 */
export function CameraFit({ request }: { request: CameraRequest | null }) {
  const camera = useThree((state) => state.camera);
  const invalidate = useThree((state) => state.invalidate);
  const controls = useThree((state) => state.controls) as
    | { target: THREE.Vector3; update: () => void }
    | null;
  const lastToken = useRef(-1);

  useEffect(() => {
    if (!request || request.token === lastToken.current) return;
    const { bounds, margin } = request;

    lastToken.current = request.token;

    const center = new THREE.Vector3(...bounds.center);
    const perspective = camera as THREE.PerspectiveCamera;
    const fov = ((perspective.fov ?? 45) * Math.PI) / 180;

    // A 100 mm pipe has a radius near zero; without a floor the camera would
    // end up inside it.
    const radius = Math.max(bounds.radius, 0.35);
    const distance = (radius * margin) / Math.sin(fov / 2);

    // Keep the direction the user is already looking from; only the distance
    // and the pivot move. A re-frame that also spins the view is disorienting.
    const direction = camera.position
      .clone()
      .sub(controls?.target ?? new THREE.Vector3())
      .normalize();
    if (direction.lengthSq() < 1e-6) direction.set(1, 0.7, 1).normalize();

    camera.position.copy(center).addScaledVector(direction, distance);
    perspective.far = Math.max(2000, distance * 6);
    perspective.near = Math.max(0.02, distance / 8000);
    perspective.updateProjectionMatrix();

    if (controls) {
      controls.target.copy(center);
      controls.update();
    } else {
      camera.lookAt(center);
    }

    // The canvas renders on demand, so moving the camera is not enough - the
    // new viewpoint has to be asked for or it is never drawn.
    invalidate();
  }, [request, camera, controls, invalidate]);

  return null;
}
