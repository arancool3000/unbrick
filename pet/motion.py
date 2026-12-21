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
        self.hyaw = 85.0; self.hyaw_v = 0.0; self.hyaw_t = 85.0; self.hup = 0.0; self.hup_t = 0.0
        self.hpop = 0.0; self.hpop_t = 0.0; self.hlag = 0.0; self.look_hold = 0; self.poi = None; self._look = "c"
        # face
        self.expr = "n"; self.want_expr = "n"; self.base_expr = "n"; self.expr_hold = 0
        self.eyeseq = []; self.next_blink = random.randint(60, 150)
        self.idle_t = 0; self.flick = []; self.next_flick = random.randint(90, 200); self.breath = random.uniform(0, 6)
        self.t = 0; self.nz_turn = (Noise(0.011), Noise(0.037)); self.nz_speed = Noise(0.02); self.nz_look = Noise(0.015)
        self.show()

    # ------------------------------------------------------------------ facing (always animated)
    @property
    def facing(self): return self.want_facing
    @facing.setter
    def facing(self, f):
        f = 1 if f >= 0 else -1
        if f != self.want_facing:
            self.want_facing = f
            # turn through the in-betweens: 3/4 -> toward the viewer -> mirrored 3/4; the head leads the body
            self.turnseq = [("turn60", self._facing), ("turn60", self._facing), ("turn35", self._facing), ("turn35", self._facing),
                            ("turn35", f), ("turn35", f), ("turn60", f), ("turn60", f)]
            self.hyaw_t = 25; self.look_hold = 10

    # scenes set .look = "u" (look up) / "c" (look at the viewer) / "l" "r"
    @property
    def look(self): return self._look
    @look.setter
    def look(self, k):
        self._look = k; self.look_hold = 45
        if k == "u": self.hup_t = 1.0; self.hyaw_t = 85
        elif k == "c": self.hup_t = 0.0; self.hyaw_t = 25
        elif k in ("l", "r"): self.hup_t = 0.0; self.hyaw_t = 125 if (k == "r") == (self.want_facing > 0) else 25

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
        self.hyaw_t = 30 + 75 * (f + 1) / 2
        self.hup_t = 1.0 if (up > 0.72 and L > 120) else 0.0
        self.look_hold = ticks

    # ------------------------------------------------------------------ every tick
    def live(self):
        self.t += 1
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
            self.hyaw_t = 92 + 14 * self.nz_look(); self.hup_t = 0.0
            if random.random() < 0.004:
                if self.poi and random.random() < 0.7: self.gaze(*self.poi, ticks=random.randint(25, 50))
                else: m = NSEvent.mouseLocation(); self.gaze(m.x, m.y, ticks=random.randint(20, 40))
        elif self.mode == "idle" and random.random() < 0.01:
            self.hyaw_t = random.choice((45, 65, 85, 105)); self.look_hold = random.randint(25, 70)
        self.hyaw_v = self.hyaw_v * 0.68 + (self.hyaw_t - self.hyaw) * 0.07; self.hyaw += self.hyaw_v
        self.hup += (self.hup_t - self.hup) * 0.2
        self.hpop_t *= 0.9; self.hpop += (self.hpop_t - self.hpop) * 0.35
        self.hlag += (self.lift - self.hlag) * 0.4          # head lags the body's bounce a little (overlapping action)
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
        hx = ox + (nu - pu) * w; hy = M + (nv - pv) * h + (self.hlag - self.lift) * 0.7 + self.hpop
        self.headv.setFrame_(NSMakeRect(hx, hy, S, S)); self.headv.setImage_(him)
        self.win.setFrameOrigin_((self.pos[0] - M, self.pos[1] + self.lift - M))

    def foot_offset(self, frame_name):
        u, v = self.F.foot[frame_name]
        return ((u if self.want_facing > 0 else 1 - u) * self.size, v * self.size)

    # ------------------------------------------------------------------ behaviours (generators, 1 yield = 1/30 s)
    def walk_to(self, target, speed=None, idle_stops=True):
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
            wander = 0.026 * (0.65 * self.nz_turn[0]() + 0.35 * self.nz_turn[1]()) * (1 - near)
            seek = err * (0.03 + 0.22 * near + 0.02 * min(4, ticks / 300))
            want = clamp(seek + wander, -0.05 - 0.12 * near, 0.05 + 0.12 * near)
            self.turnrate += (want - self.turnrate) * 0.2                 # curvature changes smoothly, never jumps
            if abs(self.turnrate) < 0.0012: self.turnrate = math.copysign(0.0012, self.turnrate or 1)
            self.heading = wrap(self.heading + self.turnrate); turned += abs(self.turnrate)
            # pace: uneven (noise), eases in, eases out on arrival, slower in tight curves and when facing away
            vt = base * (0.8 + 0.4 * (0.5 + 0.5 * self.nz_speed())) * (0.45 + 0.55 * min(1.0, went / 70)) \
                 * clamp(math.sqrt(d / 90), 0.22, 1.0) * (1 - 0.45 * min(1.0, abs(self.turnrate) / 0.08)) \
                 * (0.45 if (d < 60 and abs(err) > 1.4) else 1.0)
            self.v += (vt - self.v) * 0.09
            step = self.v * (0.8 + 0.35 * math.cos(2 * math.pi * self.phase))   # surge on push-off, slower when gathered
            if d <= max(2.5, step * 1.2):
                self.pos = [tx, ty]; self.mode = "idle"; self.lift = 0.0; self.v = 0.0
                self.sy_t = 1.0; self.sy = 0.94; self.body = "idle_0"; self.live(); self.show(); return
            self.pos[0] += math.cos(self.heading) * step; self.pos[1] += math.sin(self.heading) * step
            went += step
            # feet advance with distance; a new, slightly different hop height every bound
            old = self.phase; self.phase = (self.phase + step / self.stride) % 1.0
            if self.phase < old: self.hopamp = random.uniform(0.65, 1.3)
            self.body = f"walk_{int(self.phase * 16) % 16}"
            self.lift = self.hopamp * (1.5 + 0.9 * self.v) * bump(self.phase, 0.03, 0.13)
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
        first, second = (125, 25) if random.random() < 0.6 else (25, 125)
        if back: first, second = 25, 125
        if random.random() < 0.3: self.hup_t = 1.0
        self.hyaw_t = first; self.look_hold = ticks
        a = max(6, int(ticks * random.uniform(0.35, 0.5)))
        for i in range(ticks):
            if i == a: self.hyaw_t = second; self.hup_t = 0.0; self.hpop_t = 3.0
            if i == a + 4 and random.random() < 0.6: self.tail_flick()
            self.live(); self.show(); yield
        self.hyaw_t = 85; self.hup_t = 0.0; self.look_hold = 0

    def look_at(self, x, ticks=14, y=None):
        cx = self.pos[0] + self.size / 2
        self.mode = "idle"; self.lift = 0.0
        if abs(x - cx) > 30: self.facing = 1 if x > cx else -1
        self.gaze(x, y if y is not None else self.pos[1] + self.size * 0.6, ticks + 10)
        for _ in range(ticks): self.live(); self.show(); yield

    def hop(self, height=None, ticks=None):
        """Anticipation crouch, push-off stretch, an arc with hang time, landing squash, settle; tail/head follow."""
        h = height or random.uniform(18, 30); air = ticks or int(10 + h * 0.25)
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
        self.hyaw_t = 25 if self.hyaw > 60 else 105; self.look_hold = 12
        for _ in range(12): self.live(); self.show(); yield
        self.gaze(x, y, 40); self.hyaw = self.hyaw_t; self.hyaw_v = 0     # the snap back
        yield from self.take("startled", 18, pop=9)

    def kick(self, on_contact=None):
        """Rears up on his hind legs (the only time he stands on two feet) and kicks; on_contact() at the top (frame 4)."""
        self.feel("effort", 40); self.mode = "kick"; self.lift = 0.0; self._facing = self.want_facing
        timing = (6, 3, 2, 1, 3, 2, 3, 4)                    # long anticipation, a snap, then follow-through
        for i, n in enumerate(timing):
            for k in range(n):
                self.body = f"kick{i}"; self.live(); self.show()
                if i == 4 and k == 0 and on_contact: on_contact()
                yield
        self.mode = "idle"; self.body = "idle_0"; self.sx, self.sy = 1.08, 0.88; self.feel("proud", 60)

    def leave(self, side=None):
        f = _pc().screen(); side = side or (1 if self.pos[0] > f.size.width / 2 else -1)
        x = f.size.width + self.M + 20 if side > 0 else -self.size - self.M - 20
        yield from self.walk_to((x, max(10, self.pos[1] - random.uniform(20, 70))), random.uniform(5.0, 6.4), idle_stops=False)
        self.win.orderOut_(None)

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
            vt = base * (0.8 + 0.4 * (0.5 + 0.5 * self.nz_speed())) * (0.45 + 0.55 * min(1.0, went / 70)) * clamp(math.sqrt(d / 90), 0.22, 1.0)
            self.v += (vt - self.v) * 0.09
            step = self.v * (0.8 + 0.35 * math.cos(2 * math.pi * self.phase))
            if d <= max(2.0, step * 1.2):
                self.pos[0] = tx; self.mode = "idle"; self.lift = 0.0; self.v = 0.0; self.sy = 0.95
                self.body = "idle_0"; self.live(); self.show(); return
            self.pos[0] += f * step; went += step
            old = self.phase; self.phase = (self.phase + step / self.stride) % 1.0
            if self.phase < old: self.hopamp = random.uniform(0.65, 1.3)
            self.body = f"walk_{int(self.phase * 16) % 16}"
            self.lift = self.hopamp * (1.5 + 0.9 * self.v) * bump(self.phase, 0.03, 0.13)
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
            self.pos[1] = y0 + rise * min(1.0, u * 1.25) + 10 * math.sin(math.pi * u)   # up first, then over the lip
            self.body = f"walk_{(int(u * 16) + 14) % 16}"; self.lift = 0.0
            self.live(); self.show(); yield
        self.pos = [x1, y1]; self.sx, self.sy = 1.1, 0.86; self.body = "idle_0"; self.mode = "idle"
        if random.random() < 0.5: self.tail_flick()
        for _ in range(random.randint(2, 6)): self.live(); self.show(); yield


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
