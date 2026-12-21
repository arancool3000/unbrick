# Unbrick F1 scene: the race car + Stash rendered together in one camera, as frame sets.
#   blender -b ../stash-v4.blend --python stage.py -- [out_dir] [only=set1,set2] [scale=1.0] [samples=10]
#   f1/stage/ was rendered at scale=1.5 (1440x810, 2x; stage.json keeps the logical size 720x405), with --python ../../shrink_eyes.py first (pet/shrink_eyes.py)
# Every set is a list of poses built from keyed parameters (smoothstep between keys, per-key easing), plus
# secondary motion (tail and ears follow the body's acceleration) computed over the whole set.
import bpy, sys, os, math, json, random
from mathutils import Vector, Matrix, Euler
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from f1lib import *

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = argv[0] if argv and "=" not in argv[0] else os.path.join(os.path.dirname(os.path.abspath(__file__)), "out", "stage")
opts = dict(a.split("=", 1) for a in argv if "=" in a)
ONLY = set(opts["only"].split(",")) if "only" in opts else None
SCALE = float(opts.get("scale", 1.0)); SAMPLES = int(opts.get("samples", 10)); EVERY = int(opts.get("every", 1))
os.makedirs(OUT, exist_ok=True)
W, H = int(960 * SCALE), int(540 * SCALE)
sc = setup_render(W, H, opts.get("engine", "CYCLES"), SAMPLES)
O = bpy.data.objects
for n in list(O.keys()):
    if n == "Plane" or n.startswith("Cube"): O[n].hide_render = True; O[n].hide_viewport = True
cam = O["Camera"]; cam_look(cam, (7.4, -11.0, 4.4), (-0.2, 0, 1.45), 42)
for ps in bpy.data.particles:                              # lighter fur: the characters are ~200 px tall on screen
    k = float(opts.get("hairk", 0.3)); ps.count = max(200, int(ps.count * k))
    ps.rendered_child_count = int(opts.get("children", 3)); ps.root_radius = getattr(ps, "root_radius", 1) * (1.0 / k) ** 0.5
if opts.get("dev", "CPU") == "CPU": sc.cycles.device = "CPU"   # CPU is faster than Metal for this much hair on an M1
# bake the particle fur into Curves objects parented to their emitters: moving an emitter then no longer
# re-evaluates its particle system (that was ~4 s per pose)
bpy.context.view_layer.update()
FUR = {}
for o in [o for o in O if any(m.type == "PARTICLE_SYSTEM" for m in o.modifiers)]:
    m = [m for m in o.modifiers if m.type == "PARTICLE_SYSTEM"][0]; mi = m.particle_system.settings.material
    fm = o.data.materials[mi - 1] if 0 < mi <= len(o.data.materials) else None
    before = set(O.keys())
    with bpy.context.temp_override(object=o, active_object=o, selected_objects=[o], selected_editable_objects=[o]):
        bpy.ops.curves.convert_from_particle_system()
    for n in set(O.keys()) - before:
        c = O[n]; c.data.materials.clear()
        if fm: c.data.materials.append(fm)
        FUR[o.name] = c
    o.modifiers.remove(m)
bpy.context.view_layer.update()
for e, c in FUR.items():
    mw = c.matrix_world.copy(); c.parent = O[e]; c.matrix_parent_inverse = O[e].matrix_world.inverted(); c.matrix_world = mw
STASH_S = 0.78

# ------------------------------------------------------------------ the car (faces +X)
DARK = mat("car_dark", BRAND["dark"], 0.28, 0.1, coat=0.6); ORNG = mat("car_orange", BRAND["orange"], 0.3, 0.05, coat=0.6)
CREAM = mat("car_cream", BRAND["cream"], 0.4); LIGHT = mat("car_light", BRAND["light"], 0.35)
TYRE = mat("tyre", "#151515", 0.75); CHROME = mat("chrome", "#c9ccd2", 0.18, 1.0); BAY = mat("bay", "#0b0b0c", 0.8)
RED = mat("wire_red", "#c0392b", 0.5); BLUE = mat("wire_blue", "#2a6fdb", 0.5); GLOW = mat("rain_light", "#ff5a3a", 0.3, emit=4)
car = empty("car")
parts = []
P = lambda o: parts.append(o) or o
P(loft("nose", [(4.0, 0.14, 0.46, 0.6), (3.3, 0.26, 0.42, 0.76), (2.2, 0.42, 0.38, 0.92), (1.25, 0.56, 0.36, 1.08), (1.0, 0.62, 0.35, 1.16)], DARK))
P(loft("nose_stripe", [(3.95, 0.05, 0.55, 0.62), (2.2, 0.12, 0.86, 0.95), (1.05, 0.16, 1.1, 1.19)], ORNG, sub=1))
P(box("tub_floor", (0.2, 0, 0.42), (1.75, 1.3, 0.16), DARK))
for s in (-1, 1):
    P(box(f"tub_wall{s}", (0.2, s * 0.69, 0.86), (1.65, 0.12, 0.9), DARK, 0.05))
    P(box(f"tub_lip{s}", (0.2, s * 0.69, 1.32), (1.65, 0.16, 0.06), ORNG, 0.025))
P(box("bulkhead", (-0.66, 0, 0.95), (0.16, 1.5, 1.1), DARK, 0.05))
P(loft("pods", [(0.75, 1.0, 0.36, 0.86), (0.3, 1.18, 0.36, 1.02), (-1.1, 1.12, 0.36, 1.06), (-1.9, 0.84, 0.36, 0.9)], DARK, sub=1))
P(loft("pod_stripe", [(0.7, 1.02, 0.6, 0.7), (0.25, 1.2, 0.62, 0.74), (-1.1, 1.14, 0.62, 0.74), (-1.85, 0.86, 0.6, 0.68)], ORNG, sub=1))
P(box("floor", (-0.4, 0, 0.3), (5.2, 2.3, 0.08), DARK, 0.02))
P(box("diffuser", (-3.0, 0, 0.42), (0.6, 1.4, 0.3), DARK, 0.03))
# engine bay (open box) and the engine inside it
BX0, BX1, BW, BZ0, BZ1 = -2.85, -0.78, 0.72, 0.44, 1.12
P(box("bay_floor", ((BX0 + BX1) / 2, 0, BZ0), (BX1 - BX0, 2 * BW, 0.06), BAY, 0.01))
for s in (-1, 1): P(box(f"bay_side{s}", ((BX0 + BX1) / 2, s * BW, (BZ0 + BZ1) / 2), (BX1 - BX0, 0.08, BZ1 - BZ0), DARK, 0.02))
P(box("bay_back", (BX0, 0, (BZ0 + BZ1) / 2), (0.1, 2 * BW, BZ1 - BZ0), DARK, 0.02))
P(box("engine", (-1.95, 0.25, 0.72), (1.2, 0.6, 0.5), CHROME, 0.06))
for i in range(4): P(cyl(f"intake{i}", (-2.4 + i * 0.3, 0.25, 0.95), (-2.4 + i * 0.3, 0.25, 1.06), 0.08, ORNG))
for i, mm in enumerate((RED, BLUE, ORNG)):
    P(torus(f"wire{i}", (-1.3 - i * 0.25, -0.35 + i * 0.12, 0.62), 0.16, 0.03, mm, "X"))
P(cyl("exhaust", (-2.9, 0, 0.92), (-3.35, 0, 0.98), 0.11, CHROME)); P(cyl("exhaust_in", (-3.3, 0, 0.975), (-3.36, 0, 0.985), 0.08, BAY))
P(box("rainlight", (-3.38, 0, 0.62), (0.05, 0.3, 0.1), GLOW, 0.01))
# wheels
WHEELS = []
for wx in (2.45, -2.4):
    for s in (-1, 1):
        wp = empty(f"wheel{wx}{s}", (wx, s * 1.55, 0.74), car)
        t = cyl(f"tyre{wx}{s}", (wx, s * 1.27, 0.74), (wx, s * 1.83, 0.74), 0.74, TYRE, 40); smooth(t)
        b = t.modifiers.new("bev", "BEVEL"); b.width = 0.1; b.segments = 4
        rim = cyl(f"rim{wx}{s}", (wx, s * 1.84, 0.74), (wx, s * 1.86, 0.74), 0.44, ORNG, 32)
        hub = cyl(f"hub{wx}{s}", (wx, s * 1.86, 0.74), (wx, s * 1.9, 0.74), 0.12, CHROME, 16)
        spoke = box(f"spoke{wx}{s}", (wx, s * 1.865, 0.74), (0.8, 0.03, 0.09), DARK, 0.01)   # shows the spin
        for o in (t, rim, hub, spoke): attach(o, wp)
        for a in ((0.9, 0.55), (0.9, 0.95)):
            P(cyl(f"arm{wx}{s}{a[1]}", (wx * 0.93 + (0.25 if wx > 0 else -0.25), s * 0.6, a[1] * 0.75), (wx, s * 1.3, 0.74), 0.035, DARK, 8))
        WHEELS.append(wp)
# wings
P(box("fwing", (3.72, 0, 0.27), (0.62, 3.5, 0.06), ORNG, 0.02)); P(box("fwing2", (3.55, 0, 0.38), (0.35, 3.3, 0.05), DARK, 0.02))
for s in (-1, 1): P(box(f"fplate{s}", (3.68, s * 1.77, 0.38), (0.7, 0.05, 0.3), DARK, 0.02))
P(box("rwing", (-3.25, 0, 2.08), (0.6, 2.7, 0.08), ORNG, 0.02)); P(box("rwing2", (-3.0, 0, 2.24), (0.32, 2.6, 0.06), DARK, 0.02))
for s in (-1, 1): P(box(f"rplate{s}", (-3.15, s * 1.36, 1.85), (0.8, 0.05, 0.75), DARK, 0.02))
P(box("pylon", (-3.2, 0, 1.45), (0.18, 0.08, 1.2), DARK, 0.02))
# livery: name on the pods, number roundel on the nose
for s in (-1, 1):
    tc = bpy.data.curves.new(f"name{s}", "FONT"); tc.body = "UNBRICK"; tc.extrude = 0.01; tc.size = 0.3; tc.align_x = "CENTER"
    try: tc.font = bpy.data.fonts.load("/System/Library/Fonts/Supplemental/Arial Black.ttf")
    except Exception: pass
    to = link(bpy.data.objects.new(f"name{s}", tc)); to.data.materials.append(CREAM)
    to.location = (-0.45, s * 1.2, 0.8); to.rotation_euler = (math.pi / 2, 0, 0 if s < 0 else math.pi); to.rotation_euler.x = math.radians(82 if s < 0 else 98)
    P(to)
rnd = P(cyl("roundel", (2.1, -0.44, 0.8), (2.1, -0.47, 0.8), 0.2, CREAM, 24)); rnd.rotation_euler = (0, 0, math.radians(-14))
nc = bpy.data.curves.new("num", "FONT"); nc.body = "1"; nc.size = 0.3; nc.align_x = "CENTER"; nc.extrude = 0.01
no = link(bpy.data.objects.new("num", nc)); no.data.materials.append(DARK); no.location = (2.1, -0.49, 0.7); no.rotation_euler = (math.pi / 2, 0, math.radians(-14)); P(no)
# engine cover: a lid over the bay hinged along its far (+Y) edge
hinge = empty("hinge", (-1.8, BW + 0.05, BZ1), car)
cover = loft("cover", [(-0.7, 0.74, 1.12, 1.58), (-1.1, 0.74, 1.12, 1.55), (-2.0, 0.6, 1.12, 1.36), (-2.95, 0.42, 1.12, 1.18)], DARK, sub=2)
cstripe = loft("cover_stripe", [(-0.72, 0.16, 1.5, 1.62), (-2.0, 0.14, 1.3, 1.4), (-2.9, 0.1, 1.12, 1.22)], ORNG, sub=1)
airbox = cyl("airbox", (-0.78, 0, 1.38), (-0.9, 0, 1.4), 0.16, BAY, 20); airbox.rotation_euler.y = math.radians(90)
for o in (cover, cstripe): attach(o, hinge)
for o in parts: attach(o, car)

# ------------------------------------------------------------------ Stash: pivots for every moving part
rig = empty("rig")
headp = empty("headp", (0, -0.1, 1.75), rig)
HEAD = ("head", "muzzle", "nose", "cheekL", "cheekR", "philtrum", "cowlick") + tuple(f"wh{a}{b}" for a in ("", "-") for b in ("10", "11", "12"))
headmat = O["head"].active_material
def basecol(m):
    try: return tuple(m.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value)
    except Exception: return srgb("#c87a45")
FURC = basecol(headmat)
# face rig
eyep = {}
for s, e in ((1, "1"), (-1, "-1")):
    RC = O["ring" + e].location; ep = empty("eyep" + e, (RC.x, RC.y - 0.02, RC.z), headp); eyep[e] = ep
    for n in ("eye" + e, "ring" + e, "glint" + e, ("glint2" + e) if e == "1" and "glint21" not in O else ("glint21" if e == "1" else "glint2-1")):
        if n in O: attach(O[n], ep)
earp = {}
for s, e, loc in ((1, "1", (0.44, -0.02, 2.26)), (-1, "-1", (-0.32, -0.02, 2.33))):
    p = empty("earp" + e, loc, headp); earp[e] = p
    for n in ("ear" + e, "tuft" + e): attach(O[n], p)
mouthp = empty("mouthp", (0, -0.9, 1.79), headp)
for n in ("smile", "tongue"): attach(O[n], mouthp)
for n in HEAD:
    if n in O and O[n].parent is None: attach(O[n], headp)
LIDM = mat("lid", FURC, 0.7); BROWM = mat("brow", "#4a2a1a", 0.6); MOUTHM = mat("mouth_in", "#3a1414", 0.6); TEETHM = mat("teeth", "#fbf6ee", 0.3)
lids = {}
for s, e in ((1, "1"), (-1, "-1")):
    bm = bmesh.new(); bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=16, radius=1.0)
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if v.co.z < -0.02], context="VERTS")
    LS = O["ring" + e].dimensions; for_scale = (LS.x * 0.56, 0.1, LS.z * 0.56)
    for v in bm.verts: v.co = Vector((v.co.x * for_scale[0], v.co.y * for_scale[1], v.co.z * for_scale[2]))
    lo = from_bm("lid" + e, bm, LIDM)
    sol = lo.modifiers.new("sol", "SOLIDIFY"); sol.thickness = 0.015
    RC = O["ring" + e].location; lp = empty("lidp" + e, (RC.x, RC.y - 0.015, RC.z), headp); lo.location = (0, 0, 0); lo.parent = lp; lids[e] = lp
    br = sphere("brow" + e, (0, 0, 0), (0.13, 0.035, 0.035), BROWM, 16, 8)
    bp = empty("browp" + e, (RC.x * 1.05, RC.y - 0.05, RC.z + 0.27), headp); br.parent = bp; lids["b" + e] = bp
mo = sphere("mouth_o", (0, 0, 0), (0.07, 0.03, 0.08), MOUTHM, 20, 10); mo.parent = mouthp
teeth = box("teeth", (0, -0.005, -0.01), (0.24, 0.03, 0.07), TEETHM, 0.015); teeth.parent = mouthp
gap = box("teeth_gap", (0, -0.03, -0.01), (0.25, 0.01, 0.006), MOUTHM, 0.0); gap.parent = mouthp
for i in (-1, 0, 1):
    g = box(f"tooth_line{i}", (i * 0.06, -0.03, -0.01), (0.006, 0.01, 0.075), MOUTHM, 0.0); g.parent = mouthp
TEETH = [teeth, gap] + [O[f"tooth_line{i}"] for i in (-1, 0, 1)]
# arms, legs, tail
sh = {}
for s, e in ((1, "1"), (-1, "-1")):
    p = empty("shp" + e, (s * 0.36, -0.42, 1.48), rig); sh[e] = p
    for n in ("arm" + e, "hand" + e): attach(O[n], p)
hip = {}
for s, e in ((1, "1"), (-1, "-1")):
    p = empty("hipp" + e, (s * 0.4, -0.05, 0.62), rig); hip[e] = p
    for n in ("thigh" + e, "foot" + e): attach(O[n], p)
TL = [O[f"tail{i}"].location.copy() for i in range(7)]
tp = []; prev = rig
for i in range(7):
    loc = (0, 0.42, 0.3) if i == 0 else tuple(TL[i - 1])
    p = empty(f"tailp{i}", loc, prev); attach(O[f"tail{i}"], p); tp.append(p); prev = p
for n in ("body", "belly"): attach(O[n], rig)
attach(headp, rig) if headp.parent is None else None
# helmet (open face, ears poke through the top) and the props Stash handles
HELM = mat("helmet", BRAND["cream"], 0.2, coat=1.0); HELMD = mat("helmet_dark", BRAND["orange"], 0.25, coat=1.0); VISOR = mat("visor", "#1a2233", 0.05, 0.4)
bm = bmesh.new(); bmesh.ops.create_uvsphere(bm, u_segments=40, v_segments=24, radius=1.0)
dead = [v for v in bm.verts if (v.co.y < -0.3 and -0.75 < v.co.z < 0.5) or v.co.z < -0.55]
bmesh.ops.delete(bm, geom=dead, context="VERTS")
for v in bm.verts: v.co = Vector((v.co.x * 0.86, v.co.y * 0.86, v.co.z * 0.84))
helmet = from_bm("helmet", bm, HELM); s_ = helmet.modifiers.new("sol", "SOLIDIFY"); s_.thickness = 0.06; helmet.modifiers.move(0, 0) if False else None
hs = torus("helmet_stripe", (0, 0.05, 0), 0.87, 0.05, HELMD, "X")
hv = box("visor", (0, -0.62, 0.52), (0.95, 0.42, 0.05), VISOR, 0.03); hv.rotation_euler.x = math.radians(-18)   # flipped-up visor peak
helmp = empty("helmp", (0, -0.1, 2.12), headp)
for o in (helmet, hs, hv): o.parent = helmp
SDM = mat("sd_handle", BRAND["orange"], 0.3);
sd = [cyl("sd_handle", (0, 0, -0.12), (0, 0, 0.12), 0.06, SDM, 16), cyl("sd_shaft", (0, 0, 0.12), (0, 0, 0.5), 0.018, CHROME, 10),
      cyl("sd_tip", (0, 0, 0.5), (0, 0, 0.56), 0.018, CHROME, 10, r2=0.004)]
sdp = empty("sdp", (0.22, -0.66, 1.0), sh["1"])
for o in sd: o.parent = sdp
BREAD = mat("bread", "#e8c07a", 0.6); CRUST = mat("crust", "#b9782f", 0.6); HAM = mat("ham", "#e88a92", 0.45); LETT = mat("lettuce", "#7cc040", 0.5)
sw = [box("sw_b1", (0, 0, 0.09), (0.42, 0.36, 0.07), BREAD, 0.03), box("sw_ham", (0.01, -0.01, 0.035), (0.46, 0.4, 0.04), HAM, 0.02),
      box("sw_let", (-0.01, 0.01, 0.005), (0.47, 0.41, 0.02), LETT, 0.01), box("sw_b2", (0, 0, -0.04), (0.42, 0.36, 0.07), BREAD, 0.03)]
swp = empty("swp", (-0.22, -0.7, 1.05), sh["-1"])
for o in sw: o.parent = swp

movable = [o for o in O if o.type in ("MESH", "CURVE", "EMPTY", "FONT", "CURVES") and o.name != "Camera"]
BASE = {o.name: (o.location.copy(), o.rotation_euler.copy(), o.scale.copy()) for o in movable}
WANT = {}
def apply_hide():
    for n, v in list(WANT.items()):
        if n in FUR: WANT[FUR[n].name] = v
    for n, v in WANT.items():
        if n in O and O[n].hide_render != v: O[n].hide_render = v
def reset():
    for o in movable:
        l, r, s = BASE[o.name]; o.location = l.copy(); o.rotation_euler = r.copy(); o.scale = s.copy()
        WANT[o.name] = False
    for n in list(O.keys()):
        if n == "Plane" or n.startswith("Cube"): WANT[O[n].name] = True

# ------------------------------------------------------------------ pose
NEUTRAL = dict(x=0.0, y=-2.5, z=0.0, yaw=0.0, pitch=0.0, roll=0.0, sq=0.0, hp=0.0, hy=0.0, hr=0.0,
               a1=0.0, a2=0.0, s1=0.0, s2=0.0, k1=0.0, k2=0.0, tc=0.0, tw=0.0, ep=0.0, es=0.0,
               eo=1.0, lid=0.0, lid2=None, brow=0.0, bh=0.0, smile=1.0, skew=0.0, mo=0.0, teeth=0.0, blink=0.0,
               helm=0.0, hdx=0.0, hdz=0.0, cover=0.0, wheel=0.0, sd=0.0, sw=0.0, legs=1.0, look=0.0)
SEAT = dict(x=0.25, y=0.0, z=0.6, yaw=math.pi / 2, k1=1.35, k2=1.35, tc=0.35)
STAND_CAR = dict(x=0.6, y=-2.45, z=0.0, yaw=0.0)
STAND_BAY = dict(x=-1.05, y=-2.15, z=0.0, yaw=0.0)
def pose(p):
    reset(); g = lambda k: p.get(k, NEUTRAL[k])
    rig.location = (g("x"), g("y"), g("z")); rig.rotation_euler = Euler((g("pitch"), g("roll"), g("yaw")), "XYZ")
    sq = 0.6 * g("sq"); rig.scale = (STASH_S * (1 - sq * 0.5), STASH_S * (1 - sq * 0.5), STASH_S * (1 + sq))
    headp.rotation_euler = (g("hp"), g("hr"), g("hy"))
    for e, s in (("1", 1), ("-1", -1)):
        sh[e].rotation_euler = (-g("a" + ("1" if e == "1" else "2")), -s * g("s" + ("1" if e == "1" else "2")), 0)
        hip[e].rotation_euler = (-g("k" + ("1" if e == "1" else "2")), 0, 0)
        earp[e].rotation_euler = (-g("ep"), -s * g("es"), 0)
        eo = g("eo"); eyep[e].scale = (eo, 1, eo * (1 - 0.0))
        lid = g("lid") if (e == "1" or p.get("lid2") is None) else p["lid2"]
        lid = max(lid, g("blink"))
        lids[e].rotation_euler = (math.radians(-95 + 175 * lid), 0, 0); lids[e].scale = (eo * 1.02, 1, eo * 1.02)
        b = g("brow"); bp = lids["b" + e]; bp.location.z += 0.1 * g("bh") + 0.06 * (eo - 1)
        bp.rotation_euler = (0, s * 0.5 * b, 0)                       # b<0: inner ends down (cross / determined)
        if g("helm") > 0.5: bp.location.z -= 0.02
    st_k = min(1.0, max(0.0, (g("eo") - 1.0) * 2.5) + 0.6 * g("mo")); sq_k = min(1.0, max(0.0, g("smile") - 1.1) * 1.4)
    for n in ("head", "muzzle", "cheekL", "cheekR"):
        sk = O[n].data.shape_keys if n in O and O[n].type == "MESH" else None
        if sk and "Stretch" in sk.key_blocks: sk.key_blocks["Stretch"].value = st_k; sk.key_blocks["Squash"].value = sq_k
    m = mouthp; sm = g("smile")
    m.scale = (0.6 + 0.4 * sm + 0.3 * max(0, sm - 1), 1, max(0.08, sm))
    m.rotation_euler = (0, g("skew"), 0)
    mo = g("mo"); O["mouth_o"].scale = (mo, mo, mo) if mo > 0.02 else (0, 0, 0); WANT[O["mouth_o"].name] = mo <= 0.02
    if mo > 0.02 or g("teeth") > 0.5: WANT[O["smile"].name] = True; WANT[O["tongue"].name] = True
    if sm < 0.6: WANT[O["tongue"].name] = True
    for t in TEETH: WANT[t.name] = g("teeth") < 0.5
    # tail: curl + travelling wave (phase comes in via look param 'tw' as amplitude and global t)
    for i, q in enumerate(tp):
        ph = p.get("_t", 0) * 0.55 - i * 0.7
        q.rotation_euler = (g("tc") * (0.6 if i else 1) + p.get("_tcd", 0) * (0.5 + i * 0.12), g("tw") * math.sin(ph) * (0.3 + i * 0.12), 0)
    hz = g("helm")
    WANT[helmp.name] = hz <= 0.01
    for o in (helmet, O["helmet_stripe"], O["visor"]): WANT[o.name] = hz <= 0.01
    helmp.location.y += g("hdx"); helmp.location.z += g("hdz")
    if hz > 0.5:                                                # ears poke out through the top
        for e, s in (("1", 1), ("-1", -1)):
            earp[e].location.z += 0.22; earp[e].location.x += s * 0.03
    WANT[sdp.name] = g("sd") < 0.5; [WANT.__setitem__(o.name, g("sd") < 0.5) for o in sd]
    [WANT.__setitem__(o.name, g("sw") < 0.5) for o in sw]
    if g("legs") < 0.5:
        for e in ("1", "-1"): WANT["thigh" + e] = WANT["foot" + e] = True
    hinge.rotation_euler = (-math.radians(112) * g("cover"), 0, 0)
    for w in WHEELS: w.rotation_euler = (0, g("wheel"), 0)

# ------------------------------------------------------------------ key interpolation
def ease(k, kind):
    k = max(0, min(1, k))
    if kind == "lin": return k
    if kind == "in": return k * k * k
    if kind == "out": return 1 - (1 - k) ** 3
    if kind == "snap": return 1 - (1 - k) ** 5
    if kind == "back": c = 1.9; return 1 + (c + 1) * (k - 1) ** 3 + c * (k - 1) ** 2      # overshoots then settles
    return k * k * (3 - 2 * k)

STEP = {"sw", "sd", "teeth", "legs"}      # on/off things switch, they don't blend
def build(n, keys, base):
    """keys: [(frame, {params}, ease)] -> n pose dicts. Each param interpolates between the keys that mention it."""
    track = {}
    for f, d, *e in keys:
        for k, v in d.items(): track.setdefault(k, []).append((f, v, e[0] if e else "smooth"))
    for k, ks in track.items():                      # a param first keyed later starts from the base pose
        if ks[0][0] > 0 and k in base and isinstance(base[k], (int, float)): ks.insert(0, (0, base[k], "smooth"))
    out = []
    for i in range(n):
        p = dict(base)
        for k, ks in track.items():
            if i <= ks[0][0]: p[k] = ks[0][1]; continue
            if i >= ks[-1][0]: p[k] = ks[-1][1]; continue
            for (f0, v0, _), (f1, v1, e1) in zip(ks, ks[1:]):
                if f0 <= i <= f1:
                    if k in STEP: p[k] = v1 if i >= f1 else v0
                    elif isinstance(v0, (int, float)) and isinstance(v1, (int, float)):
                        p[k] = v0 + (v1 - v0) * ease((i - f0) / max(1e-6, f1 - f0), e1)
                    else: p[k] = v1 if i >= f1 else v0
                    break
        out.append(p)
    return out

def secondary(poses, t0=0):
    """Tail and ears lag behind the body: driven by the rig's vertical acceleration and head turns."""
    zs = [p.get("z", 0) for p in poses]; hs = [p.get("hp", 0) for p in poses]
    for i, p in enumerate(poses):
        a = (zs[min(i + 1, len(zs) - 1)] - 2 * zs[i] + zs[max(i - 1, 0)]) if 0 < i < len(zs) - 1 else 0
        v = zs[min(i + 1, len(zs) - 1)] - zs[max(i - 1, 0)]
        dh = hs[min(i + 1, len(hs) - 1)] - hs[max(i - 1, 0)]
        p["ep"] = p.get("ep", 0) + max(-0.5, min(0.6, v * 1.6 - dh * 1.2))
        p["_tcd"] = max(-0.4, min(0.4, -a * 5 + v * 0.8))
        p["_t"] = t0 + i
        p.setdefault("tw", 0.18)
    return poses

# ------------------------------------------------------------------ the sets
SETS = {}
def S(name, n, keys, base, fps=24, loop=False, t0=0, events=None):
    SETS[name] = dict(poses=secondary(build(n, keys, base), t0), fps=fps, loop=loop, events=events or {})

stand = dict(NEUTRAL, **STAND_CAR)
seat = dict(NEUTRAL, **SEAT)
helmed = dict(seat, helm=1.0)
S("car_idle", 1, [(0, {})], dict(stand, legs=1), fps=1)
SETS["car_idle"]["hide_stash"] = True
SETS["car_open"] = dict(poses=[dict(stand, cover=1.0)], fps=1, loop=False, events={}, hide_stash=True)
# climb: look at the car, a sly glance at the viewer, crouch (anticipation), leap on an arc, land in the seat, settle
S("climb", 30, [
    (0, dict(hy=0.0, hp=0.0, smile=1.0)),
    (4, dict(hy=0.7, hp=-0.05, lid=0.15), "out"),                       # looks at the car
    (8, dict(hy=0.7, brow=0.4, bh=0.4, eo=1.12), "snap"),                # ooh!
    (11, dict(hy=-0.25, lid=0.45, smile=1.35, skew=0.12, brow=0.2, bh=0.0, eo=1.0), "snap"),   # smug glance at the viewer
    (14, dict(hy=-0.25), "lin"),
    (16, dict(z=0.0, sq=0.0, yaw=0.0, x=0.6, y=-2.45, hy=0.5, lid=0.1, smile=1.0, skew=0.0, a1=0.0, a2=0.0, k1=0, k2=0)),
    (18, dict(sq=-0.22, z=-0.05, a1=-0.5, a2=-0.5, hp=0.15), "out"),     # crouch
    (20, dict(sq=0.25, z=1.2, x=0.5, y=-1.6, yaw=0.9, a1=1.8, a2=1.8, k1=-0.4, k2=-0.4, hp=-0.15, eo=1.1), "out"),   # stretch up
    (22, dict(sq=0.05, z=2.1, x=0.35, y=-0.7, yaw=1.4, k1=0.8, k2=0.8, a1=1.0, a2=1.0), "out"),
    (24, dict(sq=0.0, z=0.9, x=0.25, y=0.0, yaw=math.pi / 2, k1=1.3, k2=1.3, a1=0.4, a2=0.4, hp=0.1), "in"),
    (25, dict(sq=-0.2, z=0.50, eo=0.9), "in"),                           # lands: squash
    (27, dict(sq=0.06, z=0.64, hp=-0.05, eo=1.0), "out"),
    (29, dict(sq=0.0, z=0.60, hp=0.0, hy=0.0, a1=0.3, a2=0.3, tc=0.35), "smooth"),
], dict(stand, tc=0.0), fps=24)
# helmet: reaches down, lifts it high (proud), pulls it on (squish), wiggles it, ears pop through
S("helmet", 30, [
    (0, dict(a1=0.3, a2=0.3, hp=0.0, helm=0.0, hdx=-0.5, hdz=-1.25)),
    (4, dict(a1=0.9, a2=0.9, hp=0.35, pitch=0.12), "out"),
    (5, dict(helm=1.0, hdx=-0.5, hdz=-1.25), "lin"),
    (10, dict(a1=2.6, a2=2.6, hp=-0.3, pitch=-0.05, hdx=-0.1, hdz=1.1, eo=1.1, brow=0.5, bh=0.5, smile=1.4), "out"),   # holds it up high
    (14, dict(a1=2.7, a2=2.7, hdz=1.2), "lin"),
    (17, dict(a1=2.3, a2=2.3, hdz=0.0, hdx=0.0, hp=0.1, sq=-0.08, eo=0.8, lid=0.5, smile=0.7), "in"),             # pulls it on
    (19, dict(sq=0.04, hr=0.12, eo=1.0, lid=0.0), "out"),
    (21, dict(hr=-0.12, a1=2.2, a2=2.0), "smooth"),
    (23, dict(hr=0.05, sq=0.0, a1=1.2, a2=1.2)),
    (26, dict(hr=0.0, a1=0.6, a2=0.6, smile=1.25, lid=0.3, skew=0.1, hy=-0.6, brow=0.1, bh=0.0), "out"),         # to the viewer: ready
    (29, dict(hy=-0.6)),
], dict(seat), fps=24)
# lean: the determined straight face, head forward, hands on the wheel
S("lean", 18, [
    (0, dict(hy=-0.6, smile=1.25, lid=0.3, skew=0.1, a1=0.6, a2=0.6)),
    (3, dict(hy=-0.6, lid=0.0, eo=1.05), "snap"),
    (7, dict(hy=-0.45, hp=0.22, pitch=0.08, smile=0.12, skew=0.0, lid=0.42, brow=-0.9, bh=-0.4, a1=1.1, a2=1.1, ep=-0.4, es=0.2), "in"),
    (8, dict(sq=-0.04), "lin"),
    (11, dict(sq=0.0, hp=0.25)),
    (17, dict(hp=0.25, hy=-0.45)),
], dict(helmed), fps=24)
# stall: double-take: a beat of nothing, tiny look down, then the big pop: eyes wide, brows up, mouth O, ears up
S("stall", 30, [
    (0, dict(hy=-0.45, hp=0.25, pitch=0.08, smile=0.12, lid=0.42, brow=-0.9, bh=-0.4, a1=1.1, a2=1.1)),
    (4, dict(hp=0.5, hy=0.2, lid=0.3, brow=-0.3, bh=0.0), "out"),           # glances down at the dash
    (7, dict(hp=0.5, hy=0.2)),
    (9, dict(hp=-0.3, hy=-0.7, pitch=-0.18, sq=0.12, eo=1.35, lid=0.0, brow=0.9, bh=1.0, smile=0.4, mo=1.0, ep=0.6, a1=1.7, a2=1.6, tc=0.6), "snap"),
    (12, dict(sq=0.0, hp=-0.2), "out"),
    (20, dict(hp=-0.15, hr=0.06, eo=1.3)),
    (24, dict(hr=-0.06, eo=1.0, lid=0.55, lid2=0.35, brow=-0.2, bh=0.0, mo=0.0, smile=0.5, skew=-0.15, hy=-0.75, hp=0.05, pitch=0.0, a1=0.6, a2=0.6, ep=0.0), "out"),   # flat, annoyed stare at the viewer
    (29, dict(hr=0.0, lid=0.6, lid2=0.4)),
], dict(helmed), fps=24)
# hopout: eye-roll sigh, grabs the screwdriver, hops out on an arc to the engine bay, flips the cover open
hop_bay = dict(STAND_BAY)
S("hopout", 34, [
    (0, dict(hy=-0.75, lid=0.6, lid2=0.4, smile=0.5, skew=-0.15, a1=0.6, a2=0.6, brow=-0.2)),
    (3, dict(hp=-0.35, hy=-0.4, lid=0.75, lid2=0.75, eo=1.0), "out"),     # rolls eyes up
    (6, dict(hp=0.1, hy=-0.3, lid=0.2, lid2=0.2, smile=0.8, skew=0.0, brow=-0.5, bh=-0.2), "out"),
    (8, dict(a1=0.4, sd=1.0, hp=0.2), "out"),                            # grabs screwdriver
    (10, dict(sq=-0.15, z=0.50, a1=1.6, sd=1.0), "out"),                  # crouch in seat
    (13, dict(sq=0.2, z=1.6, x=-0.2, y=-0.8, yaw=0.9, k1=0.2, k2=0.2, a1=2.4, a2=1.2), "out"),
    (16, dict(sq=0.0, z=1.0, x=-0.8, y=-1.8, yaw=0.15, k1=0.0, k2=0.0), "smooth"),
    (18, dict(sq=-0.2, z=0.0, x=-1.05, y=-2.15, yaw=0.0, a1=0.8, a2=0.5, hp=0.1, hy=0.0), "in"),
    (20, dict(sq=0.05, z=0.06), "out"),
    (22, dict(sq=0.0, z=0.0, hy=0.6, hp=-0.1, a2=0.4), "smooth"),
    (25, dict(a2=2.5, s2=-0.2, hp=-0.3, hy=0.5, cover=0.0), "out"),      # reaches up for the cover
    (29, dict(cover=1.05, a2=2.9), "out"),
    (31, dict(cover=0.97, a2=1.0, hp=0.0), "smooth"),
    (33, dict(cover=1.0, a2=0.3, hy=0.3, brow=-0.6, lid=0.25)),
], dict(helmed, tc=0.0, k1=0, k2=0), fps=24)
# dive: looks at the camera with gritted determination, crouch, dives head first into the bay, legs up
DIVE = dict(x=-1.1, y=-0.6, z=1.25, yaw=0.0 + math.pi, pitch=2.05, k1=-0.7, k2=-0.5, a1=2.9, a2=2.9)
S("dive", 24, [
    (0, dict(hy=0.3, brow=-0.6, lid=0.25, cover=1.0, a1=0.8, a2=0.3, sd=1.0)),
    (3, dict(hy=-0.2, teeth=1.0, smile=1.0, brow=-1.0, bh=-0.4, lid=0.3), "snap"),    # gritted teeth at the viewer
    (8, dict(hy=-0.2)),
    (10, dict(hy=0.0, yaw=0.5, sq=-0.25, z=-0.06, a1=-0.6, a2=-0.6, hp=0.25), "out"),
    (12, dict(yaw=1.6, sq=-0.28, eo=0.85), "lin"),
    (15, dict(x=-1.1, y=-1.6, z=1.9, yaw=math.pi, pitch=0.9, sq=0.28, a1=3.0, a2=3.0, k1=0.3, k2=0.3), "out"),
    (18, dict(x=-1.1, y=-0.75, z=1.6, pitch=1.9, sq=0.15, k1=-0.5, k2=-0.4), "smooth"),
    (20, {**DIVE, "sq": -0.12}, "in"),
    (22, dict(sq=0.05, k1=-0.9, k2=-0.3), "out"),
    (23, dict(sq=0.0, k1=-0.6, k2=-0.6)),
], dict(hop_bay, helm=1.0, cover=1.0), fps=24)
# dig: loop. body rocks side to side, one arm (shoulder) at a time; legs paddle out of phase; tail flags
dig = []
N = 16
for i in range(N):
    t = i / N * 2 * math.pi
    dig.append({**NEUTRAL, "helm": 1.0, "cover": 1.0, **DIVE, **dict(
                    roll=0.13 * math.sin(t), z=DIVE["z"] + 0.05 * abs(math.sin(t)), x=DIVE["x"] + 0.06 * math.sin(t),
                    k1=-0.7 + 0.55 * math.sin(t + 0.6), k2=-0.6 - 0.55 * math.sin(t + 0.6),
                    a1=2.9 + 0.35 * max(0, math.sin(t)), a2=2.9 + 0.35 * max(0, -math.sin(t)),
                    sq=0.04 * math.sin(2 * t), tw=0.4, tc=-0.2 + 0.15 * math.sin(t * 2))})
SETS["dig"] = dict(poses=secondary(dig, 0), fps=24, loop=True, events={"throw_left": [4], "throw_right": [12]})
for p in SETS["dig"]["poses"]: p["tw"] = 0.4
# startled: the cat bursts out: legs jolt straight up, freeze (hold), tail bristles
S("startle", 18, [
    (0, {**DIVE, "k1": -0.7, "k2": -0.6, "tc": -0.2}),
    (2, dict(z=DIVE["z"] + 0.35, k1=-1.6, k2=-1.6, sq=0.2, tc=-0.6, tw=0.0), "snap"),
    (10, dict(z=DIVE["z"] + 0.3, k1=-1.55, k2=-1.62, sq=0.18), "lin"),     # frozen hold
    (14, dict(z=DIVE["z"], k1=-0.8, k2=-0.6, sq=-0.06, tc=-0.2), "in"),
    (17, dict(sq=0.0, tw=0.3)),
], dict(NEUTRAL, helm=1.0, cover=1.0), fps=24)
# emerge: pops out backwards, wobbly, then a slow head turn to the viewer; holds up a ham sandwich, proud smile, tosses it
S("sandwich", 64, [
    (0, dict(**DIVE)),
    (4, dict(x=-1.1, y=-1.5, z=1.2, pitch=0.6, sq=0.15, k1=0.0, k2=0.0, a1=1.0, a2=1.0), "out"),
    (8, dict(x=-1.05, y=-2.15, z=0.0, pitch=0.0, yaw=math.pi, sq=-0.18, a1=0.2, a2=0.3, eo=0.9), "in"),
    (10, dict(sq=0.0, hr=0.25), "out"),
    (12, dict(hr=-0.2, yaw=math.pi * 0.95), "smooth"),
    (14, dict(hr=0.0)),
    (18, dict(yaw=math.pi * 0.6), "smooth"),                                # turns...
    (24, dict(yaw=0.0, hy=0.25, eo=1.0, lid=0.0), "out"),                   # ...and looks out at the viewer
    (27, dict(hy=0.0)),
    (30, dict(brow=0.6, bh=0.6, eo=1.15, smile=1.2), "snap"),               # a little "oh, and..."
    (33, dict(sw=1.0, a2=0.4), "lin"),
    (38, dict(a2=1.0, s2=1.45, hy=0.35, hp=-0.05, smile=1.7, lid=0.35, brow=0.3, bh=0.2, eo=1.0), "back"),   # proudly holds up the sandwich
    (46, dict(a2=1.1, s2=1.5)),
    (49, dict(a2=2.4, s2=0.9, hy=0.5, hp=-0.15, pitch=-0.1, sq=0.08, smile=1.4, lid=0.5), "out"),   # wind-up over the shoulder
    (51, dict(a2=0.6, s2=0.6, pitch=0.12, sq=-0.06, sw=0.0, hy=-0.1, smile=1.9, lid=0.55, skew=0.1), "snap"),   # toss (release on 51)
    (55, dict(a2=-0.2, s2=0.2, pitch=0.0, sq=0.0), "out"),
    (63, dict(a2=0.2, s2=0.0, hy=0.0, smile=1.6, lid=0.5)),
], dict(hop_bay, helm=1.0, cover=1.0, a1=0.3, a2=0.3, legs=1), fps=24, events={"release": [51]})
# hopin: hops back into the seat, reaches back, slams the cover, smug nod
S("hopin", 36, [
    (0, dict(x=-1.05, y=-2.15, z=0.0, yaw=0.0, smile=1.6, lid=0.5, a2=0.2)),
    (3, dict(sq=-0.2, z=-0.04, hy=-0.6, smile=1.2, lid=0.1), "out"),
    (6, dict(sq=0.22, z=1.5, x=-0.5, y=-1.3, yaw=0.8, a1=2.0, a2=2.0, k1=0.3, k2=0.3), "out"),
    (9, dict(sq=0.0, z=1.4, x=0.15, y=-0.3, yaw=1.4, k1=1.2, k2=1.2), "smooth"),
    (11, dict(z=0.50, x=0.25, y=0.0, yaw=math.pi / 2, sq=-0.2, k1=1.35, k2=1.35, a1=0.5, a2=0.5, hy=0.0), "in"),
    (13, dict(z=0.62, sq=0.04), "out"),
    (15, dict(z=0.60, sq=0.0, hy=1.2, a1=0.8, s1=0.0, cover=1.0), "smooth"),   # looks back at the cover
    (19, dict(a1=3.2, s1=0.3, hy=1.3, pitch=-0.15), "out"),
    (22, dict(cover=0.0, a1=1.5, pitch=0.05, sq=-0.06), "in"),               # slam
    (23, dict(cover=0.04, sq=0.0), "out"),
    (24, dict(cover=0.0)),
    (28, dict(hy=-0.6, hp=0.0, pitch=0.0, a1=0.6, smile=1.35, skew=0.15, lid=0.45, brow=0.2), "out"),   # smug half-lidded grin
    (31, dict(hp=0.18), "out"), (33, dict(hp=-0.02), "smooth"), (35, dict(hp=0.0)),
], dict(seat, helm=1.0, cover=1.0, tc=0.35), fps=24)
# go: determined lean, then the launch (stretch handled by the desktop: these frames tilt back and squash)
S("go", 14, [
    (0, dict(hy=-0.6, smile=1.35, skew=0.15, lid=0.45, a1=0.6, a2=0.6)),
    (3, dict(hy=-0.5, hp=0.4, pitch=0.15, smile=0.1, skew=0.0, lid=0.45, brow=-1.0, bh=-0.4, a1=1.1, a2=1.1, ep=-0.5, teeth=0.0), "snap"),
    (7, dict(hp=0.42)),
    (8, dict(teeth=1.0, smile=1.0)),
    (10, dict(hp=-0.45, pitch=-0.3, eo=1.25, lid=0.0, brow=0.6, bh=0.6, ep=1.0, es=0.5, tc=1.0, wheel=8.0), "snap"),   # g-force snaps head back
    (13, dict(hp=-0.5, wheel=16.0)),
], dict(helmed, cover=0.0), fps=24)

# ------------------------------------------------------------------ render + anchors
def proj(p): return uv(sc, cam, p)
STASH_OBJS = [o for o in O if o.name in BASE and (o.parent and (o.parent == rig or o.parent.name.startswith(("headp", "shp", "hipp", "tailp", "eyep", "earp", "mouthp", "lidp", "browp", "helmp", "sdp", "swp")))) or o.name == "rig"]
bay_top = Vector(((BX0 + BX1) / 2, 0, BZ1 + 0.1))
anchors = dict(bay=proj(bay_top), bay_left=proj((BX0 + 0.3, 0, BZ1)), bay_right=proj((BX1 - 0.2, 0, BZ1)),
               exhaust=proj((-3.4, 0, 0.98)), rear=proj((-3.5, 0, 1.0)), rear_wing=proj((-3.4, 0, 2.1)),
               nose=proj((4.0, 0, 0.5)), ground_front=proj((2.45, -1.55, 0.0)), ground_rear=proj((-2.4, -1.55, 0.0)),
               ground=proj((0, -1.55, 0.0)), seat=proj((0.25, 0, 1.6)),
               stand=proj((STAND_CAR["x"], STAND_CAR["y"], 0)), stand_head=proj((STAND_CAR["x"], STAND_CAR["y"], 2.9)))
meta = dict(size=[W, H], anchors=anchors, sets={})
order = [k for k in SETS if not ONLY or k in ONLY]
for name in order:
    st = SETS[name]; hands = []; heads = []
    for i, p in enumerate(st["poses"]):
        import time; _t = time.time(); pose(p)
        hide = st.get("hide_stash", False)
        for o in STASH_OBJS:
            if hide: WANT[o.name] = True
        apply_hide(); bpy.context.view_layer.update()
        if opts.get('dbg') and i == int(opts['dbg']): print('DBG', [(o.name, o.hide_render, tuple(round(v, 2) for v in o.matrix_world.translation)) for o in sw + [O['hand-1'], O['arm-1']]], p.get('sw'), p.get('a2'))
        print('TIMING pose', round(time.time() - _t, 2)); _t = time.time()
        hands.append([proj(O["hand1"].matrix_world.translation), proj(O["hand-1"].matrix_world.translation)])
        heads.append(proj(headp.matrix_world @ Vector((0, -0.05, 0.3))))
        if i % EVERY == 0 or i == len(st["poses"]) - 1:
            sc.render.filepath = os.path.join(OUT, f"{name}_{i:02d}.png"); bpy.ops.render.render(write_still=True); print('TIMING render', round(time.time() - _t, 2))
    meta["sets"][name] = dict(frames=len(st["poses"]), fps=st["fps"], loop=st["loop"], events=st["events"], hands=hands, head=heads)
mp = os.path.join(OUT, "stage.json")
if os.path.isfile(mp) and ONLY:
    old = json.load(open(mp)); old["sets"].update(meta["sets"]); old["anchors"] = anchors; old["size"] = [W, H]; meta = old
json.dump(meta, open(mp, "w"), indent=1); print("DONE", OUT)
