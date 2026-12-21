# Pre-script: Stash's eyes 5% smaller. Run before any render script:  blender -b stash-vN.blend --python shrink_eyes.py --python <script>.py -- ...
import bpy
K = 0.95; O = bpy.data.objects
for s in ("1", "-1"):
    if "ring" + s not in O: continue
    c = O["ring" + s].location.copy()
    for n in ("ring" + s, "eye" + s, "glint" + s, ("glint21" if s == "1" else "glint2-1")):
        o = O.get(n)
        if not o or o.type != "MESH": continue
        for v in o.data.vertices: v.co.x *= K; v.co.z *= K
        o.location.x = c.x + (o.location.x - c.x) * K; o.location.z = c.z + (o.location.z - c.z) * K
print("SHRINK_EYES done")
