"""Read an exported scene back into arrays, so that a Python without OpenUSD can use it.

    blender --background --python read_scene.py -- scene.usdc scene.npz
"""
import json
import sys

import numpy
from pxr import Usd, UsdGeom, UsdPhysics


def read(scene, output):
    stage = Usd.Stage.Open(scene)
    cache, arrays, shapes, hinges = UsdGeom.XformCache(), {}, [], []
    for prim in stage.Traverse():
        if prim.IsA(UsdGeom.Mesh) and prim.HasAPI(UsdPhysics.CollisionAPI):
            mesh, matrix = UsdGeom.Mesh(prim), numpy.array(cache.GetLocalToWorldTransform(prim))
            points = numpy.array(mesh.GetPointsAttr().Get(), dtype=float)
            arrays[f"p{len(shapes)}"] = points @ matrix[:3, :3] + matrix[3, :3]  # USD multiplies row vectors
            arrays[f"f{len(shapes)}"] = numpy.array(mesh.GetFaceVertexIndicesAttr().Get()).reshape(-1, 3)
            shapes.append({"body": str(prim.GetParent().GetPath()),
                           "convex": UsdPhysics.MeshCollisionAPI(prim).GetApproximationAttr().Get() == "convexHull"})
        elif prim.IsA(UsdPhysics.RevoluteJoint):
            joint = UsdPhysics.RevoluteJoint(prim)
            leaf = stage.GetPrimAtPath(joint.GetBody1Rel().GetTargets()[0])
            matrix = cache.GetLocalToWorldTransform(leaf)
            turn = joint.GetLocalRot1Attr().Get()
            axis = matrix.TransformDir(type(matrix.ExtractTranslation())(*turn.Transform(type(turn.imaginary)(0, 0, 1))))
            hinges.append({
                "leaf": str(leaf.GetPath()), "door": str(joint.GetBody0Rel().GetTargets()[0]),
                "entity_id": leaf.GetParent().GetAttribute("luxdata:entityId").Get(),
                "pivot": list(matrix.Transform(type(matrix.ExtractTranslation())(*joint.GetLocalPos1Attr().Get()))),
                "axis": list(axis), "lower_deg": joint.GetLowerLimitAttr().Get(), "upper_deg": joint.GetUpperLimitAttr().Get(),
                "density": UsdPhysics.MassAPI(leaf).GetDensityAttr().Get()})
    numpy.savez(output, info=json.dumps({"shapes": shapes, "hinges": hinges}), **arrays)


if __name__ == "__main__":
    read(*sys.argv[sys.argv.index("--") + 1:])
