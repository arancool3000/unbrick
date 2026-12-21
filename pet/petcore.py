"""Shared pieces of the Stash desktop pet (Mac, PyObjC): frames, click-through overlay windows, a full-screen
drawing canvas, and Stash himself with a little "mind" (varied pace, pauses, glances, blinks, hops).

Used by stashpet.py (the Wi-Fi kick) and scenes.py (recover / unlock / popups). Nothing here changes any setting
or file: it only draws windows.
"""
import json, math, os, random
import objc
from AppKit import (NSWindow, NSImageView, NSImage, NSColor, NSView, NSScreen, NSMakeRect, NSBackingStoreBuffered,
                    NSWindowStyleMaskBorderless, NSImageScaleProportionallyUpOrDown, NSGraphicsContext,
                    NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorStationary, NSAffineTransform)
import Quartz

HERE = os.path.dirname(os.path.abspath(__file__))

def default_frames():
    """frames2/ (12-frame walk with looks and blinks) when it is complete, else frames/ (8-frame walk)."""
    f2 = os.path.join(HERE, "frames2")
    if os.path.isfile(os.path.join(f2, "foot.json")) and os.path.isfile(os.path.join(f2, "walk_c_11.png")): return f2
    return os.path.join(HERE, "frames")

def _flip(im):
    if im is None: return None
    s = im.size(); out = NSImage.alloc().initWithSize_(s); out.lockFocus()
    t = NSAffineTransform.transform(); t.translateXBy_yBy_(s.width, 0); t.scaleXBy_yBy_(-1, 1); t.concat()
    im.drawAtPoint_fromRect_operation_fraction_((0, 0), ((0, 0), s), 2, 1.0); out.unlockFocus(); return out

class Frames:
    """walk[look][i] / walk_blink[look][i] / idle[look] / idle_blink[look] / kick[i], each also mirrored (facing left).
    look: c (camera), l, r, u. Older frames/ have only walk0-7 and kick0-7: every look falls back to those."""
    def __init__(self, folder=None):
        self.dir = folder or default_frames()
        load = lambda n: NSImage.alloc().initWithContentsOfFile_(os.path.join(self.dir, n + ".png")) \
            if os.path.isfile(os.path.join(self.dir, n + ".png")) else None
        self.foot = json.load(open(os.path.join(self.dir, "foot.json")))
        self.kick = [load(f"kick{i}") for i in range(8)]
        if load("walk_c_0") is not None:
            self.n = 12
            self.walk = {k: [load(f"walk_{k}_{i}") for i in range(12)] for k in "clru"}
            self.walk_b = {k: [load(f"walk_{k}_{i}_b") for i in range(12)] for k in "clru"}
            self.idle = {k: load(f"idle_{k}") for k in "clru"}; self.idle_b = {k: load(f"idle_{k}_b") for k in "clru"}
            for k in "lru":                                       # any missing look borrows the camera one
                self.walk[k] = [a or b for a, b in zip(self.walk[k], self.walk["c"])]
                self.idle[k] = self.idle[k] or self.idle["c"] or self.walk[k][0]
            self.idle["c"] = self.idle["c"] or self.walk["c"][0]
        else:
            self.n = 8; w = [load(f"walk{i}") for i in range(8)]
            self.walk = {k: w for k in "clru"}; self.walk_b = {k: [None] * 8 for k in "clru"}
            self.idle = {k: w[0] for k in "clru"}; self.idle_b = {k: None for k in "clru"}
        self._m = {}

    def mirrored(self, im):
        if im is None: return None
        k = id(im)
        if k not in self._m: self._m[k] = _flip(im)
        return self._m[k]

def overlay(frame, view, above=2):
    """A borderless, click-through window above everything (menu bar included), on every Space."""
    w = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(frame, NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False)
    w.setOpaque_(False); w.setBackgroundColor_(NSColor.clearColor()); w.setHasShadow_(False); w.setIgnoresMouseEvents_(True)
    w.setLevel_(Quartz.CGWindowLevelForKey(Quartz.kCGMainMenuWindowLevelKey) + above)
    w.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorStationary)
    w.setReleasedWhenClosed_(False)
    w.setContentView_(view); w.orderFrontRegardless(); return w

def screen():
    return NSScreen.screens()[0].frame()

class Canvas(NSView):
    """A transparent full-screen view; each frame it calls every painter(ctx_view) in self.painters."""
    def initWithFrame_(self, f):
        self = objc.super(Canvas, self).initWithFrame_(f)
        if self is None: return None
        self.painters = []; return self
    def isFlipped(self): return False
    def drawRect_(self, r):
        for p in list(self.painters):
            try: p()
            except Exception as ex: print("paint:", ex)

def make_canvas(above=1):
    f = screen(); v = Canvas.alloc().initWithFrame_(((0, 0), (f.size.width, f.size.height)))
    return overlay(f, v, above), v

def ease_out(k): k = max(0.0, min(1.0, k)); return 1 - (1 - k) ** 3

class Stash:
    """The 3D Stash in his own small window. Every behaviour is a generator: one yield = one 1/30 s tick.
    Pace drifts, he sometimes stops to look around, blinks on his own, faces the way he walks, and hops when pleased."""
    def __init__(self, frames=None, size=190, start=(0, 30)):
        self.F = frames or Frames(); self.size = size
        self.view = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, size, size))
        self.view.setImageScaling_(NSImageScaleProportionallyUpOrDown)
        self.pos = [float(start[0]), float(start[1])]; self.lift = 0.0
        self.win = overlay(NSMakeRect(start[0], start[1], size, size), self.view, above=3)
        self.facing = 1; self.look = "c"; self.dist = 0.0; self.stride = size * 0.42
        self.blink_left = 0; self.next_blink = random.randint(50, 120); self.pose = ("idle", 0)
        self.t = 0; self.mood = random.uniform(0, 6.28)
        self.show()

    # ---- drawing ----
    def _img(self):
        kind, i = self.pose; F = self.F; blink = self.blink_left > 0
        if kind == "kick": im = F.kick[i]
        elif kind == "walk": im = (blink and F.walk_b[self.look][i]) or F.walk[self.look][i]
        else: im = (blink and F.idle_b[self.look]) or F.idle[self.look]
        return F.mirrored(im) if self.facing < 0 else im

    def show(self):
        self.view.setImage_(self._img())
        self.win.setFrameOrigin_((self.pos[0], self.pos[1] + self.lift))

    def live(self):
        """Called once per tick by every behaviour: the involuntary bits (blinking)."""
        self.t += 1
        if self.blink_left > 0: self.blink_left -= 1
        else:
            self.next_blink -= 1
            if self.next_blink <= 0:
                self.blink_left = 4; self.next_blink = random.randint(60, 160) if random.random() > .2 else 10   # sometimes a double blink

    def foot_offset(self, frame_name):
        u, v = self.F.foot[frame_name]
        return ((u if self.facing > 0 else 1 - u) * self.size, v * self.size)

    # ---- behaviours ----
    def walk_to(self, target, speed=None, idle_stops=True):
        base = speed or random.uniform(3.8, 5.6)
        target = (float(target[0]), float(target[1])); went = 0.0; stopped = False; curv = random.uniform(-0.004, 0.004); off = random.choice((-1, 1)) * random.uniform(0.2, 0.5); self.mood += random.uniform(1, 5)
        while True:
            self.live()
            dx, dy = target[0] - self.pos[0], target[1] - self.pos[1]; d = math.hypot(dx, dy)
            if abs(dx) > 8: self.facing = 1 if dx > 0 else -1
            # pace breathes: a slow wave, slower at the start and as he arrives
            sp = base * (1 + 0.22 * math.sin(self.t * 0.06 + self.mood)) * min(1.0, 0.4 + went / 60) \
                 * (0.55 + 0.45 * min(1, d / 70))
            sp = max(1.2, sp)
            if d <= sp:
                self.pos = list(target); self.pose = ("idle", 0); self.look = "c"; self.show(); return
            # never a straight line: the heading swings off the direct line by a slowly changing angle, which
            # fades out on arrival so he still ends exactly on the target
            curv += random.gauss(0, 0.0009); curv = max(-0.006, min(0.006, curv * 0.995))   # curvature drifts, never periodic
            off = max(-0.9, min(0.9, off + curv * sp))
            if abs(off) < 0.12: off += 0.01 if off >= 0 else -0.01                          # never settles into a straight line
            bend = off * min(1, d / 180)
            ang = math.atan2(dy, dx) + bend; mx, my = math.cos(ang), math.sin(ang)
            self.pos[0] += mx * sp; self.pos[1] += my * sp; self.dist += sp; went += sp
            self.look = "u" if dy > abs(dx) * 1.5 else ("r" if self.facing > 0 else "l") if self.F.n == 12 else "c"
            self.pose = ("walk", int(self.dist / (self.stride / self.F.n)) % self.F.n); self.show()
            yield
            if idle_stops and not stopped and went > 200 and d > 200 and random.random() < 0.004:   # at most one pause per walk
                stopped = True; yield from self.glance(random.randint(12, 30))

    def idle(self, ticks):
        self.pose = ("idle", 0)
        for _ in range(ticks):
            self.live(); self.show(); yield

    def glance(self, ticks=20, back=None):
        """Stops, looks over his shoulder (or at the camera), then carries on."""
        keep = (self.facing, self.look); self.pose = ("idle", 0)
        if back is None: back = random.random() < .55
        if back: self.facing = -self.facing; self.look = "c"
        else: self.look = random.choice("lrc")
        yield from self.idle(ticks)
        self.facing, self.look = keep

    def look_at(self, x, ticks=14):
        self.facing = 1 if x > self.pos[0] + self.size / 2 else -1; self.look = "c"
        yield from self.idle(ticks)

    def hop(self, height=None, ticks=14):
        h = height or random.uniform(14, 26); self.pose = ("idle", 0); self.look = "c"
        for i in range(ticks + 1):
            self.live(); self.lift = h * math.sin(math.pi * i / ticks); self.show(); yield
        self.lift = 0; self.show()

    def react(self, emotion=None):
        """A small, never-the-same reaction when something good happens."""
        r = random.random()
        if r < .4: yield from self.hop()
        elif r < .7: self.blink_left = 4; yield from self.look_at(self.pos[0] + random.choice((-1, 1)) * 300, random.randint(8, 16))
        else: yield from self.hop(10, 10); yield from self.hop(6, 8)
        yield from self.idle(random.randint(2, 10))

    def kick(self, on_contact=None):
        """Kick frames 0-7, two ticks each; on_contact() is called at the top of the kick (frame 4)."""
        for n in range(16):
            self.live(); self.pose = ("kick", n // 2); self.show()
            if n == 8 and on_contact: on_contact()
            yield
        self.pose = ("idle", 0); self.show()

    def leave(self, side=None):
        f = screen(); side = side or (1 if self.pos[0] > f.size.width / 2 else -1)
        x = f.size.width + 40 if side > 0 else -self.size - 40
        yield from self.walk_to((x, max(10, self.pos[1] - random.uniform(20, 70))), random.uniform(5.2, 6.6), idle_stops=False)
        self.win.orderOut_(None)

def run_script(gen, on_done):
    """Drive a generator at 30 fps on the main run loop; on_done() when it ends."""
    from Foundation import NSObject, NSTimer
    class _Driver(NSObject):
        def tick_(self, t):
            try: next(self.g)
            except StopIteration: t.invalidate(); on_done()
            except Exception as ex:
                import traceback; traceback.print_exc(); t.invalidate(); on_done()
    d = _Driver.alloc().init(); d.g = gen
    d.t = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(1 / 30, d, "tick:", None, True)
    run_script._keep = d          # keep it alive
    return d

# The motion system the scenes talk to: walk_to(point), idle(ticks), glance(), look_at(x), hop(), react(emotion), kick(), leave().
# Swap this name for another class with the same methods to change how Stash moves without touching the scenes.
Walker = Stash
try:                                    # the quadruped motion system (motion.py + frames3/), when its frames are there
    import motion as _motion
    if os.environ.get("STASH_QUAD", "1") == "1" and _motion.available(): Walker = _motion.Walker   # the scenes need its API
except Exception as _ex:
    print("motion.py unavailable, using the old walker:", _ex)
try:                                    # real rendered performances (seqpet.py + frames4/), like the F1 scene: the default
    import seqpet as _seqpet
    if os.environ.get("STASH_WALKER", "seq") == "seq" and _seqpet.available(): Walker = _seqpet.Performer
except Exception as _ex:
    print("seqpet.py unavailable:", _ex)
