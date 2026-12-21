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
        size = 170
        self.view = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, size, size)); self.view.setImageScaling_(NSImageScaleProportionallyUpOrDown)
        self.a = (min(self.icon.origin.x + 60, scr.size.width - size), 40)
        self.b = (self.icon.origin.x + w / 2 - size * 0.62, self.icon.origin.y - size * 0.80)
        self.win = overlay(NSMakeRect(self.a[0], self.a[1], size, size), self.view)
        self.n = 0; self.phase = "walk"
        self.t = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(1 / 30, self, "tick:", None, True)

    def tick_(self, _):
        self.n += 1
        if self.phase == "walk":
            k = min(1, self.n / 100)
            self.view.setImage_(WALK[(self.n // 3) % 8])
            self.win.setFrameOrigin_((self.a[0] + (self.b[0] - self.a[0]) * k, self.a[1] + (self.b[1] - self.a[1]) * k))
            if k >= 1: self.phase, self.n = "kick", 0
        elif self.phase == "kick":
            i = self.n // 2
            if i < 8: self.view.setImage_(KICK[i])
            if i >= 4: self.fly(self.n - 8)
            if self.n > 60: self.phase, self.n = "leave", 0
        elif self.phase == "leave":
            self.win.setAlphaValue_(max(0, 1 - self.n / 20))
            if self.n >= 20:
                self.t.invalidate(); self.win.orderOut_(None)
                if DEMO: NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(5, self, "done:", None, False)
                else: NSApp.terminate_(None)

    @objc.python_method
    def fly(self, i):          # the copy spins up and away
        if i < 0 or i > 30: (self.wifiWin.orderOut_(None) if i > 30 else None); return
        o = self.wifiWin.frame().origin
        self.wifiWin.setFrameOrigin_((o.x + 13, o.y + 8 - i * 0.9))
        self.wifiWin.contentView().layer().setAffineTransform_(Quartz.CGAffineTransformMakeRotation(i * 0.35))
        self.wifiWin.setAlphaValue_(max(0, 1 - i / 30))

    def done_(self, _):
        subprocess.run(["networksetup", "-setairportpower", self.dev, "on"]); NSApp.terminate_(None)

app = NSApplication.sharedApplication(); app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
pet = Pet.alloc().init(); pet.start(); app.run()
