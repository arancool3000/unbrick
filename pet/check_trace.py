#!/usr/bin/env python3
"""Checks a Stash run recorded with STASH_TRACE=<file>: until he starts his walk-off (EXIT), every tick's drawn box must
be fully on screen: inside the visible frame (below the menu bar, above the Dock), except kick frames, which may reach
into the menu bar strip but not past the screen. Checking starts at ENTERED if the scene marks it, else once he is
first fully on screen (walking in from off screen).   python3 check_trace.py trace.json
"""
import json, sys
from AppKit import NSScreen

def main(path):
    tr = json.load(open(path)); scr = NSScreen.screens()[0]; F, V = scr.frame(), scr.visibleFrame()
    box = lambda r: (r.origin.x, r.origin.y, r.origin.x + r.size.width, r.origin.y + r.size.height)
    full, vis = box(F), box(V)
    explicit = "ENTERED" in tr; on = False; bad = []; n = 0
    for i, e in enumerate(tr):
        if e == "ENTERED": on = True; continue
        if e == "EXIT": break
        if isinstance(e, str) or (explicit and not on): continue
        mode, name, x0, y0, x1, y1 = e
        lim = full if name.startswith("kick") else vis
        if not on and not explicit:      # walking in from off screen: checking starts once he's fully in
            on = x0 >= lim[0] and y0 >= lim[1] and x1 <= lim[2] and y1 <= lim[3]
            if not on: continue
        n += 1
        if x0 < lim[0] - 1 or y0 < lim[1] - 1 or x1 > lim[2] + 1 or y1 > lim[3] + 1:
            bad.append((i, name, [round(v) for v in (x0, y0, x1, y1)], [round(v) for v in lim]))
    print(f"{n} ticks checked, {len(bad)} off screen")
    for b in bad[:10]: print("  off:", b)
    return 1 if bad or n == 0 else 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
