import { useEffect, useMemo } from "react";
import * as THREE from "three";
import { useThree } from "@react-three/fiber";
import { toSceneBox } from "../model/rooms";
import type { Vec3 } from "../model/types";

/**
 * The selected room's extent, drawn as a wireframe box.
 *
 * A room has no mesh. Revit models it as a bounded volume with a name and an
 * area, and the FBX export carries nothing for it at all - so "show me this
 * room" cannot be answered by highlighting geometry the way selecting a pump
 * is. Flying the camera alone does not answer it either: it tells you roughly
 * where, and says nothing about where the room ends.
 *
 * One `Box3Helper`, one draw call, and it is removed the moment the selection
 * clears. Deliberately not depth-tested: a room boundary is a piece of
 * annotation about the building, and burying it inside the slab it describes
 * would make it useless exactly when the floor above is switched on.
 */
export function RoomBox({
  box,
  color = "#38bdf8",
}: {
  box: { min: Vec3; max: Vec3 } | null;
  color?: string;
}) {
  const { invalidate } = useThree();

  const helper = useMemo(() => {
    if (!box) return null;
    const scene = toSceneBox(box);
    const bounds = new THREE.Box3(
      new THREE.Vector3(...scene.min),
      new THREE.Vector3(...scene.max),
    );
    const made = new THREE.Box3Helper(bounds, new THREE.Color(color));
    const material = made.material as THREE.LineBasicMaterial;
    material.depthTest = false;
    material.transparent = true;
    material.opacity = 0.9;
    // Drawn after everything else so "no depth test" does not also mean
    // "behind whatever happened to render later".
    made.renderOrder = 999;
    return made;
  }, [box, color]);

  // `frameloop="demand"` renders only when something asks. Appearing and
  // disappearing both count.
  useEffect(() => {
    invalidate();
    return () => {
      invalidate();
    };
  }, [helper, invalidate]);

  useEffect(() => {
    return () => {
      helper?.geometry.dispose();
    };
  }, [helper]);

  if (!helper) return null;
  return <primitive object={helper} />;
}
