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
from petcore import Frames, Stash, overlay, screen, run_script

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
        size = 190; F = Frames(FR)
        u, v = F.foot["kick4.png"]                     # where his foot is at the top of the kick
        cx, cy = self.icon.origin.x + w / 2, self.icon.origin.y + h / 2
        b = (cx - u * size, cy - v * size)             # stand so the foot lands exactly on the icon
        a = (max(0, b[0] - 520), 30)                   # start lower-left: he walks up and to the right, facing his way
        self.stash = Stash(F, size, a)
        run_script(self.scene(b), self.finished)

    @objc.python_method
    def scene(self, b):
        st = self.stash
        yield from st.walk_to((b[0] - 6, b[1] - 6), random.uniform(4.6, 5.8))
        yield from st.glance(random.randint(8, 14), back=False)   # sizes the icon up
        yield from st.walk_to(b, 2.0, idle_stops=False)
        st.facing = 1; self.i = -1
        def contact(): self.i = 0
        for _ in st.kick(contact):
            if self.i >= 0: self.fly(self.i); self.i += 1
            yield
        for _ in range(26): self.fly(self.i); self.i += 1; st.live(); st.show(); yield
        yield from st.look_at(screen().size.width, 10)
        yield from st.react()
        yield from st.leave(1)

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
