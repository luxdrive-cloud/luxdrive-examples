"""Copy a scene and add pieces of furniture to it, then read the copy back. Runs inside Blender.

    blender --background --python furnish_writer.py -- scene.usdc pieces.npz furnished.usdc result.json
"""
import json
import sys
from pathlib import Path

import numpy
from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics

sys.path.insert(0, str(Path(__file__).parent))
from usd_writer import _identify, _mesh, check  # noqa: E402

if __name__ == "__main__":
    scene, package, output, result = sys.argv[sys.argv.index("--") + 1:]
    data = numpy.load(package, allow_pickle=False)
    info = json.loads(str(data["info"]))
    Sdf.Layer.FindOrOpen(scene).Export(output)
    stage = Usd.Stage.Open(output)
    UsdGeom.Scope.Define(stage, "/World/Furniture")
    for index, part in enumerate(info["parts"]):
        path = f"/World/Furniture/{part['prim']}"
        prim = UsdGeom.Xform.Define(stage, path)
        prim.AddTranslateOp().Set(Gf.Vec3d(*part["origin"]))
        _identify(prim.GetPrim(), {"entity_id": part["entity_id"], "name": part["kind"], "class": part["kind"]})
        prim.GetPrim().CreateAttribute("luxdata:kind", Sdf.ValueTypeNames.String, custom=True).Set(part["kind"])
        prim.GetPrim().CreateAttribute("luxdata:valueSource", Sdf.ValueTypeNames.String, custom=True).Set("assumed")
        prim.GetPrim().CreateAttribute("luxdata:sizeM", Sdf.ValueTypeNames.Float3, custom=True).Set(Gf.Vec3f(*part["size_m"]))
        _mesh(stage, f"{path}/Shape", data[f"p{index}"], data[f"f{index}"], part["kind"], UsdPhysics.Tokens.convexDecomposition)
    stage.GetRootLayer().documentation += f" Furniture added at random by {info['generator']}."
    stage.GetRootLayer().Save()
    found = check(Path(output), info)
    Path(result).write_text(json.dumps(found), encoding="utf-8")
