/**
 * Pulling Revit identity out of a loaded GLB.
 *
 * This is where the whole 3D view once turned grey. Revit writes
 * `011_エルボ Common [17293320]` into the FBX and it survives into the GLB
 * intact - but GLTFLoader runs every node name through
 * `PropertyBinding.sanitizeNodeName`, which strips `[`, `]`, `.` and `/` because
 * they are reserved for animation property paths. By the time a Mesh exists the
 * name reads `011_エルボ_Common_17293320`, a bracket-matching regex finds
 * nothing, and every asset silently falls back to the unmapped colour.
 */

import { describe, expect, it } from "vitest";
import * as THREE from "three";
import { elementIdFromName, identityOf } from "./Model";

describe("elementIdFromName", () => {
  it("reads the bracketed id Revit writes into the FBX", () => {
    expect(elementIdFromName("011_エルボ Common [17293320]")).toBe(17293320);
  });

  it("reads the id back after three.js has sanitised the name", () => {
    // The spelling that actually arrives in the browser.
    expect(elementIdFromName("011_エルボ_Common_17293320")).toBe(17293320);
  });

  it("does not mistake a family name ending in a number for an id", () => {
    // Type names carry capacities: `9.0kW` sanitises to `..._9`. Treating that
    // as an ElementId would bind geometry to whatever asset owns id 9.
    expect(elementIdFromName("07061_EHP_ビルマルチ室外機_9")).toBeNull();
    expect(elementIdFromName("Pipe_450")).toBeNull();
  });

  it("returns null when there is no id at all", () => {
    expect(elementIdFromName("RootNode")).toBeNull();
    expect(elementIdFromName("")).toBeNull();
  });

  it("prefers the bracketed form when both could match", () => {
    expect(elementIdFromName("thing_99999 [17293320]")).toBe(17293320);
  });
});

describe("identityOf", () => {
  it("reads the stamped extras first", () => {
    // `glb_stamp.py` writes these; GLTFLoader copies glTF `extras` straight
    // into userData, which is why stamping survives the name rewriting.
    const mesh = new THREE.Mesh();
    mesh.name = "whatever";
    mesh.userData = { elementId: 17293320, uniqueId: "706c1fe4-abc" };
    expect(identityOf(mesh)).toEqual({
      elementId: 17293320,
      uniqueId: "706c1fe4-abc",
    });
  });

  it("falls back to the node name on an unstamped GLB", () => {
    const mesh = new THREE.Mesh();
    mesh.name = "011_エルボ_Common_17293320";
    expect(identityOf(mesh)).toEqual({ elementId: 17293320, uniqueId: null });
  });

  it("walks up to the parent that carries the identity", () => {
    // Revit families arrive as a group of meshes under one named node.
    const parent = new THREE.Object3D();
    parent.userData = { elementId: 17293320, uniqueId: "706c1fe4-abc" };
    const child = new THREE.Mesh();
    child.name = "part_1";
    parent.add(child);
    expect(identityOf(child).elementId).toBe(17293320);
  });

  it("returns nulls for geometry with no identity anywhere", () => {
    // Walls and slabs: context geometry that is deliberately not selectable.
    const mesh = new THREE.Mesh();
    mesh.name = "Wall";
    expect(identityOf(mesh)).toEqual({ elementId: null, uniqueId: null });
  });

  it("keeps a uniqueId even when the elementId has to come from the name", () => {
    const mesh = new THREE.Mesh();
    mesh.name = "pipe_17293320";
    mesh.userData = { uniqueId: "706c1fe4-abc" };
    expect(identityOf(mesh)).toEqual({
      elementId: 17293320,
      uniqueId: "706c1fe4-abc",
    });
  });
});
