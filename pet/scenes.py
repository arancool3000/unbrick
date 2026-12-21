#!/usr/bin/env python3
"""Stash desktop scenes (Mac): the app's in-window animations, played on the real desktop with the 3D Stash.

  python3 scenes.py recover <file paths...>            recovered files' real Finder icons fly together from 4x4 blocks
  python3 scenes.py unlock <names...> [--note <name>]   scrambled ".locked" names resolve letter by letter, then the icon
                                                        assembles; --note names are ransom notes: they glitch and get struck out
  python3 scenes.py popups <n>                          n fake scare pop-ups show up; Stash kicks the first, gravity takes the rest
  python3 scenes.py intruder                           a break-in was stopped: storm and a laughing hacker entity up top;
                                                        Stash whistles in, claps twice at the centre, the sun comes out
  options: --frames <folder>

Purely visual: click-through windows that draw and go away. Nothing here touches a setting or a file.
"""
import json, math, os, random, sys
import objc
from AppKit import (NSApplication, NSApp, NSApplicationActivationPolicyAccessory, NSWorkspace, NSColor, NSFont, NSBezierPath,
                    NSBitmapImageRep, NSGraphicsContext, NSDeviceRGBColorSpace, NSAffineTransform, NSFontAttributeName,
                    NSForegroundColorAttributeName, NSStrikethroughStyleAttributeName, NSShadow, NSShadowAttributeName,
                    NSMakeRect, NSRectFill)
from Foundation import NSString
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from petcore import Frames, Walker as Stash, make_canvas, screen, run_script, ease_out

GLYPH = "▓▒░#%&@$?!*+=<>/\\|{}[]~^"
scramble = lambda n: "".join(random.choice(GLYPH) for _ in range(n))
ICON = 64; BLOCK = 4

def text(s, x, y, size=13, color=None, bold=False, mono=False, strike=False, alpha=1.0, shadow=True):
    f = NSFont.monospacedSystemFontOfSize_weight_(size, 0.3 if bold else 0) if mono else \
        (NSFont.boldSystemFontOfSize_(size) if bold else NSFont.systemFontOfSize_(size))
    c = (color or NSColor.whiteColor()).colorWithAlphaComponent_(alpha)
    at = {NSFontAttributeName: f, NSForegroundColorAttributeName: c}
    if strike: at[NSStrikethroughStyleAttributeName] = 1
    if shadow:
        sh = NSShadow.alloc().init(); sh.setShadowBlurRadius_(3); sh.setShadowOffset_((0, -1))
        sh.setShadowColor_(NSColor.blackColor().colorWithAlphaComponent_(0.6 * alpha)); at[NSShadowAttributeName] = sh
    ns = NSString.stringWithString_(s); ns.drawAtPoint_withAttributes_((x, y), at); return ns.sizeWithAttributes_(at).width

def rgb(r, g, b, a=1.0): return NSColor.colorWithSRGBRed_green_blue_alpha_(r / 255, g / 255, b / 255, a)

def file_icon(path):
    ws = NSWorkspace.sharedWorkspace()
    if os.path.exists(path): return ws.iconForFile_(path)
    ext = os.path.splitext(path)[1].lstrip(".")
    return ws.iconForFileType_(ext or "public.data")

def blocks_of(icon):
    """The icon at 64x64, cut into 4x4 blocks: [(x, y, NSColor)] with y from the bottom, transparent blocks left out."""
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, ICON, ICON, 8, 4, True, False, NSDeviceRGBColorSpace, 0, 0)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
    icon.drawInRect_fromRect_operation_fraction_(((0, 0), (ICON, ICON)), ((0, 0), (0, 0)), 2, 1.0)
    NSGraphicsContext.restoreGraphicsState()
    out = []
    for by in range(0, ICON, BLOCK):
        for bx in range(0, ICON, BLOCK):
            c = rep.colorAtX_y_(bx + BLOCK // 2, by + BLOCK // 2)
            if c is not None and c.alphaComponent() > 0.15: out.append((bx, ICON - BLOCK - by, c))
    return out

class Assembly:
    """One file icon flying together from blocks at (x, y) (bottom-left), then shown crisp with its label."""
    def __init__(self, path, x, y, label=None, origin=None):
        self.icon = file_icon(path); self.x, self.y = x, y; self.label = label if label is not None else os.path.basename(path)
        W, H = screen().size.width, screen().size.height; self.t = 0; self.alpha = 1.0
        self.parts = []
        for bx, by, c in blocks_of(self.icon):
            if origin and random.random() < .35: sx, sy = origin[0] + random.uniform(-30, 30), origin[1] + random.uniform(-20, 40)
            else:
                side = random.random()
                sx = random.uniform(0, W) if side < .7 else (-10 if side < .85 else W + 10)
                sy = (H + 10 if random.random() < .5 else -10) if side < .7 else random.uniform(0, H)
            self.parts.append((bx, by, c, sx, sy, random.randint(0, 12), random.uniform(.7, 1.3)))
        self.done = False
    def step(self):
        self.t += 1
        if not self.done and all(self.t - d > 33 * s for *_, d, s in self.parts): self.done = True
        return self.done
    def paint(self):
        if self.done:
            self.icon.drawInRect_fromRect_operation_fraction_(((self.x, self.y), (ICON, ICON)), ((0, 0), (0, 0)), 2, self.alpha)
        else:
            for bx, by, c, sx, sy, d, s in self.parts:
                k = ease_out((self.t - d) / (33 * s)); tx, ty = self.x + bx, self.y + by
                c.colorWithAlphaComponent_(c.alphaComponent() * min(1, .3 + k)).set()
                NSRectFill(NSMakeRect(sx + (tx - sx) * k, sy + (ty - sy) * k, BLOCK, BLOCK))
        if self.done and self.label:
            name = self.label if len(self.label) < 22 else self.label[:19] + "..."
            f = NSFont.systemFontOfSize_(12); w = NSString.stringWithString_(name).sizeWithAttributes_({NSFontAttributeName: f}).width
            text(name, self.x + ICON / 2 - w / 2, self.y - 18, 12, alpha=self.alpha)

class Scene:
    def __init__(self, frames=None):
        self.F = Frames(frames); self.win, self.canvas = make_canvas(1); self.items = []
        self.canvas.painters.append(self.paint)
        f = screen(); self.W, self.H = f.size.width, f.size.height
    def paint(self):
        for it in list(self.items): it.paint()
    def redraw(self): self.canvas.setNeedsDisplay_(True)
    def wait(self, st, ticks, also=None):
        for _ in range(ticks):
            if also: also()
            st.live(); st.show(); self.redraw(); yield
    def tick_items(self):
        for it in self.items:
            if hasattr(it, "step"): it.step()
        self.redraw()
    def fade_out(self, st, ticks=24):
        for i in range(ticks):
            for it in self.items: it.alpha = 1 - (i + 1) / ticks
            st.live(); st.show(); self.redraw(); yield
        self.items = []; self.redraw()

# ---- 1. recover ----
class Recover(Scene):
    def run(self, paths):
        paths = paths[:8]; st = Stash(self.F, 190, (self.W + 20, 20))
        col_x = self.W - 110                                       # where Finder lines up new things on the Desktop
        slots = [(col_x - (i // 6) * 100, self.H - 140 - (i % 6) * 104) for i in range(len(paths))]
        yield from st.walk_to((col_x - 260, max(20, slots[0][1] - 230)))
        yield from st.glance(random.randint(10, 18), back=False)
        for p, (x, y) in zip(paths, slots):
            spot = (x - 200 - random.uniform(0, 30), max(10, y - 150 + random.uniform(-15, 15)))
            if math.hypot(spot[0] - st.pos[0], spot[1] - st.pos[1]) > 40:
                for _ in st.walk_to(spot, random.uniform(3.2, 4.6), idle_stops=False): self.tick_items(); yield
            st.facing = 1; a = Assembly(p, x, y, origin=(st.pos[0] + st.size * .6, st.pos[1] + st.size * .5)); self.items.append(a)
            while not a.step():
                st.live(); st.show(); self.redraw(); yield
            self.redraw()
            for _ in st.react("pleased"): self.redraw(); yield
        yield from self.wait(st, 50)
        yield from st.glance(16, back=True)
        yield from self.wait(st, 30)
        yield from self.fade_out(st)
        yield from st.leave(-1)

# ---- 2. unlock ----
class Label:
    """A name that starts as scrambled garbage + ".locked" and settles into the real name, letter by letter."""
    def __init__(self, name, x, y, note=False):
        self.name, self.x, self.y, self.note = name, x, y, note; self.t = 0; self.alpha = 1.0
        self.shown = scramble(max(8, len(name))) + ".locked"; self.i = 0; self.wait = 0; self.state = "scrambled"
    def step(self):
        self.t += 1
        if self.state == "scrambled":
            if self.t % 2 == 0: self.shown = scramble(max(8, len(self.name))) + ".locked"
            if self.t > 14: self.state = "glitch" if self.note else "settling"
        elif self.state == "settling":
            self.wait -= 1
            if self.wait <= 0:
                self.i += 1; self.wait = random.choice((1, 1, 1, 2, 3))     # not a metronome
                self.shown = self.name[:self.i] + scramble(max(0, len(self.name) - self.i))
                if self.i >= len(self.name): self.state = "done"; self.shown = "✓ " + self.name
        elif self.state == "glitch":
            if self.t % 2 == 0: self.shown = scramble(len(self.name)) if self.t < 40 and random.random() < .7 else self.name
            if self.t >= 42: self.state = "struck"; self.shown = self.name
        return self.state in ("done", "struck")
    def paint(self):
        a = self.alpha; f = NSFont.monospacedSystemFontOfSize_weight_(15, 0.3)
        w = NSString.stringWithString_(self.shown).sizeWithAttributes_({NSFontAttributeName: f}).width
        sub = {"struck": "ransom note: removed (kept in quarantine)", "glitch": "ransom note"}.get(self.state, "")
        bw = max(w, 0 if not sub else 290) + 28
        jit = (random.uniform(-2, 2), random.uniform(-1, 1)) if self.state == "glitch" else (0, 0)
        rgb(20, 22, 28, .86 * a).set()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(self.x + jit[0], self.y - 8 + jit[1] - (16 if sub else 0), bw, 36 + (16 if sub else 0)), 10, 10).fill()
        col = {"done": rgb(90, 220, 130), "struck": rgb(150, 150, 150), "glitch": rgb(255, 90, 90)}.get(self.state, rgb(255, 196, 70))
        text(self.shown, self.x + 14 + jit[0], self.y + jit[1], 15, col, bold=True, mono=True, strike=self.state == "struck", alpha=a, shadow=False)
        if sub: text(sub, self.x + 14, self.y - 18, 11, rgb(200, 200, 200), alpha=a, shadow=False)
        self.width = bw

class Unlock(Scene):
    def run(self, names, notes):
        todo = [(n, False) for n in names] + [(n, True) for n in notes]; random.shuffle(todo) if len(todo) > 1 else None
        todo = todo[:8]
        st = Stash(self.F, 190, (-200, 30)); x0 = self.W * 0.40
        rows = [self.H * 0.72 - i * 86 for i in range(len(todo))]
        yield from st.walk_to((x0 - 250, max(10, rows[0] - 170)))
        for (name, note), y in zip(todo, rows):
            spot = (x0 - 240 + random.uniform(-15, 15), max(10, y - 160))
            if abs(spot[1] - st.pos[1]) > 30:
                for _ in st.walk_to(spot, random.uniform(2.8, 4.0), idle_stops=False): self.tick_items(); yield
            st.facing = 1; st.look = "c"
            lab = Label(os.path.basename(name), x0, y, note); self.items.append(lab)
            while not lab.step():
                st.live(); st.show(); self.redraw(); yield
            self.redraw()
            if note:
                for _ in st.glance(14, back=False): self.redraw(); yield          # side-eyes the note
            else:
                a = Assembly(name, x0 + getattr(lab, "width", 200) + 16, y - 22, label="", origin=(st.pos[0] + 120, st.pos[1] + 90))
                self.items.append(a)
                while not a.step():
                    st.live(); st.show(); self.redraw(); yield
                for _ in st.react("pleased"): self.redraw(); yield
            yield from self.wait(st, random.randint(4, 14))
        yield from self.wait(st, 60)
        yield from self.fade_out(st)
        yield from st.leave(-1)

# ---- 3. popups ----
SCARES = ["5 VIRUSES found on your PC!", "Your PC is INFECTED. Call now!", "TROJAN detected!! Act now!",
          "Click CLEAN NOW to remove 3 threats", "Your protection has EXPIRED!", "WARNING: system damaged (2 errors)",
          "Your files will be DELETED in 5:00", "Memory is 97% INFECTED"]

class Popup:
    def __init__(self, x, y, msg, img=None, w=320, h=150):
        self.x, self.y, self.msg = x, y, msg; self.w, self.h = w, h; self.img = img; self.t = 0 if img is None else 99; self.alpha = 1.0
        self.dy = self.vy = self.vx = self.dx = self.ang = self.spin = 0.0; self.falling = False
        self.pivot = random.choice((0, 1)); self.gone = False; self.dent = 0; self.burst = 0; self.hitp = (0, 0); self.hold = 0
    def knock(self, vx=0.0, vy=0.0, spin=None, hit=None):
        """A hit at screen point `hit`: linear velocity plus a spin from how far off-centre it landed (torque = r x F),
        a dent at the contact point and a small impact burst."""
        self.falling = True; self.vx, self.vy = vx, vy
        if hit is not None:
            cx, cy = self.x + self.dx + self.w / 2, self.y + self.dy + self.h / 2
            rx, ry = hit[0] - cx, hit[1] - cy
            self.spin = clampf((rx * vy - ry * vx) * 0.012, -7, 7) * -1
            self.dent = 7; self.hitp = (hit[0] - (self.x + self.dx), hit[1] - (self.y + self.dy)); self.burst = 9
        else:
            self.spin = spin if spin is not None else random.choice((-1, 1)) * random.uniform(1.5, 3.5)
    def step(self):
        self.t += 1
        if self.dent: self.dent -= 1
        if self.burst: self.burst -= 1
        if self.hold: self.hold -= 1; return          # hit-stop: the world freezes for a beat on impact
        if self.falling:
            W = screen().size.width
            x = self.x + self.dx
            if (x < 0 and self.vx < 0) or (x + self.w > W and self.vx > 0): self.vx = -self.vx * 0.45; self.spin = -self.spin * 0.6
            self.vy -= 1.1; self.dy += self.vy; self.dx += self.vx; self.vx *= .985; self.vy *= .995; self.spin *= .99
            self.ang = max(-80, min(80, self.ang + self.spin))
            if self.y + self.dy + self.h < -260: self.gone = True
    def paint(self):
        if self.gone: return
        pop = min(1, self.t / 6); s = .6 + .4 * ease_out(pop) + (0.04 * math.sin(self.t * 1.3) if self.t < 10 else 0)
        NSGraphicsContext.saveGraphicsState()
        tr = NSAffineTransform.transform()
        px, py = self.x + self.dx + (self.w if self.pivot else 0), self.y + self.dy + self.h
        tr.translateXBy_yBy_(px, py); tr.rotateByDegrees_(self.ang); tr.scaleBy_(s); tr.translateXBy_yBy_(-(self.w if self.pivot else 0), -self.h)
        if self.dent:                         # squashed in at the contact point, springing back
            k = self.dent / 7 * 0.07; hx, hy = self.hitp
            tr.translateXBy_yBy_(hx, hy); tr.scaleXBy_yBy_(1 - k, 1 + k * 0.5); tr.translateXBy_yBy_(-hx, -hy)
        tr.concat()
        if self.img is not None:                       # a pixel copy of a real window the virus opened
            self.img.drawInRect_fromRect_operation_fraction_(NSMakeRect(0, 0, self.w, self.h), NSMakeRect(0, 0, 0, 0), 2, 1.0)
            NSGraphicsContext.restoreGraphicsState(); return
        sh = NSShadow.alloc().init(); sh.setShadowBlurRadius_(14); sh.setShadowOffset_((0, -6)); sh.setShadowColor_(NSColor.blackColor().colorWithAlphaComponent_(.45)); sh.set()
        rgb(250, 250, 245).set(); NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(0, 0, self.w, self.h), 6, 6).fill()
        NSShadow.alloc().init().set()
        flash = (self.t // 8) % 2 == 0
        (rgb(214, 30, 30) if flash else rgb(240, 170, 0)).set()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(0, self.h - 30, self.w, 30), 6, 6).fill()
        NSRectFill(NSMakeRect(0, self.h - 30, self.w, 10))
        text("⚠  SECURITY ALERT !!!", 10, self.h - 23, 13, NSColor.whiteColor(), bold=True, shadow=False)
        text("✕", self.w - 22, self.h - 23, 13, NSColor.whiteColor(), bold=True, shadow=False)
        text(self.msg, 14, self.h - 66, 14, rgb(30, 30, 30), bold=True, shadow=False)
        text("(a fake pop-up the virus showed you)", 14, self.h - 88, 11, rgb(120, 120, 120), shadow=False)
        rgb(30, 160, 60).set(); NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(14, 14, 120, 30), 5, 5).fill()
        text("CLEAN NOW", 34, 21, 13, NSColor.whiteColor(), bold=True, shadow=False)
        rgb(200, 200, 200).set(); NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(146, 14, 90, 30), 5, 5).fill()
        text("Call support", 154, 21, 12, rgb(40, 40, 40), shadow=False)
        if self.burst:                        # impact burst: short rays from the contact point
            hx, hy = self.hitp; k = 1 - self.burst / 9
            NSColor.colorWithSRGBRed_green_blue_alpha_(1, 0.95, 0.6, 1 - k).set()
            for a in range(8):
                ang = a * math.pi / 4 + 0.3; r0, r1 = 8 + 26 * k, 18 + 40 * k
                b = NSBezierPath.bezierPath(); b.setLineWidth_(3 * (1 - k) + 1)
                b.moveToPoint_((hx + r0 * math.cos(ang), hy + r0 * math.sin(ang))); b.lineToPoint_((hx + r1 * math.cos(ang), hy + r1 * math.sin(ang))); b.stroke()
        NSGraphicsContext.restoreGraphicsState()

def clampf(v, a, b): return a if v < a else b if v > b else v

class Popups(Scene):
    def paint(self):
        for it in reversed(self.items): it.paint()          # the first pop-up on top
    def run(self, n, real=None):
        if real:   # real pop-ups: copies already sit exactly where the closed windows were
            from AppKit import NSImage
            pops = [Popup(r["x"], r["y"], "", NSImage.alloc().initWithContentsOfFile_(r["png"]), r["w"], r["h"]) for r in real[:8]]
        else:
            n = max(1, min(8, n)); msgs = random.sample(SCARES, n)
            base_x, base_y = self.W * 0.30, 150
            pops = [Popup(base_x + i * 46 + random.uniform(-14, 14), base_y + i * 52 + random.uniform(-10, 10), m) for i, m in enumerate(msgs)]
        st = Stash(self.F, 190, (-220, 25))
        if real: self.items.extend(pops)                       # already on screen: no pop-in
        else:
            for p in reversed(pops):                           # they show up, the last one first, so the first ends on top
                self.items.append(p); self.items.sort(key=lambda q: pops.index(q))
                for _ in range(random.randint(5, 11)): self.tick_items(); yield
        first = pops[0]; u, v = st.F.foot["kick4.png"]
        hit = (first.x + 6, first.y + 34)
        b = (hit[0] - u * st.size, max(4, hit[1] - v * st.size))
        st.poi = (first.x + first.w / 2, first.y + first.h / 2)
        st.feel("curious")
        for _ in st.walk_to((b[0] - random.uniform(120, 170), b[1] + random.uniform(-30, 30))): self.tick_items(); yield
        for _ in st.double_take(*st.poi): self.tick_items(); yield               # a double take at the mess
        st.feel("suspicious")
        for _ in st.glance(24, back=False): self.tick_items(); yield
        for _ in st.walk_to((b[0] - 30, b[1]), random.uniform(2.6, 3.4), idle_stops=False): self.tick_items(); yield
        for _ in st.take("determined", 16): self.tick_items(); yield              # anticipation: a held, determined look
        for _ in st.walk_to(b, 1.6, idle_stops=False): self.tick_items(); yield
        st.facing = 1
        for _ in st.idle(4): self.tick_items(); yield
        def contact():
            foot = (hit[0], hit[1])
            first.knock(random.uniform(10, 13), random.uniform(6, 9), hit=foot); first.hold = 3
        for _ in st.kick(contact): self.tick_items(); yield
        # a physical chain: a falling pop-up that has moved far enough has hit the one behind it, which gets its own
        # (weaker, slightly random) shove and tips; Stash watches each one go
        knocked = 1; looked = 0
        while not all(p.gone for p in pops):
            for i in range(len(pops) - 1):
                a, nb = pops[i], pops[i + 1]
                if a.falling and not nb.falling and math.hypot(a.dx, a.dy) > random.uniform(34, 48):
                    nb.knock(a.vx * random.uniform(0.45, 0.7) + random.uniform(-1, 1), max(0.0, a.vy) * 0.4 + random.uniform(1, 3),
                             (a.spin * random.uniform(0.4, 0.8)) + random.uniform(-1, 1))
                    knocked += 1
            if knocked > looked:
                looked = knocked; p = pops[knocked - 1]; st.gaze(p.x + p.dx + p.w / 2, p.y + p.dy + p.h / 2, 30)
                if knocked == 2: st.feel("startled", 26)
            self.tick_items(); st.live(); st.show(); yield
        for _ in st.take("smug", 26): self.redraw(); yield
        yield from st.react("pleased")
        yield from st.leave(1)

def main(argv):
    frames = None
    if "--frames" in argv: i = argv.index("--frames"); frames = argv[i + 1]; del argv[i:i + 2]
    if not argv or argv[0] not in ("recover", "unlock", "popups", "intruder"): print(__doc__); return 2
    kind, rest = argv[0], argv[1:]
    app = NSApplication.sharedApplication(); app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    if kind == "recover":
        if not rest: print("recover: give at least one file"); return 2
        g = Recover(frames).run(rest)
    elif kind == "unlock":
        names, notes = [], []
        it = iter(rest)
        for a in it:
            if a == "--note": notes.append(next(it, ""))
            else: names.append(a)
        if not names and not notes: print("unlock: give at least one name"); return 2
        g = Unlock(frames).run(names, [n for n in notes if n])
    elif rest and rest[0] == "--windows":
        g = Popups(frames).run(0, json.load(open(rest[1])))
    elif kind == "intruder":
        from intruder import Intruder
        g = Intruder(frames).run()
    else:
        try: n = int(rest[0]) if rest else 3
        except ValueError: n = 3
        g = Popups(frames).run(n)
    run_script(g, lambda: NSApp.terminate_(None))
    app.run(); return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
