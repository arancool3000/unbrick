"""The "intruder" scene: someone tried to break in and Unbrick stopped it. Stash sends them away.

A dark storm boils in the top tenth of the screen around a glitching hacker entity that laughs ("muhahaha"). Stash
struts in from the left, whistling (notes float up and fade), stops at the exact centre of the screen and claps twice.
Each clap stops the whistle and bursts little lines out round his hands. On the second the storm parts, the entity
glitches, shrinks and blinks out with a static pop, and a warm sun rises. A second later he whistles again and walks
out to the right.

Purely visual: one click-through canvas and Stash's own window. Movement goes through petcore.Walker, so the scene
picks up a better motion system by itself. Art: intruder/ (made by intruder/src/gen_art.py and stash_whistle.py).
"""
import math, os, random
from AppKit import NSImage, NSColor, NSBezierPath, NSGradient, NSMakeRect, NSRectFill, NSRectFillUsingOperation
from petcore import Frames, Walker, ease_out
import scenes as S

ART = os.path.join(os.path.dirname(os.path.abspath(__file__)), "intruder")
OVER = 2                                                  # NSCompositingOperationSourceOver

def img(name):
    p = os.path.join(ART, name + ".png")
    return NSImage.alloc().initWithContentsOfFile_(p) if os.path.isfile(p) else None

def draw(im, x, y, w, h, a=1.0, src=None):
    if im is None or a <= 0.003: return
    im.drawInRect_fromRect_operation_fraction_(NSMakeRect(x, y, w, h), src or ((0, 0), (0, 0)), OVER, max(0.0, min(1.0, a)))

def ease_io(k): k = max(0.0, min(1.0, k)); return k * k * (3 - 2 * k)

class Storm:
    """Clouds layered across the top 10% of the screen, drifting and boiling, with lightning glowing inside them."""
    def __init__(self, W, H):
        self.W, self.H = W, H; self.band = H * 0.10; self.t = 0; self.alpha = 0.0; self.part = 0.0
        small = [img(f"cloud_{k}") for k in range(6)]; big = [img(f"cloudbig_{k}") for k in range(3)]
        self.clouds = []
        for layer, (pool, n, sc, sp) in enumerate(((big, 7, 0.9, 0.12), (small, 10, 0.75, 0.22), (small, 9, 0.6, 0.35))):
            for i in range(n):
                im = random.choice(pool); w = im.size().width * sc * random.uniform(0.85, 1.2) if im else 300
                self.clouds.append(dict(im=im, x=(i + random.uniform(-.3, .3)) / n * (W + w) - w / 2, w=w,
                                        h=w * (im.size().height / im.size().width if im else .33), layer=layer,
                                        y=H - self.band * random.uniform(0.55, 1.15) - layer * self.band * 0.18,
                                        v=sp * random.uniform(.6, 1.4) * random.choice((-1, 1)), ph=random.uniform(0, 6.3),
                                        side=0))
        self.flash = 0.0; self.fx = W / 2; self.next = random.randint(40, 90)

    def step(self):
        self.t += 1
        self.next -= 1
        if self.next <= 0 and self.part < 0.2:
            self.flash = random.uniform(0.6, 1.0); self.fx = random.uniform(0.1, 0.9) * self.W
            self.next = random.randint(70, 200) if random.random() > .3 else random.randint(5, 9)     # sometimes a double flicker
        self.flash *= 0.82 if random.random() > .15 else 1.05

    def paint(self):
        a = self.alpha * (1 - self.part)
        if a <= 0.003: return
        W, H, b = self.W, self.H, self.band
        top = NSColor.colorWithSRGBRed_green_blue_alpha_(0.05, 0.05, 0.10, 0.70 * a)
        NSGradient.alloc().initWithStartingColor_endingColor_(NSColor.clearColor(), top).drawInRect_angle_(NSMakeRect(0, H - b * 1.9, W, b * 1.9), 90)
        if self.flash > 0.02:                                  # lightning: a glow inside the clouds, a little sky flicker
            g = NSGradient.alloc().initWithStartingColor_endingColor_(
                NSColor.colorWithSRGBRed_green_blue_alpha_(0.75, 0.80, 1.0, 0.75 * self.flash * a), NSColor.clearColor())
            g.drawInBezierPath_relativeCenterPosition_(NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(self.fx - 260, H - b * 1.6, 520, b * 1.6)), (0, 0))
            NSColor.colorWithSRGBRed_green_blue_alpha_(0.7, 0.75, 1.0, 0.07 * self.flash * a).set()
            NSRectFillUsingOperation(NSMakeRect(0, H - b * 1.3, W, b * 1.3), OVER)
        for c in sorted(self.clouds, key=lambda c: c["layer"]):
            c["x"] += c["v"]
            if c["x"] > W + 40: c["x"] = -c["w"] - 40
            if c["x"] < -c["w"] - 40: c["x"] = W + 40
            boil = 1 + 0.045 * math.sin(self.t * 0.03 + c["ph"]) + 0.02 * math.sin(self.t * 0.071 + c["ph"] * 2)
            w, h = c["w"] * boil, c["h"] * (2 - boil)
            k = ease_io(self.part); cx = c["x"] + c["w"] / 2
            dx = (cx - W / 2) * 1.4 * k + (1 if cx > W / 2 else -1) * 220 * k     # clouds part from the middle
            dy = 40 * k * (1 + c["layer"] * .4)
            lit = 1.0 if self.flash < 0.05 else 1 - 0.25 * self.flash * max(0, 1 - abs(cx - self.fx) / 400)   # thinner where it flashes
            draw(c["im"], c["x"] + c["w"] / 2 - w / 2 + dx, c["y"] + dy, w, h, (0.95 - c["layer"] * 0.05) * a * lit)

class Entity:
    """The hacker entity: laugh loop, glitch at runtime (slice offsets, RGB-split frames, block corruption, jitter)."""
    def __init__(self, W, H):
        self.f = [img(f"hacker_{i}") for i in range(16)]; self.g = [img(f"hackerg_{i}") for i in range(16)]
        self.h = min(250.0, H * 0.27); self.w = self.h * 380 / 320; self.cx = W / 2; self.top = H - 6
        self.t = 0; self.alpha = 0.0; self.burst = 0; self.dying = -1; self.scale = 1.0; self.gone = False; self.pop = 0

    def step(self):
        self.t += 1
        if self.burst > 0: self.burst -= 1
        elif random.random() < (0.035 if self.dying < 0 else 0.5): self.burst = random.randint(2, 7)
        if self.dying >= 0:
            self.dying += 1; d = self.dying
            if d > 22: self.scale = max(0.0, 1 - ease_io((d - 22) / 14))       # squash to a line, then gone
            if d == 36: self.gone = True; self.pop = 10

    def paint(self):
        if self.pop > 0:                                       # the static pop as it blinks out
            self.pop -= 1; k = self.pop / 10; cy = self.top - self.h * 0.5
            NSColor.colorWithSRGBRed_green_blue_alpha_(1, 1, 1, 0.9 * k).set()
            NSRectFill(NSMakeRect(self.cx - 160 * (1 - k) - 6, cy - 1.5, 320 * (1 - k) + 12, 3))
            for _ in range(int(26 * k)):
                c = random.choice(((1, 1, 1), (.4, 1, .9), (1, .3, .4), (.2, .2, .25)))
                NSColor.colorWithSRGBRed_green_blue_alpha_(*c, random.uniform(.4, .9) * k).set()
                NSRectFill(NSMakeRect(self.cx + random.gauss(0, 70), cy + random.gauss(0, 16), random.uniform(2, 14), random.uniform(1, 4)))
        if self.gone or self.alpha <= 0.003: return
        i = (self.t // 2) % 16; glitchy = self.burst > 0
        im = self.g[i] if glitchy and random.random() < .7 else self.f[i]
        sx = 1.0 if self.dying < 22 else 1 + 0.4 * (1 - self.scale)              # widens as it squashes
        w, h = self.w * self.scale ** 0.3 * sx, self.h * self.scale
        x0 = self.cx - w / 2 + (random.uniform(-6, 6) if glitchy else 0); y0 = self.top - self.h * 0.5 - h / 2
        if not glitchy: draw(im, x0, y0, w, h, self.alpha); return
        iw, ih = 380.0, 320.0; y = 0.0                         # draw in horizontal slices, some shifted
        while y < ih:
            sh = random.uniform(6, 40); off = random.choice((0, 0, 0, random.uniform(-28, 28) * (2 if self.dying >= 0 else 1)))
            draw(im, x0 + off, y0 + y / ih * h, w, sh / ih * h + 0.5, self.alpha, ((0, y), (iw, sh)))
            y += sh
        for _ in range(random.randint(1, 4)):                  # block corruption
            c = random.choice(((1, .15, .25), (.15, 1, .85), (.9, .9, 1), (.02, .02, .05)))
            NSColor.colorWithSRGBRed_green_blue_alpha_(*c, .75 * self.alpha).set()
            NSRectFill(NSMakeRect(x0 + random.uniform(.2, .75) * w, y0 + random.uniform(.15, .8) * h, random.uniform(6, 50), random.uniform(3, 10)))

class Sun:
    """A warm sun drawn live: wide soft bloom, a bright core, slow shimmering light rays. No hard outline."""
    def __init__(self, W, H):
        self.W, self.H = W, H; self.k = 0.0; self.t = 0; self.alpha = 1.0
    def radial(self, cx, cy, r, inner, outer):
        g = NSGradient.alloc().initWithColors_([NSColor.colorWithSRGBRed_green_blue_alpha_(*inner), NSColor.colorWithSRGBRed_green_blue_alpha_(*outer)])
        g.drawInBezierPath_relativeCenterPosition_(NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - r, cy - r, 2 * r, 2 * r)), (0, 0))
    def paint(self):
        if self.k <= 0.003: return
        self.t += 1; k = ease_out(self.k); a = k * self.alpha; W, H = self.W, self.H; band = H * 0.10
        warm = NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 0.88, 0.62, 0.20 * a)     # the sky brightens a little
        NSGradient.alloc().initWithStartingColor_endingColor_(NSColor.clearColor(), warm).drawInRect_angle_(NSMakeRect(0, H - band * 2.4, W, band * 2.4), 90)
        cx = W / 2; cy = H - 70 - 60 * (1 - k)                                              # rises into place
        self.radial(cx, cy, 340, (1.0, 0.85, 0.55, 0.28 * a), (1.0, 0.8, 0.5, 0.0))        # wide bloom
        for i in range(18):                                                                 # soft rays: thin long gradient wedges
            ang = i / 18 * 2 * math.pi + self.t * 0.0025 + 0.3 * math.sin(i * 2.3)
            L = (170 + 70 * math.sin(self.t * 0.03 + i * 1.9)) * k; wdt = 0.035 + 0.02 * math.sin(i * 1.3)
            p = NSBezierPath.bezierPath(); p.moveToPoint_((cx, cy))
            p.lineToPoint_((cx + L * math.cos(ang - wdt), cy + L * math.sin(ang - wdt)))
            p.lineToPoint_((cx + L * math.cos(ang + wdt), cy + L * math.sin(ang + wdt))); p.closePath()
            NSGradient.alloc().initWithStartingColor_endingColor_(NSColor.colorWithSRGBRed_green_blue_alpha_(1, .92, .68, .22 * a),
                NSColor.colorWithSRGBRed_green_blue_alpha_(1, .9, .6, 0)).drawInBezierPath_angle_(p, math.degrees(ang))   # fades along the ray
        self.radial(cx, cy, 120, (1.0, 0.88, 0.55, 0.75 * a), (1.0, 0.75, 0.35, 0.0))      # inner glow
        self.radial(cx, cy, 46, (1.0, 0.99, 0.9, 1.0 * a), (1.0, 0.84, 0.45, 0.95 * a))     # the disc itself

class Notes:
    GLYPHS = "♪♫♪♬"
    def __init__(self): self.n = []
    def emit(self, x, y, facing):
        self.n.append(dict(x=x, y=y, vx=facing * random.uniform(0.15, 0.6), vy=random.uniform(0.7, 1.15), age=0,
                           life=random.randint(70, 110), g=random.choice(self.GLYPHS), size=random.uniform(17, 25),
                           ph=random.uniform(0, 6.3), wob=random.uniform(4, 9),
                           col=random.choice(((1, 1, 1), (1, .95, .75), (.85, .95, 1)))))
    def paint(self):
        for d in self.n:
            d["age"] += 1; d["x"] += d["vx"]; d["y"] += d["vy"] * (1 - d["age"] / d["life"] * .5)
            k = d["age"] / d["life"]; a = min(1, d["age"] / 6) * (1 - k) ** 1.6
            x = d["x"] + d["wob"] * math.sin(d["age"] * 0.09 + d["ph"])
            S.text(d["g"], x, d["y"], d["size"] * (0.8 + 0.3 * min(1, d["age"] / 10)), NSColor.colorWithSRGBRed_green_blue_alpha_(*d["col"], 1), bold=True, alpha=a)
        self.n = [d for d in self.n if d["age"] < d["life"]]

class Bursts:
    """Short lines shooting out round the hands for half a second on each clap."""
    def __init__(self): self.b = []
    def emit(self, x, y):
        self.b.append(dict(x=x, y=y, age=0, rays=[(i / 9 * 2 * math.pi + random.uniform(-.15, .15), random.uniform(.8, 1.25)) for i in range(9)]))
    def paint(self):
        for b in self.b:
            b["age"] += 1; k = b["age"] / 15.0; a = (1 - k) ** 1.3
            NSColor.colorWithSRGBRed_green_blue_alpha_(1, .97, .8, a).set()
            for ang, ln in b["rays"]:
                r0 = (18 + 30 * ease_out(k)) * ln; r1 = r0 + (14 * (1 - k) + 4) * ln
                p = NSBezierPath.bezierPath(); p.setLineWidth_(3.2 * (1 - k) + 1); p.setLineCapStyle_(1)
                p.moveToPoint_((b["x"] + r0 * math.cos(ang), b["y"] + r0 * math.sin(ang)))
                p.lineToPoint_((b["x"] + r1 * math.cos(ang), b["y"] + r1 * math.sin(ang))); p.stroke()
        self.b = [b for b in self.b if b["age"] < 15]

def strut(st, target, speed, on_tick):
    """Walk in a straight line to target (the claps need the exact centre), with a little proud lift on every step.
    Uses the Walker's own strut() when the motion system has one, else drives the classic Walker's walk poses."""
    if hasattr(st, "strut"):
        for _ in st.strut(target, speed): on_tick(); yield
        return
    if not hasattr(st, "pose"):
        for _ in st.walk_to(target, speed, idle_stops=False): on_tick(); yield
        return
    x0, y0 = st.pos; tx, ty = target; d = math.hypot(tx - x0, ty - y0); went = 0.0; n = st.F.n
    st.facing = 1 if tx >= x0 else -1; st.look = "r" if st.facing > 0 else "l"
    while went < d:
        st.live()
        sp = speed * min(1.0, 0.35 + went / 50) * (0.4 + 0.6 * min(1.0, (d - went) / 90)) * (1 + 0.08 * math.sin(st.t * 0.07))
        went = min(d, went + max(0.8, sp)); k = went / d
        st.pos = [x0 + (tx - x0) * k, y0 + (ty - y0) * k]; st.dist += max(0.8, sp)
        ph = st.dist / st.stride * 2 * math.pi
        st.lift = 2.5 * abs(math.sin(ph)) ** 8                    # the extra little lift at the top of each step
        st.pose = ("walk", int(st.dist / (st.stride / n)) % n); st.show(); on_tick(); yield
    st.pos = [tx, ty]; st.lift = 0; st.pose = ("idle", 0); st.look = "c"; st.show()

class Dim:
    """The whole screen dims (a little cold) while the storm is up; a warm wash passes over it as the sun comes out."""
    def __init__(self, scene): self.s = scene
    def paint(self):
        sc = self.s; W, H = sc.W, sc.H; a = sc.storm.alpha * (1 - ease_io(sc.storm.part))
        if a > 0.003:
            NSColor.colorWithSRGBRed_green_blue_alpha_(0.02, 0.03, 0.08, 0.42 * a).set(); NSRectFillUsingOperation(NSMakeRect(0, 0, W, H), OVER)
        k = sc.sun.k * sc.sun.alpha; warm = 0.16 * k * (1 - 0.6 * k) if k < 1 else 0.06 * sc.sun.alpha
        if warm > 0.003:
            NSGradient.alloc().initWithStartingColor_endingColor_(NSColor.colorWithSRGBRed_green_blue_alpha_(1, .78, .45, 0.0),
                NSColor.colorWithSRGBRed_green_blue_alpha_(1, .82, .5, warm)).drawInRect_angle_(NSMakeRect(0, 0, W, H), 90)

class Platform:
    """A thin glowing ledge he walks along, drawn in from the left and away at the end."""
    def __init__(self, W, y): self.W, self.y = W, y; self.k = 0.0; self.alpha = 1.0; self.t = 0
    def paint(self):
        self.t += 1
        if self.k <= 0.003 or self.alpha <= 0.003: return
        w = self.W * ease_out(self.k); a = self.alpha; y = self.y
        NSGradient.alloc().initWithStartingColor_endingColor_(NSColor.colorWithSRGBRed_green_blue_alpha_(0.6, 0.85, 1, 0.0),
            NSColor.colorWithSRGBRed_green_blue_alpha_(0.6, 0.85, 1, 0.22 * a)).drawInRect_angle_(NSMakeRect(0, y - 1, w, 10), 270)   # soft glow under
        NSColor.colorWithSRGBRed_green_blue_alpha_(0.85, 0.95, 1, 0.85 * a).set(); NSRectFillUsingOperation(NSMakeRect(0, y - 1, w, 2), OVER)
        NSColor.colorWithSRGBRed_green_blue_alpha_(0.85, 0.95, 1, 0.35 * a).set()
        for i in range(int(w // 46)):                              # faint ticks under the ledge, like a shelf's edge
            NSRectFillUsingOperation(NSMakeRect(i * 46 + (self.t * 0.3) % 46, y - 7, 18, 1), OVER)

class Intruder(S.Scene):
    SIZE = 200
    MOUTH = (0.60, 0.64)      # where his mouth is in a right-facing frame (fraction of the frame, from bottom-left)
    HANDS = (0.58, 0.50)      # where his hands meet in clap3

    def __init__(self, frames=None):
        super().__init__(frames or os.path.join(ART, "stash"))
        self.storm, self.ent, self.sun = Storm(self.W, self.H), Entity(self.W, self.H), Sun(self.W, self.H)
        self.notes, self.bursts = Notes(), Bursts()
        from AppKit import NSScreen
        vis = NSScreen.screens()[0].visibleFrame()                # stay above the Dock, inside the screen
        self.floor = vis.origin.y + 34
        self.dim, self.plat = Dim(self), Platform(self.W, self.floor)
        self.items = [self.dim, self.sun, self.storm, self.ent, self.plat, self.notes, self.bursts]
        self.clap = [img(f"stash/clap{i}") for i in range(5)]; self.smile = img("stash/smile_c"); self.smile_b = img("stash/smile_c_b")
        self.whistling = True; self.next_note = 10

    def tick(self, st=None):
        self.storm.step(); self.ent.step()
        if st is not None and self.whistling:
            self.next_note -= 1
            if self.next_note <= 0:                           # whistle phrasing: little runs of notes, then a breath
                f = st.facing; mx = st.pos[0] + st.size * (self.MOUTH[0] if f > 0 else 1 - self.MOUTH[0]); my = st.pos[1] + getattr(st, "lift", 0) + st.size * self.MOUTH[1]
                self.notes.emit(mx + f * 6, my, f)
                self.next_note = random.choice((9, 11, 13, 16, 22, 34)) + random.randint(-2, 3)
        self.redraw()

    def pose(self, st, im):
        """Show one of this scene's own frames on Stash (the Walker has no clap); keeps blinking and his window in place."""
        st.live(); st.show()
        if im is not None: st.view.setImage_(im if st.facing > 0 else st.F.mirrored(im))

    def run(self):
        W, H = self.W, self.H; size = self.SIZE
        y = self.floor - size * 0.235                             # his feet (the frame has a little empty space below them) on the ledge
        st = Walker(self.F, size, (-size - 30, y))
        for i in range(45):                                    # the storm rolls in, the entity fades in glitching
            k = (i + 1) / 45; self.storm.alpha = ease_io(k); self.ent.alpha = ease_io(max(0, (k - .3) / .7))
            if i == 20: self.ent.burst = 8
            self.plat.k = ease_io(k)
            self.tick(); st.live(); yield
        for _ in range(25): self.tick(); st.live(); yield
        centre = (W / 2 - size / 2, y)
        yield from strut(st, centre, random.uniform(3.4, 4.0), lambda: self.tick(st))
        st.pos = [centre[0], centre[1]]; st.facing = 1; st.look = "c"
        for _ in st.idle(10): self.tick(st); yield              # settles; a last couple of notes
        hx = lambda: st.pos[0] + size * self.HANDS[0]; hy = lambda: st.pos[1] + size * self.HANDS[1]
        seq = [(0, 3), (1, 6), (2, 2), (3, 0), (3, 3), (4, 3), (2, 2), (3, 0), (3, 3), (4, 4)]
        claps = 0
        for f, n in seq:
            if f == 3 and n == 0:                              # contact
                claps += 1; self.whistling = False; self.bursts.emit(hx(), hy())
                if claps == 2: self.ent.dying = 0; self.ent.burst = 30
                continue
            for _ in range(n): self.tick(); self.pose(st, self.clap[f]); yield
        rest = 0
        for i in range(150):                                    # storm parts, sun rises; he looks pleased
            self.storm.part = min(1, i / 70); self.sun.k = min(1, max(0, (i - 20) / 80))
            if i == 30: self.whistling = True; self.next_note = 1        # a second after the clap: whistling again
            if i < 30: self.tick(); self.pose(st, self.smile_b if 12 <= i < 15 else self.smile); yield
            else: rest += 1; self.tick(st); st.live(); st.show(); yield
            if i == 30: break
        for _ in st.idle(20): self.storm.part = min(1, self.storm.part + 1 / 70); self.sun.k = min(1, self.sun.k + 1 / 80); self.tick(st); yield
        st.look = "u"
        for _ in st.idle(26): self.storm.part = min(1, self.storm.part + 1 / 70); self.sun.k = min(1, self.sun.k + 1 / 80); self.tick(st); yield
        st.look = "c"
        while self.storm.part < 1 or self.sun.k < 1:
            self.storm.part = min(1, self.storm.part + 1 / 70); self.sun.k = min(1, self.sun.k + 1 / 80); self.tick(st); st.live(); st.show(); yield
        yield from strut(st, (W + 40, y), random.uniform(4.0, 4.6), lambda: self.tick(st))
        st.win.orderOut_(None)
        for _ in range(int(self.notes.n and 90 or 20)): self.tick(); yield     # last notes fade
        for i in range(40): self.sun.alpha = self.plat.alpha = 1 - (i + 1) / 40; self.tick(); yield
        self.items = []; self.redraw()
