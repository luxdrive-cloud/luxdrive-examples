"""Write the parts of a storey as an OpenUSD scene, then open the file again and check it.

    blender --background --python usd_writer.py -- parts.npz scene.usdc result.json

Needs `pxr` and numpy and nothing else of luxdata: Blender ships both, and an interpreter with usd-core works too.
"""
import json
import math
import sys
from collections import Counter
from pathlib import Path

import numpy
from pxr import Gf, Sdf, Tf, Usd, UsdGeom, UsdPhysics, UsdSemantics, Vt

COLOURS = {
    "Wall": (0.80, 0.80, 0.78), "Slab": (0.62, 0.62, 0.62), "Covering": (0.86, 0.84, 0.78), "Door": (0.55, 0.36, 0.22),
    "Ground": (0.45, 0.47, 0.45), "Window": (0.55, 0.72, 0.85), "Plate": (0.55, 0.72, 0.85), "Column": (0.50, 0.52, 0.58), "Stair": (0.70, 0.66, 0.60),
}
# Added furniture (luxdata.furnish), as made up as the colours above.
COLOURS.update({"desk": (0.62, 0.48, 0.32), "chair": (0.25, 0.27, 0.30), "cabinet": (0.76, 0.77, 0.79), "shelf": (0.58, 0.45, 0.30),
                "box": (0.72, 0.58, 0.40), "bin": (0.30, 0.30, 0.30), "divider": (0.45, 0.55, 0.60)})
OTHER_COLOUR = (0.70, 0.70, 0.72)


def write(package: Path, output: Path) -> dict:
    data = numpy.load(package, allow_pickle=False)
    info = json.loads(str(data["info"]))
    stage = Usd.Stage.CreateNew(str(output))
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    UsdPhysics.SetStageKilogramsPerUnit(stage, 1.0)
    stage.GetRootLayer().documentation = f"{info['title']}. Written by {info['generator']}."
    world = UsdGeom.Xform.Define(stage, "/World")
    stage.SetDefaultPrim(world.GetPrim())
    physics = UsdPhysics.Scene.Define(stage, "/World/PhysicsScene")
    physics.CreateGravityDirectionAttr(Gf.Vec3f(0, 0, -1))
    physics.CreateGravityMagnitudeAttr(9.81)

    # The building's own tree, as IFC has it: site, building, storey; what stands on the storey under Elements.
    storey = info.get("storey") or {}
    UsdGeom.Xform.Define(stage, "/World/Site")
    UsdGeom.Xform.Define(stage, "/World/Site/Building")
    UsdGeom.Scope.Define(stage, "/World/Site/Building/Storeys")
    floor = UsdGeom.Xform.Define(stage, "/World/Site/Building/Storeys/"
                                 + Tf.MakeValidIdentifier(storey.get("name") or storey.get("space_id") or "Storey"))
    if storey.get("space_id"):
        floor.GetPrim().CreateAttribute("luxdata:spaceId", Sdf.ValueTypeNames.String, custom=True).Set(storey["space_id"])
    if storey.get("name"):
        floor.GetPrim().SetDisplayName(storey["name"])
    elements = f"{floor.GetPath()}/Elements"
    UsdGeom.Scope.Define(stage, elements)

    origins, shapes, leaves = {}, {}, []
    for index, part in enumerate(info["parts"]):
        group = f"{elements}/{part['class']}"
        if not stage.GetPrimAtPath(group):
            UsdGeom.Scope.Define(stage, group)
        path = f"{group}/{part['prim']}"
        origin = Gf.Vec3d(*part["origin"])
        points, faces = data[f"p{index}"], data[f"f{index}"]
        if "leaf" in part:
            _leaf(stage, path, origins[path], origin, part, points, faces, info)
            leaves.append((f"{path}/Leaf{part['leaf']}", part))
            continue
        origins[path] = origin
        prim = UsdGeom.Xform.Define(stage, path)
        prim.AddTranslateOp().Set(origin)
        _identify(prim.GetPrim(), part)
        if len(faces):
            _mesh(stage, f"{path}/Shape", points, faces, part["class"], UsdPhysics.Tokens.none)
            shapes[part["entity_id"]] = f"{path}/Shape"
    ground = info.get("ground")
    if ground:
        # Not from the model: something to stand on outside the building, just under the storey's floor.
        (x0, y0), (x1, y1), z = ground["low_m"], ground["high_m"], ground["z_m"]
        holder = UsdGeom.Xform.Define(stage, "/World/Ground")
        holder.GetPrim().CreateAttribute("luxdata:synthetic", Sdf.ValueTypeNames.Bool, custom=True).Set(True)
        holder.GetPrim().CreateAttribute("luxdata:heightSource", Sdf.ValueTypeNames.Token, custom=True).Set("assumed")
        UsdSemantics.LabelsAPI.Apply(holder.GetPrim(), "class").CreateLabelsAttr(["Ground"])
        _mesh(stage, "/World/Ground/Shape", numpy.array([[x0, y0, z], [x1, y0, z], [x1, y1, z], [x0, y1, z]], dtype=numpy.float32),
              numpy.array([[0, 1, 2], [0, 2, 3]], dtype=numpy.int32), "Ground", UsdPhysics.Tokens.none)
    # A leaf is drawn inside its frame and inside the opening of the wall it stands in, so it must not collide with
    # either: PhysX holds a leaf that touches them a few degrees short of shut. The joint's collisionEnabled does
    # not do it, because the door is not a rigid body. Everything else still stops the leaf.
    for path, part in leaves:
        apart = [shapes[key] for key in [part["entity_id"], *part.get("hosts", [])] if key in shapes]
        if apart:
            UsdPhysics.FilteredPairsAPI.Apply(stage.GetPrimAtPath(path)).CreateFilteredPairsRel().SetTargets(apart)
    stage.GetRootLayer().Save()
    return check(output, info)


def _identify(prim, part):
    prim.CreateAttribute("luxdata:entityId", Sdf.ValueTypeNames.String, custom=True).Set(part["entity_id"])
    if part["name"]:
        prim.SetDisplayName(part["name"])
    UsdSemantics.LabelsAPI.Apply(prim, "class").CreateLabelsAttr([part["class"]])


def _mesh(stage, path, points, faces, kind, approximation):
    """One mesh both to look at and to collide with; `approximation` says what a simulator makes of it."""
    mesh = UsdGeom.Mesh.Define(stage, path)
    mesh.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(points))
    mesh.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(faces.reshape(-1)))
    mesh.CreateFaceVertexCountsAttr(Vt.IntArray(len(faces), 3))
    mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    # One normal a face: the shapes are flat-sided, and a polygon mesh without normals fails Isaac Sim's asset
    # validator (NormalsExistChecker). A triangle without an area gets the up axis, never a zero vector.
    corners = numpy.asarray(points, dtype=numpy.float64)[faces]
    normals = numpy.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    lengths = numpy.linalg.norm(normals, axis=1)
    flat = lengths < 1e-12
    normals[flat], lengths[flat] = (0.0, 0.0, 1.0), 1.0
    mesh.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy((normals / lengths[:, None]).astype(numpy.float32)))
    mesh.SetNormalsInterpolation(UsdGeom.Tokens.uniform)
    mesh.CreateDoubleSidedAttr(True)
    mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(mesh.GetPointsAttr().Get()))
    mesh.CreateDisplayColorAttr([Gf.Vec3f(*COLOURS.get(kind, OTHER_COLOUR))])
    UsdPhysics.CollisionAPI.Apply(mesh.GetPrim())
    UsdPhysics.MeshCollisionAPI.Apply(mesh.GetPrim()).CreateApproximationAttr(approximation)


def _leaf(stage, door, door_origin, pivot, part, points, faces, info):
    """A body of its own, its origin on the hinge, joined to the door by a revolute joint."""
    path = f"{door}/Leaf{part['leaf']}"
    body = UsdGeom.Xform.Define(stage, path)
    body.AddTranslateOp().Set(pivot - door_origin)
    UsdPhysics.RigidBodyAPI.Apply(body.GetPrim())
    UsdPhysics.MassAPI.Apply(body.GetPrim()).CreateDensityAttr(info["leaf_density"])
    body.GetPrim().CreateAttribute("luxdata:densitySource", Sdf.ValueTypeNames.Token, custom=True).Set("assumed")
    body.GetPrim().CreateAttribute("luxdata:assumedGap", Sdf.ValueTypeNames.Double, custom=True).Set(info["leaf_gap"])
    _mesh(stage, f"{path}/Shape", points, faces, part["class"], UsdPhysics.Tokens.convexHull)

    joint = UsdPhysics.RevoluteJoint.Define(stage, f"{door}/Hinge{part['leaf']}")
    joint.CreateBody0Rel().SetTargets([door])
    joint.CreateBody1Rel().SetTargets([path])
    joint.CreateCollisionEnabledAttr(False)  # some leaves are drawn partly inside their frame
    joint.CreateAxisAttr(UsdPhysics.Tokens.z)
    # The joint turns about its own Z, so its frame is turned to bring that Z onto the hinge's axis.
    turn = Gf.Quatf(Gf.Rotation(Gf.Vec3d(0, 0, 1), Gf.Vec3d(*part["joint"]["axis"])).GetQuat())
    joint.CreateLocalPos0Attr(Gf.Vec3f(pivot - door_origin))
    joint.CreateLocalPos1Attr(Gf.Vec3f(0, 0, 0))
    joint.CreateLocalRot0Attr(turn)
    joint.CreateLocalRot1Attr(turn)
    joint.CreateLowerLimitAttr(math.degrees(part["joint"]["lower_rad"]))
    joint.CreateUpperLimitAttr(round(math.degrees(part["joint"]["upper_rad"]), 2))
    joint.GetPrim().CreateAttribute("luxdata:upperLimitSource", Sdf.ValueTypeNames.Token, custom=True).Set(
        part["joint"]["upper_source"])


def check(output: Path, info: dict) -> dict:
    """What the written file holds, read back from disk."""
    stage = Usd.Stage.Open(str(output))
    found, joints, problems, mapping = Counter(), 0, [], []
    for prim in stage.Traverse():
        attribute = prim.GetAttribute("luxdata:entityId")
        if attribute and attribute.HasAuthoredValue():
            found[attribute.Get()] += 1
            mapping.append({"entity_id": attribute.Get(), "part_key": None, "prim_path": str(prim.GetPath())})
        elif prim.HasAPI(UsdPhysics.RigidBodyAPI):  # a leaf: a part of the door above it, not an object of its own
            owner = prim.GetParent().GetAttribute("luxdata:entityId")
            mapping.append({"entity_id": owner.Get() if owner else None, "part_key": prim.GetName(),
                            "prim_path": str(prim.GetPath())})
        if prim.IsA(UsdPhysics.RevoluteJoint):
            joints += 1
            problems += _joint_problems(stage, UsdPhysics.RevoluteJoint(prim))
    wanted = {part["entity_id"] for part in info["parts"]}
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_]).ComputeWorldBound(
        stage.GetPrimAtPath("/World/Site")).ComputeAlignedRange()  # the model's own extent, without the ground
    return {
        "usd_version": ".".join(str(v) for v in Usd.GetVersion()),
        "objects": sum(found.values()),
        # Not an object of the model, and counted nowhere above: see scene.ground_of.
        "ground": info.get("ground"),
        "objects_missing": sorted(wanted - set(found)),
        "objects_twice": sorted(e for e, n in found.items() if n > 1),
        "joints": joints,
        "joint_problems": problems,
        "bounds_m": [[round(v, 3) for v in bounds.GetMin()], [round(v, 3) for v in bounds.GetMax()]],
        "validation": validation(stage),
        # Which prim each object of the dataset became, and each moving part of it: the way back from a simulator.
        "mapping": mapping,
    }


def _joint_problems(stage, joint) -> list:
    """The two bodies must see the hinge in the same place, or a simulator snaps the leaf there."""
    cache, ends = UsdGeom.XformCache(), []
    for body, position in ((joint.GetBody0Rel(), joint.GetLocalPos0Attr()), (joint.GetBody1Rel(), joint.GetLocalPos1Attr())):
        prim = stage.GetPrimAtPath(body.GetTargets()[0])
        ends.append(cache.GetLocalToWorldTransform(prim).Transform(Gf.Vec3d(position.Get())))
    apart = (ends[0] - ends[1]).GetLength()
    return [f"{joint.GetPath()}: its two ends are {apart:.4f} m apart"] if apart > 1e-3 else []


def validation(stage) -> dict:
    """OpenUSD's own validators, every one this build has."""
    from pxr import UsdValidation

    validators = UsdValidation.ValidationRegistry().GetOrLoadAllValidators()
    errors = UsdValidation.ValidationContext(validators).Validate(stage)
    listed = [{"name": str(e.GetName()), "message": e.GetMessage()[:300]} for e in errors]
    return {"validators": len(validators), "problems": len(listed), "by_name": dict(Counter(e["name"] for e in listed)),
            "first": listed[:20]}


if __name__ == "__main__":
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    outcome = write(Path(arguments[0]), Path(arguments[1]))
    Path(arguments[2]).write_text(json.dumps(outcome, ensure_ascii=False, indent=2), encoding="utf-8")
