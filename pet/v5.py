# stash-v4 -> stash-v5: fur-free area around the eyes, bigger glossier eyes set wide and low, and face shape keys
# (Stretch / Squash on head, muzzle, cheeks) so expressions can deform the whole face.
#   blender -b stash-v4.blend --python v5.py
import bpy, math, os
from mathutils import Vector
O = bpy.data.objects
EYES = [Vector(O["eye1"].location), Vector(O["eye-1"].location)]
# 1. bigger eyes, a touch wider and lower (cute-animal proportions)
for s in ("1", "-1"):
    c = O["ring" + s].location.copy(); new_c = Vector((c.x * 1.06, c.y - 0.01, c.z - 0.03))
    for n in ("eye", "ring", "glint", "glint2"):
        o = O[n + s]; o.location = new_c + (o.location - c) * 1.15 + Vector((0, -0.012 if n.startswith("glint") else 0, 0)); o.scale *= 1.15
for n in ("glint1", "glint-1"): O[n].scale *= 1.25
EYES = [Vector(O["ring1"].location), Vector(O["ring-1"].location)]
# 2. glossy eyes
for m in {s.material for n in ("eye1", "eye-1") for s in O[n].material_slots}:
    if m and m.use_nodes:
        b = m.node_tree.nodes.get("Principled BSDF")
        if b:
            b.inputs["Roughness"].default_value = 0.04
            if "Coat Weight" in b.inputs: b.inputs["Coat Weight"].default_value = 1.0
# 3. no fur around the eyes: density vertex group, 0 within ~0.30 of an eye centre, ramping to 1 by 0.42
for n in ("head", "muzzle", "cheekL", "cheekR"):
    o = O[n]; me = o.data; mw = o.matrix_world
    g = o.vertex_groups.get("fur_density") or o.vertex_groups.new(name="fur_density")
    for v in me.vertices:
        p = mw @ v.co; d = min((p - e).length for e in EYES)
        w = max(0.0, min(1.0, (d - 0.30) / 0.12)); g.add([v.index], w, "REPLACE")
    for ps in o.particle_systems: ps.vertex_group_density = "fur_density"
# 4. face shape keys: Stretch (long face, jaw drops: surprise) and Squash (wide, cheeks pushed up: grin)
def keys(o, stretch, squash, centre):
    if not o.data.shape_keys: o.shape_key_add(name="Basis")
    mw = o.matrix_world; inv = mw.inverted()
    for name, f in (("Stretch", stretch), ("Squash", squash)):
        k = o.data.shape_keys.key_blocks.get(name) or o.shape_key_add(name=name)
        for i, v in enumerate(o.data.vertices):
            p = mw @ v.co; k.data[i].co = inv @ f(p, centre)
for n in ("head",):
    c = O[n].location.copy()
    keys(O[n], lambda p, c: Vector((c.x + (p.x - c.x) * 0.95, p.y, c.z + (p.z - c.z) * (1.10 if p.z < c.z else 1.03))),
               lambda p, c: Vector((c.x + (p.x - c.x) * 1.07, p.y, c.z + (p.z - c.z) * 0.93)), c)
for n in ("muzzle",):
    c = O[n].location.copy()
    keys(O[n], lambda p, c: Vector((c.x + (p.x - c.x) * 0.88, p.y, c.z + (p.z - c.z) * (1.35 if p.z < c.z else 1.05))),
               lambda p, c: Vector((c.x + (p.x - c.x) * 1.22, p.y, c.z + (p.z - c.z) * 0.85 + 0.02)), c)
for n in ("cheekL", "cheekR"):
    c = O[n].location.copy()
    keys(O[n], lambda p, c: Vector((c.x + (p.x - c.x) * 0.9, p.y, c.z + (p.z - c.z) * 1.2 - 0.03)),
               lambda p, c: Vector((c.x + (p.x - c.x) * 1.15 + 0.03 * (1 if c.x > 0 else -1), p.y, c.z + (p.z - c.z) * 0.92 + 0.05)), c)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(os.path.dirname(bpy.data.filepath), "stash-v5.blend"))
print("SAVED v5")
