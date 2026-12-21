#!/usr/bin/env python3
"""Contact sheet of a playback trace (f1scene.py --trace DIR): python3 tracesheet.py DIR OUT.png [cols] [cell_w]"""
import os, sys
from PIL import Image, ImageDraw
d, out = sys.argv[1], sys.argv[2]; cols = int(sys.argv[3]) if len(sys.argv) > 3 else 6; cw = int(sys.argv[4]) if len(sys.argv) > 4 else 320
fs = sorted(f for f in os.listdir(d) if f.startswith("t") and f.endswith(".png"))
im0 = Image.open(os.path.join(d, fs[0])); ch = int(cw * im0.size[1] / im0.size[0])
rows = (len(fs) + cols - 1) // cols; sheet = Image.new("RGB", (cols * cw, rows * (ch + 12)), (70, 76, 86)); dr = ImageDraw.Draw(sheet)
for i, f in enumerate(fs):
    im = Image.open(os.path.join(d, f)).convert("RGBA").resize((cw, ch)); bg = Image.new("RGBA", (cw, ch), (150, 160, 172, 255)); bg.alpha_composite(im)
    x, y = (i % cols) * cw, (i // cols) * (ch + 12); sheet.paste(bg.convert("RGB"), (x, y + 12))
    dr.text((x + 2, y), f"{f[1:-4]} ({int(f[1:-4]) / 30:.1f}s)", fill=(255, 255, 255))
sheet.save(out); print(out, len(fs))
