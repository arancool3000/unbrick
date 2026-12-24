#!/usr/bin/env python3
"""Check the Raspberry Pi rescue files, and pack them with the app as Unbrick-Pi.zip.

  python3 pack.py check DIR              every file config.txt names is there, for every Pi model it is meant for
  python3 pack.py zip REPO DIR OUT.zip   the app's own files from REPO + DIR, in one folder called Unbrick-Pi

config.txt is the last file in the zip: a Pi calls a card startable as soon as config.txt is on it, so a copy or a download
that stopped half way is plainly not ready, instead of starting with files missing. Python standard library only.
"""
import importlib.util, os, re, sys, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = "Unbrick-Pi"
APP = ("ScanAndFix", "Guide", "Guides", "brand", "LICENSE")
FOLDERS = ("Reports", "Quarantine", "Learned")
# the board description each model's start-up program asks for (its EEPROM names them; a Pi 500+ uses the 500's)
BOARDS = {"4": "bcm2711-rpi-4-b.dtb", "400": "bcm2711-rpi-400.dtb", "5": "bcm2712-rpi-5-b.dtb", "5 (newer chip)": "bcm2712-d-rpi-5-b.dtb",
          "500 and 500+": "bcm2712-rpi-500.dtb"}
MARKER = """This is an Unbrick repair card (or stick) for a Raspberry Pi 4, 400, 5, 500 or 500+.

If the Pi won't start:
  Memory card: put it in the Pi's card slot while the Pi is off, then switch the Pi on.
  USB stick: plug it into a blue USB port, press the space bar again and again as you switch the Pi on, then
  press the number shown for USB.
  Unbrick's first screen says what it found. Nothing is changed until you choose Repair.

If the Pi still starts: run ScanAndFix/Start Here (Linux and Pi).sh

config.txt, start4.elf, fixup4.dat and the unbrick folder must be at the top of the card (next to this file, not inside
a folder), and the card must be FAT32.
This file also tells Unbrick where its files are, so please leave it here.
"""


def settings(cfg, model):
    """config.txt as a Pi 4 ("pi4") or a Pi 5, 500, 500+ ("pi5") reads it: -> ({name: value}, [initramfs files], [overlays])"""
    on, val, ini, ov = True, {}, [], []
    for line in cfg.splitlines():
        line = line.split("#")[0].strip()
        if not line: continue
        m = re.fullmatch(r"\[(.+)\]", line)
        if m: on = m.group(1) in ("all", model); continue
        if not on: continue
        if line.startswith("initramfs "): ini += line.split()[1].split(","); continue
        k, _, v = line.partition("=")
        if k == "dtoverlay": ov.append(v.split(",")[0])
        elif k == "dtparam": val.setdefault("dtparam", []).append(v)
        else: val[k] = v
    return val, ini, ov


def needed(d):
    """-> [(path in the folder, why it is needed)]"""
    out = [("config.txt", "a Pi won't start from a card without it"), ("start4.elf", "Pi 4 and 400"), ("fixup4.dat", "Pi 4 and 400"),
           ("unbrick/unbrick-stick.txt", "Unbrick finds its own files by it")]
    with open(os.path.join(d, "config.txt"), encoding="utf-8") as f: cfg = f.read()
    for model in ("pi4", "pi5"):
        val, ini, ov = settings(cfg, model); pre = val.get("os_prefix", "")
        out += [(pre + val.get("kernel", "kernel8.img"), "kernel="), (pre + val.get("cmdline", "cmdline.txt"), "cmdline=")]
        out += [(pre + i, "initramfs") for i in ini]
        out += [(pre + "overlays/README", "without it the Pi looks for overlays at the top of the card"), (pre + "overlays/overlay_map.dtb", "it picks each model's own overlay")]
        for o in ov:
            for name in ([o + "-pi4"] if model == "pi4" else [o + "-pi5"]) if o == "vc4-kms-v3d" else [o]: out.append((pre + f"overlays/{name}.dtbo", "dtoverlay="))
        if model == "pi5": out.append((pre + "overlays/bcm2712d0.dtbo", "the newer Pi 5 and 500+ chip"))
        out += [(pre + b, f"Raspberry Pi {m}") for m, b in BOARDS.items() if b.startswith("bcm2711" if model == "pi4" else "bcm2712")]
        try:
            with open(os.path.join(d, pre + val.get("cmdline", "cmdline.txt")), encoding="utf-8") as f: line = f.read()
        except OSError: continue
        m = re.search(r"\blive-media-path=/?(\S+)", line)
        out.append(((m.group(1) if m else "live") + "/filesystem.squashfs", "live-media-path="))
    return list(dict.fromkeys(out))


def problems(d):
    if not os.path.isfile(os.path.join(d, "config.txt")): return ["config.txt is missing"]
    bad = []
    for rel, why in needed(d):
        p = os.path.join(d, *rel.split("/"))
        if not os.path.isfile(p) or not os.path.getsize(p): bad.append(f"{rel} is missing ({why})")
    with open(os.path.join(d, "config.txt"), encoding="utf-8") as f: cfg = f.read()
    if "pciex1" not in settings(cfg, "pi5")[0].get("dtparam", []): bad.append("config.txt doesn't switch on the built-in SSD of a Pi 500+ (dtparam=pciex1)")
    if any(len(l) > 98 for l in cfg.splitlines() if not l.startswith("#")): bad.append("config.txt has a line over 98 characters, which a Pi cuts off")
    cl = os.path.join(d, settings(cfg, "pi5")[0].get("os_prefix", ""), "cmdline.txt")
    if os.path.isfile(cl):
        with open(cl, encoding="utf-8") as f:
            if len(f.read().strip().splitlines()) != 1: bad.append("cmdline.txt must be one line")
    return bad


def usbzip():
    s = importlib.util.spec_from_file_location("usbzip", os.path.join(HERE, "..", "..", ".github", "scripts", "usbzip.py"))
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m); return m


def cmd_check(d):
    bad = problems(d)
    for b in bad: print(f"  Problem: {b}.")
    if not bad: print("  Every file config.txt names is there, for the Pi 4, 400, 5, 500 and 500+.")
    return 1 if bad else 0


def cmd_zip(repo, d, out):
    u = usbzip(); files = {}                        # {path inside Unbrick-Pi: file on this computer, or text}
    for name in APP:
        a = os.path.join(repo, name)
        if os.path.isfile(a): files[name] = a
        for rel, _, link in u.scan_dir(a) if os.path.isdir(a) else []:
            if not link: files[f"{name}/{rel}"] = os.path.join(a, *rel.split("/"))
    for rel, _, _ in u.scan_dir(d): files[rel] = os.path.join(d, *rel.split("/"))
    files["UNBRICK-USB.txt"] = MARKER.replace("\n", "\r\n")
    if "ScanAndFix/offline-repair.sh" not in files: print("  Problem: the app's files (ScanAndFix) are missing."); return 1
    bad = problems(d)
    entries = [(r, 0 if r == "UNBRICK-USB.txt" else os.path.getsize(p), False) for r, p in files.items()]
    more, _ = u.problems_in(entries, False)          # what a FAT32 card can't hold: 4 GB files, odd names, clashing capitals
    bad += more
    if bad:
        for b in bad: print(f"  Problem: {b}.")
        return 1
    order = sorted(files, key=lambda r: (r == "config.txt", r.startswith("unbrick/"), r))
    tmp = out + ".part"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, allowZip64=True, compresslevel=6, strict_timestamps=False) as z:
        for f in FOLDERS: z.writestr(f"{TOP}/{f}/.keep", b"")
        for r in order:
            if r == "UNBRICK-USB.txt": z.writestr(f"{TOP}/{r}", files[r]); continue
            z.write(files[r], f"{TOP}/{r}", compress_type=zipfile.ZIP_STORED if r.lower().endswith(u.STORE + ("kernel8.img", "initramfs8")) else zipfile.ZIP_DEFLATED)
    os.replace(tmp, out)
    total = sum(s for _, s, _ in entries)
    print(f"  {out}: {u.mb(os.path.getsize(out))} to download, {u.mb(total)} on the card, {len(files)} files."); return 0


def main(a):
    try:
        if len(a) == 2 and a[0] == "check": return cmd_check(a[1])
        if len(a) == 4 and a[0] == "zip": return cmd_zip(*a[1:])
    except OSError as e: print(f"  Couldn't finish: {e.strerror or e} ({e.filename or 'unknown file'})."); return 1
    print(__doc__.split("\n\n")[1]); return 2


if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
