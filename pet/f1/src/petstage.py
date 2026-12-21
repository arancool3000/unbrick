# Stash desktop-pet scenes, rendered like the F1 scene: keyed performances, real renders, per-frame anchors.
#   blender -b ../stash-v5.blend --python petstage.py -- [out_dir] [only=set1,set2] [scale=1.0] [samples=10]
#   frames4/ was rendered at scale=2 (800x800, 2x), with --python ../../shrink_eyes.py first (pet/shrink_eyes.py)
# Every set is a list of poses built from keyed parameters (smoothstep between keys, per-key easing), plus
# secondary motion (tail and ears follow the body's acceleration) computed over the whole set.
import bpy, sys, os, math, json, random
from mathutils import Vector, Matrix, Euler
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from f1lib import *

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = argv[0] if argv and "=" not in argv[0] else os.path.join(os.path.dirname(os.path.abspath(__file__)), "out", "pet")
opts = dict(a.split("=", 1) for a in argv if "=" in a)
ONLY = set(opts["only"].split(",")) if "only" in opts else None
SCALE = float(opts.get("scale", 1.0)); SAMPLES = int(opts.get("samples", 10)); EVERY = int(opts.get("every", 1))
os.makedirs(OUT, exist_ok=True)
W, H = int(400 * SCALE), int(400 * SCALE)
sc = setup_render(W, H, opts.get("engine", "CYCLES"), SAMPLES)
O = bpy.data.objects
for n in list(O.keys()):
    if n == "Plane" or n.startswith("Cube"): O[n].hide_render = True; O[n].hide_viewport = True
cam = O["Camera"]; cam_look(cam, (2.55, -4.75, 1.45), (0, 0, 1.0), 40)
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

attach(headp, rig) if headp.parent is None else None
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
               helm=0.0, hdx=0.0, hdz=0.0, cover=0.0, wheel=0.0, sd=0.0, sw=0.0, legs=1.0, look=0.0, kl=0.0)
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
        if e == "-1": hip[e].scale = (1 + 0.2 * g("kl"), 1 + 0.2 * g("kl"), 1 + g("kl"))      # cartoon stretch of the kicking leg
        earp[e].rotation_euler = (-g("ep"), -s * g("es"), 0)
        eo = g("eo"); eyep[e].scale = (eo, 1, eo * (1 - 0.0))
        lid = g("lid") if (e == "1" or p.get("lid2") is None) else p["lid2"]
        lid = max(lid, g("blink"))
        lids[e].rotation_euler = (math.radians(-95 + 175 * lid), 0, 0); lids[e].scale = (eo * 1.02, 1, eo * 1.02)
        b = g("brow"); bp = lids["b" + e]; bp.location.z += 0.1 * g("bh") + 0.06 * (eo - 1)
        bp.rotation_euler = (0, s * 0.5 * b, 0)                       # b<0: inner ends down (cross / determined)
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
    if g("legs") < 0.5:
        for e in ("1", "-1"): WANT["thigh" + e] = WANT["foot" + e] = True

# ------------------------------------------------------------------ key interpolation
def ease(k, kind):
    k = max(0, min(1, k))
    if kind == "lin": return k
    if kind == "in": return k * k * k
    if kind == "out": return 1 - (1 - k) ** 3
    if kind == "snap": return 1 - (1 - k) ** 5
    if kind == "back": c = 1.9; return 1 + (c + 1) * (k - 1) ** 3 + c * (k - 1) ** 2      # overshoots then settles
    return k * k * (3 - 2 * k)

STEP = {"teeth", "legs"}      # on/off things switch, they don't blend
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
        p["_tcd"] = max(-0.15, min(0.15, -a * 2 + v * 0.4))
        p["_t"] = t0 + i
        p.setdefault("tw", 0.18)
    return poses


#SETS
# ------------------------------------------------------------------ the pet sets (24 fps, Stash in place; the desktop moves the window)
for n in list(O.keys()):
    if n.startswith("Cube"): O[n].hide_render = True
SETS = {}
def S(name, n, keys, base, loop=False, t0=0, events=None, adv=None):
    SETS[name] = dict(poses=secondary(build(n, keys, base), t0), fps=24, loop=loop, events=events or {}, adv=adv or [0.0] * n)
R = 1.45                                    # yaw: facing screen-right, three-quarter toward the viewer
ST = dict(NEUTRAL, x=0.0, y=0.0, z=0.0, yaw=R, hy=-0.45, tc=0.0)
# hop: one squirrel hop, loops. contact 0-2 and 10-11 (no travel), flight 3-9 (travel), so feet never slide
HOP = [(0, dict(z=0.0, sq=-0.10, k1=0.25, k2=0.25, a1=0.35, a2=0.35, pitch=0.05, hp=-0.02)),
       (2, dict(z=0.0, sq=-0.20, k1=0.55, k2=0.55, a1=0.25, a2=0.25, pitch=0.12, hp=-0.08), "out"),
       (4, dict(z=0.18, sq=0.20, k1=-0.35, k2=-0.30, a1=0.80, a2=0.75, pitch=0.22, hp=-0.15), "snap"),
       (7, dict(z=0.42, sq=0.04, k1=0.55, k2=0.50, a1=0.55, a2=0.55, pitch=0.12, hp=-0.08), "out"),
       (10, dict(z=0.0, sq=-0.16, k1=0.10, k2=0.15, a1=0.30, a2=0.30, pitch=0.0, hp=0.04), "in"),
       (11, dict(z=0.0, sq=-0.12, k1=0.22, k2=0.22, a1=0.34, a2=0.34, pitch=0.04, hp=0.0))]
adv = [0, 0, 0, .04, .12, .14, .15, .15, .14, .12, .14, 0]; t = sum(adv); adv = [a / t for a in adv]
S("hop", 12, HOP, ST, loop=True, adv=adv)
S("hop_start", 6, [(0, dict(sq=0.0, k1=0, k2=0, a1=0, a2=0)), (5, dict(sq=-0.10, k1=0.25, k2=0.25, a1=0.35, a2=0.35, pitch=0.05), "smooth")], ST)
S("hop_stop", 10, [(0, dict(sq=-0.12, k1=0.22, k2=0.22, a1=0.34, a2=0.34, pitch=0.04)),
                   (3, dict(sq=-0.22, k1=0.35, k2=0.35, pitch=-0.04), "out"), (6, dict(sq=0.06, k1=0, k2=0, a1=0, a2=0, pitch=0.0), "out"),
                   (9, dict(sq=0.0), "smooth")], ST)
S("idle", 36, [(0, dict(sq=0.0, hy=-0.35, blink=0)), (10, dict(sq=0.03, hp=-0.03)), (17, dict(blink=0.0)), (19, dict(blink=1.0), "snap"),
               (22, dict(blink=0.0), "out"), (26, dict(sq=0.0, hp=0.0, hy=-0.25)), (35, dict(sq=0.0, hy=-0.35))], ST, loop=True)
# spot: looks at the thing (up-right), looks away - nothing - SNAP back (double take), then a suspicious squint
S("spot", 52, [(0, dict(hy=-0.35, hp=0.0)),
               (6, dict(hy=0.45, hp=-0.25), "out"), (12, dict(hy=0.45, hp=-0.25)),
               (17, dict(hy=-0.55, hp=0.0, smile=1.15, lid=0.2), "out"),                      # meh. (looks at us)
               (19, dict(hy=-0.55)),
               (22, dict(hy=0.55, hp=-0.3, eo=1.4, brow=0.5, bh=0.7, ep=-0.6, mo=0.6, smile=0.6, lid=0.0, sq=0.18), "snap"),   # !!
               (30, dict(eo=1.35, sq=0.0), "smooth"),
               (36, dict(eo=1.0, lid=0.45, lid2=0.25, brow=-0.45, bh=0.0, mo=0.0, smile=0.75, skew=0.12, hy=0.5, hp=-0.2), "out"),   # suspicious
               (46, dict(lid=0.45, lid2=0.25)),
               (51, dict(lid=0.3, lid2=0.3, brow=-0.6, skew=0.0, smile=0.8, hy=0.35, hp=-0.1), "smooth")], ST)
# kick: determined; wind-up (crouch, leg back, tail cocked, teeth); snap; contact + hit-stop; follow-through; recovery hop; smug
S("kick", 44, [(0, dict(lid=0.3, brow=-0.6, smile=0.8, hy=0.35, hp=-0.1)),
               (8, dict(sq=-0.22, z=0.0, pitch=-0.18, k2=-0.75, k1=0.15, a1=0.7, a2=-0.4, lid=0.55, teeth=1.0, tc=-0.25, hy=0.3, hp=0.05), "out"),
               (10, dict(sq=-0.24, k2=-0.85, pitch=-0.2)),                              # held wind-up
               (11, dict(sq=0.22, k2=1.55, kl=0.9, pitch=0.22, a1=-0.5, a2=0.9, tc=0.15, eo=0.9), "snap"),   # the snap (one frame)
               (12, dict(k2=1.85, kl=1.0, sq=0.16, pitch=0.25)), (14, dict(k2=1.85, kl=1.0, sq=0.16, pitch=0.25)),  # contact + hit-stop
               (18, dict(k2=2.3, kl=0.6, pitch=-0.15, sq=0.08, z=0.05, teeth=0.0, lid=0.2, eo=1.05), "out"),   # follow-through, counter-rotation
               (22, dict(k2=0.4, kl=0.0, z=0.22, sq=0.1, pitch=0.0, a1=0.3, a2=0.3), "out"),     # a little hop to catch his balance
               (26, dict(k2=-0.1, z=0.0, sq=-0.16), "in"), (29, dict(sq=0.04, k2=-0.0, a1=0.0, a2=0.0), "out"),
               (34, dict(sq=0.0, hy=-0.45, hp=0.08, lid=0.45, lid2=0.4, brow=0.2, smile=1.45, skew=0.16), "back"),   # smug
               (43, dict(hy=-0.4, smile=1.4))], ST, events={"contact": [12]})
S("happy", 30, [(0, dict(hy=-0.4, smile=1.4, lid=0.4, skew=0.16)),
                (5, dict(sq=-0.18, z=0.0, smile=1.6, lid=0.55, skew=0.0, eo=1.0, a1=0.3, a2=0.3), "out"),
                (9, dict(sq=0.2, z=0.45, a1=1.6, a2=1.6, ep=-0.4), "snap"), (13, dict(z=0.55, sq=0.0), "out"),
                (18, dict(z=0.0, sq=-0.18, a1=0.4, a2=0.4), "in"), (22, dict(sq=0.04, a1=0.0, a2=0.0), "out"),
                (29, dict(sq=0.0, smile=1.3, lid=0.2, hy=-0.35))], ST)
# turn: right-facing to left-facing through the front; head leads, body follows, tail swings round last (secondary)
ML = 2 * math.atan2(2.55, 4.75) - R          # the yaw whose render equals the mirror of yaw R
S("turn", 12, [(0, dict(yaw=R, hy=-0.35)), (3, dict(hy=-0.9, yaw=R - 0.1), "out"),
               (9, dict(yaw=ML, hy=-0.6 + 0.0, sq=-0.04), "smooth"), (11, dict(yaw=ML, hy=0.35 - 0.0, sq=0.0), "out")], ST)

# ------------------------------------------------------------------ render + anchors
def proj(p): return uv(sc, cam, p)
meta = dict(size=[W, H], fps=24, sets={})
for name in [k for k in SETS if not ONLY or k in ONLY]:
    st = SETS[name]; ground = []; toe = []; head = []; tt = 0
    for i, p in enumerate(st["poses"]):
        import time; _t = time.time(); pose(p); apply_hide(); bpy.context.view_layer.update()
        ground.append(proj(rig.matrix_world.translation))
        toe.append(proj(O["foot-1"].matrix_world @ Vector((0, -O["foot-1"].dimensions.y / 2 / max(1e-6, O["foot-1"].scale.y), 0))))
        head.append(proj(headp.matrix_world @ Vector((0, -0.05, 0.3))))
        if i % EVERY == 0 or i == len(st["poses"]) - 1:
            sc.render.filepath = os.path.join(OUT, f"{name}_{i:02d}.png"); bpy.ops.render.render(write_still=True)
        tt += time.time() - _t
    meta["sets"][name] = dict(frames=len(st["poses"]), fps=24, loop=st["loop"], events=st["events"], adv=st["adv"],
                              ground=ground, toe=toe, head=head, secs=round(tt, 1))
    print("SET", name, len(st["poses"]), "frames", round(tt, 1), "s")
mp = os.path.join(OUT, "pet.json")
if os.path.isfile(mp) and ONLY:
    old = json.load(open(mp)); old["sets"].update(meta["sets"]); meta = dict(old, size=[W, H])
json.dump(meta, open(mp, "w"), indent=1); print("DONE", OUT)
