#!/usr/bin/env python3
"""Adds stash_box (Stash's standing bbox in the stage frames, fractions, y from the bottom) to stage.json:
   python3 measure.py <stage_dir>  (the difference between climb_00, Stash standing by the car, and car_idle_00)."""
import json, os, sys
from PIL import Image, ImageChops
d = sys.argv[1]; a = Image.open(os.path.join(d, "climb_00.png")).split()[3]; b = Image.open(os.path.join(d, "car_idle_00.png")).split()[3]
x0, y0, x1, y1 = ImageChops.subtract(a, b).point(lambda v: 255 if v > 40 else 0).getbbox(); w, h = a.size
m = json.load(open(os.path.join(d, "stage.json"))); m["stash_box"] = [x0 / w, 1 - y1 / h, x1 / w, 1 - y0 / h]
json.dump(m, open(os.path.join(d, "stage.json"), "w"), indent=1); print(m["stash_box"])
