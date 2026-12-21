"""Stash's motion system (see ANIMATION-NOTES.md): a quadruped Stash that bounds along curving paths, turns his head
and body through in-between frames, blinks, changes expression at natural moments, and hops with squash and stretch.

Frames come from frames3/ (rendered by stash3d/quad3.py): a body layer (walk/idle/turn/kick) and a head layer
(yaw x expression x eye state) that is drawn on the body's neck every tick, so the face, the gaze and the gait are
independent. Same interface as petcore's old Stash (walk_to/idle/glance/look_at/hop/react/kick/leave/live/show,
pos/size/facing/look/F.foot), so the scenes need no changes to use it.
"""
import json, math, os, random
from AppKit import NSImage, NSImageView, NSView, NSMakeRect, NSImageScaleAxesIndependently, NSEvent
def _pc():
    import petcore; return petcore

HERE = os.path.dirname(os.path.abspath(__file__))
FR3 = os.path.join(HERE, "frames3")
YAWS = (25, 45, 65, 85, 105, 125)          # head yaw in-betweens (25 = toward the viewer, 125 = looking far ahead)
EXPRS = "nhsdpqekr"   # neutral-curious, happy, startled, determined, smug/proud, suspicious, effort, sheepish, eye-roll
EMOTION = {"curious": "n", "neutral": "n", "happy": "h", "pleased": "h", "surprised": "s", "determined": "d",
           "proud": "p", "smug": "p", "suspicious": "q", "effort": "e", "strain": "e", "sheepish": "k",
           "eyeroll": "r", "startled": "s"}

def available(folder=FR3):
    return os.path.isfile(os.path.join(folder, "body.json")) and os.path.isfile(os.path.join(folder, "head", "85_n_o.png"))

def wrap(a): return (a + math.pi) % (2 * math.pi) - math.pi
def clamp(x, a, b): return a if x < a else b if x > b else x
def bump(p, c, w): d = (p - c + 0.5) % 1.0 - 0.5; return math.exp(-(d / w) ** 2)

class Noise:
    """Smooth 1-D value noise (smoothstep between random lattice values). Never periodic."""
    def __init__(self, rate):
        self.rate = rate; self.t = random.uniform(0, 1); self.a = random.uniform(-1, 1); self.b = random.uniform(-1, 1)
    def __call__(self):
        self.t += self.rate
        while self.t >= 1: self.t -= 1; self.a, self.b = self.b, random.uniform(-1, 1)
        f = self.t * self.t * (3 - 2 * self.t); return self.a + (self.b - self.a) * f

class Frames3:
    def __init__(self, folder=FR3):
        self.dir = folder; self.body = json.load(open(os.path.join(folder, "body.json")))
        self.head = {}
        for y in [str(v) for v in YAWS] + ["up"]:
            p = os.path.join(folder, f"head_{y}.json")
            if os.path.isfile(p): self.head.update(json.load(open(p)))
        self.foot = {k + ".png": v["foot"] for k, v in self.body.items()}
        self.exprs = [e for e in EXPRS if f"85_{e}_o" in self.head] or ["n"]
        self.yaws = [y for y in YAWS if f"{y}_n_o" in self.head] or [85]
        self._c = {}
        # the buck kick fires backwards: it is played facing away from the target, so the foot as seen is mirrored
        for i in range(8):
            if f"kick{i}.png" in self.foot: u, v = self.foot[f"kick{i}.png"]; self.foot[f"kick{i}.png"] = (1 - u, v)
        self.bbox = self._bboxes()
    def _bboxes(self):
        """Opaque bounds of every frame, (u0, v0, u1, v1) with v up; cached in bbox.json."""
        p = os.path.join(self.dir, "bbox.json")
        try:
            bb = json.load(open(p))
            if len(bb) >= len(self.body) + len(self.head): return bb
        except Exception: pass
        bb = {}
        try:
            from PIL import Image
            for kind, names in (("body", self.body), ("head", self.head)):
                for n in names:
                    im = Image.open(os.path.join(self.dir, kind, n + ".png")); W, H = im.size
                    b = im.getchannel("A").point(lambda a: 255 if a > 40 else 0).getbbox() or (0, 0, W, H)
                    bb[f"{kind}/{n}"] = (b[0] / W, 1 - b[3] / H, b[2] / W, 1 - b[1] / H)
            json.dump(bb, open(p, "w"))
        except Exception as ex: print("bbox:", ex)
        return bb
    def img(self, kind, name, mirror):
        k = (kind, name, mirror)
        if k not in self._c:
            p = os.path.join(self.dir, kind, name + ".png")
            im = NSImage.alloc().initWithContentsOfFile_(p) if os.path.isfile(p) else None
            self._c[k] = _pc()._flip(im) if (mirror and im is not None) else im
        return self._c[k]

_SHARED = {}
def frames3():
    if "f" not in _SHARED: _SHARED["f"] = Frames3()
    return _SHARED["f"]

class Walker:
    M = 40   # margin around the body image inside the window (head offsets, squash)
    def __init__(self, frames=None, size=190, start=(0, 30)):
        self.F = frames3(); self.size = S = int(size * 1.2)
        self.view = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, S + 2 * self.M, S + 2 * self.M))
        self.bodyv = NSImageView.alloc().initWithFrame_(NSMakeRect(self.M, self.M, S, S))
        self.headv = NSImageView.alloc().initWithFrame_(NSMakeRect(self.M, self.M, S, S))
        for v in (self.bodyv, self.headv): v.setImageScaling_(NSImageScaleAxesIndependently); self.view.addSubview_(v)
        self.pos = [float(start[0]), float(start[1])]; self.lift = 0.0
        self.win = _pc().overlay(NSMakeRect(start[0] - self.M, start[1] - self.M, S + 2 * self.M, S + 2 * self.M), self.view, above=3)
        # body
        self._facing = 1; self.want_facing = 1; self.turnseq = []; self.body = "idle_0"; self.mode = "idle"
        self.heading = 0.0; self.turnrate = 0.0; self.v = 0.0; self.phase = random.random(); self.hopamp = 1.0
        self.sx = self.sy = 1.0; self.sxv = self.syv = 0.0; self.sx_t = self.sy_t = 1.0
        # stride: how far the body travels per bound so the planted feet don't slide (hind foot in stance, frames 7 -> 15)
        u7, u15 = self.F.body["walk_7"]["foot"][0], self.F.body["walk_15"]["foot"][0]
        self.stride = max(20.0, abs(u7 - u15) / 0.5 * S)
        # head
        self.hyaw = 55.0; self.hyaw_v = 0.0; self.hyaw_t = 55.0; self.hup = 0.0; self.hup_t = 0.0
        self.hpop = 0.0; self.hpop_t = 0.0; self.hlag = 0.0; self.look_hold = 0; self.poi = None; self._look = "c"
        # face
        self.expr = "n"; self.want_expr = "n"; self.base_expr = "n"; self.expr_hold = 0
        self.eyeseq = []; self.next_blink = random.randint(60, 150)
        self.idle_t = 0; self.flick = []; self.next_flick = random.randint(90, 200); self.breath = random.uniform(0, 6)
        self.t = 0; self.nz_turn = (Noise(0.011), Noise(0.037)); self.nz_speed = Noise(0.02); self.nz_look = Noise(0.015)
        self.trace = [] if os.environ.get("STASH_TRACE") else None
        self.show()
        G = ground(); G.g, G.cx = self.ground(), S * 0.5
        G.arrive(self.pos[0] + S * 0.5, self.pos[1] + self.ground())

    # ------------------------------------------------------------------ facing (always animated)
    @property
    def facing(self): return self.want_facing
    @facing.setter
    def facing(self, f):
        f = 1 if f >= 0 else -1
        if f != self.want_facing:
            self.want_facing = f
            # turn through the in-betweens: 3/4 -> toward the viewer -> mirrored 3/4; the head leads the body
            old = self._facing; seq = []
            if "turn72" in self.F.body:
                # 85 -> 72 -> 58 -> 44 -> 28 (facing the viewer) -> 12 -> -2 -> -16 -> -29 (= mirrored 85): eased
                for name, side, n in (("turn72", old, 3), ("turn58", old, 2), ("turn44", old, 2), ("turn28", old, 2),
                                      ("turn44", f, 2), ("turn58", f, 2), ("turn72", f, 3)):
                    seq += [(name, side)] * n
            else:
                seq = [("turn60", old)] * 2 + [("turn35", old)] * 2 + [("turn35", f)] * 2 + [("turn60", f)] * 2
            self.turnseq = [("idle_0", old)] * 2 + seq       # the head starts first (overlapping action)
            self.hyaw_t = 25; self.look_hold = 14

    # scenes set .look = "u" (look up) / "c" (look at the viewer) / "l" "r"
    @property
    def look(self): return self._look
    @look.setter
    def look(self, k):
        self._look = k; self.look_hold = 45
        if k == "u": self.hup_t = 1.0; self.hyaw_t = 85
        elif k == "c": self.hup_t = 0.0; self.hyaw_t = 25
        elif k in ("l", "r"): self.hup_t = 0.0; self.hyaw_t = 85 if (k == "r") == (self.want_facing > 0) else 25

    # ------------------------------------------------------------------ face
    def feel(self, emotion, ticks=None):
        """Show an emotion (name or letter). It switches behind a blink, like a real change of mind; after `ticks` it
        relaxes back to the base mood (None: it becomes the base mood)."""
        e = EMOTION.get(emotion, emotion)
        if e not in self.F.exprs: e = {"q": "d", "p": "h"}.get(e, "n")
        if e not in self.F.exprs: e = "n"
        if ticks is None: self.base_expr = e; self.expr_hold = 0
        else: self.expr_hold = ticks
        self.want_expr = e
        if e != self.expr and not self.eyeseq: self.eyeseq = ["m", "c", "c", "m"]   # blink-switch now

    def _blink(self):
        self.eyeseq = ["m", "c", "c", "m"] + (["o", "o", "m", "c", "m"] if random.random() < 0.15 else [])
        self.next_blink = int(random.uniform(2.0, 6.0) * 30)

    def gaze(self, x, y, ticks=30):
        """Turn the head toward a screen point (through the in-between yaws)."""
        cx, cy = self.pos[0] + self.size / 2, self.pos[1] + self.size * 0.55
        vx, vy = x - cx, y - cy; L = math.hypot(vx, vy) or 1
        f = vx * self.want_facing / L; up = vy / L
        self.hyaw_t = 25 + 62 * (f + 1) / 2
        self.hup_t = 1.0 if (up > 0.72 and L > 120) else 0.0
        self.look_hold = ticks

    # ------------------------------------------------------------------ every tick
    def live(self):
        self.t += 1
        G = ground()
        if hasattr(G, "g") and self.win.isVisible():
            G.here = (self.pos[0] + G.cx, self.pos[1] + G.g)
            if G.pad and self.mode != "walk": G.pad[0], G.pad[1] = G.here
        G.tick()
        # eyes / expression
        if self.eyeseq:
            e = self.eyeseq.pop(0)
            if e == "c" and self.want_expr != self.expr: self.expr = self.want_expr   # change of face hidden in the blink
            self.eye = e
        else:
            self.eye = "o"; self.next_blink -= 1
            if self.next_blink <= 0: self._blink()
            elif self.want_expr != self.expr and random.random() < 0.15: self.eyeseq = ["m", "c", "m"]
        if self.expr_hold > 0:
            self.expr_hold -= 1
            if self.expr_hold == 0: self.want_expr = self.base_expr
        # head: springs (slight overshoot = follow-through), drifting idle gaze, occasional glance at the cursor
        if self.look_hold > 0: self.look_hold -= 1
        elif self.mode == "walk":
            self.hyaw_t = 62.0; self.hup_t = 0.0   # steady head while walking: no popping between head angles
            if random.random() < 0.004:
                if self.poi and random.random() < 0.7: self.gaze(*self.poi, ticks=random.randint(25, 50))
                else: m = NSEvent.mouseLocation(); self.gaze(m.x, m.y, ticks=random.randint(20, 40))
        elif self.mode == "idle" and random.random() < 0.01:
            self.hyaw_t = random.choice((25, 45, 45, 65, 85)); self.look_hold = random.randint(25, 70)
        self.hyaw_v = self.hyaw_v * 0.68 + (self.hyaw_t - self.hyaw) * 0.07; self.hyaw += self.hyaw_v
        self.hup += (self.hup_t - self.hup) * 0.2
        self.hpop_t *= 0.9; self.hpop += (self.hpop_t - self.hpop) * 0.35
        self.hlag += (self.lift - self.hlag) * 0.6          # head lags the body's bounce a little (overlapping action)
        # squash / stretch spring
        self.sxv = self.sxv * 0.6 + (self.sx_t - self.sx) * 0.3; self.sx += self.sxv
        self.syv = self.syv * 0.6 + (self.sy_t - self.sy) * 0.3; self.sy += self.syv
        # body: turning overrides everything; standing still breathes and flicks the tail now and then
        if self.turnseq:
            self.body, self._facing = self.turnseq.pop(0)
        elif self.mode != "walk" and self.mode != "kick":
            self._facing = self.want_facing; self.idle_t += 1
            if self.flick: self.body = self.flick.pop(0)
            else:
                self.next_flick -= 1
                if self.next_flick <= 0: self.tail_flick(); self.next_flick = random.randint(100, 260)
                b = math.sin(self.idle_t * 0.075 + self.breath)
                self.body = "idle_0" if b > -0.35 else ("idle_7" if b > -0.85 else "idle_6")

    def tail_flick(self):
        self.flick = [f"idle_{i}" for i in (1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 7, 7)]

    def show(self):
        F, S, M = self.F, self.size, self.M
        mir = self._facing < 0
        bname = self.body if self.body in F.body else "idle_0"
        bim = F.img("body", bname, mir)
        yaw = min(F.yaws, key=lambda y: abs(y - self.hyaw))
        expr = self.expr if f"{yaw}_{self.expr}_o" in F.head else "n"
        hname = f"{'up' if self.hup > 0.5 else yaw}_{expr}_{getattr(self, 'eye', 'o')}"
        if hname not in F.head: hname = f"{yaw}_{expr}_o"
        him = F.img("head", hname, mir)
        nu, nv = F.body[bname]["neck"]; pu, pv = F.head.get(hname, (nu, nv))
        if mir: nu, pu = 1 - nu, 1 - pu
        # squash/stretch about the feet (bottom centre of the body image)
        sx, sy = self.sx, self.sy; w, h = S * sx, S * sy; ox = M + (S - w) / 2
        self.bodyv.setFrame_(NSMakeRect(ox, M, w, h)); self.bodyv.setImage_(bim)
        hx = ox + (nu - pu) * w; hy = M + (nv - pv) * h + (self.hlag - self.lift) * 0.7 + self.hpop - (0.03 * S if bname.startswith('kick') and bname not in ('kick0', 'kick7') else 0)
        self.headv.setFrame_(NSMakeRect(hx, hy, S, S)); self.headv.setImage_(him)
        self.win.setFrameOrigin_((self.pos[0] + getattr(self, "kx", 0.0) - M, self.pos[1] + self.lift - M))
        if self.trace is not None:
            l, b, r, t = self.extent([bname]); x, y = self.pos[0] + getattr(self, "kx", 0.0), self.pos[1] + self.lift
            self.trace.append((self.mode, bname, x + l, y + b, x + r, y + t))

    def foot_offset(self, frame_name):
        u, v = self.F.foot[frame_name]
        return ((u if self.want_facing > 0 else 1 - u) * self.size, v * self.size)

    # ------------------------------------------------------------------ behaviours (generators, 1 yield = 1/30 s)
    def walk_free(self, target, speed=None, idle_stops=True):
        """Bounds to target along a path whose curvature drifts smoothly (two noise octaves + seeking): never a
        straight line, never a repeating wave. Eases in and out; the gait is advanced by the distance travelled."""
        tx, ty = float(target[0]), float(target[1]); base = speed or random.uniform(3.6, 5.4)
        dx, dy = tx - self.pos[0], ty - self.pos[1]; total = math.hypot(dx, dy)
        if total < 2: self.pos = [tx, ty]; self.show(); return
        if self.mode != "walk":
            self.heading = math.atan2(dy, dx) + random.choice((-1, 1)) * random.uniform(0.25, 0.6); self.v = 0.0
            if math.cos(self.heading) * self.want_facing < -0.1:
                self.facing = 1 if math.cos(self.heading) > 0 else -1
                while self.turnseq: self.live(); self.show(); yield
        self.mode = "walk"; went = 0.0; flip = 0; ticks = 0
        pause_at = random.uniform(0.4, 0.7) * total if (idle_stops and total > 520 and random.random() < 0.3) else None
        turned = 0.0
        while True:
            ticks += 1
            dx, dy = tx - self.pos[0], ty - self.pos[1]; d = math.hypot(dx, dy)
            err = wrap(math.atan2(dy, dx) - self.heading)
            near = 1 - min(1.0, d / 140)
            wander = 0.014 * (0.65 * self.nz_turn[0]() + 0.35 * self.nz_turn[1]()) * (1 - near)
            seek = err * (0.03 + 0.22 * near + 0.02 * min(4, ticks / 300))
            want = clamp(seek + wander, -0.05 - 0.12 * near, 0.05 + 0.12 * near)
            self.turnrate += (want - self.turnrate) * 0.2                 # curvature changes smoothly, never jumps
            if abs(self.turnrate) < 0.0012: self.turnrate = math.copysign(0.0012, self.turnrate or 1)
            self.heading = wrap(self.heading + self.turnrate); turned += abs(self.turnrate)
            # pace: uneven (noise), eases in, eases out on arrival, slower in tight curves and when facing away
            vt = base * (0.9 + 0.2 * (0.5 + 0.5 * self.nz_speed())) * (0.45 + 0.55 * min(1.0, went / 70)) \
                 * clamp(math.sqrt(d / 90), 0.22, 1.0) * (1 - 0.45 * min(1.0, abs(self.turnrate) / 0.08)) \
                 * (0.45 if (d < 60 and abs(err) > 1.4) else 1.0)
            self.v += (vt - self.v) * 0.05
            step = self.v * (0.94 + 0.1 * math.cos(2 * math.pi * self.phase))   # surge on push-off, slower when gathered
            if d <= max(2.5, step * 1.2):
                self.pos = [tx, ty]; self.mode = "idle"; self.lift = 0.0; self.v = 0.0
                self.sy_t = 1.0; self.sy = 0.94; self.body = "idle_0"; self.live(); self.show(); return
            self.pos[0] += math.cos(self.heading) * step; self.pos[1] += math.sin(self.heading) * step
            went += step
            # feet advance with distance; a new, slightly different hop height every bound
            old = self.phase; self.phase = (self.phase + step / (self.stride * getattr(self, 'sk', 1.0))) % 1.0
            if self.phase < old: self.hopamp = random.uniform(0.9, 1.1); self.sk = random.uniform(0.97, 1.03)   # every bound a bit different
            self.body = f"walk_{int(self.phase * 16) % 16}"
            self.lift = self.hopamp * (0.8 + 0.45 * self.v) * bump(self.phase, 0.03, 0.13)
            # facing follows the heading with hysteresis; the flip is the animated turn
            if math.cos(self.heading) * self.want_facing < -0.25: flip += 1
            else: flip = 0
            if flip > 5:
                self.facing = -self.want_facing; flip = 0
                if idle_stops and turned > 2.2 and random.random() < 0.5: pause_at = went   # a big turn: stop and look
            self.live(); self.show(); yield
            if pause_at is not None and went >= pause_at:
                pause_at = None; v0 = self.v
                for i in range(10): self.v *= 0.8; self.lift *= 0.7; self.live(); self.show(); yield   # slow to a stop
                self.mode = "idle"; self.lift = 0
                yield from self.glance(random.randint(26, 44), back=False)
                self.mode = "walk"; self.v = v0 * 0.3; went = 0.0; turned = 0.0

    def idle(self, ticks):
        self.mode = "idle"; self.lift = 0.0
        for _ in range(ticks): self.live(); self.show(); yield

    def glance(self, ticks=20, back=None):
        """Stop-and-scan: an alert head pop, a look one way, then the other (through the in-betweens), a tail flick."""
        self.mode = "idle"; self.lift = 0.0
        self.hpop_t = 6.0
        first, second = (85, 25) if random.random() < 0.6 else (25, 85)
        if back: first, second = 25, 85
        if random.random() < 0.3: self.hup_t = 1.0
        self.hyaw_t = first; self.look_hold = ticks
        a = max(6, int(ticks * random.uniform(0.35, 0.5)))
        for i in range(ticks):
            if i == a: self.hyaw_t = second; self.hup_t = 0.0; self.hpop_t = 3.0
            if i == a + 4 and random.random() < 0.6: self.tail_flick()
            self.live(); self.show(); yield
        self.hyaw_t = 55; self.hup_t = 0.0; self.look_hold = 0

    def look_at(self, x, ticks=14, y=None):
        cx = self.pos[0] + self.size / 2
        self.mode = "idle"; self.lift = 0.0
        if abs(x - cx) > 30: self.facing = 1 if x > cx else -1
        self.gaze(x, y if y is not None else self.pos[1] + self.size * 0.6, ticks + 10)
        for _ in range(ticks): self.live(); self.show(); yield

    def hop(self, height=None, ticks=None):
        """Anticipation crouch, push-off stretch, an arc with hang time, landing squash, settle; tail/head follow."""
        h = height or random.uniform(18, 30)
        from AppKit import NSScreen
        vf = NSScreen.screens()[0].visibleFrame(); room = vf.origin.y + vf.size.height - (self.pos[1] + self.extent()[3]) - 2
        h = max(0.0, min(h, room))                       # never hops off the top of the screen
        air = ticks or int(10 + h * 0.25)
        self.mode = "idle"; self.lift = 0.0
        for i in range(5):                                            # crouch
            self.sx_t, self.sy_t = 1.07, 0.86; self.live(); self.show(); yield
        self.sx_t, self.sy_t = 0.93, 1.13; self.sx, self.sy = 0.95, 1.08
        for i in range(air + 1):
            u = i / air; self.lift = h * math.sin(math.pi * u) ** 0.65   # flatter top = hang time
            if u > 0.35: self.sx_t, self.sy_t = 1.0, 1.0
            if u > 0.75: self.sx_t, self.sy_t = 0.96, 1.06            # stretch into the fall
            self.live(); self.show(); yield
        self.lift = 0.0; self.sx, self.sy = 1.12, 0.82; self.sx_t, self.sy_t = 1.0, 1.0   # land: squash, spring back
        self.tail_flick(); self.hpop_t = -3.0
        for _ in range(8): self.live(); self.show(); yield

    def react(self, emotion=None):
        """An emotional reaction: the face first, then the body. Never the same twice."""
        e = EMOTION.get(emotion or "pleased", emotion or "h")
        self.feel(e, random.randint(70, 120)); self.look = "c"
        for _ in range(random.randint(4, 8)): self.live(); self.show(); yield
        r = random.random()
        if e in ("h", "p") and r < 0.55:
            yield from self.hop()
            if random.random() < 0.35: yield from self.hop(random.uniform(8, 12))
        elif e == "s":
            self.hpop_t = 8; self.sx, self.sy = 0.92, 1.1
        else:
            self.tail_flick()
        yield from self.idle(random.randint(14, 30))

    def take(self, emotion, hold=24, pop=0.0):
        """A cartoon 'take': a tiny anticipation squash, the face snaps (no blink: the snap is the point), a held pose."""
        self.mode = "idle"; self.lift = 0.0
        self.sx_t, self.sy_t = 1.05, 0.92
        for _ in range(3): self.live(); self.show(); yield
        e = EMOTION.get(emotion, emotion); e = e if e in self.F.exprs else "n"
        self.expr = self.want_expr = e; self.expr_hold = hold + 30; self.eyeseq = []
        self.sx_t, self.sy_t = 1.0, 1.0; self.sx, self.sy = 0.94, 1.08; self.hpop_t = pop
        for _ in range(hold): self.live(); self.show(); yield

    def double_take(self, x, y):
        """Glances at something, looks away as if it's nothing... then snaps back, startled."""
        self.gaze(x, y, 14)
        for _ in range(10): self.live(); self.show(); yield
        self.hyaw_t = 25 if self.hyaw > 55 else 85; self.look_hold = 12
        for _ in range(12): self.live(); self.show(); yield
        self.gaze(x, y, 40); self.hyaw = self.hyaw_t; self.hyaw_v = 0     # the snap back
        yield from self.take("startled", 18, pop=9)

    def kick(self, on_contact=None, reach=(0.0, 0.0)):
        """Buck kick: turns his back to the target (animated), plants his front paws, and fires a hind leg up and back.
        on_contact() at the top (frame 4). reach > 0: a little jump into the kick (px), for targets just out of reach."""
        target_side = self.want_facing
        self.facing = -target_side
        while self.turnseq: self.live(); self.show(); yield
        self.feel("effort", 40); self.mode = "kick"; self.lift = 0.0; self._facing = self.want_facing
        # timing from cartoon kicks: long wind-up (squash, held), a 1-tick snap with a smear (stretched along the kick),
        # contact + 3-tick hit-stop, the leg carries on up (follow-through), then a little recovery hop
        timing = (8, 3, 2, 1, 4, 2, 3, 4)
        total = sum(timing); t = 0
        for i, n in enumerate(timing):
            for k in range(n):
                t += 1
                if i == 0: self.sx_t, self.sy_t = 1.06, 0.9          # wind-up crouch
                elif i == 3: self.sx, self.sy = 1.22, 0.92; self.sx_t, self.sy_t = 1.0, 1.0   # smear on the snap
                elif i == 4 and k < 3: self.sx, self.sy = 1.04, 0.97                         # hit-stop: frozen pose
                rx, ry = reach if isinstance(reach, (tuple, list)) else (0.0, reach)
                if rx or ry:
                    u = clamp((t - 6) / (total - 9), 0, 1); j = math.sin(math.pi * u) ** 0.7
                    self.lift = ry * j; self.kx = rx * j
                self.body = f"kick{i}"; self.hyaw_t = 25; self.look_hold = 4; self.live(); self.show()
                if i == 4 and k == 0 and on_contact: on_contact()
                yield
        self.lift = 0.0; self.kx = 0.0; self.mode = "idle"; self.body = "idle_0"; self.sx, self.sy = 1.08, 0.88
        yield from self.hop(8, 8)                            # catches his balance
        self.feel("proud", 60)
        self.facing = target_side

    def leave(self, side=None):
        if self.trace is not None: self.trace.append("EXIT")
        f = _pc().screen(); side = side or (1 if self.pos[0] > f.size.width / 2 else -1)
        x = f.size.width + self.M + 20 if side > 0 else -self.size - self.M - 20
        yield from self.walk_to((x, self.pos[1] + random.uniform(-40, 10)), random.uniform(5.0, 6.4), idle_stops=False, exit=True)
        self.win.orderOut_(None); ground().hide_pad(); self.dump_trace()
        for s in ground().segs: s["to"] = 0.0
        for _ in range(20): ground().tick(); yield

    # ------------------------------------------------------------------ platforms: walking on ledges, climbing stairs
    def ground(self):
        """Height of his paws above the bottom of the body image (so pos.y = surface - ground())."""
        return self.F.foot.get("idle_0.png", (0.5, 0.08))[1] * self.size

    def walk_level(self, x, surface_y, speed=None):
        """Walks along a ledge at surface_y to x: level (it's a floor), but with uneven pace, easing and a bounce."""
        y = surface_y - self.ground(); tx = float(x); base = speed or random.uniform(3.4, 5.0)
        self.pos[1] = y
        if abs(tx - self.pos[0]) < 2: return
        f = 1 if tx > self.pos[0] else -1
        if f != self.want_facing:
            self.facing = f
            while self.turnseq: self.live(); self.show(); yield
        self.mode = "walk"; went = 0.0; self.v = max(self.v, 0.0)
        while True:
            d = abs(tx - self.pos[0])
            vt = base * (0.9 + 0.2 * (0.5 + 0.5 * self.nz_speed())) * (0.45 + 0.55 * min(1.0, went / 70)) * clamp(math.sqrt(d / 90), 0.22, 1.0)
            self.v += (vt - self.v) * 0.05
            step = self.v * (0.94 + 0.1 * math.cos(2 * math.pi * self.phase))
            if d <= max(2.0, step * 1.2):
                self.pos[0] = tx; self.mode = "idle"; self.lift = 0.0; self.v = 0.0; self.sy = 0.95
                self.body = "idle_0"; self.live(); self.show(); return
            self.pos[0] += f * step; went += step
            old = self.phase; self.phase = (self.phase + step / (self.stride * getattr(self, 'sk', 1.0))) % 1.0
            if self.phase < old: self.hopamp = random.uniform(0.9, 1.1); self.sk = random.uniform(0.97, 1.03)   # every bound a bit different
            self.body = f"walk_{int(self.phase * 16) % 16}"
            self.lift = self.hopamp * (0.8 + 0.45 * self.v) * bump(self.phase, 0.03, 0.13)
            self.live(); self.show(); yield

    def climb_step(self, x, surface_y, effort=1.0):
        """One stair: gather (squash), scramble up in an arc (stretch, effort face), land (squash), tail balances."""
        y0 = self.pos[1]; y1 = surface_y - self.ground(); x0 = self.pos[0]; x1 = float(x)
        f = 1 if x1 >= x0 else -1
        if f != self.want_facing:
            self.facing = f
            while self.turnseq: self.live(); self.show(); yield
        self.mode = "walk"
        if effort > 0.5 and self.want_expr not in ("e", "d"): self.feel("effort", 50)
        crouch = random.randint(3, 6)
        for i in range(crouch):
            self.body = "walk_8"; self.sx_t, self.sy_t = 1.06, 0.88; self.live(); self.show(); yield
        n = random.randint(9, 13); rise = y1 - y0
        self.sx, self.sy = 0.94, 1.1; self.sx_t, self.sy_t = 1.0, 1.0
        for i in range(1, n + 1):
            u = i / n; e = u * u * (3 - 2 * u)
            self.pos[0] = x0 + (x1 - x0) * e
            if rise >= 0: self.pos[1] = y0 + rise * min(1.0, u * 1.25) + 10 * math.sin(math.pi * u)   # up, then over the lip
            else: self.pos[1] = y0 + rise * clamp((u - 0.25) / 0.75, 0, 1) ** 1.6 + 8 * math.sin(math.pi * u)  # out, then drop
            self.body = f"walk_{(int(u * 16) + 14) % 16}"; self.lift = 0.0
            self.live(); self.show(); yield
        self.pos = [x1, y1]; self.sx, self.sy = 1.1, 0.86; self.body = "idle_0"; self.mode = "idle"
        if random.random() < 0.5: self.tail_flick()
        for _ in range(random.randint(2, 6)): self.live(); self.show(); yield


    def dump_trace(self):
        if self.trace is not None:
            json.dump(self.trace, open(os.environ["STASH_TRACE"], "w"))

    # ------------------------------------------------------------------ always on a line
    def extent(self, names=None):
        """(left, bottom, right, top) of everything he draws, relative to pos, over the given body frames (walk, idle
        and turns by default), mirrored too, head included. Used to keep him fully on screen."""
        bb = self.F.bbox; S = self.size
        if not bb: return (0, 0, S, S)
        key = tuple(names) if names else None
        if not hasattr(self, "_ext"): self._ext = {}
        if key in self._ext: return self._ext[key]
        self._ext[key] = self._extent(names); return self._ext[key]

    def _extent(self, names):
        bb = self.F.bbox; S = self.size
        names = names or [n for n in self.F.body if n.startswith(("walk", "idle", "turn"))]
        l = b = 1e9; r = t = -1e9
        hb = [v for k, v in bb.items() if k.startswith("head/")]
        hu0 = min(v[0] for v in hb); hu1 = max(v[2] for v in hb); hv0 = min(v[1] for v in hb); hv1 = max(v[3] for v in hb)
        pu = sum(v[0] for v in self.F.head.values()) / len(self.F.head); pv = sum(v[1] for v in self.F.head.values()) / len(self.F.head)
        for n in names:
            u0, v0, u1, v1 = bb.get("body/" + n, (0, 0, 1, 1)); nu, nv = self.F.body[n]["neck"]
            du, dv = nu - pu, nv - pv
            if True:                          # the head layer
                if n.startswith("kick") and n not in ("kick0", "kick7"): dv -= 0.03
                u0, v0, u1, v1 = min(u0, hu0 + du), min(v0, hv0 + dv), max(u1, hu1 + du), max(v1, hv1 + dv)
            for a0, a1 in ((u0, u1), (1 - u1, 1 - u0)):
                l = min(l, a0 * S); r = max(r, a1 * S)
            b = min(b, v0 * S); t = max(t, v1 * S)
        return (l, b, r, t)

    def clamp_pos(self, x, y, names=None, frame=None):
        from AppKit import NSScreen
        f = frame or NSScreen.screens()[0].visibleFrame()
        l, b, r, t = self.extent(names); pad = 4
        x = clamp(x, f.origin.x - l + pad, f.origin.x + f.size.width - r - pad)
        y = clamp(y, f.origin.y - b + pad, f.origin.y + f.size.height - t - pad)
        return x, y

    def walk_to(self, target, speed=None, idle_stops=True, exit=False):
        """Walks to target ON A LINE: a ground line that gently curves and slopes (never one ruler-straight line) is
        drawn under him, fading in ahead and out behind; a big change of height becomes a staircase he scrambles up
        (or hops down). He stays fully on screen unless exit=True (walking off)."""
        tx, ty = float(target[0]), float(target[1])
        if not exit: tx, ty = self.clamp_pos(tx, ty)
        G = ground(); x0, y0 = self.pos; dx, dy = tx - x0, ty - y0
        if math.hypot(dx, dy) < 2: self.pos = [tx, ty]; self.show(); return
        g = self.ground(); cx = self.size * 0.5
        route = []                                    # [("line", [(x, y)...]) | ("step", (x, y))] in pos coordinates
        if abs(dy) <= 0.45 * abs(dx) + 14:
            route.append(("line", curvy(x0, y0, tx, ty)))
        else:
            n = max(1, int(round(abs(dy) / random.uniform(30, 36)))); rise = dy / n; run = random.uniform(44, 52)
            d = (1 if dx >= 0 else -1) if abs(dx) > 8 else random.choice((-1, 1))
            if not exit:   # make sure the stairs fit on screen; otherwise run them the other way
                from AppKit import NSScreen
                f = NSScreen.screens()[0].visibleFrame(); l, _, r, _ = self.extent()
                lo, hi = f.origin.x - l + 4, f.origin.x + f.size.width - r - 4
                if dy > 0 and not (lo <= tx - d * n * run <= hi): d = -d
                if dy < 0 and not (lo <= x0 + d * n * run <= hi): d = -d
            if dy > 0:     # walk to the foot of the stairs, then up
                bx = tx - d * n * run
                if abs(bx - x0) > 3: route.append(("line", curvy(x0, y0, bx, y0)))
                route += [("step", (bx + d * (i + 1) * run, y0 + (i + 1) * rise)) for i in range(n)]
            else:          # down the stairs first, then along
                route += [("step", (x0 + d * (i + 1) * run, y0 + (i + 1) * rise)) for i in range(n)]
                ex = x0 + d * n * run
                if abs(tx - ex) > 3: route.append(("line", curvy(ex, ty, tx, ty)))
        if not exit:     # the bow of a line must not dip him off screen either
            route = [(k, [self.clamp_pos(x, y) for x, y in d] if k == "line" else self.clamp_pos(*d)) for k, d in route]
        G.set_route(route, g, cx, self.size)
        for kind, data in route:
            if kind == "line": yield from self._follow(data, speed, G)
            else:
                G.reached_step(data)
                yield from self.climb_step(data[0], data[1] + g, effort=1.0 if data[1] > self.pos[1] else 0.3)
        self.pos = [tx, ty]; self.mode = "idle"; self.lift = 0.0
        G.arrive(self.pos[0] + cx, self.pos[1] + g); self.show()

    def _follow(self, pts, speed, G):
        base = speed or random.uniform(3.4, 5.2)
        cum = [0.0]
        for a, b in zip(pts, pts[1:]): cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
        L = cum[-1]; s = 0.0; went = 0.0; i = 0
        f = 1 if pts[-1][0] >= pts[0][0] else -1
        if f != self.want_facing:
            self.facing = f
            while self.turnseq: G.tick(); self.live(); self.show(); yield
        self.mode = "walk"
        while True:
            left = L - s
            vt = base * (0.9 + 0.2 * (0.5 + 0.5 * self.nz_speed())) * (0.45 + 0.55 * min(1.0, went / 70)) \
                 * clamp(math.sqrt(left / 90), 0.25, 1.0)
            while i < len(pts) - 2 and cum[i + 1] < s: i += 1
            sl = (pts[i + 1][1] - pts[i][1]) / max(1e-6, abs(pts[i + 1][0] - pts[i][0]))
            vt *= clamp(1 - 0.6 * sl, 0.6, 1.25)           # slower uphill, a little faster downhill
            self.v += (vt - self.v) * 0.05
            step = self.v * (0.94 + 0.1 * math.cos(2 * math.pi * self.phase))
            if left <= max(2.0, step * 1.2):
                self.pos = list(pts[-1]); self.lift = 0.0; G.progress(self.pos); self.live(); self.show(); return
            s += step; went += step
            while i < len(pts) - 2 and cum[i + 1] < s: i += 1
            k = (s - cum[i]) / max(1e-6, cum[i + 1] - cum[i])
            self.pos = [pts[i][0] + (pts[i + 1][0] - pts[i][0]) * k, pts[i][1] + (pts[i + 1][1] - pts[i][1]) * k]
            old = self.phase; self.phase = (self.phase + step / (self.stride * getattr(self, 'sk', 1.0))) % 1.0
            if self.phase < old: self.hopamp = random.uniform(0.9, 1.1); self.sk = random.uniform(0.97, 1.03)   # every bound a bit different
            self.body = f"walk_{int(self.phase * 16) % 16}"
            self.lift = self.hopamp * (0.8 + 0.45 * self.v) * bump(self.phase, 0.03, 0.13)
            G.progress(self.pos); self.live(); self.show(); yield


def curvy(x0, y0, x1, y1):
    """A ground line from (x0,y0) to (x1,y1): its slope and curvature drift (two random harmonics with random phases,
    a gentle bow) and it never comes out as one perfectly straight line."""
    dx = x1 - x0; n = max(2, int(abs(dx) / 12))
    amp = min(46.0, abs(dx) * random.uniform(0.035, 0.075)) * random.choice((-1, 1))
    a2 = random.uniform(-0.45, 0.45); ph = random.uniform(0, 2 * math.pi)
    pts = []
    for j in range(n + 1):
        t = j / n; e = t * t * (3 - 2 * t) * 0.35 + t * 0.65
        bow = amp * (math.sin(math.pi * t) + a2 * math.sin(2 * math.pi * t + ph) * math.sin(math.pi * t))
        pts.append((x0 + dx * t, y0 + (y1 - y0) * e + bow))
    return pts


class Ground:
    """One shared full-screen layer: the line under Stash's feet. The route ahead fades in, the part behind fades out;
    stair treads appear as he gets near them; when he stands still a short line stays under him."""
    def __init__(self):
        self.win, self.canvas = _pc().make_canvas(2); self.canvas.painters.append(self.paint)
        self.segs = []; self.pad = None; self.t = 0
    def set_route(self, route, g, cx, S):
        self.g, self.cx = g, cx; self.segs = [s for s in self.segs if (max(s["a"]) if isinstance(s["a"], list) else s["a"]) > 0.03]
        for s in self.segs: s["to"] = 0.0
        prev = None
        for kind, data in route:
            if kind == "line":
                pts = [(x + cx, y + g) for x, y in data]
                self.segs.append({"kind": "line", "pts": pts, "a": [0.0] * len(pts), "to": None}); prev = pts[-1]
            else:
                x, y = data[0] + cx, data[1] + g
                self.segs.append({"kind": "step", "x": x, "y": y, "w": 54, "a": 0.0, "to": None, "near": False})
        self.here = (route[0][1][0][0] + cx, route[0][1][0][1] + g) if route[0][0] == "line" else (route[0][1][0] + cx, route[0][1][1] + g)
        self.pad = None
    def progress(self, pos): self.here = (pos[0] + self.cx, pos[1] + self.g)
    def reached_step(self, data): self.here = (data[0] + self.cx, data[1] + self.g)
    def arrive(self, x, y):
        self.pad = [x, y, self.pad[2] if self.pad else 0.0]; self.here = (x, y)
    def tick(self):
        hx, hy = self.here
        for s in self.segs:
            if s["kind"] == "line":
                if s["to"] == 0.0: s["a"] = [a * 0.85 for a in s["a"]]; continue
                for j, (x, y) in enumerate(s["pts"]):
                    d = math.hypot(x - hx, y - hy)
                    want = clamp(1 - (d - 240) / 160, 0, 1)
                    s["a"][j] += (want - s["a"][j]) * 0.15
            else:
                d = math.hypot(s["x"] - hx, s["y"] - hy)
                want = 0.0 if s["to"] == 0.0 else clamp(1 - (d - 170) / 120, 0, 1)
                s["a"] += (want - s["a"]) * 0.15
        if self.pad: self.pad[2] += (1.0 - self.pad[2]) * 0.1
        self.canvas.setNeedsDisplay_(True)
    def paint(self):
        from AppKit import NSColor, NSBezierPath
        line = lambda a: NSColor.colorWithSRGBRed_green_blue_alpha_(0.97, 0.80, 0.55, 0.95 * a)
        shade = lambda a: NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.0, 0.0, 0.22 * a)
        for s in self.segs:
            if s["kind"] == "line":
                for (x0, y0), (x1, y1), a0, a1 in zip(s["pts"], s["pts"][1:], s["a"], s["a"][1:]):
                    a = (a0 + a1) / 2
                    if a < 0.02: continue
                    for col, off, w in ((shade(a), -3, 5), (line(a), 0, 3.2)):
                        p = NSBezierPath.bezierPath(); p.setLineWidth_(w); p.setLineCapStyle_(1)
                        p.moveToPoint_((x0, y0 + off)); p.lineToPoint_((x1, y1 + off)); col.set(); p.stroke()
            elif s["a"] > 0.02:
                a = s["a"]; x, y, w = s["x"], s["y"], s["w"]
                NSColor.colorWithSRGBRed_green_blue_alpha_(0.2, 0.22, 0.28, 0.30 * a).set()
                NSBezierPath.bezierPathWithRect_(((x - w / 2, y - 30), (w, 30))).fill()
                shade(a).set(); NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(((x - w / 2, y - 6), (w, 5)), 2.5, 2.5).fill()
                line(a).set(); NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(((x - w / 2, y - 3), (w, 4)), 2, 2).fill()
        if self.pad and self.pad[2] > 0.02:
            x, y, a = self.pad; p = NSBezierPath.bezierPath(); p.setLineWidth_(3.2); p.setLineCapStyle_(1)
            p.moveToPoint_((x - 70, y)); p.curveToPoint_controlPoint1_controlPoint2_((x + 70, y), (x - 20, y - 3), (x + 20, y + 2))
            line(a).set(); p.stroke()
    def hide_pad(self):
        self.pad = None; self.canvas.setNeedsDisplay_(True)

def ground():
    if "g" not in _SHARED: _SHARED["g"] = Ground()
    return _SHARED["g"]


class Platforms:
    """Surfaces Stash can stand on. A platform is a horizontal segment (x0, x1, y): either drawn (a slim ledge or a
    stair tread that fades in and out) or a real window's top edge (kind="window", not drawn). Usage:
        P = Platforms(); floor = P.ledge(x0, x1, y); steps = P.stairs(x, y, n, run, rise); P.fade(...); P.tick()
    """
    def __init__(self):
        self.win, self.canvas = _pc().make_canvas(2); self.canvas.painters.append(self.paint); self.items = []
    def add(self, x0, x1, y, kind="ledge"):
        p = {"x0": x0, "x1": x1, "y": y, "kind": kind, "a": 0.0, "to": 0.0}; self.items.append(p); return p
    def ledge(self, x0, x1, y): return self.add(x0, x1, y)
    def window_edge(self, rect):
        (x, y), (w, h) = rect; return self.add(x, x + w, y + h, "window")
    def stairs(self, x, y, n, run=46, rise=34, direction=1):
        out = []
        for i in range(n):
            sx = x + direction * i * run
            out.append(self.add(min(sx, sx + direction * run), max(sx, sx + direction * run), y + (i + 1) * rise, "step"))
        return out
    def show(self, items, on=True):
        for p in items: p["to"] = 1.0 if on else 0.0
    def tick(self):
        ch = False
        for p in self.items:
            if abs(p["a"] - p["to"]) > 0.01: p["a"] += (p["to"] - p["a"]) * 0.18; ch = True
        if ch: self.canvas.setNeedsDisplay_(True)
    def paint(self):
        from AppKit import NSColor, NSBezierPath
        for p in self.items:
            if p["kind"] == "window" or p["a"] < 0.02: continue
            a = p["a"]; x0, x1, y = p["x0"], p["x1"], p["y"]
            if p["kind"] == "step":       # a tread with a riser below it
                NSColor.colorWithSRGBRed_green_blue_alpha_(0.20, 0.22, 0.28, 0.35 * a).set()
                NSBezierPath.bezierPathWithRect_(((x0, y - 34), (x1 - x0, 34))).fill()
            NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.0, 0.0, 0.25 * a).set()
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(((x0, y - 6), (x1 - x0, 5)), 2.5, 2.5).fill()
            NSColor.colorWithSRGBRed_green_blue_alpha_(0.97, 0.80, 0.55, 0.95 * a).set()
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(((x0, y - 3), (x1 - x0, 4)), 2, 2).fill()
    def close(self): self.win.orderOut_(None)
