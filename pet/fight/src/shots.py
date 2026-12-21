# Render the fight frame sets.
#   blender -b ../stash-v4.blend --python shots.py -- <set|all> [preview] [every=N]
# Sets: Stash (faces right): s_strut s_aim s_cock s_shoot s_dodge s_dance
#       Robot (faces left):  r_intro r_walk r_growl r_shoot r_hit r_defeat r_fall
# Output out/<set>/<set>_NN.png + out/<set>.json (per-frame anchors, uv 0..1 of the frame, origin bottom-left)
import sys; sys.path.insert(0, __import__("os").path.dirname(__file__))
from common import *
from stash import Stash
from robot import Robot

args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else ["all"]
PREVIEW = "preview" in args
EVERY = next((int(a[6:]) for a in args if a.startswith("every=")), 1)
OUT = os.path.join(HERE, "preview" if PREVIEW else "out")
cam = setup_render(PREVIEW)
S = Stash(); Rb = Robot()
R = math.radians; sn = math.sin; cs = math.cos; TAU = 2 * math.pi
bump = lambda t: max(0.0, sn(math.pi * min(max(t, 0), 1)))
ease = lambda t: 0.5 - 0.5 * cs(math.pi * min(max(t, 0), 1))

def show(stash):
    for o in S.parts:
        if o.type in ("MESH", "CURVE"): o.hide_render = not stash
    for o in Rb.parts:
        if o.type in ("MESH", "CURVE"): o.hide_render = stash
    for o in PAPER: o.hide_render = True

def hold(d1=(0, 0, 0), d2=(0, 0, 0)):
    return ((R(-38 + d1[0]), R(d1[1]), R(3 + d1[2])), (R(-38 + d2[0]), R(d2[1]), R(-3 + d2[2])))

# ---------------- paper "file" the wolf chews (two halves, torn edge zigzag) ----------------
def build_paper():
    white = mat("p_white", (0.96, 0.96, 0.93), rough=0.6); blue = mat("p_blue", (0.2, 0.45, 0.95), rough=0.5)
    grey = mat("p_fold", (0.78, 0.8, 0.84), rough=0.6); ink = mat("p_ink", (0.35, 0.4, 0.5), rough=0.6)
    W, H = 0.46, 0.6; zig = [(0.02 * (1 if i % 2 else -1), -H * i / 8) for i in range(9)]
    halves = []
    for side in (-1, 1):
        outer = side * W / 2
        if side < 0: poly = [(outer, 0)] + [(x, z) for x, z in zig] + [(outer, -H)]
        else: poly = [(x, z) for x, z in zig] + [(outer, -H), (outer, -0.11), (outer - 0.11, 0)]
        me = bpy.data.meshes.new("paper"); bm = bmesh.new(); vs = [bm.verts.new((x, 0, z)) for x, z in poly]
        bm.faces.new(vs if side > 0 else vs[::-1]); bm.to_mesh(me)
        o = bpy.data.objects.new("p_half%d" % side, me); link(o); me.materials.append(white)
        sd = o.modifiers.new("s", "SOLIDIFY"); sd.thickness = 0.008
        kids = []
        for i in range(5):
            z = -0.2 - i * 0.075; x0, x1 = (outer + 0.05 * -side, 0.03 * -side) if side < 0 else (0.03, outer - 0.05)
            if side > 0 and i % 2: x1 -= 0.06
            kids.append(prim("cube", "p_line", ((x0 + x1) / 2, -0.008, z), (abs(x1 - x0) / 2, 0.003, 0.011), m=ink))
        if side < 0: kids.append(prim("cube", "p_head", (outer / 2 + 0.01, -0.008, -0.1), (abs(outer) / 2 - 0.04, 0.003, 0.03), m=blue))
        else:
            me2 = bpy.data.meshes.new("fold"); bm = bmesh.new()
            vs = [bm.verts.new(p) for p in ((outer - 0.11, -0.01, 0), (outer, -0.01, -0.11), (outer - 0.11, -0.01, -0.11))]
            bm.faces.new(vs); bm.to_mesh(me2); f = bpy.data.objects.new("p_fold", me2); link(f); me2.materials.append(grey); kids.append(f)
        for k in kids: k.parent = o
        halves.append(o)
    return halves

HALVES = build_paper(); PAPER = [o for h in HALVES for o in [h] + list(h.children)]
for h in HALVES: h.parent = Rb.mouthp; h.location = (0, 0, 0)

def paper_pose(f, swing, det):
    """det: {half_index: (frame, velocity, spin)}; before its frame a half hangs from the jaws."""
    for i, h in enumerate(HALVES):
        h.parent = Rb.mouthp; h.matrix_parent_inverse = Matrix.Identity(4)
        h.location = (0, 0, 0); h.rotation_euler = (swing * (1 if i else 0.8), 0, math.pi / 2 + 0.15 * swing * (1 if i else -1))
    for i, (f0, v, w) in det.items():
        if f < f0: continue
        h = HALVES[i]
        # pose of the half at the detach frame is approximated by its current hanging pose, then it flies
        bpy.context.view_layer.update(); M = h.matrix_world.copy(); h.parent = None
        t = (f - f0) / 30; p = M.translation + Vector(v) * t + Vector((0, 0, -7.0 * t * t))
        rot = (M.to_quaternion().to_matrix().to_4x4()) @ Euler((w[0] * t, w[1] * t, w[2] * t)).to_matrix().to_4x4()
        h.matrix_world = Matrix.Translation(p) @ rot

# ---------------- anchors / output ----------------
def stash_anchor():
    g = Vector((S.rig.location.x, 0, 0))
    v = world_to_camera_view(sc, cam, g)
    return {"ground": [round(v.x, 4), round(v.y, 4)], "nozzle": anchor(cam, S.nozzle), "chest": anchor(cam, S.chest)}

def robot_anchor():
    v = world_to_camera_view(sc, cam, Vector((Rb.rig.location.x, 0, 0)))
    return {"ground": [round(v.x, 4), round(v.y, 4)], "nozzle": anchor(cam, Rb.cannon), "chest": anchor(cam, Rb.chest)}

def run(name, n, posefn, stash, fps=30, loop=False, note=""):
    d = os.path.join(OUT, name); os.makedirs(d, exist_ok=True); show(stash); frames = []
    for i in range(n):
        posefn(i)
        if not stash: Rb.sparks_at(i)
        bpy.context.view_layer.update()
        frames.append(stash_anchor() if stash else robot_anchor())
        if i % EVERY == 0: render(os.path.join(d, "%s_%02d.png" % (name, i)))
    json.dump({"name": name, "frames": n, "fps": fps, "loop": loop, "size": [360, 360], "facing": "right" if stash else "left",
               "note": note, "anchors": frames}, open(os.path.join(OUT, name + ".json"), "w"), indent=1)

# ---------------- Stash ----------------
def s_strut(i):
    ph = TAU * i / 12; s = sn(ph)
    S.pose(feet=((-0.3 * s, max(0, 0.2 * s), R(-20) * max(0, s)), (0.3 * s, max(0, -0.2 * s), R(-20) * max(0, -s))),
           upl=(0, 0, 0.06 * abs(cs(ph)) - 0.02), up=(0.04, 0.07 * s, 0.1 * s), head=(-0.1 + 0.04 * cs(2 * ph + 0.5), -0.06 * s, -0.08 * s),
           tail=(ph, 0.14), ears=0.06 * sn(2 * ph + 1), smile=0.35, sh=hold((5 * s, 0, 0), (-5 * s, 0, 0)))

def s_aim(i):
    S.pose(up=(0.03, 0, 0), head=(-0.05, 0.05, 0), smile=0.3, tail=(0.4, 0.05))

def s_cock(i):
    t = i / 17; p = bump((i - 4) / 6); nod = bump((i - 10) / 6)
    S.pose(up=(0.03 - 0.02 * p, 0.03 * sn(TAU * t), 0.05 * sn(TAU * t)), upl=(0.02 * sn(TAU * t), 0, -0.02 * p),
           head=(-0.05 + 0.12 * nod, 0.16 * ease(t * 2), -0.05 * nod), smile=0.3 + 0.3 * ease((i - 9) / 6), pump=p,
           tail=(TAU * t, 0.1), ears=0.05 * sn(TAU * t + 2), sh=hold((3 * p, 0, 0), (-12 * p, 0, 0)))

def s_shoot(i):
    # one shot per 8-frame loop: sharp kick on frame 0-1, eased recovery, a squint and ear flick with each shot
    rc = (1.0, 0.85, 0.55, 0.32, 0.18, 0.08, 0.03, 0.0)[i]; fl = (0.2, 1.0, 0.7, 0.35, 0.15, 0.05, 0, 0)[i]
    S.pose(up=(-0.05 * rc, 0.015 * sn(TAU * i / 8), 0.02 * rc), upl=(0, 0.02 * rc, 0), head=(-0.05 - 0.05 * rc, 0.08, 0.03 * fl),
           recoil=rc, smile=0.45, squint=0.2 + 0.45 * fl, tail=(TAU * i / 8, 0.06 + 0.05 * fl), ears=-0.05 - 0.14 * fl, sq=-0.5 * fl,
           sh=hold((-7 * rc, 0, 0), (-7 * rc, 0, 0)))

def s_dodge(i):
    if i < 4: c, z, tuck = 0.12 * ease(i / 3), 0, 0
    elif i < 10: t = (i - 4) / 6; c, z, tuck = 0.12 * (1 - ease(t * 3)), 0.6 * sn(math.pi * t), sn(math.pi * t)
    else: c, z, tuck = 0.1 * bump((i - 10) / 4), 0, 0
    S.pose(z=z, upl=(0, 0, -c), up=(0.12 * c / 0.12 if c else 0, 0, 0), head=(0.15 * tuck - 0.05, 0, 0.1 * tuck),
           feet=((-0.05 * tuck, 0.12 * tuck + 0.6 * c, R(25) * tuck), (0.05 * tuck, 0.15 * tuck + 0.6 * c, R(25) * tuck)),
           tail=(1 + 2 * tuck, 0.15 * tuck + 0.05), ears=0.15 * tuck, smile=0.2 + 0.4 * tuck, squint=0.3 * tuck,
           sh=hold((-15 * tuck, 0, 0), (-15 * tuck, 0, 0)))
    # crouch: feet stay planted, so pull the whole rig's legs down with the body
    for s in ("1", "-1"): O["foot" + s].location.z -= 0.6 * c; O["thigh" + s].location.z -= 0.6 * c * 0.45 - 0.0

def s_dance(i):
    i = i * 1.5                                              # 48 frames at 24 fps cover the 72-step choreography
    t = i / 72; b = TAU * i / 18; w = TAU * i / 36           # 4 beats, 2 weight-shift cycles in 2.4 s
    hop = max(0.0, sn(b + 0.3)) ** 1.6 * (0.15 if (i // 18) % 2 else 0.22)
    land = max(0.0, -sn(b + 0.3)) ** 3
    shift = sn(w)
    lift1, lift2 = max(0, shift) * 0.09, max(0, -shift) * 0.09
    joy = 0.5 + 0.5 * sn(TAU * t * 2 - 0.4); pk = max(0.0, sn(b + 0.8)) ** 1.5
    S.pose(yaw=62 + 10 * sn(w + 0.6), x=0.04 * shift, z=hop,
           up=(0.04 - 0.05 * land, -0.1 * shift, 0.22 * sn(w + 0.25)), upl=(0.07 * shift, 0, -0.06 * land),
           head=(-0.08 + 0.1 * sn(b + 1.1) + 0.02 * sn(5 * w), 0.12 * sn(w + 0.9), -0.1 * sn(w + 0.4)),
           feet=((-0.05 * sn(w), lift1, R(-15) * lift1 / 0.09), (0.05 * sn(w), lift2, R(-15) * lift2 / 0.09)),
           tail=(b * 0.5 + 1.0, 0.2), ears=0.1 * sn(b + 2.0), smile=1.0, squint=0.55 + 0.35 * joy,
           sq=0.7 * hop / 0.16 - 0.6 * land,
           sh=hold((-16 * pk, 0, 5 * sn(w)), (-16 * pk, 0, 5 * sn(w))), gunrot=(-0.3 * pk, 0.12 * sn(w), 0.1 * sn(w + 0.3)))

# ---------------- Robot ----------------
def r_walk(i):
    ph = TAU * i / 12; s = sn(ph)
    Rb.pose(legs=(0.38 * s, -0.38 * s), bz=0.035 * abs(cs(ph)), lean=(0.06, 0.04 * s, 0.07 * s), head=(0.08 + 0.04 * cs(2 * ph), 0, -0.06 * s),
            arms=((-0.25 * s, 0, 0), (0.3 * s, 0, 0)), tail=(ph, 0.25), jaw=4 + 3 * sn(2 * ph))

def r_growl(i):
    t = i / 18; g = bump((i - 2) / 8) + 0.6 * bump((i - 10) / 7)
    Rb.pose(lean=(0.1 + 0.05 * g, 0, 0.04 * sn(TAU * t)), bz=-0.03 * g, head=(0.18 + 0.05 * g, 0.06 * sn(TAU * t * 2), 0.05 * sn(TAU * t)),
            jaw=6 + 24 * g, eyes=0.8 + 0.6 * g, ant=1 if (i // 3) % 2 else 0.2, tail=(TAU * t * 2, 0.35),
            arms=((-0.15, 0, 0.1), (-0.3 * g, 0.2, -0.2)), legs=(0.08, -0.08))

def r_shoot(i):
    k = i / 8; rc = 0.5 + 0.5 * cs(TAU * k)
    Rb.pose(lean=(0.05 - 0.04 * rc, 0, -0.08), head=(0.12, 0, -0.05), jaw=18, arms=((-0.05 - 0.15 * rc, 0, -0.1), (0.2, 0, -0.2)),
            tail=(TAU * k, 0.2), eyes=1.2, legs=(0.12, -0.12))

def r_hit(i):
    j = bump(i / 6) if i < 6 else 0.3 * bump((i - 6) / 4)
    Rb.pose(lean=(-0.28 * j, 0.1 * j, 0.15 * j), bz=-0.02 * j, head=(-0.35 * j, 0.2 * j, 0.1 * j), jaw=8 + 30 * j,
            eyes=(1, 0.2, 1, 0.1, 0.9, 1, 0.3, 1, 1, 1)[i], arms=((-0.6 * j, 0, 0.5 * j), (-0.7 * j, 0, -0.5 * j)),
            tail=(i * 1.3, 0.4 * j + 0.05), legs=(-0.1 * j, 0.1 * j))
    if i == 0: Rb.spark_events.clear(); Rb.burst(1, 6, 1.2, seed=3, src=Rb.head)

FLICK = (1, 0.1, 0.8, 0, 0.5, 0, 0, 0.3, 0, 0, 0.1, 0)
def r_defeat(i):
    if i == 0:
        Rb.spark_events.clear(); Rb.burst(1, 5, 1.0, seed=11, src=Rb.head)
        for f0, n, sp in ((7, 14, 2.2), (15, 8, 1.6), (24, 6, 1.3), (30, 6, 1.2)): Rb.burst(f0, n, sp, seed=f0)
    jolt = bump(i / 6); t = max(0, i - 7)
    hatch = 0 if i < 7 else min(128, 118 * (1 - math.exp(-t / 2.2) * cs(t * 0.9)))
    eyes = 1 if i < 14 else (FLICK[i - 14] if i - 14 < len(FLICK) else 0)
    e = ease((i - 22) / 13); slump = ease((i - 14) / 12)
    Rb.pose(tilt=(-8 * e, 30 * e), lean=(-0.25 * jolt + 0.15 * slump, 0.1 * slump, 0.1 * jolt), bz=-0.08 * slump,
            head=(-0.3 * jolt + 0.35 * slump, 0.25 * slump, 0.1 * jolt), jaw=10 + 25 * jolt + 22 * slump, hatch=hatch,
            eyes=eyes, ant=eyes, antdroop=65 * slump, arms=((0.55 * slump - 0.5 * jolt, 0, 0.35), (0.5 * slump - 0.5 * jolt, 0, -0.35)),
            legs=(0.15 * slump, -0.1 * slump), tail=(i * 0.8, 0.3 * (1 - slump) + 0.05),
            wires=None if i < 7 else (t, 0.28 * math.exp(-t / 12) + 0.06))

def r_fall(i):
    if i == 0:
        Rb.spark_events.clear()
        for f0, n in ((-3, 4), (-1, 3), (1, 4), (3, 3)): Rb.burst(f0, n, 1.3, seed=40 + f0)
    Rb.pose(tilt=(-8, 30), lean=(0.15, 0.1, 0), bz=-0.08, head=(0.35, 0.25, 0), jaw=32, hatch=118 + 6 * sn(TAU * i / 6), eyes=0, ant=0,
            antdroop=65, arms=((0.55 + 0.1 * sn(TAU * i / 6), 0, 0.35), (0.5, 0, -0.35)), legs=(0.15, -0.1), tail=(i, 0.05),
            wires=(i * 2.1, 0.12))

def r_intro(i):
    for o in PAPER: o.hide_render = False
    shake = 1.0 if i < 32 else 0.0; sh = sn(TAU * i / 9)
    pull = bump((i - 31) / 10)
    Rb.pose(lean=(0.06 - 0.05 * pull, 0.05 * sh * shake, 0.12 * sh * shake + 0.15 * pull),
            head=(0.12 - 0.2 * pull + 0.1 * ease((i - 44) / 4), 0.18 * sh * shake, 0.42 * sh * shake - 0.35 * pull),
            jaw=4 if i < 46 else 26 * ease((i - 46) / 4) - 10 * ease((i - 52) / 8),
            tail=(TAU * i / 7, 0.45), legs=(0.08 * sh * shake, -0.08 * sh * shake),
            arms=((-0.3 * pull, 0, 0.1), (-0.8 * pull, 0.3 * pull, -0.4 * pull)), eyes=1.0 + 0.4 * pull, ant=1 if (i // 4) % 2 else 0.3)
    swing = -0.5 * sn(TAU * (i - 2) / 9) * shake
    paper_pose(i, swing, {1: (38, (3.2, -1.6, 3.4), (7, 3, 10)), 0: (47, (-0.6, -0.8, 0.8), (-4, 2, -3))})

SETS = {"s_strut": (12, s_strut, 1, True, "walk cycle; overlay moves the window ~95 px per cycle at 220 px display"),
        "s_aim": (1, s_aim, 1, False, "static ready pose"),
        "s_cock": (18, s_cock, 1, False, "face-off: pumps blaster, cool head tilt"),
        "s_shoot": (8, s_shoot, 1, True, "loop while the water stream flies from anchors.nozzle"),
        "s_dodge": (14, s_dodge, 1, False, "hops over the oil"),
        "s_dance": (48, s_dance, 1, True, "victory dance (blaster pumped on the beats), play twice"),
        "r_intro": (60, r_intro, 0, False, "chews a file, shakes it, tears it in two"),
        "r_walk": (12, r_walk, 0, True, "walk cycle"),
        "r_growl": (18, r_growl, 0, False, "face-off growl"),
        "r_shoot": (8, r_shoot, 0, True, "oil squirt loop from anchors.nozzle"),
        "r_hit": (10, r_hit, 0, False, "flinch when water hits anchors.chest"),
        "r_defeat": (36, r_defeat, 0, False, "hatch bursts open, sparks, eyes die, topples"),
        "r_fall": (6, r_fall, 0, True, "loop while the overlay drops the window off-screen with spin")}
want = [a for a in args if a in SETS] or list(SETS)
for name in want:
    n, fn, st, loop, note = SETS[name]
    run(name, n, fn, bool(st), fps=24 if name == "s_dance" else 30, loop=loop, note=note)
print("DONE", want)
