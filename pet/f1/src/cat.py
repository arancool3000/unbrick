# Original scared black cat: arched back, puffed fur, wide eyes, hissing open mouth.
#   blender -b --factory-startup --python cat.py -- [out_dir] [samples=12]
# Sets: scrabble_NN (legs scrabbling in place, 8 frames loop), run_NN (gallop, 8 frames loop), pop_NN (bursting up, 6).
# Faces +X (screen right); the desktop mirrors it.
import bpy, sys, os, math, json
from mathutils import Vector, Euler
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from f1lib import *
argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = argv[0] if argv and "=" not in argv[0] else os.path.join(os.path.dirname(os.path.abspath(__file__)), "out", "cat")
opts = dict(a.split("=", 1) for a in argv if "=" in a); os.makedirs(OUT, exist_ok=True)
for o in list(bpy.data.objects): bpy.data.objects.remove(o)
sc = setup_render(360, 360, "CYCLES", int(opts.get("samples", 12))); sc.cycles.device = "CPU"
cam = link(bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))); sc.camera = cam; cam_look(cam, (1.0, -7.5, 1.6), (-0.15, 0, 1.05), 40)
for loc, e in (((-3, -4, 4), 700), ((4, -2, 3), 350), ((1, 4, 3.5), 900)):
    L = bpy.data.lights.new("l", "AREA"); L.energy = e; L.size = 3; lo = link(bpy.data.objects.new("l", L)); lo.location = loc
    lo.rotation_euler = (Vector((0, 0, 1)) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
W = bpy.data.worlds.new("w"); sc.world = W; W.use_nodes = True; W.node_tree.nodes["Background"].inputs[1].default_value = 0.35

BLK = mat("catfur", "#141416", 0.55); EYE = mat("cateye", "#f4d03a", 0.15, emit=0.3); PUP = mat("pupil", "#050505", 0.1)
MOUTH = mat("catmouth", "#7a1f2b", 0.5); TONGUE = mat("cattongue", "#e0707f", 0.5); FANG = mat("fang", "#fbfbf6", 0.3)
GLINT = mat("glint", "#ffffff", 0.1, emit=3.0); NOSE = mat("catnose", "#3a2a2e", 0.4)

rig = empty("cat")
# body: a chain of spheres along an arch (the arch height is a pose parameter)
BODY = [sphere(f"b{i}", (0, 0, 0), (0.42, 0.42, 0.42), BLK, 24, 12) for i in range(7)]
head = sphere("head", (0, 0, 0), (0.5, 0.46, 0.44), BLK, 32, 16)
parts_head = []
def hp(o): parts_head.append(o); return o
headp = empty("headp", (0, 0, 0), rig); attach(head, headp)
for s in (-1, 1):
    hp(cyl(f"ear{s}", (0.0, s * 0.27, 0.3), (-0.12, s * 0.42, 0.78), 0.17, BLK, 12, r2=0.01))
    hp(cyl(f"earin{s}", (0.04, s * 0.27, 0.32), (-0.08, s * 0.41, 0.7), 0.1, MOUTH, 12, r2=0.01))
    hp(sphere(f"eye{s}", (0.36, s * 0.19, 0.12), (0.12, 0.15, 0.17), EYE, 24, 12))
    hp(sphere(f"pup{s}", (0.46, s * 0.2, 0.12), (0.04, 0.03, 0.12), PUP, 16, 8))   # slit pupils (scared: thin)
    hp(sphere(f"gl{s}", (0.48, s * 0.17, 0.2), 0.025, GLINT, 8, 6))
    hp(cyl(f"fang{s}", (0.48, s * 0.09, -0.12), (0.5, s * 0.08, -0.25), 0.03, FANG, 8, r2=0.004))
    for k in range(3):
        hp(cyl(f"wh{s}{k}", (0.48, s * 0.12, -0.05), (0.75, s * (0.6 + 0.05 * k), 0.1 - 0.1 * k), 0.006, mat("whisk", "#dddddd", 0.4), 6))
hp(sphere("mouth", (0.42, 0, -0.2), (0.12, 0.17, 0.15), MOUTH, 20, 10))
hp(sphere("tongue", (0.44, 0, -0.29), (0.08, 0.1, 0.04), TONGUE, 16, 8))
hp(sphere("nose", (0.5, 0, 0.0), (0.04, 0.05, 0.035), NOSE, 12, 6))
for o in parts_head: attach(o, headp)
legs = {}
for nm, x, s in (("fl", 0.55, -1), ("fr", 0.55, 1), ("bl", -0.55, -1), ("br", -0.55, 1)):
    p = empty("leg" + nm, (x, s * 0.22, 0.75), rig)
    l = cyl("l" + nm, (x, s * 0.22, 0.75), (x, s * 0.22, 0.08), 0.12, BLK, 12); fur(l, "#141416", length=0.05, count=150, children=4, radius=0.004, name="cat"); f = sphere("f" + nm, (x + 0.06, s * 0.22, 0.06), (0.14, 0.1, 0.07), BLK, 16, 8)
    attach(l, p); attach(f, p); legs[nm] = p
tail = [sphere(f"t{i}", (0, 0, 0), 0.13, BLK, 16, 8) for i in range(9)]
for o in BODY + tail: o.parent = rig
for o in BODY + tail: fur(o, "#141416", length=0.16 if o in tail else 0.1, count=500, children=8, radius=0.006, name="cat")
fur(head, "#141416", length=0.035, count=400, children=4, radius=0.004, name="cat")
for o in parts_head:                       # face pushed out in front of the fur, eyes big
    if o.name.startswith(("eye", "pup", "gl", "mouth", "tongue", "nose", "fang")):
        for v in o.data.vertices: v.co.x += 0.07
    if o.name.startswith(("eye", "pup", "gl")):
        c = sum((v.co for v in o.data.vertices), Vector()) / len(o.data.vertices)
        for v in o.data.vertices: v.co = c + (v.co - c) * 1.3

def place(arch, lean, t, run=0.0, stretch=0.0):
    """arch: 0..1 how hunched; lean: body pitch; t: phase; run: 0 scrabble / 1 gallop; stretch: gallop extension."""
    L = 1.25 + 0.35 * stretch
    for i, o in enumerate(BODY):
        u = i / (len(BODY) - 1) - 0.5
        x = u * L; z = 1.0 + arch * 0.5 * math.cos(u * math.pi) + 0.1 * math.sin(t) * run
        o.location = (x, 0, z); r = 0.36 + 0.1 * math.cos(u * math.pi)
        o.scale = (1.0, r / 0.42, r / 0.42)
    hx = L * 0.5 + 0.35; hz = 0.95 + arch * 0.1 + 0.08 * math.sin(t + 1) * run
    headp.location = (hx - 0.1, -0.1, hz + 0.25 * (1 - run)); headp.rotation_euler = (0.15, -0.1 - 0.1 * run + 0.06 * math.sin(t * 2), -0.95 + 0.5 * run)   # turned to us, hissing
    # tail: straight up and bushy when scared, streams back when running
    for i, o in enumerate(tail):
        k = i / (len(tail) - 1)
        up = (1 - run) * 1.0
        ang = math.radians(95 - 60 * run) * (0.3 + 0.7 * k) + 0.12 * math.sin(t * 2 - i * 0.5)
        x = -L * 0.5 - 0.1 - math.cos(ang) * 0.12 * i * (1 + run); z = 0.9 + arch * 0.2 + math.sin(ang) * 0.17 * i * (0.5 + 0.5 * up)
        o.location = (x, 0, z); o.scale = (1.1 - 0.3 * run,) * 3
    for nm, p in legs.items():
        front = nm[0] == "f"; ph = t + (0 if nm in ("fl", "br") else math.pi) + (0.4 if nm[0] == "b" else 0)
        base_x = (L * 0.5 - 0.05) if front else (-L * 0.5 + 0.08)
        p.location = (base_x, p.location.y, 0.75 + arch * 0.05)
        if run:
            ph = t + (0 if front else math.pi) + (0.3 if nm[1] == "r" else 0)      # gallop: fronts together, backs together
            sw = 0.9 * math.sin(ph) * (1 if front else -1) * (0.6 + 0.4 * stretch)
            p.rotation_euler = (0, sw, 0); p.location.z += 0.12 * max(0, math.cos(ph))
        else:
            sw = 0.75 * math.sin(ph * 1.0); p.rotation_euler = (0, sw, 0)   # scrabbling: fast paddling in place
            p.location.z += 0.06 * max(0, math.sin(ph + 1.2))
    rig.rotation_euler = (0, lean, 0)

meta = {"facing": "right", "size": [360, 360], "sets": {}}
def shoot(name, n, fn, fps):
    for i in range(n):
        fn(i); sc.render.filepath = os.path.join(OUT, f"{name}_{i:02d}.png"); bpy.ops.render.render(write_still=True)
    meta["sets"][name] = dict(frames=n, fps=fps, loop=name != "pop")
shoot("pop", 6, lambda i: place(1.0 * min(1, (i + 1) / 4), -0.15 + 0.05 * i, i * 0.9), 24)
shoot("scrabble", 8, lambda i: place(1.0, -0.05, i / 8 * 2 * math.pi), 24)
shoot("run", 8, lambda i: place(0.35 - 0.25 * math.sin(i / 8 * 2 * math.pi), 0.08 * math.sin(i / 8 * 2 * math.pi), i / 8 * 2 * math.pi, 1.0,
                                0.5 + 0.5 * math.sin(i / 8 * 2 * math.pi)), 20)
bpy.context.view_layer.update()
from bpy_extras.object_utils import world_to_camera_view
meta["feet"] = list(world_to_camera_view(sc, cam, Vector((0, 0, 0)))[:2])
json.dump(meta, open(os.path.join(OUT, "cat.json"), "w"), indent=1); print("DONE")
