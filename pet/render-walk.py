# Render Stash walking (8 frames) and kicking (8 frames) from stash-v4.blend, transparent PNGs.
#   blender -b stash-v4.blend --python walk.py
import bpy, math, os
OUT = os.path.join(os.path.dirname(bpy.data.filepath), "pet"); os.makedirs(OUT, exist_ok=True)
sc = bpy.context.scene; O = bpy.data.objects
sc.render.film_transparent = True
sc.render.resolution_x = sc.render.resolution_y = 720; sc.render.resolution_percentage = 100   # 2x (was 360); displayed at a fixed point size
sc.render.image_settings.file_format = "PNG"; sc.render.image_settings.color_mode = "RGBA"
if sc.render.engine == "CYCLES": sc.cycles.samples = 48; sc.cycles.use_denoising = True
if "Plane" in O: O["Plane"].hide_render = True
# frame the whole body with headroom for the kick
cam = O["Camera"]; cam.location = (3.4, -6.4, 2.0)
direction = __import__("mathutils").Vector((0, -0.1, 1.35)) - cam.location
cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
cam.data.lens = 50

# turn the whole character to face screen-right (three-quarter side view) via a parent empty
import mathutils
rig = bpy.data.objects.new("rig", None); sc.collection.objects.link(rig)
for o in [o for o in O if o.type in ("MESH", "CURVE") and o.name not in ("Plane",) and o.parent is None and o != rig]:
    o.parent = rig; o.matrix_parent_inverse = rig.matrix_world.inverted()
rig.rotation_euler.z = math.radians(float(os.environ.get("FACE_DEG", "58")))
bpy.context.view_layer.update()
parts = {n: (O[n].location.copy(), O[n].rotation_euler.copy()) for n in
         ("foot1", "foot-1", "thigh1", "thigh-1", "arm1", "arm-1", "hand1", "hand-1")}
movable = [o for o in O if o.type in ("MESH", "CURVE") and o.name != "Plane"]
base_z = {o.name: o.location.z for o in movable}

def reset():
    for n, (loc, rot) in parts.items(): O[n].location = loc.copy(); O[n].rotation_euler = rot.copy()
    for o in movable: o.location.z = base_z[o.name]

def pose(stride, lift_r, lift_l, bob, arm, kick=0.0):
    reset()
    for side, s, lift in (("1", 1, lift_r), ("-1", -1, lift_l)):
        f, t, a, h = O["foot" + side], O["thigh" + side], O["arm" + side], O["hand" + side]
        f.location.y += -stride * s; f.location.z += lift
        t.location.y += -stride * s * 0.45; t.location.z += lift * 0.4
        a.rotation_euler.x += arm * s; h.location.y += arm * s * 0.25
    if kick:   # right foot swings forward and up, body leans back
        O["foot1"].location.y -= 0.85 * kick; O["foot1"].location.z += 0.95 * kick
        O["foot1"].rotation_euler.x += math.radians(-35) * kick
        O["thigh1"].location.y -= 0.32 * kick; O["thigh1"].location.z += 0.22 * kick
        O["arm-1"].rotation_euler.x += 0.8 * kick; O["arm1"].rotation_euler.x -= 0.6 * kick
    for o in movable:
        if not o.name.startswith(("foot", "thigh")): o.location.z = base_z[o.name] + bob

FOOT = {}
from bpy_extras.object_utils import world_to_camera_view
def render(name):
    bpy.context.view_layer.update()
    f = O["foot1"]; tip = f.matrix_world @ mathutils.Vector((0, -f.dimensions.y / 2, 0))
    v = world_to_camera_view(sc, cam, tip); FOOT[name] = (round(v.x, 4), round(v.y, 4))   # 0..1, origin bottom-left
    sc.render.filepath = os.path.join(OUT, name); bpy.ops.render.render(write_still=True)

for i in range(8):                       # walk cycle
    ph = i / 8 * 2 * math.pi
    pose(0.34 * math.sin(ph), max(0, 0.24 * math.sin(ph)), max(0, -0.24 * math.sin(ph)),
         0.06 * abs(math.cos(ph)), 0.6 * math.sin(ph))
    render(f"walk{i}.png")
for i, k in enumerate((0.1, 0.25, 0.45, 0.7, 1.0, 1.0, 0.6, 0.25)):   # kick
    pose(0, 0, 0, 0.02 * k, 0, kick=k); render(f"kick{i}.png")
import json; json.dump(FOOT, open(os.path.join(OUT, "foot.json"), "w"), indent=1)
print("DONE", OUT)
