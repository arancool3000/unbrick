# Stash setup-screen loops (no shades, no blaster):  blender -b stash-v5.blend --python wave.py -- [s_wave] [s_run] [preview] [every=N]
import sys; sys.path.insert(0, __import__("os").path.dirname(__file__))
from common import *
from stash import Stash
args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
PREVIEW = "preview" in args; EVERY = next((int(a[6:]) for a in args if a.startswith("every=")), 1)
OUT = os.path.join(HERE, "..") if not PREVIEW else "/private/tmp/claude-503/s/956912292036/scratchpad/prev"
cam = setup_render(PREVIEW); sc.render.resolution_x = sc.render.resolution_y = 720; S = Stash()
for o in S.shade_parts + [S.gunp] + S.gunp.children_recursive:
    if o.type in ("MESH", "CURVE"): o.hide_render = True
EYES = ("eye1", "eye-1", "ring1", "ring-1", "glint1", "glint-1", "glint21", "glint2-1")
for e in EYES:                                    # eyes 5% smaller, each about its own origin
    l, r, s = S.base[e]; S.base[e] = (l, r, s * 0.95)
R = math.radians; sn = math.sin; cs = math.cos; TAU = 2 * math.pi
FACE = float(os.environ.get("FACE", "28"))   # yaw that points Stash's face at the camera

def s_wave(i):
    p = TAU * i / 24; w = TAU * i / 8              # 3 waves per loop, 1 bounce per wave
    S.pose(yaw=FACE + 6 * sn(p), z=0.07 * max(0.0, sn(w)), gun=False,
           up=(0.02, 0.06 * sn(w), 0.08 * sn(p)), upl=(0, 0, -0.03 * max(0.0, -sn(w))),
           head=(-0.08 + 0.03 * sn(w + 1), 0.18 * sn(p + 0.5), 0.06 * sn(p)),
           tail=(p * 3, 0.18), ears=0.08 * sn(w + 2), smile=1.0, squint=0.5, sq=0.35 * sn(w),
           sh=((R(0), R(-150 - 25 * sn(w)), R(0)), (R(-10), R(8 + 4 * sn(w)), R(-3))))

def s_run(i, n=14):
    ph = TAU * i / n; s = sn(ph); c = cs(ph)
    S.pose(yaw=80, z=abs(c) * 0.12, gun=False, up=(0.12, 0.05 * s, 0.06 * s), upl=(0, 0, -0.04 * (1 - abs(c))),
           head=(-0.18 + 0.05 * cs(2 * ph), -0.05 * s, -0.05 * s),
           feet=((-0.26 * s, max(0, 0.17 * s), R(-30) * max(0, s)), (0.26 * s, max(0, -0.17 * s), R(-30) * max(0, -s))),
           tail=(2 * ph, 0.28), ears=-0.08 + 0.06 * sn(2 * ph), smile=0.8, squint=0.3, sq=0.3 * (abs(c) - 0.5),
           sh=((R(-8 + 12 * s), 0, R(3)), (R(-8 - 12 * s), 0, R(-3))))

SETS = {"s_wave": (24, s_wave), "s_run": (14, s_run)}
for name in [a for a in args if a in SETS] or list(SETS):
    n, fn = SETS[name]; d = os.path.join(OUT, name); os.makedirs(d, exist_ok=True)
    for i in range(0, n, EVERY):
        fn(i); render(os.path.join(d, "%s_%02d.png" % (name, i)))
print("DONE")
