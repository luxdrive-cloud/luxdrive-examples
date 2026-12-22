"""Render the views of a scene, label them, and check the labels against rays cast without the renderer.

    blender --background --python render_views.py -- scene.usdc job.json folder views.json

Runs inside Blender. The colour image is rendered with many samples a pixel. Depth and object index come from a second
render with one ray through the centre of each pixel, so that no pixel mixes two objects.
"""
import json
import math
import sys
import time
from pathlib import Path

import bpy
import mathutils
import numpy
import OpenImageIO as oiio
from mathutils.bvhtree import BVHTree
from pxr import Usd, UsdGeom, UsdPhysics

sys.path.insert(0, str(Path(__file__).parent))
import pinhole  # noqa: E402

LEVELS = (-0.5, 0.0, 0.5)  # heights around the camera at which it needs room
CHECKED_PIXELS = 400
FLOOR_M = 0.2  # how far the floor may lie from the room's own level


def load(path, open_doors):
    """Triangles of every object in the map frame, with the leaves of hinged doors turned open."""
    stage, cache = Usd.Stage.Open(path), UsdGeom.XformCache()
    turns = {}
    for prim in stage.Traverse():
        if prim.IsA(UsdPhysics.RevoluteJoint) and open_doors:
            joint = UsdPhysics.RevoluteJoint(prim)
            leaf = joint.GetBody1Rel().GetTargets()[0]
            matrix = cache.GetLocalToWorldTransform(stage.GetPrimAtPath(leaf))
            axis = matrix.TransformDir(type(matrix.ExtractTranslation())(
                *joint.GetLocalRot1Attr().Get().Transform(type(joint.GetLocalPos1Attr().Get())(0, 0, 1))))
            turns[str(leaf)] = (numpy.array(matrix.ExtractTranslation()), numpy.array(mathutils.Matrix.Rotation(
                math.radians(joint.GetUpperLimitAttr().Get()), 3, mathutils.Vector(axis))))
    objects = {}
    for prim in stage.Traverse():
        if not prim.IsA(UsdGeom.Mesh):
            continue
        if prim.GetParent().GetAttribute("luxdata:synthetic").Get():
            continue  # the ground under the storey: not an object of the model, and nothing to label
        mesh, matrix = UsdGeom.Mesh(prim), numpy.array(cache.GetLocalToWorldTransform(prim))
        points = numpy.array(mesh.GetPointsAttr().Get(), dtype=float) @ matrix[:3, :3] + matrix[3, :3]
        body = str(prim.GetParent().GetPath())
        if body in turns:
            pivot, turn = turns[body]
            points = (points - pivot) @ turn.T + pivot
        owner = prim
        while not owner.GetAttribute("luxdata:entityId").HasAuthoredValue():
            owner = owner.GetParent()
        kind = owner.GetAttribute("luxdata:kind")  # furniture added by luxdata.furnish names what it is
        entity = objects.setdefault(owner.GetAttribute("luxdata:entityId").Get(), {
            "meshes": [], "class": kind.Get() if kind and kind.HasAuthoredValue() else str(owner.GetParent().GetName())})
        entity["meshes"].append((points, numpy.array(mesh.GetFaceVertexIndicesAttr().Get()).reshape(-1, 3),
                                 tuple(mesh.GetDisplayColorAttr().Get()[0])))
    for index, entity_id in enumerate(sorted(objects), start=1):
        objects[entity_id]["index"] = index
        objects[entity_id]["triangles"] = numpy.concatenate([p[f] for p, f, _ in objects[entity_id]["meshes"]])
    return objects


def build(objects, lamps, job):
    """The same triangles as Blender objects, plain materials, lamps, and a render set up for this machine."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    materials = {}
    for entity_id, thing in objects.items():
        for points, faces, colour in thing["meshes"]:
            mesh = bpy.data.meshes.new(entity_id[-40:])
            mesh.from_pydata(points.tolist(), [], faces.tolist())
            if colour not in materials:
                material = materials[colour] = bpy.data.materials.new(str(colour))
                if not material.node_tree:
                    material.use_nodes = True
                shader = next(n for n in material.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
                shader.inputs["Base Color"].default_value = (*colour, 1)
                shader.inputs["Roughness"].default_value = 0.7
            mesh.materials.append(materials[colour])
            obj = bpy.data.objects.new(entity_id[-40:], mesh)
            obj.pass_index = thing["index"]
            scene.collection.objects.link(obj)
    for lamp in lamps:
        light = bpy.data.lights.new("lamp", "POINT")
        light.energy, light.shadow_soft_size = 4.0 * max(4.0, min(lamp["area"], 60.0)), 0.15
        obj = bpy.data.objects.new("lamp", light)
        obj.location = (lamp["x"], lamp["y"], max(lamp["floor"] + 1.8, min(lamp["ceiling"], lamp["floor"] + 3.5) - 0.6))
        obj.visible_camera = False
        scene.collection.objects.link(obj)
    world = scene.world = bpy.data.worlds.new("sky")
    if not world.node_tree:
        world.use_nodes = True
    background = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
    background.inputs["Color"].default_value, background.inputs["Strength"].default_value = (0.75, 0.85, 1.0, 1), 0.6

    camera = job["camera"]
    data = bpy.data.cameras.new("camera")
    data.sensor_fit, data.angle, data.clip_start, data.clip_end = "HORIZONTAL", 2 * math.atan(camera["width"] / 2 / camera["fx"]), 0.01, 1000
    scene.camera = bpy.data.objects.new("camera", data)
    scene.collection.objects.link(scene.camera)
    render = scene.render
    render.engine = "CYCLES"
    render.resolution_x, render.resolution_y, render.resolution_percentage = camera["width"], camera["height"], 100
    render.use_persistent_data = True
    scene.cycles.seed, scene.cycles.max_bounces = 0, 4
    scene.cycles.denoising_use_gpu = False  # on a 4 GB card it was slower than the processor
    device = "CPU"
    if job["device"] != "cpu":
        preferences = bpy.context.preferences.addons["cycles"].preferences
        for kind in ("OPTIX", "CUDA"):
            try:
                preferences.compute_device_type = kind
                preferences.get_devices()
            except TypeError:
                continue
            if any(d.type == kind for d in preferences.devices):
                for d in preferences.devices:
                    d.use = d.type == kind
                scene.cycles.device, device = "GPU", f"{kind}: " + next(d.name for d in preferences.devices if d.type == kind)
                break
        if device == "CPU" and job["device"] == "gpu":
            raise SystemExit("Blender found no graphics card it can render on")
    scene.view_settings.view_transform = "Standard"
    layer = scene.view_layers[0]
    layer.use_pass_z = layer.use_pass_object_index = True
    return scene, device


def shoot(scene, matrix, samples, temporary, filter_width):
    """Render once: a colour image to the file, or with one sample the depth and the object index as arrays."""
    blender = matrix.copy()
    blender[:3, 1] *= -1  # Blender's camera has Y up and looks along -Z
    blender[:3, 2] *= -1
    scene.camera.matrix_world = mathutils.Matrix(blender.tolist())
    scene.cycles.samples, scene.cycles.use_adaptive_sampling, scene.cycles.use_denoising = samples, False, samples > 1
    scene.cycles.pixel_filter_type, scene.cycles.filter_width = ("BLACKMAN_HARRIS", 1.5) if samples > 1 else ("BOX", filter_width)
    settings = scene.render.image_settings
    if samples > 1:
        settings.file_format = "PNG"
        settings.color_mode, settings.color_depth = "RGB", "8"
    else:
        if hasattr(settings, "media_type"):
            settings.media_type = "MULTI_LAYER_IMAGE"
        settings.file_format, settings.color_depth = "OPEN_EXR_MULTILAYER", "32"
    scene.render.filepath, scene.render.use_file_extension = str(temporary), False
    bpy.ops.render.render(write_still=True)
    if samples > 1:
        return None
    if hasattr(settings, "media_type"):
        settings.media_type = "IMAGE"
    # Every pass is an image of its own in the file.
    source, passes = oiio.ImageInput.open(str(temporary)), {}
    while source.seek_subimage(len(passes), 0):
        spec = source.spec()
        passes[spec.channelnames[0].lower()] = source.read_image(len(passes), 0, 0, spec.nchannels, oiio.FLOAT)
    source.close()
    return tuple(next(v for k, v in passes.items() if f".{name}." in k)[:, :, 0] for name in ("depth", "object index"))


def write_png(path, array):
    height, width = array.shape
    out = oiio.ImageOutput.create(str(path))
    out.open(str(path), oiio.ImageSpec(width, height, 1, oiio.UINT16))
    out.write_image(array.astype(numpy.uint16)[:, :, None])
    out.close()


def lidar(tree, owners, matrix, spec):
    """One turn of an ideal scanner at the camera, level with it: every ray exact, none lost. Points in the camera frame."""
    azimuth = numpy.radians(numpy.arange(spec["columns"]) * 360.0 / spec["columns"])
    elevation = numpy.radians(numpy.linspace(spec["lowest_deg"], spec["highest_deg"], spec["rings"]))
    a, e = (g.reshape(-1) for g in numpy.meshgrid(azimuth, elevation, indexing="xy"))
    rays = numpy.stack([numpy.sin(a) * numpy.cos(e), -numpy.sin(e), numpy.cos(a) * numpy.cos(e)], axis=1)
    origin, world = mathutils.Vector(matrix[:3, 3]), rays @ matrix[:3, :3].T
    rings = numpy.repeat(numpy.arange(spec["rings"]), spec["columns"])
    points, indices, kept = [], [], []
    for n, ray in enumerate(world):
        _, _, face, distance = tree.ray_cast(origin, mathutils.Vector(ray), spec["range_m"])
        if face is not None:
            points.append(rays[n] * distance)
            indices.append(owners[face])
            kept.append(rings[n])
    return numpy.array(points, dtype=numpy.float32).reshape(-1, 3), numpy.array(indices, dtype=numpy.uint16), numpy.array(kept, dtype=numpy.uint8)


def main(scene_path, job_path, folder, result_path):
    job, folder = json.loads(Path(job_path).read_text(encoding="utf-8")), Path(folder)
    camera, objects, started = job["camera"], load(scene_path, job["open_doors"]), time.time()
    by_index = {o["index"]: o for o in objects.values()}
    ordered = sorted(objects.values(), key=lambda o: o["index"])
    corners = numpy.concatenate([o["triangles"] for o in ordered])
    owners = numpy.repeat([o["index"] for o in ordered], [len(o["triangles"]) for o in ordered])
    tree = BVHTree.FromPolygons(corners.reshape(-1, 3).tolist(), numpy.arange(len(corners) * 3).reshape(-1, 3).tolist(), all_triangles=True)

    def has_room(place):
        # A room's outline can span a void, such as an atrium's, where nothing would carry a robot.
        eye = mathutils.Vector((place["x"], place["y"], place["floor"] + job["height_m"]))
        ground = tree.ray_cast(eye, mathutils.Vector((0, 0, -1)), job["height_m"] + FLOOR_M)[0]
        if ground is None or ground.z > place["floor"] + FLOOR_M:
            return False  # a void, or a table
        place["floor"] = ground.z  # a room's level in the model can be the raw slab's, below the finished floor
        for level in LEVELS:
            hit = tree.find_nearest(mathutils.Vector((place["x"], place["y"], place["floor"] + job["height_m"] + level)), job["clearance_m"])
            if hit[0] is not None:
                return False
        return True

    free = [p for p in job["places"] if has_room(p)]
    chosen = pinhole.spread(free, job["views"])
    scene, device = build(objects, job["lamps"], job)
    for name in ("rgb", "depth", "index", *(["lidar"] if job["lidar"] else [])):
        (folder / name).mkdir(exist_ok=True)
    trees, views, errors, wrong, stray, checked = {}, [], [], 0, 0, 0
    seconds = {"prepare": time.time() - started, "rgb": 0.0, "depth_and_index": 0.0, "labels": 0.0, "lidar": 0.0, "check": 0.0}
    random = numpy.random.default_rng(0)
    poses = [pinhole.camera_to_map(p["x"], p["y"], p["floor"] + job["height_m"], p["yaw"]) for p in chosen]
    at = time.time()
    for number, matrix in enumerate(poses):
        shoot(scene, matrix, job["samples"], folder / "rgb" / f"{number:05d}.png", None)
    seconds["rgb"] = time.time() - at
    for number, (place, matrix) in enumerate(zip(chosen, poses)):
        files = {"rgb": f"rgb/{number:05d}.png", "depth": f"depth/{number:05d}.png", "index": f"index/{number:05d}.png"}
        at = time.time()
        temporary = folder / "_passes.exr"
        depth, index = shoot(scene, matrix, 1, temporary, 0.01)
        index = numpy.rint(index).astype(int)
        depth = numpy.where((index > 0) & (depth < 65.535), depth, 0.0)  # 0: nothing there, or beyond 16 bits of millimetres
        write_png(folder / files["depth"], numpy.rint(depth * 1000))
        write_png(folder / files["index"], index)
        seconds["depth_and_index"] += time.time() - at

        at, found, inverse = time.time(), [], numpy.linalg.inv(matrix)
        for i in numpy.unique(index[index > 0]):
            visible = index == i
            triangles = by_index[int(i)]["triangles"] @ inverse[:3, :3].T + inverse[:3, 3]
            whole = pinhole.outline(triangles, camera)
            stray += int((visible & ~whole).sum())
            pixels = int(visible.sum())
            found.append({"index": int(i), "box": pinhole.box_of(visible), "pixels": pixels,
                          "share": round(pixels / max(pixels, int((whole | visible).sum())), 4)})
        seconds["labels"] += time.time() - at

        # The same pixels by another way: a ray through each, cast in Python, and the distance of the point that
        # depth and camera give from the surface of the object the index names.
        at = time.time()
        rows, columns = (random.integers(0, camera[side], CHECKED_PIXELS) for side in ("height", "width"))
        points = pinhole.unproject(columns, rows, numpy.ones(CHECKED_PIXELS), camera)
        for row, column, ray in zip(rows, columns, points):
            direction = matrix[:3, :3] @ ray
            length = float(numpy.linalg.norm(direction))
            _, _, face, distance = tree.ray_cast(mathutils.Vector(matrix[:3, 3]), mathutils.Vector(direction / length))
            checked += 1
            wrong += int((0 if face is None else owners[face]) != index[row, column])
            if depth[row, column] > 0:
                i = int(index[row, column])
                if i not in trees:
                    own = by_index[i]["triangles"]
                    trees[i] = BVHTree.FromPolygons(own.reshape(-1, 3).tolist(), numpy.arange(len(own) * 3).reshape(-1, 3).tolist(), all_triangles=True)
                stored = round(float(depth[row, column]) * 1000) / 1000
                errors.append(trees[i].find_nearest(mathutils.Vector(matrix[:3, 3] + direction * stored))[3])
        seconds["check"] += time.time() - at

        view = {"files": files, "room": place["room"], "camera_to_map": matrix.tolist(), "objects": found}
        if job["lidar"]:
            at = time.time()
            files["lidar"] = f"lidar/{number:05d}.npz"
            points, indices, rings = lidar(tree, owners, matrix, job["lidar"])
            numpy.savez_compressed(folder / files["lidar"], points=points, index=indices, ring=rings)
            view["lidar_points"] = len(points)
            seconds["lidar"] += time.time() - at
        views.append(view)
        (folder / "_passes.exr").unlink(missing_ok=True)

    total = len(chosen) * camera["width"] * camera["height"]
    Path(result_path).write_text(json.dumps({
        "camera": camera, "views": views,
        "objects": [{"index": o["index"], "entity_id": e, "class": o["class"], "cuboid": pinhole.upright_cuboid(o["triangles"].reshape(-1, 3))}
                    for e, o in objects.items()],
        "places": {"on_the_way": len(job["places"]), "with_room": len(free), "used": len(chosen)},
        "check": {
            "pixels_checked": checked, "index_differs": wrong,
            "depth_point_to_surface_m": {"median": float(numpy.median(errors)), "p99": float(numpy.percentile(errors, 99)),
                                         "max": float(max(errors))} if errors else None,
            "pixels_outside_outline": stray, "pixels_total": total,
        },
        "seconds": {k: round(v, 1) for k, v in seconds.items()}, "device": device, "blender": bpy.app.version_string,
    }), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[sys.argv.index("--") + 1:])
