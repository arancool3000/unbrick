# Stash frames for the "intruder" scene: proud whistling strut, smug half-lidded eyes, two-clap action, satisfied smile.
#   blender -b ../../../../stash3d/stash-v4.blend --python stash_whistle.py -- <out dir>
# Same rig/camera as stash3d/walk2.py but the paper is put away (hands are free to swing and clap).
# Output: walk_<c|r>_<i>[_b].png, idle_<c|r>[_b].png (whistling), smile_c[_b].png, clap<i>.png, foot.json
import bpy, math, os, sys, json, mathutils
from bpy_extras.object_utils import world_to_camera_view
argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = argv[0] if argv else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "stash"); os.makedirs(OUT, exist_ok=True)
sc = bpy.context.scene; O = bpy.data.objects
sc.render.film_transparent = True; sc.render.resolution_x = sc.render.resolution_y = 720   # 2x (was 360)
sc.render.image_settings.file_format = "PNG"; sc.render.image_settings.color_mode = "RGBA"
if sc.render.engine == "CYCLES": sc.cycles.samples = int(os.environ.get("SAMPLES", 32)); sc.cycles.use_denoising = True
if "Plane" in O: O["Plane"].hide_render = True
cam = O["Camera"]; cam.location = (3.4, -6.4, 2.0)
cam.rotation_euler = (mathutils.Vector((0, -0.1, 1.35)) - cam.location).to_track_quat("-Z", "Y").to_euler(); cam.data.lens = 50

for o in O:                                   # paper away
    if o.name.startswith("Cube"): o.hide_render = True

# whistle pucker: a small dark "o" with a lip ring, where the smile is
mat_dark = bpy.data.materials.new("pucker"); mat_dark.diffuse_color = (0.05, 0.02, 0.02, 1)
mat_dark.use_nodes = True; mat_dark.node_tree.nodes["Principled BSDF"].inputs[0].default_value = (0.06, 0.02, 0.02, 1)
lip_src = O["muzzle"].active_material
bpy.ops.mesh.primitive_torus_add(major_radius=0.055, minor_radius=0.03, location=(0.0, -0.9, 1.74), rotation=(math.radians(90), 0, 0))
lip = bpy.context.active_object; lip.name = "lip"
if lip_src: lip.data.materials.append(lip_src)
bpy.ops.mesh.primitive_uv_sphere_add(radius=0.045, location=(0.0, -0.89, 1.74)); hole = bpy.context.active_object; hole.name = "hole"
hole.scale = (1, 0.5, 1.1); hole.data.materials.append(mat_dark)

rig = bpy.data.objects.new("rig", None); sc.collection.objects.link(rig)
headp = bpy.data.objects.new("headpivot", None); sc.collection.objects.link(headp); headp.location = (0, -0.1, 1.75)
bpy.context.view_layer.update()
HEAD = ("head", "muzzle", "nose", "cheekL", "cheekR", "eye1", "eye-1", "ring1", "ring-1", "glint1", "glint-1", "glint21",
        "glint2-1", "ear1", "ear-1", "tuft1", "tuft-1", "tongue", "smile", "philtrum", "cowlick", "lip", "hole") + tuple(f"wh{a}{b}" for a in ("", "-") for b in ("10", "11", "12"))
for o in list(O):
    if o.type in ("MESH", "CURVE") and o.name != "Plane" and o.parent is None:
        p = headp if o.name in HEAD else rig
        o.parent = p; o.matrix_parent_inverse = p.matrix_world.inverted()
headp.parent = rig; headp.matrix_parent_inverse = rig.matrix_world.inverted()
rig.rotation_euler.z = math.radians(58); bpy.context.view_layer.update()

movable = [o for o in O if o.type in ("MESH", "CURVE") and o.name not in ("Plane",)]
base = {o.name: (o.location.copy(), o.rotation_euler.copy(), o.scale.copy()) for o in movable}
EYES = ("eye1", "eye-1", "ring1", "ring-1"); GLINTS = ("glint1", "glint-1", "glint21", "glint2-1")
def reset():
    for o in movable:
        l, r, s = base[o.name]; o.location = l.copy(); o.rotation_euler = r.copy(); o.scale = s.copy()
    headp.rotation_euler = (0, 0, 0); rig.rotation_euler.x = 0

def face(mouth="whistle", lids=0.62, blink=False):
    """mouth: whistle (pucker, smile hidden) or smile. lids: eye height (1 open, 0.6 smug half-lidded)."""
    w = mouth == "whistle"
    for n in ("lip", "hole"): O[n].hide_render = not w
    O["smile"].hide_render = w; O["tongue"].hide_render = True
    k = 0.1 if blink else lids
    for e in EYES + GLINTS:
        O[e].scale.z *= k; O[e].location.z -= (1 - k) * 0.06     # lids come down from the top
    if blink:
        for g in GLINTS: O[g].hide_render = True
    else:
        for g in GLINTS: O[g].hide_render = False

LOOK = {"c": (0, 0), "r": (0, -0.4)}
def strut(ph, look):
    """Proud walk: bigger bob with an extra lift at the top of each step, chest out (lean back), chin up, arms swing, tail sways."""
    reset(); s = math.sin(ph)
    stride, lr, ll = 0.34 * s, max(0, 0.26 * s), max(0, -0.26 * s)
    up = abs(math.cos(ph)); bob = 0.06 * up + 0.05 * up ** 6           # the little proud "extra" at the top
    for side, sg, lift in (("1", 1, lr), ("-1", -1, ll)):
        f, t = O["foot" + side], O["thigh" + side]
        f.location.y += -stride * sg; f.location.z += lift; t.location.y += -stride * sg * 0.45; t.location.z += lift * 0.4
        a, h = O["arm" + side], O["hand" + side]                         # arms swing opposite the legs
        a.rotation_euler.x += 0.35 * s * sg; h.location.y += 0.16 * s * sg; h.location.z += 0.04 * abs(s)
    for o in movable:
        if not o.name.startswith(("foot", "thigh")): o.location.z += bob
    for i in range(7):                                                   # tail sways with a lag up its length
        O[f"tail{i}"].location.x += 0.05 * (i / 6) * math.sin(ph - 0.5 - i * 0.25)
    for e, sg in (("ear1", 1), ("ear-1", -1), ("tuft1", 1), ("tuft-1", -1)):
        O[e].rotation_euler.y += 0.08 * sg * math.sin(ph * 2 - 1.0)
    rig.rotation_euler.x = math.radians(-4)                              # chest out
    pitch, yaw = LOOK[look]; headp.rotation_euler = (-0.12 - 0.04 * up, 0.03 * s, yaw)

FOOT = {}
def render(name):
    bpy.context.view_layer.update()
    f = O["foot1"]; tip = f.matrix_world @ mathutils.Vector((0, -f.dimensions.y / 2, 0))
    v = world_to_camera_view(sc, cam, tip); FOOT[name] = (round(v.x, 4), round(v.y, 4))
    if os.environ.get("KEEP") and os.path.isfile(os.path.join(OUT, name)): return      # resume a stopped batch
    sc.render.filepath = os.path.join(OUT, name); bpy.ops.render.render(write_still=True)

only = os.environ.get("ONLY", "")
N = 12
if not only or "walk" in only:
    for look in os.environ.get("LOOKS", "cr"):
        for i in range(N):
            ph = i / N * 2 * math.pi
            strut(ph, look); face(); render(f"walk_{look}_{i}.png")
            if i in (0, N // 2): strut(ph, look); face(blink=True); render(f"walk_{look}_{i}_b.png")
        reset(); rig.rotation_euler.x = math.radians(-4); headp.rotation_euler = (-0.12, 0, LOOK[look][1])
        face(); render(f"idle_{look}.png"); face(blink=True); render(f"idle_{look}_b.png")

def clap(sep, lift, lean, mouth="smile", lids=0.75):
    """sep: half distance between hands (0.04 = touching); lift: hands height up the chest; lean: body pitch."""
    reset(); rig.rotation_euler.x = math.radians(lean); headp.rotation_euler = (-0.1, 0, 0)
    for side, sg in (("1", 1), ("-1", -1)):
        h, a = O["hand" + side], O["arm" + side]
        h.location = (sg * sep, -1.0, 1.12 + lift); h.scale *= 1.45
        a.rotation_euler.x = math.radians(-80 * min(1, lift / 0.3 + 0.3)); a.location.y -= 0.32; a.location.z += lift * 0.55; a.location.x = sg * (0.2 + sep * 0.5)
        a.rotation_euler.y = math.radians(-sg * 25 * (0.4 - sep) / 0.4)
    face(mouth, lids)
if not only or "clap" in only:
    # 0 hands rise, 1 wind up (apart, lean back), 2 closing, 3 contact, 4 rebound
    for i, (sep, lift, lean) in enumerate(((0.30, 0.18, -2), (0.42, 0.40, -6), (0.20, 0.38, -1), (0.09, 0.36, 3), (0.17, 0.36, 0))):
        clap(sep, lift, lean); render(f"clap{i}.png")
    reset(); face("smile", 0.78); render("smile_c.png"); face("smile", 0.78, blink=True); render("smile_c_b.png")
    reset(); face("smile", 0.78); headp.rotation_euler = (0, 0, -0.4); render("smile_r.png")
fp = os.path.join(OUT, "foot.json")
old = json.load(open(fp)) if os.path.isfile(fp) else {}
old.update(FOOT); json.dump(old, open(fp, "w"), indent=1); print("DONE", OUT)
