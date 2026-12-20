"""Code that executes *inside* Blender.

Everything under this package must import only the standard library and `bpy`.
It runs in Blender's bundled Python (3.13 for Blender 5.2), which does not see
the worker's virtualenv, so pydantic & friends are unavailable here.
"""
