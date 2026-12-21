# Offline still of the water-on-glass effect over a screenshot: python3 droptest.py <bg.png> <out.png> [frames...]
import sys, random
sys.path.insert(0, "/Users/shayan/RepairStick/wt/fight/pet")
import fightpet as F
from AppKit import NSImage, NSBitmapImageRep, NSGraphicsContext, NSMakeRect, NSCalibratedRGBColorSpace
bgp, out = sys.argv[1], sys.argv[2]; frames = [int(a) for a in sys.argv[3:]] or [5, 60, 160]
src = NSImage.alloc().initWithContentsOfFile_(bgp); W, H = 900, 560; src.setSize_((W, H))
random.seed(4)
fx = F.FX.alloc().initWithFrame_(NSMakeRect(0, 0, W, H))
sp = [F.Splat(fx, 300, 380, 50, bg=src, box=(0, 0, W, H)), F.Splat(fx, 620, 330, 40, bg=src, box=(0, 0, W, H))]
fx.splats = sp
for n, fr in enumerate(frames):
    while sp[0].t < fr:
        for s in sp: s.tick()
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, W, H, 8, 4, True, False, NSCalibratedRGBColorSpace, 0, 0)
    NSGraphicsContext.saveGraphicsState(); NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
    src.drawInRect_(NSMakeRect(0, 0, W, H))
    for s in sp: s.draw()
    NSGraphicsContext.restoreGraphicsState()
    rep.representationUsingType_properties_(4, None).writeToFile_atomically_(out.replace(".png", "_%d.png" % fr), True)
print("ok")
