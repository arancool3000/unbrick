#!/usr/bin/env python3
"""Stash vs the malware wolf (Mac desktop overlay). Only draws click-through windows; changes no settings.

  python3 fightpet.py [frames-folder]          (default: ./fight next to this file)

Story: the robot wolf chews a file and tears it in two (centre-right of the screen); Stash struts in from the left
with shades and a water blaster; face-off; water fight (blobs of water arc across the gap, splash, some splat on
the screen glass and dribble down); the wolf's belly hatch bursts open and it falls off the bottom of the screen;
Stash does a victory dance and walks off to the right.
The two fighters stand 1/4 of the screen width apart, centred on the screen. Frame sets + anchors: fight/*.json.
"""
import os, sys, json, math, random
import objc
from AppKit import (NSApplication, NSApp, NSWindow, NSImageView, NSImage, NSColor, NSScreen, NSMakeRect, NSView,
                    NSBezierPath, NSAffineTransform, NSGradient, NSBitmapImageRep, NSColorSpace, NSGraphicsContext, NSBackingStoreBuffered, NSWindowStyleMaskBorderless,
                    NSImageScaleProportionallyUpOrDown, NSApplicationActivationPolicyAccessory,
                    NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorStationary)
from Foundation import NSObject, NSTimer
import Quartz
from Quartz import CIImage, CIFilter, CIVector, CIContext

HERE = os.path.dirname(os.path.abspath(__file__))
FR = next((a for a in sys.argv[1:] if not a.startswith("--")), os.path.join(HERE, "fight")) if __name__ == "__main__" else os.path.join(HERE, "fight")
SIZE = 230                                   # on-screen size of a 360 px frame
SETS = {}
NEED = ("r_intro r_growl r_shoot r_hit r_defeat r_fall s_strut s_cock s_aim s_shoot s_dodge s_dance").split()
for f in (sorted(os.listdir(FR)) if os.path.isdir(FR) else []):
    if f.endswith(".json"):
        meta = json.load(open(os.path.join(FR, f))); n = meta["name"]
        meta["img"] = [NSImage.alloc().initWithContentsOfFile_(os.path.join(FR, n, "%s_%02d.png" % (n, i))) for i in range(meta["frames"])]
        SETS[n] = meta

missing = [n for n in NEED if n not in SETS or any(i is None for i in SETS[n]["img"])]
if missing and __name__ == "__main__" and "--splats" not in sys.argv:
    sys.exit("fight frames missing or incomplete in %s: %s" % (FR, ", ".join(missing)))

def overlay(frame, view, lift=2):
    w = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(frame, NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False)
    w.setOpaque_(False); w.setBackgroundColor_(NSColor.clearColor()); w.setHasShadow_(False); w.setIgnoresMouseEvents_(True)
    w.setLevel_(Quartz.CGWindowLevelForKey(Quartz.kCGFloatingWindowLevelKey) + lift)
    w.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorStationary)
    w.setContentView_(view); w.orderFrontRegardless(); return w

class Actor:
    """one character window: plays frame sets, positioned by the set's ground anchor."""
    def __init__(self, gx, gy):
        self.view = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, SIZE, SIZE))
        self.view.setImageScaling_(NSImageScaleProportionallyUpOrDown); self.view.setWantsLayer_(True)
        self.win = overlay(NSMakeRect(-1000, -1000, SIZE, SIZE), self.view)
        self.ghost = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, SIZE, SIZE))   # last frame of the previous set, dissolving
        self.ghost.setImageScaling_(NSImageScaleProportionallyUpOrDown); self.ghost.setWantsLayer_(True); self.ghost.setAlphaValue_(0); self.view.addSubview_(self.ghost)
        self.wetness = 0.0
        self.gx, self.gy = gx, gy; self.set = None; self.i = 0; self.dy = 0.0; self.rot = 0.0; self.fade = 0
    def play(self, name):
        if self.set is not None and self.set["name"] == name and self.set["loop"]: return   # already looping it: no restart
        if self.set is not None and self.view.image() is not None:
            self.ghost.setImage_(self.view.image()); self.fade = 6        # dissolve the old pose into the new one
        self.set, self.i = SETS[name], 0
    def soak(self, amount):
        self.wetness = min(1.0, self.wetness + amount); w = self.wetness
        try:
            self.view.setLayerUsesCoreImageFilters_(True)
            f = CIFilter.filterWithName_("CIColorControls"); f.setDefaults()
            f.setValue_forKey_(-0.07 * w, "inputBrightness"); f.setValue_forKey_(1.0 + 0.25 * w, "inputContrast"); f.setValue_forKey_(1.0 + 0.15 * w, "inputSaturation")
            self.view.setContentFilters_([f])
        except Exception: pass
    def frame_anchor(self, key):
        a = self.set["anchors"][min(self.i, self.set["frames"] - 1)][key]; o = self.win.frame().origin
        return (o.x + a[0] * SIZE, o.y + a[1] * SIZE)
    def step(self, adv=1):
        """advance one tick; returns True when a non-looping set finished."""
        s = self.set; n = s["frames"]; done = False
        if self.i >= n: self.i = 0 if s["loop"] else n - 1; done = not s["loop"]
        im = s["img"][self.i]
        if im is not None: self.view.setImage_(im)
        if self.fade: self.fade -= 1; self.ghost.setAlphaValue_(self.fade / 6.0)
        if not self.fade: self.ghost.setAlphaValue_(0)
        g = s["anchors"][self.i]["ground"]
        self.win.setFrameOrigin_((self.gx - g[0] * SIZE, self.gy - g[1] * SIZE + self.dy))
        if self.rot:
            c = SIZE / 2; t = Quartz.CGAffineTransformMakeTranslation(c, c)
            t = Quartz.CGAffineTransformRotate(t, self.rot); t = Quartz.CGAffineTransformTranslate(t, -c, -c)
            self.view.layer().setAffineTransform_(t)
        self.f = getattr(self, "f", 0.0) + adv * s.get("fps", 30) / 30.0   # sets may be authored at 24 fps
        if self.f >= 1: self.i += int(self.f); self.f -= int(self.f)
        return done or (not s["loop"] and self.i >= n)

# ------------------------------------------------------------------------------------------------ water & oil FX
def oval(cx, cy, rx, ry, ang=0.0):
    p = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(-rx, -ry, 2 * rx, 2 * ry))
    t = NSAffineTransform.transform(); t.translateXBy_yBy_(cx, cy); t.rotateByRadians_(ang); p.transformUsingAffineTransform_(t)
    return p

def rgba(r, g, b, a): return NSColor.colorWithCalibratedRed_green_blue_alpha_(r, g, b, a)

class FX(NSView):
    def initWithFrame_(self, fr):
        self = objc.super(FX, self).initWithFrame_(fr)
        self.blobs, self.drops, self.splats, self.wet = [], [], [], []
        self.splat_spot = None; self.splat_floor = -1e9
        self.line = dict(x0=0, x1=0, y=-100, a=0.0, target=0.0); return self

    def isFlipped(self): return False

    @objc.python_method
    def shoot(self, a, b, oil=False, frames=17, on_hit=None, splat=False):
        g = 0.55; dx, dy = b[0] - a[0], b[1] - a[1]
        self.blobs.append(dict(x=a[0], y=a[1], vx=dx / frames, vy=dy / frames + 0.5 * g * frames, g=g, t=0, T=frames, oil=oil,
                               orb=[(random.uniform(0, 6.3), random.uniform(10, 18), random.uniform(1.6, 3.2), random.uniform(0.2, 0.45)) for _ in range(6)],
                               cb=on_hit, splat=splat, wob=random.uniform(0, 6)))

    @objc.python_method
    def burst(self, x, y, n, oil=False, power=1.0, dirx=0.0):
        for _ in range(n):
            a = random.uniform(0, 2 * math.pi); s = random.uniform(2, 9) * power
            self.drops.append([x, y, math.cos(a) * s + dirx, math.sin(a) * s + 2.5, random.uniform(1.4, 4.2), 1.0, oil])

    @objc.python_method
    def soak(self, x0, x1, ytop, yfeet):
        """the wolf gets wet: a few small drips slide down his plates and fall off; now and then a fizz of sparks."""
        for _ in range(random.randint(4, 6)):
            self.wet.append([random.uniform(x0, x1), random.uniform(yfeet + (ytop - yfeet) * 0.35, ytop), -random.uniform(0.2, 0.8),
                             random.uniform(1.6, 2.8), 1.0, yfeet])
        if random.random() < 0.6:
            cx, cy = (x0 + x1) / 2, (ytop + yfeet) / 2
            for _ in range(random.randint(4, 8)):
                a = random.uniform(0, 2 * math.pi); sp = random.uniform(2, 6)
                self.drops.append([cx + random.uniform(-10, 10), cy + random.uniform(-10, 20), math.cos(a) * sp, math.sin(a) * sp + 2, random.uniform(0.8, 1.6), 0.8, "spark"])

    @objc.python_method
    def splat_at(self, x, y, r=None):
        self.splats.append(Splat(self, x, y, r or random.uniform(46, 66)))

    @objc.python_method
    def tick(self):
        L = self.line; L["a"] += (L["target"] - L["a"]) * 0.06
        for b in list(self.blobs):
            b["t"] += 1; b["x"] += b["vx"]; b["y"] += b["vy"]; b["vy"] -= b["g"]
            if random.random() < 0.6:   # trailing spray
                self.drops.append([b["x"] - b["vx"] * 0.6, b["y"] - b["vy"] * 0.6, b["vx"] * 0.3 + random.uniform(-1.5, 1.5),
                                   b["vy"] * 0.3 + random.uniform(-1, 1.5), random.uniform(1.2, 2.6), 0.9, b["oil"]])
            if b["t"] >= b["T"]:
                self.blobs.remove(b); self.burst(b["x"], b["y"], 10 if not b["oil"] else 8, b["oil"], 0.7, -b["vx"] * 0.5)
                if b["splat"] and self.splat_spot:      # a stray drop hits the screen glass, well clear of both fighters
                    x, y = self.splat_spot(); self.splat_at(x, y, random.uniform(30, 42)); self.splats[-1].floor = self.splat_floor
                if b["cb"]: b["cb"]()
        for w in list(self.wet):        # water running down the wolf's plates, then dripping off his feet
            w[1] += w[2]; w[2] = max(-6.0, w[2] - 0.04 - (0.35 if w[1] < w[5] else 0)); w[0] += math.sin(w[1] * 0.08) * 0.15; w[4] -= 0.008
            if w[4] <= 0 or w[1] < w[5] - 60: self.wet.remove(w)
        for d in list(self.drops):
            d[0] += d[2]; d[1] += d[3]; d[3] -= 0.5; d[5] -= 0.035
            if d[5] <= 0: self.drops.remove(d)
        for sp in list(self.splats):
            if not sp.tick(): self.splats.remove(sp)
        # running drips merge when they touch
        heads = [(sp, r) for sp in self.splats for r in sp.rivs]
        for i, (s1, r1) in enumerate(heads):
            for s2, r2 in heads[i + 1:]:
                if r1.get("dead") or r2.get("dead"): continue
                if abs(r1["x"] - r2["x"]) < (r1["w"] + r2["w"]) * 0.6 and abs(r1["y"] - r2["y"]) < (r1["w"] + r2["w"]):
                    r2["dead"] = True; r1["w"] = min(13, math.hypot(r1["w"], r2["w"])); r1["v"] += 1.5
        self.setNeedsDisplay_(True)

    def drawRect_(self, rect):
        # the ground line the fighters stand on: thin glassy bar with a soft shadow, ends fade out
        L = self.line
        if L["a"] > 0.01 and L["x1"] > L["x0"]:
            n = 80; w = (L["x1"] - L["x0"]) / n
            for i in range(n):
                u = (i + 0.5) / n; e = min(1.0, u / 0.12, (1 - u) / 0.06) * L["a"]
                x = L["x0"] + i * w
                rgba(0.1, 0.12, 0.2, 0.18 * e).setFill(); NSBezierPath.fillRect_(NSMakeRect(x, L["y"] - 5, w + 0.5, 4))
                rgba(0.55, 0.85, 1.0, 0.75 * e).setFill(); NSBezierPath.fillRect_(NSMakeRect(x, L["y"] - 1.5, w + 0.5, 3))
                rgba(1, 1, 1, 0.8 * e).setFill(); NSBezierPath.fillRect_(NSMakeRect(x, L["y"] + 0.5, w + 0.5, 1))
        for sp in self.splats: sp.draw()
        for x, y, vy, r, life, floor in self.wet:
            a = min(1.0, life * 2); rgba(0.55, 0.8, 1.0, 0.55 * a).setFill(); oval(x, y, r * 0.8, r * (1 + min(0.8, -vy * 0.2))).fill()
            rgba(1, 1, 1, 0.8 * a).setFill(); oval(x - r * 0.25, y + r * 0.3, r * 0.25, r * 0.25).fill()
        # spray droplets
        for x, y, vx, vy, r, life, oil in self.drops:
            if oil == "spark": rgba(1.0, 0.85, 0.3, 0.95 * life).setFill()
            elif oil: rgba(0.12, 0.16, 0.08, 0.8 * life).setFill()
            else: rgba(0.55, 0.78, 1.0, 0.75 * life).setFill()
            ang = math.atan2(vy, vx); sp = min(2.2, 1 + math.hypot(vx, vy) / 10)
            oval(x, y, r * sp, r, ang).fill()
            if oil is False: rgba(1, 1, 1, 0.8 * life).setFill(); oval(x - r * 0.3, y + r * 0.3, r * 0.3, r * 0.3).fill()
        # flying blobs: stretched along travel, wobbling, ~5 % bigger by the end (comes closer), orbiting droplets
        for b in self.blobs:
            k = b["t"] / b["T"]; sc = 1 + 0.05 * k; ang = math.atan2(b["vy"], b["vx"]); wob = math.sin(b["t"] * 0.9 + b["wob"])
            rx, ry = 17 * sc * (1 + 0.12 * wob), 9 * sc * (1 - 0.12 * wob)
            if b["oil"]: body, rim = rgba(0.1, 0.14, 0.06, 0.9), rgba(0.5, 0.6, 0.3, 0.7)
            else: body, rim = rgba(0.45, 0.72, 1.0, 0.62), rgba(1, 1, 1, 0.8)
            body.setFill(); p = oval(b["x"], b["y"], rx, ry, ang); p.fill()
            rgba(1, 1, 1, 0.35 if not b["oil"] else 0.15).setFill(); oval(b["x"] - math.cos(ang) * rx * 0.9, b["y"] - math.sin(ang) * rx * 0.9, rx * 0.55, ry * 0.6, ang).fill()
            rim.setStroke(); p.setLineWidth_(1.5); p.stroke()
            rgba(1, 1, 1, 0.9).setFill(); oval(b["x"] + math.cos(ang + 1.9) * ry * 0.5, b["y"] + math.sin(ang + 1.9) * ry * 0.5, rx * 0.28, ry * 0.2, ang).fill()
            for a0, d, r, spd in b["orb"]:
                a = a0 + b["t"] * spd; x = b["x"] + math.cos(a) * d * sc * 1.2; y = b["y"] + math.sin(a) * d * sc * 0.8
                body.setFill(); oval(x, y, r * sc, r * sc).fill()
                if not b["oil"]: rgba(1, 1, 1, 0.8).setFill(); oval(x - r * 0.3, y + r * 0.3, r * 0.3 * sc, r * 0.3 * sc).fill()


# ------------------------------------------------------------------------------------------------ water on the glass
CLEAN = [None, 1.0]
def snap_clean():
    try:
        img = Quartz.CGWindowListCreateImage(Quartz.CGDisplayBounds(Quartz.CGMainDisplayID()), Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID, Quartz.kCGWindowImageDefault)
        if img: CLEAN[0] = img; CLEAN[1] = Quartz.CGImageGetWidth(img) / NSScreen.screens()[0].frame().size.width
    except Exception: pass

class Splat:
    """A splash that hit the screen glass. Each drop is a clear lens: the screen behind it (captured once, our own
    windows excluded) is bulged through Core Image - magnified in the middle, squeezed at the rim, with red/green/blue
    bent by different amounts for rainbow fringing - plus a crisp glint and a faint one-sided edge; no outline. Drips cling, then run in short jerks, leave a barely visible wet streak that dries, sweep up the
    small droplets in their way and merge when they touch. Light comes from the top-left."""
    def __init__(self, fx, x, y, R, bg=None, box=None):
        self.fx, self.x, self.y, self.R, self.t = fx, x, y, R, 0
        self.life = random.randint(280, 340)
        k = 36; ph = [random.uniform(0, 6.3) for _ in range(3)]          # smooth, round-ish organic outline
        self.shape = [(2 * math.pi * i / k, R * (0.9 + 0.07 * math.sin(2 * 2 * math.pi * i / k + ph[0]) + 0.05 * math.sin(3 * 2 * math.pi * i / k + ph[1])
                                               + 0.025 * math.sin(5 * 2 * math.pi * i / k + ph[2]))) for i in range(k)]
        self.sats = []                                    # a few satellite droplets thrown off the splash
        for _ in range(random.randint(5, 9)):
            a = random.uniform(0, 2 * math.pi); d = R * random.uniform(1.15, 1.9)
            self.sats.append(dict(x=x + math.cos(a) * d, y=y + math.sin(a) * d * 0.85, r=random.uniform(2.5, 8.0) * (2.2 - d / R) / 1.1))
        self.rivs = []
        for _ in range(random.randint(2, 3)):
            sx = x + random.uniform(-0.6, 0.6) * R
            self.rivs.append(dict(x=sx, y=y - R * random.uniform(0.55, 0.8), w=random.uniform(5.5, 8.5), v=0.0,
                                  stick=random.randint(10, 45), trail=[], wig=random.uniform(0, 6)))
        for r in self.rivs: r["trail"].append([r["x"], r["y"]])
        # a picture of the screen behind us (our own windows excluded); needs Screen Recording, else drops are just tinted
        self.bg, self.box = bg, box or (x - R * 2.4, max(0, y - 900), R * 4.8, y + R * 2.4 - max(0, y - 900))
        if bg is None:
            try:
                H = NSScreen.screens()[0].frame().size.height; bx, by, bw, bh = self.box
                # crop from the clean picture taken before any fighter appeared, so a fighter never gets "frozen" into a drop
                cg = Quartz.CGImageCreateWithImageInRect(CLEAN[0], Quartz.CGRectMake(bx * CLEAN[1], (H - by - bh) * CLEAN[1], bw * CLEAN[1], bh * CLEAN[1])) if CLEAN[0] else None
                if cg and Quartz.CGImageGetWidth(cg) > 2: self.bg = NSImage.alloc().initWithCGImage_size_(cg, (bw, bh))
            except Exception: self.bg = None
        self.cache = {}; self.ci = None; self.k = 1.0
        if self.bg is not None:
            cg = self.bg.CGImageForProposedRect_context_hints_(None, None, None)
            cg = cg[0] if isinstance(cg, tuple) else cg
            self.ci = CIImage.imageWithCGImage_(cg); self.k = Quartz.CGImageGetWidth(cg) / self.box[2]

    def alpha(self): return max(0.0, min(1.0, self.t / 2) * (1 - max(0, self.t - self.life * 0.65) / (self.life * 0.35)))

    def tick(self):
        self.t += 1
        for r in self.rivs:
            if r.get("dead"): continue
            if r["stick"] > 0: r["stick"] -= 1; r["v"] *= 0.6
            else:
                r["v"] += random.uniform(1.2, 3.0) * (r["w"] / 7)          # jerk forward ...
                r["stick"] = random.randint(5, 25) if r["w"] < 9 else random.randint(1, 6)   # ... then cling again
            if r["y"] <= getattr(self, "floor", -1e9): r["v"] = 0; r["stick"] = 999
            r["y"] -= r["v"]; r["v"] *= 0.82; r["x"] += math.sin(r["y"] * 0.05 + r["wig"]) * 0.2
            r["w"] = max(2.5, r["w"] - 0.005 * r["v"])
            if abs(r["y"] - r["trail"][-1][1]) > 4: r["trail"].append([r["x"], r["y"]])
            for d in self.sats:
                if not d.get("gone") and abs(d["x"] - r["x"]) < r["w"] + d["r"] and abs(d["y"] - r["y"]) < r["w"] + d["r"]:
                    d["gone"] = True; r["w"] = min(12, math.hypot(r["w"], d["r"] * 0.8)); r["stick"] = 0
        return self.t < self.life

    CTX = None
    def lensimg(self, cx, cy, rx, ry):
        """the screen behind a drop seen through it: spherical bulge (magnified in the middle, squeezed at the rim),
        done with slightly different strengths for red, green and blue = rainbow fringing toward the rim."""
        if self.ci is None: return None
        key = (round(cx), round(cy), round(rx), round(ry))
        if key in self.cache: return self.cache[key]
        if Splat.CTX is None: Splat.CTX = CIContext.contextWithOptions_(None)
        bx, by = self.box[0], self.box[1]; k = self.k
        c = CIVector.vectorWithX_Y_((cx - bx) * k, (cy - by) * k); rad = max(rx, ry) * k * 1.04
        out = None
        for (mr, mg, mb), sc in (((1, 0, 0), 0.62), ((0, 1, 0), 0.58), ((0, 0, 1), 0.54)):
            f = CIFilter.filterWithName_("CIBumpDistortion"); f.setValue_forKey_(self.ci, "inputImage")
            f.setValue_forKey_(c, "inputCenter"); f.setValue_forKey_(rad, "inputRadius"); f.setValue_forKey_(sc, "inputScale")
            m = CIFilter.filterWithName_("CIColorMatrix"); m.setValue_forKey_(f.valueForKey_("outputImage"), "inputImage")
            m.setValue_forKey_(CIVector.vectorWithX_Y_Z_W_(mr, 0, 0, 0), "inputRVector")
            m.setValue_forKey_(CIVector.vectorWithX_Y_Z_W_(0, mg, 0, 0), "inputGVector")
            m.setValue_forKey_(CIVector.vectorWithX_Y_Z_W_(0, 0, mb, 0), "inputBVector")
            m.setValue_forKey_(CIVector.vectorWithX_Y_Z_W_(0, 0, 0, 1), "inputAVector")
            img = m.valueForKey_("outputImage")
            if out is None: out = img
            else:
                add = CIFilter.filterWithName_("CIMaximumCompositing"); add.setValue_forKey_(img, "inputImage")
                add.setValue_forKey_(out, "inputBackgroundImage"); out = add.valueForKey_("outputImage")
        rect = Quartz.CGRectMake((cx - rx - bx) * k, (cy - ry - by) * k, 2 * rx * k, 2 * ry * k)
        cg = Splat.CTX.createCGImage_fromRect_(out, rect)
        im = NSImage.alloc().initWithCGImage_size_(cg, (2 * rx, 2 * ry)) if cg else None
        if len(self.cache) > 400: self.cache.clear()
        self.cache[key] = im; return im

    def lens(self, path, cx, cy, rx, ry, a):
        im = self.lensimg(cx, cy, rx, ry)
        if im is None:   # no picture of the screen: a faint clear tint so the drop still reads
            rgba(0.8, 0.9, 1.0, 0.12 * a).setFill(); path.fill(); return
        NSGraphicsContext.saveGraphicsState(); path.addClip()
        im.drawInRect_fromRect_operation_fraction_(NSMakeRect(cx - rx, cy - ry, 2 * rx, 2 * ry), NSMakeRect(0, 0, 0, 0), 2, a)
        NSGraphicsContext.restoreGraphicsState()

    def shade(self, path, cx, cy, rx, ry, a):
        # only a faint one-sided edge (away from the light, top-left) and a crisp glint; no outline, no fill
        g = NSGradient.alloc().initWithColors_atLocations_colorSpace_(
            [rgba(0, 0, 0, 0), rgba(0, 0, 0, 0), rgba(0.0, 0.03, 0.08, 0.28 * a), rgba(0.0, 0.03, 0.08, 0.45 * a)], [0.0, 0.72, 0.9, 1.0],
            NSColorSpace.genericRGBColorSpace())
        r = max(rx, ry); c = (cx - rx * 0.14, cy + ry * 0.14)
        NSGraphicsContext.saveGraphicsState(); path.addClip()
        g.drawFromCenter_radius_toCenter_radius_options_(c, 0, c, r * 1.12, 0)
        NSGraphicsContext.restoreGraphicsState()
        rgba(1, 1, 1, 0.95 * a).setFill(); oval(cx - rx * 0.4, cy + ry * 0.45, max(0.9, rx * 0.13), max(0.7, ry * 0.08), 0.6).fill()
        rgba(1, 1, 1, 0.45 * a).setFill(); oval(cx + rx * 0.1, cy + ry * 0.62, max(0.4, rx * 0.05), max(0.4, rx * 0.04)).fill()

    def drop(self, x, y, rx, ry, a):
        p = oval(x, y, rx, ry); self.lens(p, x, y, rx, ry, a); self.shade(p, x, y, rx, ry, a)

    def draw(self):
        a = self.alpha(); ev = 1 - 0.3 * max(0, self.t - self.life * 0.45) / (self.life * 0.55)   # evaporating
        if a <= 0: return
        for r in self.rivs:          # wet streaks: barely visible, slightly clearer stripe that dries
            tr = r["trail"] + [[r["x"], r["y"]]]
            if len(tr) < 2: continue
            p = NSBezierPath.bezierPath(); p.moveToPoint_(tuple(tr[0]))
            for q in tr[1:]: p.lineToPoint_(tuple(q))
            p.setLineCapStyle_(1); p.setLineJoinStyle_(1)
            p.setLineWidth_(r["w"] * 0.9); rgba(1, 1, 1, 0.05 * a * ev).setStroke(); p.stroke()
            p.setLineWidth_(r["w"] * 0.35); rgba(0, 0.03, 0.08, 0.035 * a * ev).setStroke(); p.stroke()
        P = [(self.x + math.cos(t) * d * ev, self.y + math.sin(t) * d * ev * 0.92) for t, d in self.shape]; k = len(P)
        p = NSBezierPath.bezierPath(); p.moveToPoint_(((P[0][0] + P[-1][0]) / 2, (P[0][1] + P[-1][1]) / 2))
        for i in range(k):
            q, n = P[i], P[(i + 1) % k]; p.curveToPoint_controlPoint1_controlPoint2_(((q[0] + n[0]) / 2, (q[1] + n[1]) / 2), q, q)
        p.closePath(); R = self.R * ev
        self.lens(p, self.x, self.y, R * 1.02, R * 0.95, a); self.shade(p, self.x, self.y, R, R * 0.92, a)
        for d in self.sats:
            if not d.get("gone"): self.drop(d["x"], d["y"], d["r"] * ev, d["r"] * ev * 0.96, a)
        for r in self.rivs:
            if not r.get("dead"): self.drop(r["x"], r["y"], r["w"] * 0.8, r["w"] * (1 + min(0.45, r["v"] * 0.08)), a)

# ------------------------------------------------------------------------------------------------ the show
class Fight(NSObject):
    @objc.python_method
    def start(self):
        snap_clean()
        scr = NSScreen.mainScreen().frame(); vis = NSScreen.mainScreen().visibleFrame()
        self.W = scr.size.width; cx = scr.origin.x + self.W / 2; gy = vis.origin.y + vis.size.height * 0.36
        self.sx, self.rx, self.gy = cx - self.W / 8, cx + self.W / 8, gy          # 1/4 screen width apart, centred
        self.fx = FX.alloc().initWithFrame_(NSMakeRect(0, 0, scr.size.width, scr.size.height))
        self.fxwin = overlay(scr, self.fx, lift=4)
        self.fx.splat_spot = lambda: (self.W / 2 + random.uniform(-self.W / 14, self.W / 14), gy + SIZE * 1.05 + random.uniform(10, 70))
        self.fx.splat_floor = gy + SIZE * 0.95
        self.fx.line.update(x0=scr.origin.x, x1=self.rx + SIZE * 0.42, y=gy - 3, target=1.0)   # fades in under the wolf
        self.robot = Actor(self.rx, gy); self.robot.play("r_intro")
        self.stash = Actor(scr.origin.x - SIZE * 0.6, gy); self.stash.win.orderOut_(None)
        self.script = self.splattest() if "--splats" in sys.argv else self.story(); self.wait = 0; self.n = 0
        self.t = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(1 / 30, self, "tick:", None, True)

    @objc.python_method
    def story(self):
        R, S, fx = self.robot, self.stash, self.fx
        # 1. the wolf chews a file and tears it up
        while not R.step() and R.i < 54: yield
        R.play("r_growl")
        # 2. Stash struts in
        S.win.orderFrontRegardless(); S.play("s_strut")
        while S.gx < self.sx:
            S.gx = min(self.sx, S.gx + 6.5); S.step(); self.loop(R); yield
        # 3. face-off
        S.play("s_cock"); R.play("r_growl")
        for _ in range(16): S.step(); R.step(); yield
        # 4. water fight
        hits = {"n": 0}
        def body():
            o = R.win.frame().origin; g = R.set["anchors"][min(R.i, R.set["frames"] - 1)]["ground"]
            return o.x + SIZE * 0.36, o.x + SIZE * 0.6, o.y + SIZE * 0.72, o.y + g[1] * SIZE
        def wet(): R.soak(0.3); fx.soak(*body())
        def hit(): hits["n"] += 1; R.play("r_hit"); wet()
        def front(): c = R.frame_anchor("chest"); return (c[0] - SIZE * 0.07, c[1])
        def stash_volley(shots, splat_every=0, final=False):
            S.play("s_shoot")
            for k in range(shots):
                for j in range(8):
                    if j == 1:
                        last = final and k == shots - 1
                        fx.shoot(S.frame_anchor("nozzle"), front(), frames=17 - k % 3,
                                 on_hit=(lambda: (R.play("r_defeat"), wet())) if last else hit, splat=bool(splat_every and k % splat_every == 0) or last)
                    S.step(); self.loop(R); yield
            S.play("s_aim")
        def robot_volley(shots):
            R.play("r_shoot")
            for k in range(shots):
                for j in range(8):
                    if j == 1:
                        fx.shoot(R.frame_anchor("nozzle"), S.frame_anchor("chest"), oil=True, frames=19)
                        if k == 0: S.play("s_dodge")
                    R.step(); self.loop(S); yield
            R.play("r_growl")
        yield from stash_volley(2, splat_every=2)
        for _ in range(12): S.step(); self.loop(R); yield
        yield from robot_volley(1)
        for _ in range(10): S.step(); self.loop(R); yield
        yield from stash_volley(4, splat_every=3, final=True)
        # 5. the wolf breaks down and drops off the screen
        while R.set["name"] != "r_defeat": S.step(); R.step(); yield
        while not R.step(): S.step(); yield
        # it staggers backwards off the end of the ground line, then drops off the screen spinning
        R.play("r_fall"); vy = 0.0; edge = self.fx.line["x1"] + SIZE * 0.12
        while R.gx < edge:
            R.gx += 4.5; R.rot -= 0.01; R.step(); S.step(); yield
        while R.win.frame().origin.y > -SIZE * 1.3:
            vy -= 0.9; R.dy += vy; R.gx += 2.0; R.rot -= 0.035 + 0.0015 * -vy; R.step(); S.step(); yield
        R.win.orderOut_(None)
        # 6. victory dance, then off he goes
        for _ in range(6): S.step(); yield
        S.play("s_dance")
        for _ in range(int(SETS["s_dance"]["frames"] * 30 / SETS["s_dance"].get("fps", 30))): S.step(); yield
        S.play("s_strut"); L = self.fx.line
        while S.win.frame().origin.x < self.W + 20:
            S.gx += 7.0; L["x1"] = max(L["x1"], min(self.W, S.gx + SIZE * 0.6)); S.step(); yield   # the line grows ahead of him
        S.win.orderOut_(None); fx.line["target"] = 0.0
        while fx.splats or fx.drops or fx.line["a"] > 0.02: yield

    @objc.python_method
    def splattest(self):
        """--splats: just the water-on-glass effect, three hits around the screen centre."""
        self.robot.win.orderOut_(None); self.fx.line["target"] = 0
        for k in range(3):
            self.fx.splat_at(self.W / 2 + (k - 1) * 220, self.gy + 160 + 40 * (k % 2))
            for _ in range(25): yield
        while self.fx.splats: yield

    @objc.python_method
    def loop(self, a):
        """keep an actor alive between its own actions (finished one-shot sets fall back to their idle)."""
        if a.step():
            a.play({"r_hit": "r_growl", "r_growl": "r_growl", "s_dodge": "s_aim", "s_cock": "s_aim"}.get(a.set["name"], a.set["name"]))

    def tick_(self, _):
        self.fx.tick()
        try: next(self.script)
        except StopIteration: self.t.invalidate(); NSApp.terminate_(None)

if __name__ == "__main__":
    app = NSApplication.sharedApplication(); app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    f = Fight.alloc().init(); f.start(); app.run()
