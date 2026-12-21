#!/usr/bin/env python3
"""Contact sheet: python3 sheet.py out.png cell_px files...  (on a mid grey so dark and light art both show)"""
import sys, math
from PIL import Image, ImageDraw
out, cell, files = sys.argv[1], int(sys.argv[2]), sys.argv[3:]
cols = min(8, len(files)); rows = math.ceil(len(files) / cols)
sh = Image.new("RGB", (cols * cell, rows * (cell + 14)), (120, 150, 185)); d = ImageDraw.Draw(sh)
for k, f in enumerate(files):
    im = Image.open(f).convert("RGBA"); im.thumbnail((cell, cell)); x, y = k % cols * cell, k // cols * (cell + 14)
    sh.paste(im, (x + (cell - im.width) // 2, y + (cell - im.height) // 2), im); d.text((x + 3, y + cell), f.split("/")[-1], fill=(0, 0, 0))
sh.save(out)
