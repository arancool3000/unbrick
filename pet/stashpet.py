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
import os, subprocess, sys, math
import objc
from AppKit import (NSApplication, NSApp, NSWindow, NSImageView, NSImage, NSColor, NSScreen, NSWorkspace, NSMakeRect,
                    NSBackingStoreBuffered, NSWindowStyleMaskBorderless, NSImageScaleProportionallyUpOrDown,
                    NSApplicationActivationPolicyAccessory, NSWindowCollectionBehaviorCanJoinAllSpaces,
                    NSWindowCollectionBehaviorStationary)
from Foundation import NSObject, NSTimer
import Quartz
from ApplicationServices import (AXUIElementCreateApplication, AXUIElementCopyAttributeValue, AXUIElementSetAttributeValue,
                                 AXIsProcessTrustedWithOptions, AXValueGetValue, kAXValueCGPointType, kAXValueCGSizeType)

HERE = os.path.dirname(os.path.abspath(__file__))
FR = next((a for a in sys.argv[1:] if not a.startswith("--")), os.path.join(HERE, "frames"))
DEMO = "--demo" in sys.argv
img = lambda n: NSImage.alloc().initWithContentsOfFile_(os.path.join(FR, n + ".png"))
WALK = [img(f"walk{i}") for i in range(8)]; KICK = [img(f"kick{i}") for i in range(8)]
import json
FOOT = json.load(open(os.path.join(FR, "foot.json")))   # foot tip per frame, 0..1 of the frame, origin bottom-left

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

def overlay(frame, view):
    w = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(frame, NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False)
    w.setOpaque_(False); w.setBackgroundColor_(NSColor.clearColor()); w.setHasShadow_(False); w.setIgnoresMouseEvents_(True)
    w.setLevel_(Quartz.CGWindowLevelForKey(Quartz.kCGMainMenuWindowLevelKey) + 2)
    w.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorStationary)
    w.setContentView_(view); w.orderFrontRegardless(); return w

class Pet(NSObject):
    @objc.python_method
    def start(self):
        if not AXIsProcessTrustedWithOptions({"AXTrustedCheckOptionPrompt": True}):
            print("Allow Accessibility for Terminal / Unbrick (System Settings > Privacy & Security > Accessibility), then run again.")
            NSApp.terminate_(None); return
        leave_fullscreen()
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(1.2, self, "begin:", None, False)

    def begin_(self, _):
        r = wifi_rect(); scr = NSScreen.screens()[0].frame()
        if not r: print("Couldn't find the Wi-Fi icon in the menu bar."); NSApp.terminate_(None); return
        x, y, w, h = r; H = scr.size.height
        shot = Quartz.CGWindowListCreateImage(Quartz.CGRectMake(x, y, w, h), Quartz.kCGWindowListOptionOnScreenOnly,
                                              Quartz.kCGNullWindowID, Quartz.kCGWindowImageBestResolution)
        copy = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h)); copy.setWantsLayer_(True)
        copy.setImage_(NSImage.alloc().initWithCGImage_size_(shot, (w, h)) if shot else NSImage.imageWithSystemSymbolName_accessibilityDescription_("wifi", None))
        self.icon = NSMakeRect(x, H - y - h, w, h); self.wifiWin = overlay(self.icon, copy)
        self.dev = wifi_device()
        subprocess.Popen(["networksetup", "-setairportpower", self.dev, "off"])
        size = 190; self.size = size
        self.view = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, size, size)); self.view.setImageScaling_(NSImageScaleProportionallyUpOrDown)
        u, v = FOOT["kick4.png"]                       # where his foot is at the top of the kick
        cx, cy = self.icon.origin.x + w / 2, self.icon.origin.y + h / 2
        self.b = (cx - u * size, cy - v * size)        # stand so the foot lands exactly on the icon
        self.a = (max(0, self.b[0] - 520), 30)         # start lower-left: he walks up and to the right, facing his way
        self.win = overlay(NSMakeRect(self.a[0], self.a[1], size, size), self.view)
        self.stride = size * 0.42                      # pixels covered by one full step cycle (8 frames)
        self.pos = list(self.a); self.dist = 0.0; self.n = 0; self.phase = "walk"
        self.t = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(1 / 30, self, "tick:", None, True)

    @objc.python_method
    def step_towards(self, target, speed):
        dx, dy = target[0] - self.pos[0], target[1] - self.pos[1]; d = math.hypot(dx, dy)
        if d <= speed: self.pos = list(target); self.dist += d; return True
        self.pos[0] += dx / d * speed; self.pos[1] += dy / d * speed; self.dist += speed
        self.view.setImage_(WALK[int(self.dist / (self.stride / 8)) % 8])   # feet move exactly as far as he travels
        self.win.setFrameOrigin_(tuple(self.pos)); return False

    def tick_(self, _):
        self.n += 1
        if self.phase == "walk":
            if self.step_towards(self.b, 5.5): self.phase, self.n = "kick", 0
        elif self.phase == "kick":
            i = self.n // 2
            if i < 8: self.view.setImage_(KICK[i])
            if self.n >= 8: self.fly(self.n - 8)        # contact on kick frame 4
            if self.n > 40:
                self.phase, self.n = "exit", 0; scr = NSScreen.screens()[0].frame(); self.out = (scr.size.width + 40, self.pos[1] - 60)
        elif self.phase == "exit":
            if self.step_towards(self.out, 6.5):
                self.t.invalidate(); self.win.orderOut_(None)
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
