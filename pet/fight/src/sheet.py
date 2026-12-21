# python3 sheet.py <dir-with-set-folders> <out.png> [sets...]  -> contact sheet (checkerboard bg, labels)
import sys, os
from PIL import Image, ImageDraw
root, out = sys.argv[1], sys.argv[2]; sets = sys.argv[3:] or sorted(d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d)))
rows = []
for s in sets:
    fs = sorted(f for f in os.listdir(os.path.join(root, s)) if f.endswith(".png"))
    rows.append((s, [Image.open(os.path.join(root, s, f)).convert("RGBA") for f in fs]))
T = 150; cols = min(12, max(len(r[1]) for r in rows))
lines = sum((len(r[1]) + cols - 1) // cols for r in rows)
sheet = Image.new("RGBA", (cols * T + 90, lines * T), (255, 255, 255, 255)); d = ImageDraw.Draw(sheet); y = 0
for s, ims in rows:
    d.text((4, y + 4), s, fill=(0, 0, 0))
    for i, im in enumerate(ims):
        x = 90 + (i % cols) * T; yy = y + (i // cols) * T
        bg = Image.new("RGBA", (T, T), (205, 215, 230, 255)) if (i % 2) else Image.new("RGBA", (T, T), (225, 230, 240, 255))
        bg.alpha_composite(im.resize((T, T))); sheet.paste(bg, (x, yy))
    y += ((len(ims) + cols - 1) // cols) * T
sheet.convert("RGB").save(out); print(out)
