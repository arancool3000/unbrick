#!/usr/bin/env python3
"""Stash's "your computer is fast again" scene (Mac): a little F1 story, played on the real desktop.

  python3 f1scene.py [--frames <walker frames folder>] [--scale <stage scale; default: Stash matches the walking pet>] [--trace <dir>]

Stash walks in, climbs into his Unbrick race car, puts his helmet on, leans in with a straight face and hits the gas.
The car lurches, stalls, shakes and puffs smoke. He hops out with a screwdriver, dives head first into the engine and
throws out junk (elastic bands, a rubber chicken, a spring, a sock, a nut...) and finally a very scared black cat that
scrabbles on the spot and then bolts off the screen. He looks out at you, shows off a ham sandwich, tosses it, hops
back in, slams the cover and leaves at supersonic speed, stretching like a cartoon, with a light trail and a boom.

Purely visual: click-through overlay windows that draw and go away. Nothing here touches a setting or a file.
Frames come from pet/f1/ (rendered in Blender by pet/f1/src/*.py).
"""
import json, math, os, random, sys
import objc
from AppKit import (NSColorSpace, NSApplication, NSApp, NSApplicationActivationPolicyAccessory, NSImage, NSColor, NSBezierPath, NSGradient,
                    NSGraphicsContext, NSAffineTransform, NSMakeRect)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from petcore import Frames, Walker, make_canvas, screen, run_script, ease_out, _flip

HERE = os.path.dirname(os.path.abspath(__file__)); F1 = os.path.join(HERE, "f1")
FPS = 30.0

def load(path):
    return NSImage.alloc().initWithContentsOfFile_(path) if os.path.isfile(path) else None

def sets_from(folder, meta):
    return {k: [load(os.path.join(folder, f"{k}_{i:02d}.png")) for i in range(v["frames"])] for k, v in meta.items()}

def alpha_box(im, step=3):
    """(x0, y0, x1, y1) of an image's opaque pixels as fractions, y from the bottom."""
    from AppKit import NSBitmapImageRep
    rep = NSBitmapImageRep.imageRepWithData_(im.TIFFRepresentation()); w, h = rep.pixelsWide(), rep.pixelsHigh()
    xs, ys = [], []
    for y in range(0, h, step):
        for x in range(0, w, step):
            c = rep.colorAtX_y_(x, y)
            if c is not None and c.alphaComponent() > 0.3: xs.append(x); ys.append(y)
    return (min(xs) / w, 1 - max(ys) / h, max(xs) / w, 1 - min(ys) / h)

def lerp(a, b, k): return a + (b - a) * k
def clamp(k, a=0.0, b=1.0): return max(a, min(b, k))
def ease_in(k): k = clamp(k); return k * k * k
def smooth(k): k = clamp(k); return k * k * (3 - 2 * k)

def draw(im, x, y, w, h, alpha=1.0, rot=0.0):
    """Draw an image with its centre at (x, y), size w x h (points), rotated rot radians."""
    if im is None or alpha <= 0.01: return
    if rot:
        NSGraphicsContext.saveGraphicsState()
        t = NSAffineTransform.transform(); t.translateXBy_yBy_(x, y); t.rotateByRadians_(rot); t.concat()
        im.drawInRect_fromRect_operation_fraction_(((-w / 2, -h / 2), (w, h)), ((0, 0), (0, 0)), 2, alpha)
        NSGraphicsContext.restoreGraphicsState()
    else:
        im.drawInRect_fromRect_operation_fraction_(((x - w / 2, y - h / 2), (w, h)), ((0, 0), (0, 0)), 2, alpha)

def rgba(r, g, b, a): return NSColor.colorWithSRGBRed_green_blue_alpha_(r / 255, g / 255, b / 255, a)

# ------------------------------------------------------------------ flying things
class Prop:
    """Something thrown out of the engine: a ballistic arc with spin; bounces once or twice on the ground, then leaves."""
    def __init__(self, frames, x, y, vx, vy, size, ground, spin=None, bounces=2):
        self.F = frames; self.x, self.y, self.vx, self.vy = x, y, vx, vy; self.size = size; self.ground = ground
        self.rot = random.uniform(0, 6.28); self.spin = spin if spin is not None else random.uniform(-0.35, 0.35)
        self.k = 1.0; self.t = 0; self.bounces = bounces; self.alpha = 1.0; self.squash = 0.0; self.dead = False
    def step(self, W, H):
        self.t += 1; self.vy -= 0.85 * self.k; self.x += self.vx; self.y += self.vy; self.rot += self.spin
        self.squash *= 0.7
        if self.y < self.ground and self.vy < 0 and self.bounces > 0:
            self.y = self.ground; self.vy = -self.vy * random.uniform(0.38, 0.5); self.vx *= 0.8; self.spin *= -0.7
            self.bounces -= 1; self.squash = 0.35
        if self.x < -200 or self.x > W + 200 or self.y < -200: self.dead = True
    def paint(self, ox, oy):
        im = self.F[(self.t // 2) % len(self.F)]
        s = self.size; draw(im, self.x + ox, self.y + oy + (-s * self.squash * 0.25), s * (1 + self.squash), s * (1 - self.squash), self.alpha, self.rot)

class Puff:
    def __init__(self, frames, x, y, vx, vy, size, life=None, grey=1.0):
        self.im = random.choice(frames); self.x, self.y, self.vx, self.vy = x, y, vx, vy; self.size = size
        self.life = life or random.randint(36, 60); self.t = 0; self.rot = random.uniform(0, 6.28); self.dead = False
    def step(self, W, H):
        self.t += 1; self.x += self.vx; self.y += self.vy; self.vx *= 0.96; self.vy = self.vy * 0.97 + 0.12; self.rot += 0.01
        if self.t >= self.life: self.dead = True
    def paint(self, ox, oy):
        k = self.t / self.life; s = self.size * (0.35 + 1.1 * ease_out(k)); a = (min(1, self.t / 4)) * (1 - k) ** 1.4 * 0.9
        draw(self.im, self.x + ox, self.y + oy, s, s, a, self.rot)

class Trail:
    """The light trail: a glowing streak from where the car was to where its tail is now; fades after it's gone."""
    def __init__(self, x0, y, h): self.x0, self.x1, self.y, self.h = x0, x0, y, h; self.alpha = 1.0; self.dead = False; self.fading = False
    def step(self, W, H):
        if self.fading:
            self.alpha *= 0.93; self.x0 += (self.x1 - self.x0) * 0.06
            if self.alpha < 0.02: self.dead = True
    def paint(self, ox, oy):
        if self.x1 - self.x0 < 2: return
        for i, (c, hh) in enumerate(((rgba(232, 149, 90, 0.35), 1.0), (rgba(200, 105, 46, 0.65), 0.55), (rgba(255, 236, 200, 0.95), 0.18))):
            g = NSGradient.alloc().initWithColors_([c.colorWithAlphaComponent_(0.0), c.colorWithAlphaComponent_(c.alphaComponent() * self.alpha)])
            r = NSMakeRect(self.x0 + ox, self.y - self.h * hh / 2 + oy, self.x1 - self.x0, self.h * hh)
            g.drawInBezierPath_angle_(NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(r, self.h * hh / 2, self.h * hh / 2), 0)

class Ring:
    """A sonic-boom ring."""
    def __init__(self, x, y): self.x, self.y = x, y; self.t = 0; self.dead = False
    def step(self, W, H):
        self.t += 1; self.dead = self.t > 22
    def paint(self, ox, oy):
        k = self.t / 22; r = 30 + 260 * ease_out(k)
        p = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(self.x - r * 0.45 + ox, self.y - r + oy, r * 0.9, r * 2))
        p.setLineWidth_(6 * (1 - k) + 1); rgba(255, 245, 225, 0.7 * (1 - k)).set(); p.stroke()

# ------------------------------------------------------------------ the scene
class F1Scene:
    def __init__(self, frames=None, scale=None, pet_size=190):
        self.meta = json.load(open(os.path.join(F1, "stage", "stage.json")))
        self.F = Frames(frames) if frames else Frames(); self.pet_size = pet_size
        self.wbox = alpha_box(self.F.idle["c"])                     # Stash inside a walker frame
        if scale is None:                                           # same on-screen Stash size as the walking pet
            sb = self.meta["stash_box"]; iw, ih = self.meta["size"]
            scale = (self.wbox[3] - self.wbox[1]) * pet_size / ((sb[3] - sb[1]) * ih)
        self.S = scale; self.trace = None; self.trace_every = 10; self.ticks = 0; self.trace_wins = []
        self.stage = sets_from(os.path.join(F1, "stage"), self.meta["sets"])
        pm = json.load(open(os.path.join(F1, "props", "props.json")))
        self.props = sets_from(os.path.join(F1, "props"), pm)
        cm = json.load(open(os.path.join(F1, "cat", "cat.json"))); self.catmeta = cm
        self.cat = sets_from(os.path.join(F1, "cat"), cm["sets"])
        self.cat_l = {k: [_flip(im) for im in v] for k, v in self.cat.items()}
        self.WF = frames
        f = screen(); self.W, self.H = f.size.width, f.size.height
        iw, ih = self.meta["size"]; self.sw, self.sh = iw * scale, ih * scale      # stage size on screen (points)
        self.sx = (self.W - self.sw) / 2; self.sy = (self.H - self.sh) / 2 - 40    # centred
        self.win, self.canvas = make_canvas(1); self.canvas.painters.append(self.paint)
        self.trace_wins = [self.win]
        self.cur = self.stage["car_idle"][0]; self.car_dx = 0.0; self.car_dy = 0.0
        self.stretch = None                 # (rear_dx, front_dx) while launching
        self.items = []; self.shake = 0.0; self.shake_t = 0; self.ox = self.oy = 0.0
        self.catobj = None; self.road_a = 0.0; self.road_scroll = 0.0; self.road_fade = 0.04

    # anchors: stage-normalised (u, v from bottom-left) -> screen points
    def at(self, uv): return (self.sx + uv[0] * self.sw + self.car_dx, self.sy + uv[1] * self.sh + self.car_dy)
    def A(self, name): return self.at(self.meta["anchors"][name])

    def floor_y(self):
        """The ground line: just under the front tyre and Stash's feet (all the 2D action happens on it)."""
        an = self.meta["anchors"]; return self.sy + min(an["ground_front"][1], self.meta["stash_box"][1]) * self.sh - 2

    def road(self, ox, oy):
        """A thin, stylish ground line (cream core, orange glow, faded towards the screen edges) with a soft shadow."""
        a = self.road_a
        if a <= 0.01: return
        y = self.floor_y() + oy; cs = NSColorSpace.sRGBColorSpace()
        g = lambda c0, c1: NSGradient.alloc().initWithColors_atLocations_colorSpace_([c0, c1, c1, c0], [0.0, 0.3, 0.7, 1.0], cs)
        g(rgba(29, 29, 31, 0.0), rgba(29, 29, 31, 0.18 * a)).drawInRect_angle_(NSMakeRect(ox, y - 1, self.W, 14), 0)
        g(rgba(200, 105, 46, 0.0), rgba(200, 105, 46, 0.45 * a)).drawInRect_angle_(NSMakeRect(ox, y - 3, self.W, 6), 0)
        g(rgba(243, 227, 204, 0.0), rgba(243, 227, 204, 0.95 * a)).drawInRect_angle_(NSMakeRect(ox, y - 1, self.W, 2), 0)
        dash = 60                                                 # speed dashes under the line (they scroll at launch)
        for i in range(int(self.W / dash) + 2):
            x = i * dash + (self.road_scroll % dash)
            fade = 1 - abs(x - self.W / 2) / (self.W / 2)
            if fade > 0: rgba(232, 149, 90, 0.35 * a * fade).set(); NSBezierPath.fillRect_(NSMakeRect(x + ox, y - 9, dash * 0.4, 2))

    def paint(self):
        ox, oy = self.ox, self.oy
        self.road(ox, oy)
        for it in self.items:
            if isinstance(it, Trail): it.paint(ox, oy)
        if self.cur is not None:
            if self.stretch:
                rear, front = self.stretch; x0 = self.sx + rear; x1 = self.sx + self.sw + front
                w = x1 - x0; h = self.sh * math.sqrt(self.sw / max(w, 1))      # keeps its "volume": long and thin
                self.cur.drawInRect_fromRect_operation_fraction_(((x0 + ox, self.sy + self.sh * 0.18 * (1 - h / self.sh) + oy), (w, h)), ((0, 0), (0, 0)), 2, 1.0)
            else:
                self.cur.drawInRect_fromRect_operation_fraction_(((self.sx + self.car_dx + ox, self.sy + self.car_dy + oy), (self.sw, self.sh)), ((0, 0), (0, 0)), 2, 1.0)
        for it in self.items:
            if not isinstance(it, Trail): it.paint(ox, oy)
        if self.catobj: self.catobj.paint(ox, oy)

    def snap(self):
        """--trace: every few ticks, grab just this scene's windows (canvas + walker) into a PNG."""
        if not self.trace: return
        self.ticks += 1
        if self.ticks % self.trace_every: return
        import Quartz
        from AppKit import NSBitmapImageRep
        ids = [w.windowNumber() for w in self.trace_wins if w.isVisible()]
        H = self.H; r = Quartz.CGRectMake(self.sx - self.sw * 0.6, H - (self.sy + self.sh * 1.25), self.sw * 2.2, self.sh * 1.5)
        img = Quartz.CGWindowListCreateImageFromArray(r, ids, Quartz.kCGWindowImageBoundsIgnoreFraming)
        if img is None: return
        rep = NSBitmapImageRep.alloc().initWithCGImage_(img)
        rep.representationUsingType_properties_(4, None).writeToFile_atomically_(os.path.join(self.trace, f"t{self.ticks:05d}.png"), True)

    def tick(self):
        """One 1/30 s: move everything, shake decays, redraw."""
        self.snap()
        for it in self.items: it.step(self.W, self.H)
        if self.road_fade: self.road_a = clamp(self.road_a + self.road_fade)
        self.items = [it for it in self.items if not it.dead]
        if self.catobj: self.catobj.step(self.W, self.H)
        if self.shake > 0.3:
            self.shake_t += 1; self.ox = self.shake * math.sin(self.shake_t * 2.7) * random.uniform(0.6, 1)
            self.oy = self.shake * 0.6 * math.cos(self.shake_t * 3.3) * random.uniform(0.6, 1); self.shake *= 0.86
        else: self.ox = self.oy = 0.0; self.shake = 0.0
        self.canvas.setNeedsDisplay_(True)

    def hold(self, n, every=None):
        for i in range(n):
            if every: every(i)
            self.tick(); yield

    def play(self, name, speed=1.0, on=None, hold_last=0, start=0, stop=None):
        """Play a stage set at its fps (speed scales it); on(frame_index) is called once per new frame."""
        fr = self.stage[name]; m = self.meta["sets"][name]; fps = m["fps"] * speed
        n = (stop or len(fr)) - start; ticks = max(1, int(round(n * FPS / fps))); last = -1
        for t in range(ticks):
            i = start + min(n - 1, int(t * fps / FPS))
            if i != last:
                self.cur = fr[i]; last = i
                if on: on(i)
            self.tick(); yield
        for _ in range(hold_last): self.tick(); yield

    def puff(self, at, n=3, size=90, spread=12, vy=(1.0, 2.6), vx=(-2.5, 0.5)):
        for _ in range(n):
            S = self.S; self.items.append(Puff(self.props["smoke"], at[0] + random.uniform(-spread, spread) * S, at[1] + random.uniform(-spread, spread) * S,
                                   random.uniform(*vx) * S, random.uniform(*vy) * S, size * S * random.uniform(0.7, 1.2)))

    # ---------------------------------------------------------------- the story
    def run(self):
        F = self.F; size = self.pet_size; wb = self.wbox; sb = self.meta["stash_box"]
        # where the walker window must stand so its Stash lands exactly on the rendered one (feet + centre)
        tx = self.sx + (sb[0] + sb[2]) / 2 * self.sw - (wb[0] + wb[2]) / 2 * size
        ty = self.sy + sb[1] * self.sh - wb[1] * size
        walker = Walker(F, size, (max(-size - 30, tx - 900), ty)); self.trace_wins.append(walker.win)
        yield from self.hold(10)
        def walking():
            g = walker.walk_to((tx, ty), 7.0, idle_stops=False)
            for _ in g:
                walker.pos[1] = ty; walker.show()                  # feet stay on the ground line
                self.tick(); yield
        yield from walking()
        for _ in walker.look_at(self.A("seat")[0], 10): self.tick(); yield
        walker.facing = 1; walker.look = "c"; walker.pose = ("idle", 0); walker.show()
        for _ in range(4): self.tick(); yield
        walker.win.orderOut_(None)                                   # hand over to the rendered stage (same spot, same size)

        yield from self.play("climb")
        yield from self.play("helmet")
        yield from self.play("lean", hold_last=8)
        # hits the gas: the car lurches forward, a hiccup, stalls
        def lurch(i):
            k = i / 20.0
            self.car_dx = 26 * math.sin(min(1, k) * math.pi * 0.9) * (1 - 0.3 * k)
            if i % 4 == 0: self.puff(self.A("exhaust"), 1, 50, 4, (0.3, 1.0), (-4, -1))
        yield from self.hold(20, lurch)
        stall_frames = self.stage["stall"]
        def shaky(i):
            if i == 9:                                                # the stall: shake + a big burst of smoke
                self.shake = 9
                self.puff(self.A("exhaust"), 5, 110, 10, (0.6, 2.2), (-5, -1)); self.puff(self.A("bay"), 4, 120, 30)
            if i > 9 and i % 3 == 0:
                self.puff(self.A("bay"), 1, 100, 40); self.car_dy = random.uniform(-2, 2); self.car_dx = 22 + random.uniform(-3, 3)
        yield from self.play("stall", on=shaky)
        self.car_dy = 0
        # the car settles back
        for i in range(10): self.car_dx *= 0.75; self.tick(); yield
        self.car_dx = 0
        yield from self.play("hopout", on=lambda i: i == 29 and self.puff(self.A("bay"), 3, 120, 25))
        yield from self.play("dive", on=lambda i: i == 20 and setattr(self, "shake", 3))

        # dig: props come out one by one, left arm, right arm... not quite a metronome
        junk = ["band_orange", "nut", "band_red", "spring", "chicken", "sock", "band_green", "chicken"]
        dig = self.stage["dig"]; ev = self.meta["sets"]["dig"]["events"]; fi = 0.0; thrown = 0; side = -1; wait = 0
        while thrown < len(junk):
            prev = int(fi); fi = (fi + 24 / FPS * random.uniform(0.85, 1.25)) % len(dig); i = int(fi)
            self.cur = dig[i]
            crossed = [e for e in ev["throw_left"] + ev["throw_right"] if (prev < e <= i) or (prev > i and (e > prev or e <= i))]
            if crossed and wait <= 0:
                name = junk[thrown]; b = self.A("bay"); side = -side
                spd = random.uniform(0.8, 1.2)
                S = self.S; vx = side * random.uniform(6, 11) * spd * S; vy = random.uniform(15, 21) * spd * S ** 0.5
                if name == "chicken": vy += 4 * S ** 0.5                  # a squeaky high one
                pr = Prop(self.props[name], b[0] + side * 30 * S, b[1] + 10 * S, vx, vy, random.uniform(55, 80) * S, self.floor_y() + 14 * S); pr.k = S
                self.items.append(pr)
                thrown += 1; wait = random.choice((14, 18, 22, 30))
                if random.random() < 0.3: self.puff(b, 1, 60, 10)
            wait -= 1; self.tick(); yield
        for _ in range(int(FPS * 0.6)):
            fi = (fi + 24 / FPS) % len(dig); self.cur = dig[int(fi)]; self.tick(); yield

        # the cat: bursts out, Stash freezes; the cat scrabbles on the spot (slow start) then shoots off the screen
        b = self.A("bay")
        cat = CatRun(self, b[0], b[1]); self.catobj = cat
        yield from self.play("startle", on=lambda i: i == 1 and setattr(self, "shake", 4))
        while not cat.gone:
            self.tick(); yield
        self.catobj = None
        yield from self.hold(12)

        def toss(i):
            if i == 51:
                h = self.at(self.meta["sets"]["sandwich"]["hands"][51][1])
                S = self.S; pr = Prop(self.props["sandwich"], h[0], h[1] + 20 * S, -random.uniform(7, 9) * S, random.uniform(17, 20) * S ** 0.5, 70 * S, -400, spin=-0.25, bounces=0)
                pr.k = S; self.items.append(pr)
        yield from self.play("sandwich", on=toss)
        yield from self.play("hopin", on=lambda i: i == 22 and (setattr(self, "shake", 5), self.puff(self.A("bay"), 2, 80, 30)))
        yield from self.play("go", stop=9)
        # launch: the front shoots off, the back (and Stash's head) lag, then snap after it
        go = self.stage["go"]; self.cur = go[10]
        rear_uv = self.meta["anchors"]["rear"]; trail = Trail(self.A("rear")[0], self.A("rear")[1], 26); self.items.append(trail)
        self.items.append(Ring(self.A("rear")[0], self.A("rear")[1] + 20)); self.shake = 10
        self.puff(self.A("exhaust"), 6, 120, 14, (0.5, 2.0), (-9, -3))
        front = rear = 0.0; vf = 0.0; t = 0
        for i in range(7):                                    # anticipation: the car squats back a touch
            k = math.sin(i / 6 * math.pi / 2); self.stretch = (-14 * k, -26 * k); self.tick(); yield
        stretch_ticks = 8                                    # the front shoots ahead, the back stays: long and thin
        while self.sx + rear < self.W + 40:
            t += 1
            if t <= stretch_ticks:
                front = -26 + (self.sw * 0.9 + 26) * ease_out(t / stretch_ticks); rear = -14 + 10 * (t / stretch_ticks) ** 3
                self.cur = go[10 + min(3, t // 4)]
            else:                                             # ...then the back snaps after it and it's gone
                vf = vf + 30 + (t - stretch_ticks) * 18; front += vf
                rear = rear + (front - rear) * 0.55
                self.cur = go[13]
            self.road_scroll -= (vf or 20) * 0.3; self.stretch = (rear, front)
            trail.x1 = self.sx + rear + rear_uv[0] * self.sw
            self.tick(); yield
        self.cur = None; self.stretch = None; trail.x1 = self.W + 50; trail.fading = True
        yield from self.hold(20); self.road_fade = -0.03
        yield from self.hold(40)
        self.win.orderOut_(None)

class CatRun:
    """The scared black cat: pops up out of the bay on an arc, lands, scrabbles in place (slow, frantic, getting
    nowhere), then grips and suddenly accelerates off the nearest screen edge."""
    def __init__(self, sc, x, y):
        self.sc = sc; self.x, self.y = x, y; self.vx = -4.0 * sc.S; self.vy = 15.0 * sc.S ** 0.5; self.t = 0; self.phase = "pop"
        self.size = sc.sh * 0.42; self.ground = sc.floor_y(); self.fi = 0.0; self.gone = False; self.speed = 0.0
        self.dir = -1 if x < sc.W / 2 + 200 else 1; self.stretch = 0.0
    def frames(self, k): return (self.sc.cat if self.dir > 0 else self.sc.cat_l)[k]
    def step(self, W, H):
        self.t += 1
        if self.phase == "pop":
            self.vy -= 0.9 * self.sc.S; self.x += self.vx; self.y += self.vy
            if self.y <= self.ground and self.vy < 0:
                self.y = self.ground; self.phase = "scrabble"; self.t = 0; self.sc.puff((self.x, self.y), 3, 50, 20, (0.3, 1.0), (-1, 1))
        elif self.phase == "scrabble":
            rate = 0.25 + 0.75 * min(1, self.t / 40)                               # legs spin up: slow start, frantic
            self.fi += rate; self.x += self.dir * 0.15 * math.sin(self.t * 1.3)
            if self.t % 5 == 0: self.sc.puff((self.x - self.dir * self.size * 0.3, self.y + 5), 1, 34, 8, (0.2, 0.8), (-self.dir * 2, -self.dir * 0.5))
            if self.t > 62: self.phase = "run"; self.t = 0
        elif self.phase == "run":
            self.speed = (2 + 0.06 * self.t ** 2.1) * self.sc.S                                  # nothing... then everything
            self.x += self.dir * self.speed; self.fi += 0.5 + self.speed / 40
            self.stretch = min(0.25, self.speed / (160 * self.sc.S))
            if self.x < -self.size or self.x > W + self.size: self.gone = True
    def paint(self, ox, oy):
        s = self.size
        if self.phase == "pop":
            fr = self.frames("pop"); im = fr[min(len(fr) - 1, self.t // 3)]
        elif self.phase == "scrabble":
            fr = self.frames("scrabble"); im = fr[int(self.fi) % len(fr)]
        else:
            fr = self.frames("run"); im = fr[int(self.fi) % len(fr)]
        w = s * (1 + self.stretch); h = s * (1 - self.stretch * 0.4)
        feet = self.sc.catmeta.get("feet", [0.5, 0.1])
        draw(im, self.x + ox, self.y - feet[1] * h + h / 2 + oy, w, h)

def main():
    args = sys.argv[1:]; frames = None; scale = None
    if "--frames" in args: frames = args[args.index("--frames") + 1]
    if "--scale" in args: scale = float(args[args.index("--scale") + 1])
    trace = args[args.index("--trace") + 1] if "--trace" in args else None
    app = NSApplication.sharedApplication(); app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    sc = F1Scene(frames, scale)
    if trace: os.makedirs(trace, exist_ok=True); sc.trace = trace
    run_script(sc.run(), lambda: NSApp.terminate_(None))
    app.run()

if __name__ == "__main__":
    main()
