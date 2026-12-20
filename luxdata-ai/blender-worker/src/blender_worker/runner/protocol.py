"""The one constant both sides of the pipe need.

Kept free of `bpy` so the worker process can import it; `bridge` (which does
need bpy) imports it from here.
"""

SENTINEL = "@@BW@@"
