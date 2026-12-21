#!/usr/bin/env python3
"""2D art for the intruder scene (Pillow only): the hacker entity's laugh loop, storm cloud sprites (the sun is drawn live in intruder.py).
  python3 gen_art.py [out dir]      (default: ../)
The entity is an original design: a hood of dark smoke and static around a void, two slanted glowing eyes and a wide
jagged grin. hacker_<i>.png is the clean laugh loop, hackerg_<i>.png the same frame with baked glitch
(RGB split, slice offsets, block corruption, scanlines); the scene mixes them and adds more glitch at runtime."""
import math, os, random, sys
from PIL import Image, ImageDraw, ImageFilter, ImageChops

OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
os.makedirs(OUT, exist_ok=True)
S = 2                                     # supersample
W, H = 380, 320

def noise(w, h, lo, hi, seed):
    r = random.Random(seed); im = Image.new("L", (w, h))
    im.putdata([r.randint(lo, hi) for _ in range(w * h)]); return im

def hood_mask(t):
    """Hood silhouette: rounded peak, wide shoulders, ragged smoky edges that drift with t."""
    m = Image.new("L", (W * S, H * S), 0); d = ImageDraw.Draw(m); r = random.Random(7)
    cx = W * S / 2
    pts = []
    for i in range(80):
        a = math.pi * (0.0 + i / 79)                     # top arc, right to left
        rx, ry = 150 * S, 175 * S
        x = cx + rx * math.cos(a) * (1 - 0.08 * math.sin(a) ** 8); y = 190 * S - ry * math.sin(a) ** 0.9
        y -= 22 * S * max(0, math.sin(a)) ** 30             # the hood's peak
        pts.append((x, y))
    pts += [(cx - 175 * S, H * S), (cx + 175 * S, H * S)]
    d.polygon(pts, fill=255)
    # ragged smoke puffs on the edge, drifting
    for i in range(60):
        a = r.uniform(0, math.pi); base = r.uniform(0.9, 1.05)
        x = cx + 150 * S * base * math.cos(a) + 8 * S * math.sin(t * 2 * math.pi + i)
        y = 190 * S - 175 * S * base * math.sin(a) ** 0.9 - 6 * S * math.cos(t * 2 * math.pi + i * 1.7)
        rr = r.uniform(8, 22) * S; d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=r.randint(120, 255))
    m = m.filter(ImageFilter.GaussianBlur(5 * S))
    # fade out at the bottom like smoke
    fade = Image.linear_gradient("L").resize((W * S, H * S)).point(lambda v: 255 if v < 150 else max(0, 255 - (v - 150) * 2.4))
    return ImageChops.multiply(m, fade)

def face_void():
    m = Image.new("L", (W * S, H * S), 0); d = ImageDraw.Draw(m)
    d.ellipse((W * S / 2 - 100 * S, 70 * S, W * S / 2 + 100 * S, 300 * S), fill=255)
    return m.filter(ImageFilter.GaussianBlur(18 * S))

def frame(i, n):
    t = i / n
    # laugh rhythm: "mu-ha-ha-ha": 4 quick openings with a long inhale; jaw 0..1
    ph = (t * 4) % 1; jaw = (math.sin(ph * math.pi) ** 0.7) * (0.55 + 0.45 * abs(math.sin(t * math.pi * 2)))
    shake = 4 * jaw * math.sin(i * 2.1)
    rnd = random.Random(i * 31 + 5)
    img = Image.new("RGBA", (W * S, H * S), (0, 0, 0, 0))
    # hood: dark smoke with static grain and faint violet rim
    mask = hood_mask(t)
    grain = noise(W, H, 10, 44, i).resize((W * S, H * S))
    hood = Image.merge("RGBA", (grain, ImageChops.multiply(grain, Image.new("L", grain.size, 200)),
                                grain.point(lambda v: min(255, int(v * 1.5 + 8))), mask))
    img.alpha_composite(hood)
    rim = mask.filter(ImageFilter.FIND_EDGES).filter(ImageFilter.GaussianBlur(3 * S)).point(lambda v: min(255, v * 3))
    img.alpha_composite(Image.merge("RGBA", (Image.new("L", rim.size, 140), Image.new("L", rim.size, 60), Image.new("L", rim.size, 255), rim.point(lambda v: v // 3))))
    # the void inside the hood
    void = face_void(); img.alpha_composite(Image.merge("RGBA", (Image.new("L", void.size, 4),) * 3 + (void.point(lambda v: int(v * .92)),)))
    glow = Image.new("RGBA", img.size, (0, 0, 0, 0)); g = ImageDraw.Draw(glow)
    cx = W * S / 2 + shake * S; ey = 168 * S - jaw * 4 * S
    # angry eyes: slanted down toward the middle, narrowing as he laughs
    squint = 1 - 0.45 * jaw
    for sg in (-1, 1):
        x0 = cx + sg * 22 * S; x1 = cx + sg * 72 * S; h = 20 * S * squint
        pts = [(x0, ey + 6 * S), (x1, ey - 16 * S), (x1 - sg * 6 * S, ey - 16 * S + h), (x0 + sg * 4 * S, ey + 6 * S + h * 0.55)]
        g.polygon(pts, fill=(255, 40, 30, 255))
        # brow: a heavy dark bar cutting the top of each eye
        g.polygon([(x0 - sg * 6 * S, ey - 4 * S), (x1 + sg * 8 * S, ey - 30 * S), (x1 + sg * 8 * S, ey - 20 * S), (x0 - sg * 6 * S, ey + 4 * S)], fill=(0, 0, 0, 0))
    # grin: wide crescent; opens with the jaw; jagged teeth on top and bottom
    my = 232 * S; half = 92 * S; open_ = (8 + 46 * jaw) * S
    up = [(cx + half * math.cos(a), my - 26 * S * math.sin(a) ** 2 - 0) for a in [math.pi * k / 30 for k in range(31)]]
    lo = [(cx + half * math.cos(a) * 0.94, my + open_ * math.sin(a) ** 1.2 - 10 * S) for a in [math.pi * k / 30 for k in range(30, -1, -1)]]
    # corners curl up for the evil grin
    up = [(x, y - 24 * S * (abs(x - cx) / half) ** 3) for x, y in up]
    lo = [(x, y - 24 * S * (abs(x - cx) / half) ** 3) for x, y in lo]
    g.polygon(up + lo, fill=(255, 70, 30, 255))
    inner = Image.new("RGBA", img.size, (0, 0, 0, 0)); gi = ImageDraw.Draw(inner)
    shrink = [(cx + (x - cx) * 0.9, my - 8 * S + (y - my) * 0.75) for x, y in up + lo]
    gi.polygon(shrink, fill=(20, 0, 4, 255))
    # teeth: triangles hanging from the top lip and rising from the bottom one
    for k in range(-6, 7):
        x = cx + k * 13 * S; f = 1 - (abs(k) / 7) ** 2
        ty = my - 10 * S - 24 * S * (abs(x - cx) / half) ** 3 - 6 * S * f
        gi.polygon([(x - 6 * S, ty), (x + 6 * S, ty), (x, ty + (12 + 6 * f) * S)], fill=(255, 210, 160, 255))
        if open_ > 20 * S and abs(k) < 6:
            by = my - 12 * S + open_ * 0.75 * f - 24 * S * (abs(x - cx) / half) ** 3
            gi.polygon([(x - 5 * S, by), (x + 5 * S, by), (x, by - 10 * S * f - 3 * S)], fill=(255, 190, 140, 230))
    halo = glow.filter(ImageFilter.GaussianBlur(10 * S))
    img.alpha_composite(halo); img.alpha_composite(halo); img.alpha_composite(glow); img.alpha_composite(inner)
    # hot cores of the eyes
    core = Image.new("RGBA", img.size, (0, 0, 0, 0)); c = ImageDraw.Draw(core)
    for sg in (-1, 1):
        x = cx + sg * 46 * S; c.ellipse((x - 9 * S, ey - 9 * S * squint + 2 * S, x + 9 * S, ey + 3 * S * squint + 2 * S), fill=(255, 230, 180, 220))
    img.alpha_composite(core.filter(ImageFilter.GaussianBlur(3 * S)))
    # scanlines
    sl = Image.new("L", img.size, 255); sd = ImageDraw.Draw(sl)
    for y in range(0, H * S, 3 * S): sd.rectangle((0, y, W * S, y + S - 1), fill=200)
    a = img.getchannel("A"); img.putalpha(ImageChops.multiply(a, sl))
    return img.resize((W, H), Image.LANCZOS)

def glitch(im, seed, amt=1.0):
    r = random.Random(seed); R, G, B, A = im.split(); dx = int(r.randint(4, 9) * amt)
    R = ImageChops.offset(R, -dx, 0); B = ImageChops.offset(B, dx, r.randint(-2, 2))
    out = Image.merge("RGBA", (R, G, B, ImageChops.lighter(A, ImageChops.offset(A, dx, 0))))
    for _ in range(int(r.randint(3, 7) * amt)):                     # horizontal slice offsets
        y = r.randint(0, H - 12); h = r.randint(3, 22); o = r.randint(-30, 30)
        band = out.crop((0, y, W, y + h)); out.paste((0, 0, 0, 0), (0, y, W, y + h)); out.paste(band, (o, y))
    d = ImageDraw.Draw(out)
    for _ in range(int(r.randint(2, 6) * amt)):                     # block corruption
        x, y = r.randint(60, W - 80), r.randint(60, H - 60); w, h = r.randint(8, 40), r.randint(4, 14)
        col = r.choice([(255, 40, 60, 200), (40, 255, 220, 170), (230, 230, 255, 160), (10, 10, 16, 230)])
        d.rectangle((x, y, x + w, y + h), fill=col)
    return out

def cloud(seed, w=520, h=170, dark=True):
    r = random.Random(seed); m = Image.new("L", (w, h), 0); d = ImageDraw.Draw(m)
    sh = Image.new("L", (w, h), 0); ds = ImageDraw.Draw(sh)
    for _ in range(26):
        x = r.gauss(w / 2, w / 6); rr = r.uniform(30, 75) * (1 - abs(x - w / 2) / w)
        y = h * 0.62 - r.uniform(0, 1) ** 1.5 * (h * 0.35) + r.uniform(-6, 6)
        d.ellipse((x - rr, y - rr, x + rr, y + rr * 0.8), fill=255)
        ds.ellipse((x - rr * .8, y - rr * 1.05, x + rr * .8, y + rr * 0.2), fill=255)  # lit tops
    d.rectangle((w * 0.12, h * 0.62, w * 0.88, h * 0.75), fill=255)
    m = m.filter(ImageFilter.GaussianBlur(9)); sh = sh.filter(ImageFilter.GaussianBlur(14))
    tex = noise(w // 6, h // 6, 0, 255, seed).resize((w, h), Image.BICUBIC).filter(ImageFilter.GaussianBlur(6))
    base = (38, 40, 54) if dark else (120, 124, 140); top = (86, 88, 108) if dark else (200, 205, 220)
    lum = ImageChops.multiply(sh, Image.new("L", (w, h), 255))
    rgb = Image.composite(Image.new("RGB", (w, h), top), Image.new("RGB", (w, h), base), lum)
    rgb = ImageChops.multiply(rgb, Image.merge("RGB", (tex.point(lambda v: 170 + v // 3),) * 3))
    a = ImageChops.multiply(m, tex.point(lambda v: 190 + v // 4))
    return Image.merge("RGBA", (*rgb.split(), a))

def sun(size=260):
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0)); c = size / 2
    halo = Image.new("RGBA", im.size, (0, 0, 0, 0)); ImageDraw.Draw(halo).ellipse((c - 95, c - 95, c + 95, c + 95), fill=(255, 210, 90, 150))
    im.alpha_composite(halo.filter(ImageFilter.GaussianBlur(28)))
    disc = Image.new("RGBA", im.size, (0, 0, 0, 0)); d = ImageDraw.Draw(disc)
    d.ellipse((c - 62, c - 62, c + 62, c + 62), fill=(255, 196, 60, 255)); d.ellipse((c - 54, c - 58, c + 50, c + 44), fill=(255, 220, 100, 255))
    d.ellipse((c - 40, c - 46, c - 6, c - 20), fill=(255, 245, 200, 200))
    # a calm cartoon face: closed happy eyes, small smile, blush
    for sg in (-1, 1):
        d.arc((c + sg * 24 - 11, c - 14, c + sg * 24 + 11, c + 4), 200, 340, fill=(150, 80, 20, 255), width=4)
        d.ellipse((c + sg * 34 - 10, c + 6, c + sg * 34 + 10, c + 16), fill=(255, 140, 90, 140))
    d.arc((c - 18, c + 2, c + 18, c + 30), 20, 160, fill=(150, 80, 20, 255), width=4)
    im.alpha_composite(disc.filter(ImageFilter.GaussianBlur(0.6))); return im

if __name__ == "__main__":
    N = 16
    for i in range(N):
        f = frame(i, N); f.save(os.path.join(OUT, f"hacker_{i}.png")); glitch(f, i).save(os.path.join(OUT, f"hackerg_{i}.png"))
    for k in range(6): cloud(100 + k).save(os.path.join(OUT, f"cloud_{k}.png"))
    for k in range(3): cloud(300 + k, 640, 200).save(os.path.join(OUT, f"cloudbig_{k}.png"))
    print("ok", OUT)
