#!/usr/bin/env python3
"""Contact sheets: python3 sheets.py <frames_dir> <out_dir> [cell_px]. One sheet per set prefix (name_NN.png)."""
import os, re, sys
from collections import defaultdict
from PIL import Image, ImageDraw
src, out = sys.argv[1], sys.argv[2]; cell = int(sys.argv[3]) if len(sys.argv) > 3 else 240
os.makedirs(out, exist_ok=True)
groups = defaultdict(list)
for f in sorted(os.listdir(src)):
    m = re.match(r"(.+?)_(\d+)\.png$", f)
    if m: groups[m.group(1)].append(f)
for g, fs in groups.items():
    im0 = Image.open(os.path.join(src, fs[0])); w, h = im0.size; s = cell / max(w, h); cw, ch = int(w * s), int(h * s)
    cols = min(8, len(fs)); rows = (len(fs) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * cw, rows * (ch + 14)), (90, 98, 110)); d = ImageDraw.Draw(sheet)
    for i, f in enumerate(fs):
        im = Image.open(os.path.join(src, f)).convert("RGBA").resize((cw, ch))
        x, y = (i % cols) * cw, (i // cols) * (ch + 14)
        bg = Image.new("RGBA", (cw, ch), (150, 160, 172, 255) if (i % 2) else (135, 145, 160, 255)); bg.alpha_composite(im)
        sheet.paste(bg.convert("RGB"), (x, y + 14)); d.text((x + 3, y + 1), f[:-4], fill=(255, 255, 255))
    sheet.save(os.path.join(out, f"sheet_{g}.png")); print(os.path.join(out, f"sheet_{g}.png"))
