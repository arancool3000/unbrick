#!/usr/bin/env python3
"""Stash pet (Mac): 3D Stash walks up the screen to the menu bar and kicks the Wi-Fi icon away.

  python3 stashpet.py [frames-folder] [--demo]
1. any full-screen app in front leaves full screen, so the menu bar is visible
2. an exact pixel copy of the real Wi-Fi icon is laid over it, then Wi-Fi is switched off (the real icon underneath
   becomes the crossed-out one, hidden by the copy)
3. Stash walks up and kicks the copy away, revealing the real "Wi-Fi off" icon
--demo switches Wi-Fi back on after a few seconds. Needs Accessibility (to find the icon) and Screen Recording (for
the exact copy; without it a system Wi-Fi symbol is used) for the app that runs it.
"""
import os, subprocess, sys, random
import objc
from AppKit import (NSApplication, NSApp, NSImageView, NSImage, NSWorkspace, NSMakeRect, NSApplicationActivationPolicyAccessory)
from Foundation import NSObject, NSTimer
import Quartz
from ApplicationServices import (AXUIElementCreateApplication, AXUIElementCopyAttributeValue, AXUIElementSetAttributeValue,
                                 AXIsProcessTrustedWithOptions, AXValueGetValue, kAXValueCGPointType, kAXValueCGSizeType)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from petcore import Frames, Walker, overlay, screen, run_script
from motion import Platforms

FR = next((a for a in sys.argv[1:] if not a.startswith("--")), None)
DEMO = "--demo" in sys.argv

def ax(el, attr):
    err, v = AXUIElementCopyAttributeValue(el, attr, None); return v if err == 0 else None

def leave_fullscreen():
    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    if not app: return
    el = AXUIElementCreateApplication(app.processIdentifier())
    for w in ax(el, "AXWindows") or []:
        if ax(w, "AXFullScreen"): AXUIElementSetAttributeValue(w, "AXFullScreen", False)

def wifi_rect():
    for app in NSWorkspace.sharedWorkspace().runningApplications():
        if app.bundleIdentifier() not in ("com.apple.controlcenter", "com.apple.systemuiserver"): continue
        bar = ax(AXUIElementCreateApplication(app.processIdentifier()), "AXExtrasMenuBar")
        for item in (ax(bar, "AXChildren") or []) if bar else []:
            label = f"{ax(item, 'AXDescription') or ''} {ax(item, 'AXIdentifier') or ''}".lower()
            if "wi-fi" in label or "wifi" in label or "wi‑fi" in label:
                _, p = AXValueGetValue(ax(item, "AXPosition"), kAXValueCGPointType, None)
                _, s = AXValueGetValue(ax(item, "AXSize"), kAXValueCGSizeType, None)
                return (p.x, p.y, s.width, s.height)
    return None

def wifi_device():
    out = subprocess.run(["networksetup", "-listallhardwareports"], capture_output=True, text=True).stdout
    blocks = out.split("\n\n")
    for b in blocks:
        if "Wi-Fi" in b or "AirPort" in b:
            for l in b.splitlines():
                if l.startswith("Device: "): return l[8:].strip()
    return "en0"

class Pet(NSObject):
    @objc.python_method
    def start(self):
        if not AXIsProcessTrustedWithOptions({"AXTrustedCheckOptionPrompt": True}):
            print("Allow Accessibility for Terminal / Unbrick (System Settings > Privacy & Security > Accessibility), then run again.")
            NSApp.terminate_(None); return
        leave_fullscreen()
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(1.2, self, "begin:", None, False)

    def begin_(self, _):
        r = wifi_rect(); scr = screen()
        if not r: print("Couldn't find the Wi-Fi icon in the menu bar."); NSApp.terminate_(None); return
        x, y, w, h = r; H = scr.size.height
        shot = Quartz.CGWindowListCreateImage(Quartz.CGRectMake(x, y, w, h), Quartz.kCGWindowListOptionOnScreenOnly,
                                              Quartz.kCGNullWindowID, Quartz.kCGWindowImageBestResolution)
        copy = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h)); copy.setWantsLayer_(True)
        copy.setImage_(NSImage.alloc().initWithCGImage_size_(shot, (w, h)) if shot else NSImage.imageWithSystemSymbolName_accessibilityDescription_("wifi", None))
        self.icon = NSMakeRect(x, H - y - h, w, h); self.wifiWin = overlay(self.icon, copy)
        self.dev = wifi_device()
        subprocess.Popen(["networksetup", "-setairportpower", self.dev, "off"])
        self.stash = st = Walker(Frames(FR), 190, (-400, 30))
        u, v = st.F.foot["kick4.png"]                  # where his foot is at the top of the kick
        cx, cy = self.icon.origin.x + w / 2, self.icon.origin.y + h / 2
        b = (cx - u * st.size, cy - v * st.size)       # stand so the foot lands exactly on the icon
        st.poi = (cx, cy)
        run_script(self.scene(b, (cx, cy)), self.finished)

    @objc.python_method
    def scene(self, b, icon):
        """He comes in along a ledge, a staircase fades in up to the menu bar, he waddles up it step by step, kicks the
        icon off, then trots off along the top ledge. Platforms fade in just before he needs them and out after."""
        st = self.stash; P = self.P = Platforms(); W = screen().size.width
        g = st.ground(); foot = st.F.foot["idle_0.png"][0] * st.size
        n = random.randint(7, 9); rise = random.uniform(30, 36); run = random.uniform(44, 54)
        top = b[1] + g; floor = top - n * rise
        stand = [b[0] - (n - 1 - i) * run for i in range(n)]            # where he stands on each step
        x0 = stand[0] + foot - run / 2
        steps = P.stairs(x0, floor, n, run, rise)
        steps[-1]["x1"] = W + 40                                          # the top step runs on as a ledge, to walk off
        ledge = P.ledge(-60, x0 + 4, floor)
        def go(gen):
            for _ in gen: P.tick(); yield
        st.pos = [-st.size - 30, floor - g]; st.feel("curious"); P.show([ledge])
        yield from go(st.walk_level(random.uniform(0.35, 0.55) * (stand[0] - run), floor))
        yield from go(st.double_take(*icon))                               # ...wait. THAT icon?
        st.feel("suspicious", 40)
        for _ in go(st.idle(random.randint(10, 18))): st.gaze(*icon, 20); yield
        P.show(steps)                                                     # the staircase appears
        for _ in go(st.take("determined", 14)): pass; yield
        yield from go(st.walk_level(stand[0] - run, floor, random.uniform(3.2, 4.2)))
        for i in range(n):
            yield from go(st.climb_step(stand[i], steps[i]["y"]))
            if i == n // 2 and random.random() < 0.6:                    # a breather halfway, a look up at the target
                for _ in go(st.idle(random.randint(8, 14))): st.gaze(*icon, 12); yield
        P.show([ledge], False)
        st.feel("determined")
        for _ in go(st.idle(8)): st.gaze(*icon, 10); yield
        st.facing = 1
        for _ in go(st.idle(4)): yield
        self.i = -1
        def contact(): self.i = 0
        for _ in go(st.kick(contact)):
            if self.i >= 0: self.fly(self.i); self.i += 1
            yield
        st.look = "u"
        for _ in range(26): self.fly(self.i); self.i += 1; st.live(); st.show(); P.tick(); yield
        yield from go(st.take("smug", 30))
        yield from go(st.react("happy"))
        if random.random() < 0.5: yield from go(st.take("sheepish", 20))
        st.feel("happy"); P.show(steps[:-1], False)
        yield from go(st.walk_level(W + 60, top, random.uniform(4.6, 5.8)))
        st.win.orderOut_(None); P.show(steps, False)
        for _ in range(25): P.tick(); yield
        P.close()

    @objc.python_method
    def finished(self):
        if DEMO: NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(4, self, "done:", None, False)
        else: NSApp.terminate_(None)

    @objc.python_method
    def fly(self, i):          # the copy spins up and away
        if i < 0 or i > 30: (self.wifiWin.orderOut_(None) if i > 30 else None); return
        o = self.wifiWin.frame().origin
        self.wifiWin.setFrameOrigin_((o.x + 16, o.y + 10 - i * 1.1))
        self.wifiWin.contentView().layer().setAffineTransform_(Quartz.CGAffineTransformMakeRotation(i * 0.35))
        self.wifiWin.setAlphaValue_(max(0, 1 - i / 30))

    def done_(self, _):
        subprocess.run(["networksetup", "-setairportpower", self.dev, "on"]); NSApp.terminate_(None)

app = NSApplication.sharedApplication(); app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
pet = Pet.alloc().init(); pet.start(); app.run()
