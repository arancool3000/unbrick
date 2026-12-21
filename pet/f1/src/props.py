# Thrown props + smoke puffs (Eevee, transparent): each prop as an 8-frame tumble so the desktop can spin it.
#   blender -b --factory-startup --python props.py -- [out_dir]
import bpy, sys, os, math, json, random
from mathutils import Vector, Euler
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from f1lib import *
argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = argv[0] if argv else os.path.join(os.path.dirname(os.path.abspath(__file__)), "out", "props")
os.makedirs(OUT, exist_ok=True)
for o in list(bpy.data.objects): bpy.data.objects.remove(o)
sc = setup_render(200, 200, "EEVEE")
cam = link(bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))); sc.camera = cam; cam_look(cam, (0, -6, 1.2), (0, 0, 0), 50)
for loc, e in (((-3, -4, 4), 900), ((4, -2, 3), 400), ((0, 4, 3.5), 500)):
    L = bpy.data.lights.new("l", "AREA"); L.energy = e; L.size = 3; lo = link(bpy.data.objects.new("l", L)); lo.location = loc
    lo.rotation_euler = (Vector((0, 0, 0)) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
W = bpy.data.worlds.new("w"); sc.world = W; W.use_nodes = True; W.node_tree.nodes["Background"].inputs[1].default_value = 0.6

def group(name, objs):
    root = empty(name)
    for o in objs: attach(o, root)
    return root

def make_band(col, n):
    o = torus(f"band{n}", (0, 0, 0), 0.75, 0.07, mat(f"band{n}", col, 0.5), "Z"); o.scale = (1, 0.55, 1)
    o.modifiers.new("tw", "SIMPLE_DEFORM").deform_method = "TWIST"; return group(f"band{n}", [o])
def make_chicken():
    Y = mat("rubber", "#f4d23c", 0.35); R = mat("comb", "#d8322a", 0.4); OR = mat("beak", "#f08a24", 0.4); K = mat("eyeK", "#111111", 0.2)
    ob = [sphere("ch_body", (0, 0, 0), (0.55, 0.32, 0.3), Y), cyl("ch_neck", (0.4, 0, 0.1), (0.85, 0, 0.75), 0.09, Y, 16),
          sphere("ch_head", (0.9, 0, 0.85), (0.2, 0.16, 0.17), Y), cyl("ch_beak", (1.05, 0, 0.85), (1.32, 0, 0.82), 0.07, OR, 12, r2=0.01),
          sphere("ch_comb", (0.88, 0, 1.03), (0.12, 0.04, 0.08), R), sphere("ch_e1", (1.0, -0.13, 0.9), 0.035, K), sphere("ch_e2", (1.0, 0.13, 0.9), 0.035, K),
          cyl("ch_leg1", (-0.1, -0.1, -0.25), (-0.15, -0.12, -0.75), 0.04, OR, 8), cyl("ch_leg2", (0.05, 0.1, -0.25), (0.0, 0.12, -0.75), 0.04, OR, 8),
          sphere("ch_tail", (-0.55, 0, 0.18), (0.14, 0.2, 0.2), Y)]
    return group("chicken", ob)
def make_spring():
    bm = bmesh.new(); pts = []
    for i in range(140):
        a = i / 140 * 6 * 2 * math.pi; pts.append((0.35 * math.cos(a), 0.35 * math.sin(a), -0.6 + 1.2 * i / 140))
    cu = bpy.data.curves.new("spring", "CURVE"); cu.dimensions = "3D"; cu.bevel_depth = 0.05; sp = cu.splines.new("POLY"); sp.points.add(len(pts) - 1)
    for p, c in zip(sp.points, pts): p.co = (*c, 1)
    o = link(bpy.data.objects.new("spring", cu)); o.data.materials.append(mat("steel", "#b8bcc4", 0.2, 1.0)); return group("spring", [o])
def make_sock():
    S = mat("sock", "#6a8fd8", 0.8); St = mat("sockstripe", BRAND["orange"], 0.8)
    ob = [cyl("sk_leg", (0, 0, 0.7), (0, 0, -0.2), 0.25, S, 20), sphere("sk_heel", (0, 0, -0.25), 0.25, S),
          cyl("sk_foot", (0, 0, -0.25), (0.6, 0, -0.3), 0.24, S, 20), sphere("sk_toe", (0.6, 0, -0.3), 0.24, S),
          cyl("sk_band", (0, 0, 0.55), (0, 0, 0.7), 0.26, St, 20)]
    return group("sock", ob)
def make_nut():
    M = mat("nutm", "#9aa0a8", 0.3, 1.0); o = cyl("nut", (0, 0, -0.18), (0, 0, 0.18), 0.5, M, 6)
    h = cyl("nuthole", (0, 0, -0.2), (0, 0, 0.2), 0.22, mat("nuth", "#202020", 0.6), 20); return group("nut", [o, h])
def make_sandwich():
    BREAD = mat("bread", "#e8c07a", 0.6); HAM = mat("ham", "#e88a92", 0.45); LETT = mat("lettuce", "#7cc040", 0.5); CH = mat("cheese", "#f5c842", 0.5)
    ob = [box("b1", (0, 0, 0.18), (1.1, 0.95, 0.16), BREAD, 0.06), box("ham", (0.03, -0.02, 0.07), (1.2, 1.05, 0.07), HAM, 0.03),
          box("ch", (-0.02, 0.02, 0.0), (1.15, 1.0, 0.04), CH, 0.01), box("let", (-0.03, 0.03, -0.05), (1.22, 1.07, 0.04), LETT, 0.02),
          box("b2", (0, 0, -0.15), (1.1, 0.95, 0.16), BREAD, 0.06)]
    return group("sandwich", ob)
def make_screwdriver():
    ob = [cyl("h", (0, 0, -0.7), (0, 0, -0.05), 0.16, mat("sdh", BRAND["orange"], 0.3), 16), cyl("s", (0, 0, -0.05), (0, 0, 0.75), 0.04, mat("chr", "#c9ccd2", 0.18, 1.0), 10),
          cyl("t", (0, 0, 0.75), (0, 0, 0.85), 0.04, mat("chr", "#c9ccd2", 0.18, 1.0), 10, r2=0.008)]
    return group("screwdriver", ob)

PROPS = {"band_orange": lambda: make_band(BRAND["orange"], 1), "band_red": lambda: make_band("#d33f3f", 2), "band_green": lambda: make_band("#4caf50", 3),
         "chicken": make_chicken, "spring": make_spring, "sock": make_sock, "nut": make_nut, "sandwich": make_sandwich, "screwdriver": make_screwdriver}
meta = {}
for name, fn in PROPS.items():
    for o in list(bpy.data.objects):
        if o.type != "CAMERA" and o.type != "LIGHT": bpy.data.objects.remove(o)
    g = fn(); dims = max(1.0, max(o.dimensions.length for o in g.children if hasattr(o, "dimensions")))
    s = 1.8 / dims if name not in ("nut",) else 1.6; g.scale = (s, s, s)
    for i in range(8):
        a = i / 8 * 2 * math.pi
        g.rotation_euler = Euler((0.35 * math.sin(a), a, 0.3), "XYZ")
        sc.render.filepath = os.path.join(OUT, f"{name}_{i:02d}.png"); bpy.ops.render.render(write_still=True)
    meta[name] = dict(frames=8, fps=24, loop=True)
# smoke: soft grey puffs (clusters of spheres in a volume-ish soft material: emission-less, translucent)
for o in list(bpy.data.objects):
    if o.type not in ("CAMERA", "LIGHT"): bpy.data.objects.remove(o)
SM = bpy.data.materials.new("smoke"); SM.use_nodes = True; nt = SM.node_tree; nt.nodes.clear()
outp = nt.nodes.new("ShaderNodeOutputMaterial"); vol = nt.nodes.new("ShaderNodeVolumePrincipled"); vol.inputs["Color"].default_value = (0.78, 0.78, 0.8, 1)
vol.inputs["Density"].default_value = 6.0
nz = nt.nodes.new("ShaderNodeTexNoise"); nz.inputs["Scale"].default_value = 3.0; mr = nt.nodes.new("ShaderNodeMapRange")
mr.inputs["From Min"].default_value = 0.45; mr.inputs["From Max"].default_value = 0.7; mr.inputs["To Max"].default_value = 8.0
nt.links.new(nz.outputs["Fac"], mr.inputs["Value"]); nt.links.new(mr.outputs["Result"], vol.inputs["Density"]); nt.links.new(vol.outputs[0], outp.inputs["Volume"])
try: sc.eevee.volumetric_tile_size = "2"; sc.eevee.volumetric_samples = 96
except Exception: pass
random.seed(4)
for k in range(4):
    for o in list(bpy.data.objects):
        if o.type not in ("CAMERA", "LIGHT"): bpy.data.objects.remove(o)
    for j in range(5):
        c = (random.uniform(-0.6, 0.6), random.uniform(-0.3, 0.3), random.uniform(-0.4, 0.5))
        o = sphere(f"pf{j}", c, random.uniform(0.45, 0.8), SM, 24, 12)
    nz.noise_dimensions = "4D"; nz.inputs["W"].default_value = k * 1.7
    sc.render.filepath = os.path.join(OUT, f"smoke_{k:02d}.png"); bpy.ops.render.render(write_still=True)
meta["smoke"] = dict(frames=4, fps=1, loop=False)
json.dump(meta, open(os.path.join(OUT, "props.json"), "w"), indent=1); print("DONE")
