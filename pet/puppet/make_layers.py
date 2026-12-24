#!/usr/bin/env python3
"""Takes brand/stash-portrait.png apart for ScanAndFix/stash.js, the living Stash in the app.

  python3 make_layers.py        needs numpy, opencv-python-headless
  writes ScanAndFix/stash/colour.jpg and alpha.png (every piece on one sheet) and prints the sheet's map for stash.js

Each piece keeps the picture's own pixels. What was hidden behind another piece is filled in with his own fur, so nothing
shows a hole or a cut edge when the head turns: tail, body, arm, paper, curl, head (with real holes for the eyes), eyes, eyelids.
"""
import math, os, sys
import numpy as np, cv2
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(os.path.dirname(HERE))
OUT = os.path.join(ROOT, "ScanAndFix", "stash")
PT = 110; W, H = 1024, 1024 + PT                    # room above the picture: its top edge cuts off an ear and the tail
raw = cv2.imread(os.path.join(ROOT, "brand", "stash-portrait.png"), cv2.IMREAD_UNCHANGED).astype(np.float32)
SRC = np.zeros((H, W, 3), np.float32); SRC[PT:] = raw[..., 2::-1]; ALPHA = np.zeros((H, W), np.float32); ALPHA[PT:] = raw[..., 3] / 255
Y, X = np.mgrid[0:H, 0:W].astype(np.float32); Y -= PT   # picture coordinates: y is negative in the added room

def blur(m, s):
    if s < 6: return cv2.GaussianBlur(m, (0, 0), s)
    f = min(32, 2 ** int(math.log2(s / 3))); h, w = m.shape[:2]                                 # wide blurs are worked out small
    return cv2.resize(cv2.GaussianBlur(cv2.resize(m, (w // f, h // f), interpolation=cv2.INTER_AREA), (0, 0), s / f), (w, h), interpolation=cv2.INTER_LINEAR)
def poly(pts, feather=0.0):
    m = np.zeros((H, W), np.uint8); cv2.fillPoly(m, [np.round((np.array(pts, np.float32) + [0, PT]) * 8).astype(np.int32)], 255, cv2.LINE_AA, 3)
    m = m.astype(np.float32) / 255; return blur(m, feather) if feather else m
def ell(cx, cy, rx, ry, deg=0.0, x=None, y=None):
    """Signed distance (roughly, in pixels) outside an ellipse."""
    x = X if x is None else x; y = Y if y is None else y; t = math.radians(deg); c, s = math.cos(t), math.sin(t); dx, dy = x - cx, y - cy
    u, v = (dx * c + dy * s) / rx, (-dx * s + dy * c) / ry; r = np.sqrt(u * u + v * v) + 1e-6; g = np.sqrt((u / rx) ** 2 + (v / ry) ** 2) / r + 1e-9
    return (r - 1) / g
def inside(sd, soft=0.7): return np.clip(0.5 - sd / (2 * soft), 0, 1)
def smooth(t, a, b): t = np.clip((t - a) / (b - a), 0, 1); return t * t * (3 - 2 * t)
def spread(rgb, known):
    """Fill what isn't known with the colours around it, smoothly (fine first, then ever wider)."""
    out = rgb.copy(); have = known.astype(np.float32).copy(); base = rgb * have[..., None]; w0 = have.copy(); done = have > 0.98
    for s, enough in ((2, .06), (4, .06), (8, .06), (16, .06), (32, .06), (64, .03), (128, 1e-4), (300, 0)):
        k = blur(w0, s); c = blur(base, s) / np.maximum(k, 1e-7)[..., None]; take = (~done) & (k > enough); out[take] = c[take]; done |= take
    out[known > .98] = rgb[known > .98]
    un = known <= .98; soft = blur(out, 3); out[un] = soft[un]; return out
def detail(dx, dy, s=9, src=None, flip=None, tint=.45):
    """The hair pattern dx,dy away (or mirrored about x = flip), as light and dark around 1."""
    im = SRC if src is None else src; M = np.float32([[1, 0, -dx], [0, 1, -dy]]) if flip is None else np.float32([[-1, 0, 2 * flip], [0, 1, -dy]]); low = blur(im, s)
    d = np.clip(im / np.maximum(low, 1), .6, 1.4); m = d.mean(2, keepdims=True); d = m + (d - m) * tint; return cv2.warpAffine(d, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
def lay(under, over, a): return under * (1 - a[..., None]) + over * a[..., None]

SRC = np.where((ALPHA > .3)[..., None], SRC, spread(SRC, (ALPHA > .6).astype(np.float32)))      # sensible colours just outside the edge

# ---------------- the eyes: exact shapes, measured from the edges in the picture ----------------
EYES = [dict(iris=(327.0, 347.9, 62.9, 83.1, 0.0), ring=(331.1, 346.5, 79.1, 93.7, 2.4), box=(240, 240, 424, 456), donor=dict(dx=0, dy=0, flip=518),
             fur=[(270, 440), (280, 428), (293, 419), (310, 405), (332, 388), (352, 368), (364, 352), (372, 335), (371, 312), (366, 290), (368, 270), (360, 240), (440, 240), (440, 460), (270, 460)],
             muzzle=[(262, 440), (284, 424), (296, 414), (312, 402), (332, 386), (350, 373), (366, 364), (384, 366), (440, 356), (440, 460), (262, 460)]),
        dict(iris=(546.9, 348.1, 55.6, 73.3, 2.4), ring=(552.7, 346.0, 72.3, 83.8, -1.5), box=(468, 250, 636, 442), donor=dict(dx=150, dy=15),
             fur=[(460, 440), (460, 250), (512, 250), (506, 285), (497, 310), (491, 335), (491, 360), (500, 370), (520, 380), (550, 396), (574, 405), (590, 414), (612, 418), (620, 460), (460, 460)],
             muzzle=[(460, 440), (460, 362), (490, 362), (505, 370), (520, 380), (550, 396), (574, 405), (590, 415), (606, 420), (620, 460), (460, 460)])]
sat = SRC.max(2) - SRC.min(2); lum = SRC.mean(2)
eye_zone = np.zeros((H, W), np.float32); hole = np.zeros((H, W), np.float32)
for e in EYES:
    e["ringm"] = inside(ell(*e["ring"]), .8); e["irism"] = inside(ell(*e["iris"]), .8); eye_zone = np.maximum(eye_zone, inside(ell(*e["ring"]) - 2.5, .8))

# ---------------- whiskers: taken off here, drawn again by stash.js so they can move ----------------
WHISK = [((110, 382), (335, 463)), ((110, 430.5), (335, 479)), ((110, 484), (335, 494.5)), ((503, 464.5), (780, 381.5)), ((503, 480), (780, 433)), ((503, 496.5), (780, 490.5))]
wm = np.zeros((H, W), np.uint8)
for (x0, y0), (x1, y1) in WHISK:
    d = np.array([x1 - x0, y1 - y0], float); d /= np.linalg.norm(d); a, b = np.array([x0, y0]) - (6 if x0 < 200 else 8) * d, np.array([x1, y1]) + (9 if x1 > 700 else 8) * d
    cv2.line(wm, tuple(int(v * 8) for v in (a[0], a[1] + PT)), tuple(int(v * 8) for v in (b[0], b[1] + PT)), 255, 9, cv2.LINE_AA, 3)
clean = cv2.inpaint(SRC.clip(0, 255).astype(np.uint8), wm, 4, cv2.INPAINT_TELEA).astype(np.float32); SRC = np.where(wm[..., None] > 0, clean, SRC)
opened = cv2.morphologyEx((ALPHA * 255).astype(np.uint8), cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))      # outside him, only a whisker is this thin
off = (wm > 0) & (opened < 120); ALPHA = np.where(off, opened / 255., ALPHA).astype(np.float32)
sat = SRC.max(2) - SRC.min(2); lum = SRC.mean(2)

# ---------------- eyes: the hair that lies over them, and what is under it ----------------
known = (1 - blur((eye_zone > .01).astype(np.float32), 1.0) * 1.0); known[eye_zone > .01] = 0
for e in EYES:                                                               # solid muzzle hair also counts as known
    known = np.maximum(known, poly(e["muzzle"]) * (blur((lum > 165).astype(np.float32), 1.5) > .97))
lowfur = spread(SRC, known)
for e in EYES:
    ring, iris, mz, fz = e["ringm"], e["irism"], poly(e["muzzle"]), poly(e["fur"], 1.5)
    over_iris = np.maximum(np.clip((lum - 78) / 115, 0, 1) * blur(mz, 1.0), np.where(fz > 0, np.clip((sat - 40) / 65, 0, 1), 0) * (e is EYES[0]))
    over_ring = np.maximum(np.clip((sat - 22) / 70, 0, 1) * np.where(fz > 0, 1, 0), poly(e["muzzle"], 2.5))
    a = over_iris * iris + over_ring * (1 - iris); a = a * blur(poly(e["fur"]), 2.0) ** .5
    hole = np.maximum(hole, ring * (1 - a)); e["over"] = a
hole[hole < .06] = 0; HEAD = lowfur.copy()                                                         # head colours carried on under the eyes, so strand edges stay clean
fd = np.ones((H, W, 3), np.float32)
for e in EYES: fd = np.where(e["ringm"][..., None] > 0, detail(**e["donor"]), fd)
HEAD = np.where((eye_zone > .01)[..., None], lowfur * fd, SRC)
outer = np.minimum(ell(*EYES[0]["ring"]), ell(*EYES[1]["ring"])); HEAD = lay(HEAD, SRC, np.where(outer < 0, np.clip((1 - hole) * 1.15 - .15, 0, 1), np.maximum(smooth(outer, 1.2, 2.8), blur(np.maximum(poly(EYES[0]["fur"]), poly(EYES[1]["fur"])), 1.5))) * (eye_zone > .01))

# ---------------- mouth: off the muzzle; stash.js draws it, so it can smile, talk and worry ----------------
mouth = np.zeros((H, W), np.uint8)
def line(m, pts, w): cv2.polylines(m, [np.round((np.array(pts, np.float32) + [0, PT]) * 8).astype(np.int32)], False, 255, w, cv2.LINE_AA, 3)
line(mouth, [(343, 504), (358, 518), (372, 526), (395, 531), (412, 528), (440, 517), (460, 501), (474, 489)], 21)
line(mouth, [(409, 474), (408, 500)], 17); mouth = np.maximum(mouth, (inside(ell(391, 536, 27, 23), 1) * 255).astype(np.uint8))
mm = blur((mouth > 60).astype(np.float32), 1.2); lowm = spread(HEAD, (mouth == 0).astype(np.float32)); HEAD = lay(HEAD, lowm * detail(78, 42, 7) ** .7, np.clip(mm * 1.6, 0, 1))

# ---------------- the curl on his head ----------------
CURL = [(507, 152), (506.5, 128), (500.5, 103), (486, 79.5), (463, 64.5), (446.5, 69.5), (442.5, 82), (445, 101), (448, 110)]
def tube(pts, n=24):
    P = np.array(pts, float); t = np.arange(len(P)); T = np.linspace(0, len(P) - 1, n * len(P)); i = np.clip(T.astype(int), 0, len(P) - 2); f = (T - i)[:, None]
    p0, p1, p2, p3 = P[np.maximum(i - 1, 0)], P[i], P[i + 1], P[np.minimum(i + 2, len(P) - 1)]
    return .5 * ((2 * p1) + (p2 - p0) * f + (2 * p0 - 5 * p1 + 4 * p2 - p3) * f ** 2 + (3 * p1 - p0 - 3 * p2 + p3) * f ** 3)
cu = np.zeros((H, W), np.uint8); line(cu, tube(CURL), 30); curl_a = cu.astype(np.float32) / 255
gone = (cv2.dilate(cu, np.ones((7, 7), np.uint8)) > 40) & (Y < 150); gone |= inside(ell(455, 108, 24, 22), 1) > .5      # and its shadow
lowc = spread(HEAD, (~gone).astype(np.float32)); nocurl = lay(HEAD, lowc * detail(95, 0, 7), np.clip(blur(gone.astype(np.float32), 1.2) * 2, 0, 1))

# ---------------- the top of the picture cuts off his tail and one ear: grow them back along their own hair ----------------
def noise1(t, seed):
    r = np.random.RandomState(seed).rand(4096).astype(np.float32); i = np.floor(t).astype(int); f = t - i; return r[i % 4096] * (1 - f) + r[(i + 1) % 4096] * f
def fringe(t, arc, seed):
    """How solid fine hair looks: t is 0 at the tips and 1 where they start to thin out; arc is the distance round the edge."""
    n = .45 * noise1(arc / 1.9 + 900, seed) + .35 * noise1(arc / 1.1 + 900, seed + 1) + .3 * noise1(arc / 7 + 900, seed + 2); return smooth(t * 1.55 - n * .95, -.12, .62)
def grow(rgb, al, q, disc, tip, hair, seed, keep=.42):
    """Hair radiates from q; the picture stops at y = 0, the ball really ends at `disc` (cx, cy, r)."""
    dx, dy = X - q[0], Y - q[1]; r = np.hypot(dx, dy) + 1e-3; ux, uy = dx / r, dy / r
    ox, oy = q[0] - disc[0], q[1] - disc[1]; b = ux * ox + uy * oy; R = -b + np.sqrt(np.maximum(b * b - (ox * ox + oy * oy - disc[2] ** 2), 1))      # to the ball's edge
    Rs = np.where(uy < -.05, (q[1] - 3) / np.maximum(-uy, .05), 1e5); Rs = np.minimum(Rs, R); r0 = keep * Rs
    rs = np.where(r > r0, r0 + (r - r0) * (Rs - r0) / np.maximum(R - r0, 1), r); mx, my = (q[0] + ux * rs), (q[1] + uy * rs + PT)
    g = lambda im: cv2.remap(im, mx.astype(np.float32), my.astype(np.float32), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    c = g(rgb); a = np.clip(g(al), 0, 1); arc = np.arctan2(dy, dx) * R
    edge = fringe((R - r) / hair, arc, seed); cut = smooth(R - Rs, 2, 14)
    k = (cut * smooth(r, .55 * R, R) * .55)[..., None]; c = np.maximum(c, 1); c = c * (1 - k) + np.array(tip, np.float32) * np.sqrt(c.mean(2, keepdims=True) / 175) * k
    return c, a * (1 - cut * (1 - edge))
TAILQ = (588, 236); tail_c, tail_a = grow(nocurl, np.where(X < 440, 1, ALPHA), TAILQ, (577, 108, 172), (226, 168, 132), 52, 3)
ear_c, ear_a = grow(nocurl, ALPHA, (352, 74), (352, 74, 96), (228, 166, 134), 50, 11)

# ---------------- which piece is which ----------------
HEAD_LINE = [(445, 142), (475, 141), (505, 140), (530, 141), (580, 149), (620, 161), (632, 150), (650, 140), (675, 131), (710, 127), (731, 129), (737, 108)]
CHIN = [(765, 548), (757, 565), (740, 585), (713, 606), (700, 613), (670, 632), (640, 645), (600, 652), (550, 655), (500, 656), (450, 657), (400, 655), (360, 648), (320, 630), (297, 612), (280, 600)]
headm = poly([(0, 230), (300, 205), (345, 175), (400, 150)] + HEAD_LINE + [(745, 60), (760, -110), (1023, -110), (1023, 548)] + CHIN + [(0, 600)])
ang = np.arctan2(Y - 385, X - 500) * 270; strands = (noise1(ang / 2.4 + 5000, 21) - .5) * 14 + (noise1(ang / 7 + 5000, 22) - .5) * 8
head_soft = np.clip((blur(headm, 5) + strands / 40 - .5) * 2.4 + .5, 0, 1)
r = np.hypot(X - 352, Y - 74); tuft = fringe((96 - r) / 50, np.arctan2(Y - 74, X - 352) * 96, 11)
earm = np.maximum(np.where(X < 352, smooth(Y, -4, 6), 0), np.maximum(tuft, poly([(200, 90), (384, 90), (404, 108), (440, 150), (440, 190), (200, 260)], 3)))
head_soft = np.maximum(head_soft, earm * (X < 446) * (Y < 215))
in_ear = (X < 446) & (Y < 60); HEAD = np.where(in_ear[..., None], ear_c, nocurl); HEAD_A = np.where(in_ear, np.minimum(ear_a, 1), ALPHA) * head_soft
_, lab, st, _ = cv2.connectedComponentsWithStats((HEAD_A > .1).astype(np.uint8)); HEAD_A *= cv2.dilate((lab == 1 + st[1:, 4].argmax()).astype(np.float32), np.ones((7, 7)))      # no crumbs

# ---------------- tail: carried on behind the head, ear and body ----------------
dx, dy = X - TAILQ[0], Y - TAILQ[1]; th, r = np.arctan2(dy, dx), np.hypot(dx, dy); L, R_ = math.radians(-121.5), math.radians(-42)      # between these angles his own hair shows
fold = lambda t: np.where(t < L, 2 * L - t, np.where(t > R_, 2 * R_ - t, t)); t2 = fold(fold(np.where(th > 1.4, th - 2 * math.pi, th)))
top = np.interp(t2, np.radians([-131, -121, -95, -67, -63, -57, -50, -44]), [136, 120, 96, 90, 106, 123, 145, 165]); r2 = np.where(r < top, top + (top - r) * .3, r)      # close in it is hidden by the head: carried on from further out
sx, sy = (TAILQ[0] + r2 * np.cos(t2)).astype(np.float32), (TAILQ[1] + r2 * np.sin(t2) + PT).astype(np.float32)
tail_c2 = cv2.remap(tail_c, sx, sy, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE); tail_a2 = cv2.remap(tail_a.astype(np.float32), sx, sy, cv2.INTER_LINEAR)
upper = (Y < 330).astype(np.float32); behind = np.clip(poly([(716, 606), (766, 548), (840, 540), (840, 760), (786, 736), (772, 692), (747, 642)], 2), 0, 1)
low_t = spread(SRC, (behind > .9) & (ALPHA > .8)); lower = lay(low_t * detail(-34, 70, 8), SRC, behind); TAIL = lay(lower, tail_c2, upper)
disc = np.hypot(X - 577, Y - 108); solid = np.maximum(inside(disc - 128, 12), np.maximum(poly([(470, 150), (690, 150), (690, 330), (470, 330)], 8), poly([(640, 90), (708, 92), (732, 124), (738, 240), (640, 240)], 3)))
TAIL_A = np.where(Y < 330, np.maximum(np.clip(tail_a2, 0, 1) * (r2 > top + 2) * np.where(t2 == np.where(th > 1.4, th - 2 * math.pi, th), 1, fringe((172 - disc) / 44, th * 170, 41)) * smooth(178 - disc, 0, 6) * (1 - smooth(X, 730, 736) * (Y < 104)), solid), np.maximum(ALPHA * behind, poly([(690, 470), (742, 520), (760, 600), (772, 690), (764, 748), (690, 760)], 6)))

# ---------------- body, arm, paper ----------------
PAPER = [(287, 691), (292, 686), (552, 698), (556, 702), (575.5, 1022), (316.5, 1000)]      # its lower edge brought into the picture, so it stays an edge when he lifts it
paper_m = poly(PAPER, .5); ghost = inside(ell(338, 903, 42, 40), 4) * (X > 296)
pk = (blur(paper_m, 2) > .97) & (ghost < .02) & (sat < 26); PAPERC = lay(SRC, spread(SRC, pk.astype(np.float32)), np.clip(ghost * 1.5, 0, 1))
PAPERC = lay(PAPERC, np.array((222, 185, 152), np.float32), poly([(350, 874.5), (384, 877), (384, 886.5), (350, 884)], .5) * (ghost > .02))
ARM = [(630, 676), (652, 676), (672, 684), (695, 710), (708, 755), (711, 810), (703, 860), (690, 900), (671, 933), (647, 943), (623, 931), (611, 890), (601, 840), (590, 795), (589, 750), (598, 710), (612, 686)]
aarc = np.arctan2((Y - 810) / 1.1, (X - 650) / .5) * 105; arm_m = np.clip((blur(poly(ARM), 3.5) + ((noise1(aarc / 2 + 5000, 31) - .5) * 9 + (noise1(aarc / 6 + 5000, 32) - .5) * 5) / 24 - .5) * 2.2 + .5, 0, 1) * smooth(blur(poly(ARM), 3.5), .02, .15)
core = blur(poly(ARM), 3) > .93; ARMC = lay(spread(SRC, core.astype(np.float32)) * detail(-14, 0, 6), SRC, smooth(blur(core.astype(np.float32), 1.5), .4, .95))
grown = cv2.dilate(np.maximum(poly(ARM), np.maximum(paper_m, np.maximum(np.maximum(poly([(280, 500), (720, 500), (712, 562), (290, 562)]), inside(ell(445, 490, 184, 136), 1)), np.maximum(inside(ell(586, 893, 32, 58), 1), poly([(550, 696), (604, 696), (604, 900), (560, 900)]))))), np.ones((15, 15), np.uint8))
hidden = np.clip(blur(grown, 3), 0, 1); low_b = spread(SRC, ((grown < .02) & (ALPHA > .9)).astype(np.float32))
t = np.mod(712 - X, 136); fx = 722 + np.where(t < 68, t, 136 - t); side = cv2.remap(SRC, fx.astype(np.float32), (Y + PT).astype(np.float32), cv2.INTER_LINEAR); sd_ = np.clip(side / np.maximum(blur(side, 8), 1), .6, 1.4)
tuft_ = np.where((Y > 650)[..., None], sd_, detail(0, 60, 8)); ta = np.arctan2(Y - 885, X - 468) * 200; cream = 1 - smooth(ell(468, 885, 178, 226) + (tuft_.mean(2) - 1) * 60 + (noise1(ta / 1.9 + 900, 71) - .5) * 40 + (noise1(ta / 6 + 900, 72) - .5) * 22, -20, 14)     # the edge of his pale tummy, under paper and arm
low_o = spread(SRC, ((grown < .02) & (ALPHA > .9) & (sat > 75) & (X > 716) & (Y > 660)).astype(np.float32)); low_c = np.array((206, 193, 180), np.float32) * (1 - .10 * smooth(np.hypot(X - 455, Y - 830), 60, 190))[..., None]
low_b = np.where((Y > 650)[..., None], lay(low_o, low_c, cream), low_b); tuft_ = lay(tuft_, np.clip(tuft_.mean(2, keepdims=True), .78, 1.12), np.where(Y > 650, cream, 0)); BODY = lay(SRC, low_b * tuft_, hidden)
lift = blur(cv2.dilate(poly(ARM), np.ones((31, 31), np.uint8)), 12) * np.where(Y > 650, 1 - cream, 0); BODY *= 1 + lift[..., None] * np.array((.13, .17, .22), np.float32)      # the arm's own shade: stash.js puts it back while the arm is down
bodym = poly([(713, 606), (745, 640), (770, 690), (784, 735), (900, 760), (900, 1030), (100, 1030), (100, 700), (297, 611), (345, 555), (672, 552)], 1.5)
BODY_A = np.where(Y > 606, ALPHA, 1) * bodym

# ---------------- paw: he has hands, but the paper hides them. A ball of the fur at the end of his own arm ----------------
def paw(size=128, rad=45.0):
    y, x = np.mgrid[0:size, 0:size].astype(np.float32); x = x - size / 2 + .5; y = y - size / 2 + .5; a, q = np.arctan2(y, x), np.hypot(x, y); lean = noise1(a * 3.2 + 40, 61) * 5
    u = np.mod((a - math.pi / 2) * rad * .62 + 400 * 44 + 22 + lean, 88); u = np.where(u < 44, u, 88 - u) - 22                                      # round the ball = back and forth across the arm
    g = lambda im, mx, my: cv2.remap(im, mx.astype(np.float32), (my + PT).astype(np.float32), cv2.INTER_CUBIC)
    rim = g(SRC, 648 + u, 944 - (rad - q) * 1.05 - u * u * .012); al = g(arm_m, 648 + u, 944 - (rad - q) * 1.05 - u * u * .012); mid = g(SRC, 664 + x * .9, 830 + y * .9); k = smooth(q / rad, .25, .62)[..., None]
    im = mid * (1 - k) + rim * k; d = np.clip(im / np.maximum(blur(im, 7), 1), .68, 1.4); light = 1.08 - .30 * smooth((y * .8 + x * .35) / rad, -.7, 1.0) - .10 * smooth(q / rad, .5, 1.0)
    return np.clip(d * np.array((199, 134, 97), np.float32) * light[..., None], 0, 255), np.clip(al, 0, 1) * inside(q - rad * 1.12, 3)
PAW, PAW_A = paw()

# ---------------- eyes: white, black, window reflections, two bright spots, and a lid of his own hair ----------------
GLINTS = [((337, 317.5, 14.9, 17.5), (301, 372.5, 6.3, 7.5)), ((561.5, 315.5, 15.6, 18.0), (524.5, 372.5, 6.7, 7.7))]
skin = spread(SRC, ((eye_zone < .01) & (sat > 70) & (ALPHA > .9) & (inside(ell(445, 490, 190, 142), 1) < .01)).astype(np.float32))      # orange only: no pale muzzle in his eyelids
for e, gl in zip(EYES, GLINTS):
    rs, is_ = ell(*e["ring"]), ell(*e["iris"]); gd = np.minimum(ell(*gl[0]), ell(*gl[1])); clear = e["over"] < .03
    e["white"] = blur(spread(SRC, ((rs < -2) & (is_ > 2.5) & (poly(e["fur"]) < .01)).astype(np.float32)), 2)
    e["dark"] = blur(spread(SRC, ((is_ < -5) & (gd > 5) & (lum < 84) & (sat < 16) & clear).astype(np.float32)), 2.5)
    raw_w = np.clip((lum - e["dark"].mean(2)) / 128, 0, 1) * (is_ < -2) * (sat < 32) * (poly(e["muzzle"]) < .01); ok = ((gd > 3.5) & (e["over"] < .1)).astype(np.float32)
    w3 = spread(np.dstack([raw_w] * 3), ok)[..., 0]; e["win"] = np.where(gd < 3.5, np.minimum(w3, .45), raw_w) * smooth(-is_, 2, 5)
    e["glint"] = blur(spread(SRC, (gd < -1.5).astype(np.float32)), 1); e["glint_a"] = inside(gd, .8)
    e["back"] = inside(rs - 2, 1); e["lid"] = skin * (1 + (detail(**e["donor"], tint=.6) - 1) * .9)

# ---------------- one sheet for everything ----------------
SHEET = (2048, 1024); sheet = np.zeros((SHEET[1], SHEET[0], 3), np.float32); cover = np.zeros((SHEET[1], SHEET[0]), np.float32); MAP = {}
def put(name, at, box, rgb, a, off=PT):
    x0, y0, x1, y1 = box; w, h = x1 - x0, y1 - y0; ax, ay = at; assert ax + w <= SHEET[0] and ay + h <= SHEET[1], name
    assert not cover[ay:ay + h, ax:ax + w].any(), name + " overlaps"
    edge = np.zeros((h, w), np.float32); edge[3:-3, 3:-3] = 1; keep = 1 if name in "body paper armr tail2".split() else edge      # nothing bleeds into its neighbour
    sheet[ay:ay + h, ax:ax + w] = rgb[y0 + off:y1 + off, x0:x1]; cover[ay:ay + h, ax:ax + w] = np.maximum(a[y0 + off:y1 + off, x0:x1] * keep, 1e-6); MAP[name] = [ax, ay, w, h, x0, y0]
def main(a):
    one = np.ones((H, W), np.float32); curl = curl_a * (Y < 151)
    put("head", (0, 0), (190, -46, 930, 672), HEAD, HEAD_A * (1 - hole)); put("body", (744, 0), (196, 545, 806, 1024), BODY, BODY_A)
    put("paper", (1358, 0), (280, 680, 584, 1024), PAPERC, paper_m); put("tail", (1666, 0), (394, -80, 766, 330), TAIL, TAIL_A)
    put("tail2", (1666, 414), (680, 452, 800, 764), TAIL, TAIL_A); put("arm", (30, 728), (578, 664, 722, 954), ARMC, arm_m); put("curl", (400, 760), (418, 46, 532, 156), SRC, curl)
    put("paw", (230, 760), (0, 0, 108, 108), PAW[10:118, 10:118], PAW_A[10:118, 10:118], 0)
    for i, e in enumerate(EYES):
        box = ((248, 248, 414, 444), (476, 258, 630, 434))[i]
        for k, (n, a_) in enumerate((("lid", one), ("white", e["back"]), ("dark", e["win"]), ("glint", e["glint_a"]))): put(n + str(i), (744 + k * (box[2] - box[0] + 4), (484, 690)[i]), box, e[n], a_)
    os.makedirs(OUT, exist_ok=True)
    known = (cover > .02).astype(np.float32); full = np.where(cover[..., None] > 0, sheet, spread(sheet, known)).clip(0, 255)
    cv2.imwrite(os.path.join(OUT, "colour.jpg"), full[..., ::-1].astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 88, cv2.IMWRITE_JPEG_SAMPLING_FACTOR, cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444, cv2.IMWRITE_JPEG_PROGRESSIVE, 1])
    cv2.imwrite(os.path.join(OUT, "alpha.png"), (cover * 255 + .5).clip(0, 255).astype(np.uint8), [cv2.IMWRITE_PNG_COMPRESSION, 9])
    print("  const MAP = {" + ", ".join("%s: %s" % (k, str(v).replace(" ", "")) for k, v in MAP.items()) + "};"); print({f: os.path.getsize(os.path.join(OUT, f)) for f in ("colour.jpg", "alpha.png")})
if __name__ == "__main__": cv2.setNumThreads(1); main(sys.argv[1:])
