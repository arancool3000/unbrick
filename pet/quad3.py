# Stash pet frames v3: QUADRUPED half-bound, paper carried in the mouth, head rendered as a separate layer.
#   blender -b stash-v4.blend --python quad3.py -- MODE [OUTDIR]
#   MODE: body | head | test   (renders are composited at runtime: head layer drawn on the body layer at the neck)
# body/: walk_<i> (16-frame bound), idle_<i> (8, tail flick/breathing), turn43 / turn28 (body turning toward camera),
#        kick<i> (8, reared up on hind legs)                     -> body.json: neck (u,v) + foot tip per frame
# head/: <yaw>_<expr>_<eye>  yaw in 18..118 or "up"; expr n/h/s/d/p; eye o (open) / m (half) / c (closed)
#                                                                 -> head.json: pivot (u,v) per head frame
import bpy, math, os, sys, json, mathutils
from mathutils import Vector, Matrix, Euler
from bpy_extras.object_utils import world_to_camera_view
argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else ["test"]
MODE = argv[0]; OUT = argv[1] if len(argv) > 1 else os.path.join(os.path.dirname(bpy.data.filepath), "pet3")
ONLY = argv[2] if len(argv) > 2 else None
os.makedirs(OUT, exist_ok=True)
sc = bpy.context.scene; O = bpy.data.objects
sc.render.film_transparent = True; sc.render.resolution_x = sc.render.resolution_y = 720   # 2x (was 360)
sc.render.image_settings.file_format = "PNG"; sc.render.image_settings.color_mode = "RGBA"
sc.cycles.samples = 32 if MODE != "test" else 16; sc.cycles.use_denoising = True
O["Plane"].hide_render = True
cam = O["Camera"]; cam.location = (3.4, -6.4, 2.0)
cam.rotation_euler = (Vector((0, -0.1, 1.15)) - cam.location).to_track_quat("-Z", "Y").to_euler(); cam.data.lens = 46

def empty(name, loc=(0, 0, 0)):
    e = bpy.data.objects.new(name, None); sc.collection.objects.link(e); e.location = loc; return e
def attach(o, p, keep=True):
    bpy.context.view_layer.update()
    o.parent = p; o.matrix_parent_inverse = p.matrix_world.inverted() if keep else Matrix()

# ---- brows (for expressions): small dark capsules above the eyes ----
mat = bpy.data.materials.new("brow"); mat.use_nodes = True
mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.09, 0.045, 0.02, 1)
mat.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.9
for s in (1, -1):
    bpy.ops.mesh.primitive_uv_sphere_add(radius=1, segments=16, ring_count=8, location=(0.24 * s, -0.71, 2.37))
    b = bpy.context.active_object; b.name = f"brow{s}"; b.scale = (0.13, 0.04, 0.035); b.data.materials.append(mat)
    bpy.ops.object.shade_smooth()

# eyelids: upper and lower domes just over each eye's white ring, in fur colour; rotating them opens/closes the eye
import bmesh
lidm = bpy.data.materials.new("lid"); lidm.use_nodes = True
lidm.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.36, 0.13, 0.045, 1)
lidm.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.85
def dome(name, loc, rad, upper):
    me = bpy.data.meshes.new(name); bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=12, radius=1.0)
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if (v.co.z < -0.02 if upper else v.co.z > 0.02)], context="VERTS")
    bm.to_mesh(me); bm.free(); o = bpy.data.objects.new(name, me); sc.collection.objects.link(o)
    o.location = loc; o.scale = rad; me.materials.append(lidm)
    for poly in me.polygons: poly.use_smooth = True
    return o
for s_ in (1, -1):
    r = O[f"ring{s_}"]; d = r.dimensions; c = r.location
    dome(f"lidU{s_}", c, (d.x / 2 * 1.06, d.y / 2 * 1.3, d.z / 2 * 1.06), True)
    dome(f"lidL{s_}", c, (d.x / 2 * 1.06, d.y / 2 * 1.3, d.z / 2 * 1.06), False)
tm = bpy.data.materials.new("teeth"); tm.use_nodes = True
tm.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.95, 0.93, 0.88, 1)
bpy.ops.mesh.primitive_cube_add(size=1, location=(0.0, -0.905, 1.795)); t_ = bpy.context.active_object; t_.name = "teeth"
t_.scale = (0.17, 0.03, 0.05); t_.data.materials.append(tm)
HEAD = ["lidU1", "lidU-1", "lidL1", "lidL-1", "teeth", "head", "muzzle", "nose", "cheekL", "cheekR", "eye1", "eye-1", "ring1", "ring-1", "glint1", "glint-1", "glint21",
        "glint2-1", "ear1", "ear-1", "tuft1", "tuft-1", "tongue", "smile", "philtrum", "cowlick", "brow1", "brow-1"] + \
       [f"wh{a}{b}" for a in ("", "-") for b in ("10", "11", "12")]
PAPER = [o for o in O if o.name.startswith("Cube")]
TORSO = ["body", "belly", "thigh1", "thigh-1"]
LIMBS = ["arm1", "arm-1", "hand1", "hand-1", "foot1", "foot-1", "shin1"]
TAIL = [f"tail{i}" for i in range(7)]
BODY = TORSO + LIMBS + TAIL
base = {o.name: (o.location.copy(), o.rotation_euler.copy(), o.scale.copy()) for o in O if o.type in ("MESH", "CURVE")}
curve0 = {n: [(p.co.copy(), p.handle_left.copy(), p.handle_right.copy()) for p in O[n].data.splines[0].bezier_points]
          for n in ("smile",)}

shin = O["arm1"].copy(); shin.name = "shin1"; sc.collection.objects.link(shin); shin.parent = None
rig = empty("rig")
P0 = Vector((0, 0.15, 0.55)); torso = empty("torso", P0)
NECK0 = Vector((0, -0.1, 1.75)); headp = empty("headp", NECK0)
paper = empty("paper", (0, -0.75, 1.1))
for n in TORSO: attach(O[n], torso)
for n in HEAD: attach(O[n], headp)
for o in PAPER: attach(o, paper)
attach(paper, headp); attach(torso, rig); attach(headp, rig)
for n in LIMBS + TAIL: attach(O[n], rig, keep=False)   # placed directly in rig coordinates every frame

# paper: in the mouth. The sheet turns along the body (plane YZ, lines facing the camera side), scaled down,
# its front-top corner pinched between the teeth just behind the nose.
MOUTH = Vector((0.06, -0.86, 1.70))
paper.rotation_euler = (math.radians(-10), math.radians(12), math.radians(-30)); paper.scale = (0.85, 0.85, 0.85)
bpy.context.view_layer.update()
# move the sheet so its top corner (local +x/2, top) sits at the mouth
corner = paper.matrix_basis @ (Vector((0.26, -0.75, 1.44)) - Vector((0, -0.75, 1.1)))
paper.location = MOUTH - (corner - paper.location) + Vector((0, 0, 0))

def smooth(x): x = max(0.0, min(1.0, x)); return x * x * (3 - 2 * x)
def bump(p, c, w):   # periodic gaussian bump around phase c
    d = (p - c + 0.5) % 1.0 - 0.5; return math.exp(-(d / w) ** 2)

def torso_matrix():
    bpy.context.view_layer.update(); return torso.matrix_world

def place_limb(arm, hand, shoulder, paw, hand_rot=(0, 0, 0)):
    a = O[arm]; d = paw - shoulder; L = d.length
    a.location = (shoulder + paw) / 2; a.rotation_euler = d.to_track_quat("Z", "Y").to_euler()
    s = base[arm][2]; a.scale = (s.x, s.y, s.z * L / 0.6 * 1.05)
    h = O[hand]; h.location = paw; h.rotation_euler = hand_rot

REST_TAIL = [base[n][0].copy() for n in TAIL]
def place_tail(root, pitch0, waves):
    """waves: list of (amp_pitch, amp_side) per segment, already phase-lagged. FK chain from root."""
    pts = [root]; cum_p = pitch0; cum_s = 0.0
    for k in range(1, 7):
        v = REST_TAIL[k] - REST_TAIL[k - 1]
        cum_p += waves[k][0]; cum_s += waves[k][1]
        v = Matrix.Rotation(cum_s, 3, "Y") @ (Matrix.Rotation(cum_p, 3, "X") @ v)
        pts.append(pts[-1] + v)
    for k, n in enumerate(TAIL):
        O[n].location = pts[k]; O[n].rotation_euler = (cum_p * k / 7, 0, 0)

def reset():
    for n, (l, r, s) in base.items():
        if n in O: O[n].location = l.copy(); O[n].rotation_euler = r.copy(); O[n].scale = s.copy()
    for n, pts in curve0.items():
        for p, (c, hl, hr) in zip(O[n].data.splines[0].bezier_points, pts): p.co, p.handle_left, p.handle_right = c, hl, hr

# ------------------------------------------------------------------ body poses
def body_pose(p=None, yaw=85, idle=None, kick=None):
    """p: gait phase 0..1 (half-bound). idle: (breath, tailflick) for standing still. kick: 0..1 reared-up kick."""
    rig.rotation_euler = (0, 0, math.radians(yaw)); rig.location = (0, 0, 0); O["shin1"].hide_render = True
    if kick is not None:
        # buck kick (squirrel-style, stays low): front paws planted, rump up, one hind leg fires up and back;
        # the tail sweeps forward low over the back as a counterweight, so the kicking foot is his highest point
        k = max(0.0, kick); up = smooth(min(1.0, k * 2.2))
        torso.location = P0 + Vector((0, 0, 0.22 + 0.30 * up)); torso.rotation_euler = (math.radians(62 + 22 * up), 0, 0)
        torso.scale = (1, 1, 1 - 0.06 * up * (1 - k) + 0.05 * k)
        M = rig.matrix_world.inverted() @ torso_matrix()
        for s_, arm, hand in ((1, "arm1", "hand1"), (-1, "arm-1", "hand-1")):
            place_limb(arm, hand, M @ Vector((0.29 * s_, -0.36, 1.30)), Vector((0.26 * s_, -1.05, 0.07)))
        hip = M @ Vector((0.33, 0.25, 0.30))
        O["foot-1"].location = Vector((-0.33, 0.05, 0.12)); O["foot-1"].rotation_euler = (math.radians(-20 * up), 0, 0)
        f = O["foot1"]
        f.location = Vector((0.33, 0.10 + 0.70 * k, 0.12 + 2.45 * k)); f.rotation_euler = (math.radians(70 * k), 0, 0)
        O["thigh1"].location = base["thigh1"][0] + Vector((0, 0.25 * k, 0.55 * k))
        bpy.context.view_layer.update()
        hipw = rig.matrix_world.inverted() @ O["thigh1"].matrix_world.translation
        sh = O["shin1"]; d = f.location - hipw; L = d.length; sh.hide_render = k < 0.05
        sh.location = (hipw + f.location) / 2; sh.rotation_euler = d.to_track_quat("Z", "Y").to_euler()
        sh.scale = (base["arm1"][2].x * 1.15, base["arm1"][2].y * 1.15, base["arm1"][2].z * L / 0.6)
        root = M @ Vector((0, 0.52, 0.40))
        place_tail(root, math.radians(-40 - 50 * up), [(math.radians(14) * up * (j > 2), 0.03 * math.sin(k * 5 + j)) for j in range(7)])
        return
    if idle is not None:
        br, fl = idle; p = 0.30
    # gait curves (p = phase). events: 0.0 extension/flight, 0.15 front land, 0.42 hind land (gathered),
    # 0.50 front lift, 0.92 hind push-off.
    ext = bump(p, 0.0, 0.16); gather = bump(p, 0.45, 0.14); land = bump(p, 0.2, 0.08)
    lift = 0.11 * bump(p, 0.02, 0.13) - 0.05 * land
    pitch = math.radians(60 + 7 * land - 6 * ext + 3 * gather)
    stretch = 1 + 0.09 * ext - 0.07 * gather - 0.05 * land
    if idle is not None:
        lift = 0.0 + 0.012 * br; pitch = math.radians(56 - 2 * br); stretch = 1 + 0.015 * br; ext = gather = land = 0
    torso.location = P0 + Vector((0, 0, 0.22 + lift)); torso.rotation_euler = (pitch, 0, 0)
    torso.scale = (1 + 0.5 * (1 - stretch), 1 + 0.5 * (1 - stretch), stretch)   # volume-ish preserving squash/stretch
    M = rig.matrix_world.inverted() @ torso_matrix()
    for s, arm, hand, foot, ph in ((1, "arm1", "hand1", "foot1", 0.0), (-1, "arm-1", "hand-1", "foot-1", 0.05)):
        q = (p + ph) % 1.0
        # front paw: stance 0.15..0.50 (planted, slides back relative to body), swing 0.50..1.15 (lift and reach)
        if idle is not None: fy, fz, fr = -1.02, 0.07, 0.0
        elif 0.15 <= q < 0.5:
            t = (q - 0.15) / 0.35; fy, fz, fr = -1.32 + 0.46 * t, 0.07, math.radians(10 * t)
        else:
            t = ((q - 0.5) % 1.0) / 0.65; e = smooth(t)
            fy = -0.86 - 0.46 * e; fz = 0.07 + 0.30 * math.sin(math.pi * t) ** 1.3; fr = math.radians(-35 * math.sin(math.pi * t))
        sh = M @ Vector((0.29 * s, -0.36, 1.30))
        place_limb(arm, hand, sh, Vector((0.26 * s, fy, fz)), (fr, 0, 0))
        # hind foot: stance 0.42..0.95 (pushing back), swing 0.95..1.42 (tucked forward)
        if idle is not None: hy, hz, hr = -0.30, 0.12, 0.0
        elif 0.42 <= q < 0.95:
            t = (q - 0.42) / 0.53; hy, hz, hr = -0.42 + 0.62 * t, 0.12, math.radians(-25) * smooth((t - 0.7) / 0.3)
        else:
            t = ((q - 0.95) % 1.0) / 0.47; e = smooth(t)
            hy = 0.20 - 0.62 * e; hz = 0.12 + 0.22 * math.sin(math.pi * t); hr = math.radians(-30 * (1 - t))
        f = O[foot]; f.location = Vector((0.33 * s, hy, hz)); f.rotation_euler = (hr, 0, 0)
    # tail: follow-through, a travelling wave that lags the body's bounce; idle: slow sway + flick
    root = M @ Vector((0, 0.52, 0.40))
    if idle is not None:
        waves = [(0.03 * br * (k / 6) + (0.22 * fl if k in (4, 5) else 0.05 * fl), 0.04 * fl * (k / 6)) for k in range(7)]
        place_tail(root, math.radians(-38), waves)
    else:
        w = 2 * math.pi * p
        waves = [(math.radians(9) * math.sin(w - 0.75 * k) * (0.4 + k / 6), math.radians(4) * math.sin(w * 0.5 + 1.1 - 0.6 * k)) for k in range(7)]
        place_tail(root, math.radians(-42 + 6 * math.sin(w - 0.6)), waves)

def neck_uv():
    bpy.context.view_layer.update()
    v = world_to_camera_view(sc, cam, torso.matrix_world @ (NECK0 - P0)); return (round(v.x, 4), round(v.y, 4))

def foot_uv():
    bpy.context.view_layer.update(); f = O["foot1"]
    v = world_to_camera_view(sc, cam, f.matrix_world @ Vector((0, -f.dimensions.y / 2 / f.scale.y, 0))); return (round(v.x, 4), round(v.y, 4))

# ------------------------------------------------------------------ head poses (head drawn level, at a fixed spot)
HEADPOS = Vector((0, -1.03, 1.20))
def head_pose(yaw, expr, eye):
    rig.rotation_euler = (0, 0, math.radians(85 if yaw == "up" else yaw))
    headp.location = HEADPOS
    headp.rotation_euler = (math.radians(-28) if yaw == "up" else math.radians(-4), 0, 0)
    # up: upper lid angle (deg; -70 open, 0 half, 90 shut), lo: lower lid (deg; 70 open, 0 half, -90 shut)
    # brow: (height, tilt) or per side; smile: corner lift; side: one-sided grin; teeth; eye: size; look: pupil shift up
    E = {"n": dict(brow=(0.0, 0.0), smile=0.0, up=-55, lo=65, eye=1.0, ears=0.0, cheek=0.0),
         "h": dict(brow=(0.05, -0.15), smile=0.10, up=-60, lo=10, eye=1.0, ears=0.25, cheek=0.06, tongue=1),
         "s": dict(brow=(0.15, 0.22), smile=-0.04, up=-85, lo=85, eye=1.38, ears=0.8, cheek=0.0, tongue=1),
         "d": dict(brow=(-0.07, 0.6), smile=-0.02, up=12, lo=40, eye=1.0, ears=-0.25, cheek=0.02),
         "p": dict(brow=((0.08, -0.2), (-0.01, 0.1)), smile=0.04, side=0.07, up=18, lo=55, eye=1.0, ears=0.3, cheek=0.05, chin=12),
         "q": dict(brow=((0.10, -0.25), (-0.06, 0.5)), smile=-0.025, side=-0.03, up=(-20, 25), lo=(55, 35), eye=1.0, ears=-0.15, cheek=0.0),
         "e": dict(brow=(-0.08, 0.75), smile=-0.01, up=45, lo=-20, eye=0.95, ears=-0.4, cheek=0.04, teeth=1),
         "k": dict(brow=(0.06, -0.55), smile=0.025, side=0.03, up=-5, lo=60, eye=1.05, ears=-0.6, cheek=0.04, look=-1),
         "r": dict(brow=(0.08, 0.0), smile=-0.02, side=-0.02, up=10, lo=70, eye=1.0, ears=0.0, cheek=0.0, look=1)}[expr]
    FACE = {"s": (1.0, 0.0), "h": (0.0, 1.0), "e": (0.0, 0.7), "p": (0.0, 0.45), "k": (0.3, 0.2), "q": (0.0, 0.2), "d": (0.0, 0.3)}
    st, sq = FACE.get(expr, (0.0, 0.0))
    for n in ("head", "muzzle", "cheekL", "cheekR"):
        kb = O[n].data.shape_keys.key_blocks if O[n].data.shape_keys else None
        if kb and "Stretch" in kb: kb["Stretch"].value = st; kb["Squash"].value = sq
    if E.get("chin"): headp.rotation_euler.x -= math.radians(E["chin"])
    for s in (1, -1):
        i = 0 if s == 1 else 1
        by, tilt = E["brow"][i] if isinstance(E["brow"][0], tuple) else E["brow"]
        b = O[f"brow{s}"]; b.location = base[f"brow{s}"][0] + Vector((0, 0, by)); b.rotation_euler = (0, tilt * s, 0)
        up = E["up"][i] if isinstance(E["up"], tuple) else E["up"]; lo = E["lo"][i] if isinstance(E["lo"], tuple) else E["lo"]
        if eye == "m": up, lo = max(up, 35), min(lo, 30)
        if eye == "c": up, lo = 92, -60
        O[f"lidU{s}"].rotation_euler = (math.radians(up), 0, 0); O[f"lidL{s}"].rotation_euler = (math.radians(lo), 0, 0)
        for n in (f"eye{s}", f"ring{s}", f"glint{s}", f"glint2{s}"):
            sc0 = base[n][2]; O[n].scale = sc0 * E["eye"] if n.startswith(("eye", "ring")) else sc0
        for n in (f"lidU{s}", f"lidL{s}"): O[n].scale = base[n][2] * E["eye"]
        lk = E.get("look", 0) * 0.06
        for n in (f"eye{s}", f"glint{s}", f"glint2{s}"): O[n].location = base[n][0] + Vector((0.0, 0, lk))
    for n in ("cheekL", "cheekR"): O[n].location = base[n][0] + Vector((0, 0, E["cheek"]))
    side = E.get("side", 0.0)
    for p, (c, hl, hr) in zip(O["smile"].data.splines[0].bezier_points, curve0["smile"]):
        r = abs(c.x) / 0.14
        dz = E["smile"] * r ** 2 + side * r ** 2 * (1 if c.x > 0 else -0.6) - (0.012 if E["smile"] < 0 else 0) * (1 - r)
        off = Vector((0, 0, dz)); p.co, p.handle_left, p.handle_right = c + off, hl + off, hr + off
    O["tongue"].hide_render = not E.get("tongue")
    O["teeth"].hide_render = not E.get("teeth")
    for n, s in (("ear1", 1), ("ear-1", -1)):
        r = base[n][1]; O[n].rotation_euler = (r.x - 0.3 * E["ears"], r.y + 0.4 * E["ears"] * s, r.z)
    for n in ("tuft1", "tuft-1"):
        r = base[n][1]; O[n].rotation_euler = (r.x - 0.3 * E["ears"], r.y, r.z)

def pivot_uv():
    bpy.context.view_layer.update(); v = world_to_camera_view(sc, cam, headp.matrix_world.translation)
    return (round(v.x, 4), round(v.y, 4))

def show(names):
    keep = set(names)
    for o in O:
        if o.type in ("MESH", "CURVE") and o.name != "Plane": o.hide_render = o.name not in keep
def render(path):
    sc.render.filepath = path; bpy.ops.render.render(write_still=True)

if MODE in ("body", "test"):
    show(BODY + (HEAD + [o.name for o in PAPER] if MODE == "test" else []))
    J = {}; d = os.path.join(OUT, "body"); os.makedirs(d, exist_ok=True)
    jobs = [(f"walk_{i}", dict(p=i / 16)) for i in range(16)] + \
           [(f"idle_{i}", dict(idle=(math.sin(i / 8 * 2 * math.pi), [0, .35, .9, 1, .6, .25, .08, 0][i]))) for i in range(8)] + \
           [(f"turn{y}", dict(idle=(0, 0), yaw=y)) for y in (72, 58, 44, 28)] + \
           [(f"kick{i}", dict(kick=k)) for i, k in enumerate((0.0, 0.12, 0.3, 0.55, 1.0, 0.95, 0.55, 0.2))]
    if os.environ.get("BODYONLY"): jobs = [j for j in jobs if j[0].startswith(tuple(os.environ["BODYONLY"].split(",")))]
    if MODE == "test": jobs = [j for j in jobs if j[0] in (ONLY or "walk_0,walk_4,walk_8,walk_12,idle_3,kick4").split(",")]
    for name, kw in jobs:
        reset(); body_pose(**kw)
        if MODE == "test":   # head on the body for checking
            headp.location = rig.matrix_world.inverted() @ (torso.matrix_world @ NECK0) - (NECK0 - HEADPOS) * 0
            bpy.context.view_layer.update()
        J[name] = {"neck": neck_uv(), "foot": foot_uv()}
        if not os.environ.get("JSONONLY"): render(os.path.join(d, name + ".png"))
    json.dump(J, open(os.path.join(OUT, "body.json" if MODE == "body" else "test.json"), "w"), indent=1)
if MODE == "head":
    show(HEAD + [o.name for o in PAPER])
    J = {}; d = os.path.join(OUT, "head"); os.makedirs(d, exist_ok=True)
    yaws = (ONLY.split(",") if ONLY else ["25", "45", "65", "85", "105", "125", "up"])
    for y in yaws:
        for e in os.environ.get("EXPRS", "nhsdpqekr"):
            for eye in ("o" if os.environ.get("QUICK") else "omc"):
                reset(); head_pose(y if y == "up" else int(y), e, eye)
                name = f"{y}_{e}_{eye}"; J[name] = pivot_uv(); render(os.path.join(d, name + ".png"))
        json.dump(J, open(os.path.join(OUT, f"head_{y}.json"), "w"), indent=1)
print("DONE", OUT)
