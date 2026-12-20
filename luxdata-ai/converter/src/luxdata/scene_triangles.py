"""The triangles of a scene in the map frame, for a Python without OpenUSD. Runs inside Blender.

    blender --background --python scene_triangles.py -- scene.usdc open|shut triangles.npz
"""
import json
import sys
from pathlib import Path

import numpy

sys.path.insert(0, str(Path(__file__).parent))
from render_views import load  # noqa: E402

if __name__ == "__main__":
    scene, doors, output = sys.argv[sys.argv.index("--") + 1:]
    objects = load(scene, doors == "open")
    names = sorted(objects)
    numpy.savez(output, names=json.dumps(names), triangles=numpy.concatenate([objects[n]["triangles"] for n in names]),
                owner=numpy.repeat(numpy.arange(len(names)), [len(objects[n]["triangles"]) for n in names]))
