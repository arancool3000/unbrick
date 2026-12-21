#!/usr/bin/env python3
"""Copy a misbehaving program's windows pixel for pixel, then close the real ones, so the desktop scene can kick
the copies away while the real pop-ups are already gone.

  python3 snapclose.py <pid|program name> [--close] [--out DIR]     prints the JSON path to hand to:
  python3 scenes.py popups --windows <that json>
Without --close it only copies (for testing). Mac only (needs Screen Recording permission for real pixels).
"""
import json, os, signal, sys, tempfile, time
import Quartz
from AppKit import NSBitmapImageRep, NSPNGFileType, NSScreen

def windows_of(target):
    info = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID)
    out = []
    for w in info or []:
        pid, name = w.get("kCGWindowOwnerPID"), (w.get("kCGWindowOwnerName") or "")
        if str(pid) == str(target) or name.lower() == str(target).lower():
            b = w.get("kCGWindowBounds") or {}
            if b.get("Width", 0) >= 60 and b.get("Height", 0) >= 40: out.append((w["kCGWindowNumber"], pid, b))
    return out

def main(a):
    if not a: print(__doc__); return 2
    target = a[0]; close = "--close" in a
    out = a[a.index("--out") + 1] if "--out" in a else tempfile.mkdtemp(prefix="unbrick-popups-")
    H = NSScreen.screens()[0].frame().size.height
    wins = windows_of(target); items = []; pids = set()
    for wid, pid, b in wins:
        img = Quartz.CGWindowListCreateImage(Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow, wid,
                                             Quartz.kCGWindowImageBoundsIgnoreFraming | Quartz.kCGWindowImageBestResolution)
        if not img: continue
        rep = NSBitmapImageRep.alloc().initWithCGImage_(img)
        p = os.path.join(out, f"win{wid}.png"); rep.representationUsingType_properties_(NSPNGFileType, {}).writeToFile_atomically_(p, True)
        items.append({"png": p, "x": b["X"], "y": H - b["Y"] - b["Height"], "w": b["Width"], "h": b["Height"]}); pids.add(pid)
    j = os.path.join(out, "windows.json"); json.dump(items, open(j, "w"), indent=1)
    if close:                                    # the copies are ready: close the real windows in the same moment
        for pid in pids:
            try: os.kill(pid, signal.SIGTERM)
            except OSError: pass
    print(j); return 0 if items else 1

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
