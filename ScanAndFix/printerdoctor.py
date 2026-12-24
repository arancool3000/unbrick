#!/usr/bin/env python3
"""Unbrick printer doctor: a 3D printer that won't print, checked stage by stage and put right. Mac, Linux, Windows.

Plug the printer into this computer with its USB cable. The doctor talks to it in G-code, the printer's own language:
  1 port       find the printer's USB serial port and the speed (baud) it talks at
  2 firmware   M115: what firmware and version the printer runs
  3 settings   M503: every setting the printer keeps (steps, speeds, PID, Z-offset); SAVED TO THE STICK before anything
  4 heaters    M105: nozzle and bed temperatures; -14 C means an unplugged sensor, 0 or 500+ a broken or shorted one
  5 errors     anything the printer said on its own: MINTEMP, MAXTEMP, THERMAL RUNAWAY, "Printer halted"
  6 switches   M119: the end-stop switches; one pressed while nothing touches it is stuck or wired wrong
MODE=scan explains only; MODE=auto also writes the self-test print files to the stick's Printer folder.
Nothing on the printer is changed unless you run "restore", and even then it is only made permanent (M500)
after you type SAVE.

  printerdoctor.py scan [--port P] [--baud B]     the checks above (default)
  printerdoctor.py selftest-files                 write Printer/<family>/UNBRICK-SELFTEST.gcode for every printer family
  printerdoctor.py prepare-firmware <model> (--file F | --url U) [--sha256 H]
                                                  lay out OFFICIAL firmware on the stick the way that printer's updater wants
  printerdoctor.py models                         list the printer models it knows
  printerdoctor.py restore [BACKUP] [--yes]       send saved settings back (M500 only after you type SAVE)
  printerdoctor.py klipper [--root DIR]           Klipper printers: check printer.cfg (uses the gadgets Klipper checker)
"""
import os, sys, re, time, json, glob, platform, hashlib, math, urllib.request, urllib.parse, zipfile, traceback

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
PRINTER_DIR = os.path.join(STICK, "Printer")
LOG = os.path.join(STICK, "Reports", "printerdoctor.log")

def say(s=""): print(s, flush=True)
def note(s): say(f"  - {s}")
def warn(s): say(f"  ! {s}")
def found(s): say(f"  PROBLEM {s}")
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
FOUND = []                                    # (urgency, what was found, what to do): the most urgent one ends the run
def worst(rank, what, todo): FOUND.append((rank, what, todo))
def result(ok):
    """The answer, on one last line."""
    if not FOUND: say(f"Result: {ok}"); return
    f = min(FOUND, key=lambda x: x[0]); n = len(FOUND) - 1
    say(f"Result: {f[1]}." + (f" {n} more thing{'s' if n > 1 else ''} above." if n else "") + f" Next: {f[2]}.")
def log(s):
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f: f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + s + "\n")
    except OSError: pass

class Stop(Exception): pass

# ------------------------------------------------------------------ printer families
# Bed sizes are Creality's published build volumes. The self-test stays well inside them (MARGIN mm from each edge).
FAMILIES = {
    "ender3-v3-se":   dict(name="Creality Ender-3 V3 SE", fw="marlin",  bed=(220, 220, 250), probe=True),
    "ender3-v2":      dict(name="Creality Ender-3 V2",    fw="marlin",  bed=(220, 220, 250), probe=False),
    "ender3-s1":      dict(name="Creality Ender-3 S1",    fw="marlin",  bed=(220, 220, 270), probe=True),
    "ender3-v3":      dict(name="Creality Ender-3 V3",    fw="klipper", bed=(220, 220, 250), probe=True),
    "ender3-v3-plus": dict(name="Creality Ender-3 V3 Plus", fw="klipper", bed=(300, 300, 330), probe=True),
    "ender3-v3-ke":   dict(name="Creality Ender-3 V3 KE", fw="klipper", bed=(220, 220, 240), probe=True),
    "k1":             dict(name="Creality K1 / K1C",      fw="klipper", bed=(220, 220, 250), probe=True),
    # unknown printers: assume the smallest common bed and no probe
    "generic-marlin": dict(name="Any Marlin printer",     fw="marlin",  bed=(180, 180, 150), probe=False),
    "generic-klipper": dict(name="Any Klipper printer",   fw="klipper", bed=(180, 180, 150), probe=True),
}
MARGIN = 20
NOZZLE_C, BED_C = 200, 55          # modest: PLA-level, far below any printer's limit
MAX_NOZZLE_C, MAX_BED_C = 215, 65   # what the validator allows
LAYER, WIDTH, FIL_D = 0.2, 0.45, 1.75
E_PER_MM = LAYER * WIDTH / (math.pi * (FIL_D / 2) ** 2)

def selftest_gcode(key):
    f = FAMILIES[key]; X, Y, Z = f["bed"]; kl = f["fw"] == "klipper"
    lo_x, hi_x, lo_y, hi_y = MARGIN, X - MARGIN, MARGIN, Y - MARGIN
    cx, cy = X / 2, Y / 2
    g = []
    def m(s): g.append(f"M117 Unbrick: {s}")
    def mv(x=None, y=None, z=None, e=None, fr=None):
        p = ["G1"] + [f"{a}{v:.3f}" for a, v in (("X", x), ("Y", y), ("Z", z), ("E", e)) if v is not None]
        if fr: p.append(f"F{fr}")
        g.append(" ".join(p))
    g += [f"; Unbrick self-test for {f['name']} (bed {X}x{Y}x{Z} mm, PLA temperatures)",
          "; Homes, checks each axis, heats and holds, levels (if the printer has a probe), prints one test layer, cools, parks.",
          "; Read Guide/Printers.md to judge the result.",
          "M140 S0", "M104 S0", "G21", "G90", "M83", "M107"]
    m("homing"); g.append("G28")
    m("checking X"); mv(x=lo_x, fr=3000); mv(x=hi_x, fr=3000); mv(x=cx, fr=3000)
    m("checking Y"); mv(y=lo_y, fr=3000); mv(y=hi_y, fr=3000); mv(y=cy, fr=3000)
    zt = min(50, Z / 3)
    m("checking Z"); mv(z=zt, fr=600); mv(z=10, fr=600)
    g.append("M400"); m("axes OK")
    m("heating bed"); g += [f"M190 S{BED_C}", "M105"]
    m("heating nozzle"); g += [f"M109 S{NOZZLE_C}", "M105"]
    m("holding temps 60s"); g += ["G4 P60000", "M105"]   # P (ms): Klipper ignores S and would not wait at all
    m("heating OK")
    if f["probe"]:
        m("levelling bed")
        if kl: g += ["G28", "BED_MESH_CALIBRATE"]
        else: g += ["G28", "G29", "M420 S1"]
        g += ["M105"]; m("levelling OK")
        g += [f"M109 S{NOZZLE_C}"]   # the probe may have let the nozzle cool on some boards
    m("printing test layer")
    # purge line along the front-left
    mv(x=lo_x, y=lo_y, z=5, fr=6000); mv(z=LAYER, fr=600)
    mv(x=lo_x + 80, e=80 * E_PER_MM * 1.5, fr=1200); g.append("G1 E-0.8 F2100")
    # pattern centred: 50 mm square outline, then 5 lines at X and Y (belts), then a filled 20 mm square (extrusion)
    s = 25
    mv(z=1, fr=600); mv(x=cx - s, y=cy - s, fr=6000); mv(z=LAYER, fr=600); g.append("G1 E0.8 F2100")
    for (x, y) in ((cx + s, cy - s), (cx + s, cy + s), (cx - s, cy + s), (cx - s, cy - s)):
        mv(x=x, y=y, e=2 * s * E_PER_MM, fr=1500)
    for i in range(5):   # lines along X
        y = cy + s - 4 - i * 2.5
        mv(z=1, fr=600); mv(x=cx - s + 3, y=y, fr=6000); mv(z=LAYER, fr=600); mv(x=cx - 3, e=(s - 6) * E_PER_MM, fr=1500)
    for i in range(5):   # lines along Y
        x = cx + 4 + i * 2.5
        mv(z=1, fr=600); mv(x=x, y=cy + s - 3, fr=6000); mv(z=LAYER, fr=600); mv(y=cy + 3, e=(s - 6) * E_PER_MM, fr=1500)
    # filled square 20x20, lines 0.45 apart
    x0, y0, n = cx - 22, cy - 22, int(20 / WIDTH)
    mv(z=1, fr=600); mv(x=x0, y=y0, fr=6000); mv(z=LAYER, fr=600)
    for i in range(n):
        y = y0 + i * WIDTH; x_to = x0 + 20 if i % 2 == 0 else x0
        if i: mv(y=y, e=WIDTH * E_PER_MM, fr=1500)
        mv(x=x_to, e=20 * E_PER_MM, fr=1500)
    g.append("G1 E-0.8 F2100"); m("test layer done")
    m("cooling down"); g += ["M104 S0", "M140 S0", "M107"]
    mv(z=min(Z - 20, 30), fr=600); mv(x=lo_x, y=hi_y, fr=4000)
    g += ["M84", "M105"]; m("finished - compare with Guide")
    return "\n".join(g) + "\n"

ALLOWED = {"G1", "G4", "G21", "G28", "G29", "G90", "M83", "M84", "M104", "M105", "M107", "M109", "M117", "M140", "M190",
           "M400", "M420", "BED_MESH_CALIBRATE"}

def validate_gcode(text, key):
    """[problems] for a self-test file: only allowed commands, every move inside the bed, temperatures capped."""
    X, Y, Z = FAMILIES[key]["bed"]; problems = []; homed = False; heats = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.split(";", 1)[0].strip()
        if not line: continue
        cmd = line.split()[0].upper()
        if cmd not in ALLOWED: problems.append(f"line {n}: {cmd} is not allowed"); continue
        if cmd == "M117": continue
        args = dict((w[0].upper(), w[1:]) for w in line.split()[1:])
        try: args = {k: float(v) for k, v in args.items()}
        except ValueError: problems.append(f"line {n}: bad number"); continue
        if cmd == "G28": homed = True
        if cmd == "G1":
            if not homed and any(k in args for k in "XYZ"): problems.append(f"line {n}: moves before homing")
            for k, lim in (("X", X), ("Y", Y), ("Z", Z)):
                if k in args and not (0 <= args[k] <= lim): problems.append(f"line {n}: {k}{args[k]} outside 0..{lim}")
            if args.get("Z", 1) < LAYER - 1e-9: problems.append(f"line {n}: Z below first layer")
        if cmd in ("M104", "M109") and args.get("S", 0) > MAX_NOZZLE_C: problems.append(f"line {n}: nozzle too hot")
        if cmd in ("M140", "M190") and args.get("S", 0) > MAX_BED_C: problems.append(f"line {n}: bed too hot")
        if cmd in ("M104", "M109", "M140", "M190"): heats.append(args.get("S", 0))
    if not heats or heats[-1] != 0 or heats[-2] != 0: problems.append("heaters are not switched off at the end")
    return problems

def write_selftests():
    for key in FAMILIES:
        text = selftest_gcode(key); bad = validate_gcode(text, key)
        if bad: raise Stop(f"The self-test for {key} failed its own safety check: {bad[0]}")
        d = os.path.join(PRINTER_DIR, key); os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "UNBRICK-SELFTEST.gcode"), "w", newline="\n") as fh: fh.write(text)
    fixed(f"self-test prints written to {PRINTER_DIR} (one folder per printer family)")
    note("Copy the one for your printer to its memory card and print it. Guide/Printers.md shows how to read the result.")

# ------------------------------------------------------------------ official firmware
OFFICIAL_HOSTS = ("creality.com", "github.com", "githubusercontent.com")
OFFICIAL_GITHUB = ("/CrealityOfficial/",)
# Creality publishes firmware on a download page per model but no checksums. Each download's SHA-256 is pinned in
# Printer/firmware-pins.json the first time; any later download of the same URL must match it exactly.
FIRMWARE = {
    "ender3-v3-se": dict(page="https://www.creality.com/download/creality-ender-3-v3-se", kind="bin", layout="root-rename"),
    "ender3-v2":    dict(page="https://www.creality.com/pages/download-ender-3-v2", kind="bin", layout="root-rename"),
    "ender3-s1":    dict(page="https://www.creality.com/pages/download-ender-3-s1", kind="bin", layout="stm32f4-folder"),
    "ender3-v3":    dict(page="https://www.creality.com/pages/download-ender-3-v3", kind="img", layout="root-img"),
    "ender3-v3-plus": dict(page="https://www.creality.com/pages/download-ender-3-v3-plus", kind="img", layout="root-img"),
    "ender3-v3-ke": dict(page="https://www.creality.com/pages/download-ender-3-v3-ke", kind="img", layout="root-img"),
    "k1":           dict(page="https://www.creality.com/pages/download-k1-flagship", kind="img", layout="root-img"),
}
LAYOUT_STEPS = {
    "root-rename": ["Copy the ONE .bin file in CARD/ to the top of the printer's microSD card (FAT32, 4 KB clusters; nothing else named .bin on it).",
                    "Unbrick gave it a new name on purpose: these boards skip a file with the same name as last time.",
                    "Printer OFF, insert the card, power ON, wait at least 5 minutes and do not switch it off (the screen may stay dark). Check the version in the About/Info menu.",
                    "Screen (display) firmware is a separate update: follow the readme inside Creality's download for it."],
    "stm32f4-folder": ["Ender-3 S1 boards with an STM32F401 chip (look at the chip on the board) read firmware from a folder named STM32F4_UPDATE: copy CARD/STM32F4_UPDATE to the top of the card.",
                       "Boards with an STM32F103 chip want the .bin at the top of the card instead (move it out of the folder).",
                       "Printer OFF, insert the card, power ON, wait at least 5 minutes and do not switch it off. Check the version in the Info menu."],
    "root-img": ["Copy the .img file in CARD/ to the top of a FAT32 USB stick (or the printer's card, as the model's readme says), without unzipping or renaming it.",
                 "Plug it into the printer; the screen offers the update. Confirm and wait; do not power off until it restarts.",
                 "If the screen is dead, follow the recovery steps for your exact model on wiki.creality.com."],
}

def is_official(url):
    u = urllib.parse.urlparse(url)
    h = (u.hostname or "").lower()
    if u.scheme != "https" or not any(h == d or h.endswith("." + d) for d in OFFICIAL_HOSTS): return False
    if h == "github.com" and not any(u.path.startswith(p) for p in OFFICIAL_GITHUB): return False
    return True

class _OnlyOfficial(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not is_official(newurl): raise Stop("The download tried to send us to a site that isn't Creality's. Stopped.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()

def load_pins():
    try:
        with open(os.path.join(PRINTER_DIR, "firmware-pins.json")) as f: return json.load(f)
    except (OSError, ValueError): return {}

def save_pins(p):
    os.makedirs(PRINTER_DIR, exist_ok=True)
    with open(os.path.join(PRINTER_DIR, "firmware-pins.json"), "w") as f: json.dump(p, f, indent=1, sort_keys=True)

def check_bin(path):
    sys.path.insert(0, os.path.join(HERE, "fixers", "gadgets"))
    try:
        from gadgets import check_firmware_bin
    except Exception:
        log("gadgets import failed:\n" + traceback.format_exc()); warn("the firmware file's inside couldn't be checked (part of Unbrick is missing)"); return True, "not checked"
    return check_firmware_bin(path)

def prepare_firmware(model, file=None, url=None, want=None):
    if model not in FIRMWARE: raise Stop(f"Unbrick doesn't know '{model}'. Known models: {', '.join(FIRMWARE)}")
    info = FIRMWARE[model]; out = os.path.join(PRINTER_DIR, "Firmware", model)
    say(f"Firmware for {FAMILIES[model]['name']}"); note(f"official page: {info['page']}")
    if not file and not url:
        raise Stop(f"Open {info['page']} , copy the link of the firmware download (or download it), then run:\n"
                   f"  printerdoctor.py prepare-firmware {model} --url <link>   or   --file <downloaded file>")
    pins = load_pins()
    if url:
        if not is_official(url): raise Stop("That link isn't on Creality's own site (creality.com) or Creality's official GitHub. "
                                            "Unbrick only fetches printer firmware from the maker.")
        os.makedirs(os.path.join(out, "download"), exist_ok=True)
        file = os.path.join(out, "download", os.path.basename(urllib.parse.urlparse(url).path) or "firmware.bin")
        note("downloading from Creality ...")
        try:
            op = urllib.request.build_opener(_OnlyOfficial)
            with op.open(urllib.request.Request(url, headers={"User-Agent": "Unbrick"}), timeout=60) as r, open(file, "wb") as f:
                size = int(r.headers.get("Content-Length") or 0); got = 0
                while True:
                    b = r.read(1 << 20)
                    if not b: break
                    f.write(b); got += len(b)
            if size and got != size: raise Stop("The download stopped part way. Try again.")
        except Stop: raise
        except Exception as e:
            log(f"download {url}: {e!r}"); raise Stop("The download didn't work (no internet, or the link changed). Try again, or download it in a browser and use --file.")
    if not os.path.isfile(file): raise Stop("That firmware file can't be found.")
    h = sha256(file); note(f"SHA-256 {h}"); pin = None
    want = (want or (pins.get(url) if url else None) or "").lower()
    if want and want != h: raise Stop("This file's fingerprint doesn't match the pinned one: it was changed or damaged. Nothing was put on the stick.")
    if want: note("fingerprint matches the pinned one")
    elif url: pin = h
    # unpack: Creality ships zips holding the .bin / .img plus a readme
    picks = []
    if zipfile.is_zipfile(file):
        with zipfile.ZipFile(file) as z:
            for zi in z.infolist():
                n = zi.filename.replace("\\", "/")
                if zi.is_dir() or n.startswith("__MACOSX") or n.split("/")[-1].startswith("._") or ".." in n.split("/") or n.startswith("/"): continue
                if n.lower().endswith("." + info["kind"]) or re.search(r"readme|\.pdf$", n, re.I):
                    dst = os.path.join(out, "zip", *n.split("/")); os.makedirs(os.path.dirname(dst), exist_ok=True)
                    with z.open(zi) as src, open(dst, "wb") as d: d.write(src.read())
                    if n.lower().endswith("." + info["kind"]): picks.append(dst)
    elif file.lower().endswith("." + info["kind"]): picks = [file]
    if not picks: raise Stop(f"There is no .{info['kind']} firmware inside that download. Check you picked the firmware for {FAMILIES[model]['name']}.")
    if len(picks) > 1:
        raise Stop("The download holds several firmware files (different board versions). Look at the board, then run again with --file "
                   "pointing at the right one in " + os.path.join(out, "zip"))
    fw = picks[0]
    if info["kind"] == "bin":
        ok, why = check_bin(fw)
        if not ok: raise Stop(f"Not used: {why}.")
    elif os.path.getsize(fw) < 10 * 1024 * 1024: raise Stop("That .img is too small to be a Creality OS update (incomplete download?).")
    if pin: pins[url] = pin; save_pins(pins); note("first download of this link: its fingerprint is now pinned; later downloads must match it")
    card = os.path.join(out, "CARD")
    if os.path.isdir(card):   # keep the previous layout so it can be put back
        os.rename(card, os.path.join(out, "CARD-before-" + time.strftime("%Y%m%d-%H%M%S")))
    import shutil
    if info["layout"] == "root-rename": dst = os.path.join(card, "FW" + time.strftime("%d%H%M") + ".bin")
    elif info["layout"] == "stm32f4-folder": dst = os.path.join(card, "STM32F4_UPDATE", os.path.basename(fw))
    else: dst = os.path.join(card, os.path.basename(fw))
    os.makedirs(os.path.dirname(dst), exist_ok=True); shutil.copyfile(fw, dst)
    if sha256(dst) != sha256(fw): raise Stop("The copy on the stick doesn't match: the stick may be failing.")
    with open(os.path.join(out, "HOW-TO-INSTALL.txt"), "w") as f:
        f.write(f"{FAMILIES[model]['name']} firmware, from {url or info['page']}\nSHA-256 of the download: {h}\n\n")
        f.write("\n".join(f"{i}. {s}" for i, s in enumerate(LAYOUT_STEPS[info['layout']], 1)) + "\n")
    fixed(f"firmware laid out in {card}")
    for i, s in enumerate(LAYOUT_STEPS[info["layout"]], 1): note(f"{i}. {s}")

# ------------------------------------------------------------------ serial port, stdlib only
class Serial:
    def __init__(self, port, baud):
        self.port = port; self.buf = b""
        if OS == "Windows": self._open_win(port, baud)
        else: self._open_posix(port, baud)

    def _open_posix(self, port, baud):
        import termios
        self.fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        a = termios.tcgetattr(self.fd)
        speed = getattr(termios, f"B{baud}", None)
        a[0] = 0; a[1] = 0; a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL; a[3] = 0
        if speed is not None: a[4] = a[5] = speed
        a[6][termios.VMIN] = 0; a[6][termios.VTIME] = 0
        try: termios.tcsetattr(self.fd, termios.TCSANOW, a)
        except termios.error: pass
        if speed is None and OS == "Darwin":   # 250000 isn't a termios constant on macOS: IOSSIOSPEED
            import fcntl, struct
            try: fcntl.ioctl(self.fd, 0x80045402, struct.pack("I", baud))
            except OSError: pass
        if speed is None and OS == "Linux":    # same on Linux: termios2 with a free-form speed (BOTHER)
            import fcntl, struct
            try:
                t = list(struct.unpack("4IB19s2I", fcntl.ioctl(self.fd, 0x802C542A, b"\0" * 44)))
                t[2] = t[2] & ~0o10017 | 0o10000; t[6] = t[7] = baud
                fcntl.ioctl(self.fd, 0x402C542B, struct.pack("4IB19s2I", *t))
            except OSError as e: log(f"speed {baud}: {e}")

    def _open_win(self, port, baud):
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True); self.k = k
        k.CreateFileW.restype = wintypes.HANDLE
        h = k.CreateFileW("\\\\.\\" + port, 0xC0000000, 0, None, 3, 0, None)
        if h in (None, wintypes.HANDLE(-1).value): raise OSError("can't open " + port)
        self.h = h
        class DCB(ctypes.Structure):
            _fields_ = [("DCBlength", wintypes.DWORD), ("BaudRate", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("wReserved", wintypes.WORD), ("XonLim", wintypes.WORD), ("XoffLim", wintypes.WORD),
                        ("ByteSize", ctypes.c_ubyte), ("Parity", ctypes.c_ubyte), ("StopBits", ctypes.c_ubyte),
                        ("XonChar", ctypes.c_char), ("XoffChar", ctypes.c_char), ("ErrorChar", ctypes.c_char),
                        ("EofChar", ctypes.c_char), ("EvtChar", ctypes.c_char), ("wReserved1", wintypes.WORD)]
        d = DCB(); d.DCBlength = ctypes.sizeof(DCB); k.GetCommState(h, ctypes.byref(d))
        d.BaudRate = baud; d.ByteSize = 8; d.Parity = 0; d.StopBits = 0; d.flags = 0x1 | 0x10   # binary, DTR on
        k.SetCommState(h, ctypes.byref(d))
        class TO(ctypes.Structure):
            _fields_ = [(n, wintypes.DWORD) for n in ("a", "b", "c", "d", "e")]
        t = TO(0xFFFFFFFF, 0, 0, 0, 2000)   # reads return at once with what is there
        k.SetCommTimeouts(h, ctypes.byref(t))

    def write(self, data):
        if OS == "Windows":
            import ctypes; from ctypes import wintypes
            n = wintypes.DWORD(); self.k.WriteFile(self.h, data, len(data), ctypes.byref(n), None)
        else:
            end = time.time() + 5
            while data:
                try: data = data[os.write(self.fd, data):]
                except BlockingIOError:
                    if time.time() > end: raise OSError("the port doesn't take any data")
                    time.sleep(0.01)

    def _read(self):
        if OS == "Windows":
            import ctypes; from ctypes import wintypes
            b = ctypes.create_string_buffer(4096); n = wintypes.DWORD()
            self.k.ReadFile(self.h, b, 4096, ctypes.byref(n), None); return b.raw[:n.value]
        try: return os.read(self.fd, 4096)
        except (BlockingIOError, InterruptedError): return b""
        except OSError: return b""

    def lines(self, timeout):
        """Yield lines until timeout seconds pass with nothing new (or it never stops talking: 30 s at most)."""
        end = time.time() + timeout; stop = time.time() + max(30, timeout)
        while time.time() < min(end, stop):
            d = self._read()
            if d: self.buf += d; end = time.time() + timeout
            while b"\n" in self.buf:
                l, self.buf = self.buf.split(b"\n", 1)
                yield l.decode("utf-8", "replace").strip()
            if not d: time.sleep(0.02)

    def close(self):
        try:
            if OS == "Windows": self.k.CloseHandle(self.h)
            else: os.close(self.fd)
        except Exception: pass

def built_in_ports():
    """Windows: the serial ports that are part of the PC itself (often COM1). Nothing on a USB cable ever shows up as one of those."""
    out = set()
    try:
        import winreg
        def keys(k): return [winreg.EnumKey(k, i) for i in range(winreg.QueryInfoKey(k)[0])]
        top = r"SYSTEM\CurrentControlSet\Enum\ACPI"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, top) as k: found = [n for n in keys(k) if re.search(r"PNP050|DEV_050", n, re.I)]
        for n in found:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, f"{top}\\{n}") as k: each = keys(k)
            for e in each:
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, f"{top}\\{n}\\{e}\\Device Parameters") as k: out.add(str(winreg.QueryValueEx(k, "PortName")[0]).upper())
                except OSError: pass
    except (ImportError, OSError): pass
    return out

def candidate_ports():
    if OS == "Darwin": pats = ["/dev/cu.usbserial*", "/dev/cu.usbmodem*", "/dev/cu.wchusbserial*", "/dev/cu.SLAB*"]
    elif OS == "Linux": pats = ["/dev/serial/by-id/*", "/dev/ttyUSB*", "/dev/ttyACM*"]
    else:
        import ctypes
        out = []; b = ctypes.create_unicode_buffer(256); own = built_in_ports()
        for i in range(1, 64):
            if f"COM{i}" not in own and ctypes.windll.kernel32.QueryDosDeviceW(f"COM{i}", b, 256): out.append(f"COM{i}")
        return out
    seen, out = set(), []
    for p in pats:
        for d in sorted(glob.glob(p)):
            r = os.path.realpath(d)
            if r not in seen: seen.add(r); out.append(d)
    return out

class Printer:
    """A G-code conversation. Everything the printer says unasked (errors, 'echo:busy') is kept in self.unsolicited."""
    def __init__(self, ser):
        self.ser = ser; self.unsolicited = []; self.transcript = []

    def ask(self, cmd, timeout=4):
        self.ser.write((cmd + "\n").encode()); self.transcript.append(">> " + cmd)
        out = []
        for l in self.ser.lines(timeout):
            if not l: continue
            self.transcript.append(l)
            if l == "ok": return out
            if l.startswith("ok "): return out + [l[3:]]
            if re.match(r"(Error|!!)", l): self.unsolicited.append(l)
            out.append(l)
        return out if out else None

def connect(port=None, baud=None):
    ports = [port] if port else candidate_ports()
    if not ports: raise Stop("Result: no 3D printer found on a USB port. Next: plug the printer's USB cable into this computer, switch the printer on and try again. "
                             "(A charge-only cable won't work, and some printers have USB switched off in their settings.)")
    if not port:
        say("  Don't do this during a print: connecting restarts many printers and would ruin it.")
        say("  Starting in 5 seconds. Press Stop now if it is printing."); time.sleep(5)
    shut = None
    for p in ports:
        say(f"  Trying {p}; up to 12 seconds ...")
        for b in ([baud] if baud else [115200, 250000]):
            try: s = Serial(p, b)
            except OSError as e:
                log(f"open {p}: {e!r}")
                if isinstance(e, PermissionError): shut = "this account isn't allowed to open it. Next: run Unbrick as administrator (sudo)"; warn(f"{p} is there, but this account isn't allowed to open it. Run Unbrick as administrator (sudo), or add yourself to the 'dialout' group and sign in again."); break
                shut = "another program is using it. Next: close Cura, OctoPrint or any other printer program, then try again"
                warn(f"{p} can't be opened (another program such as Cura or OctoPrint may be using it; close it and try again)"); break
            pr = Printer(s)
            boot = []                   # boards restart when the port opens and print a greeting
            for l in s.lines(2.5):
                boot.append(l)
                if len(boot) >= 500: break
            pr.transcript += boot; pr.unsolicited += [l for l in boot if re.match(r"(Error|!!)", l)]
            try: r = pr.ask("M115", 3)
            except OSError as e: log(f"talk {p}: {e!r}"); s.close(); break
            if r is not None and any("FIRMWARE_NAME" in l or "ok" in l for l in r + ["ok"]):
                if any("FIRMWARE_NAME" in l for l in r): return pr, p, b, r
            s.close()
    if shut: raise Stop(f"Result: a USB device is there, but {shut}.")
    raise Stop("Result: a USB device was found, but it didn't answer like a 3D printer. Next: switch the printer off and on and try again; if that fails, try another cable.")

# ------------------------------------------------------------------ explanations
EXPLAIN = [
    (r"MINTEMP", "MINTEMP: the printer reads an impossibly cold temperature, which almost always means the temperature sensor "
     "(thermistor) is unplugged or its wire is broken. Fix: power off, reseat the thermistor plug on the board and at the hot end/bed, check the wire for breaks."),
    (r"MAXTEMP", "MAXTEMP: the printer reads an impossibly hot temperature: the sensor's wires are touching (shorted), or a heater is stuck on. "
     "Fix: power off, check the thermistor wires for a short; if it really was hot, the heater switch (MOSFET) on the board may have failed: pull the plug and don't use the printer until the board is replaced."),
    (r"[Tt]hermal [Rr]unaway", "THERMAL RUNAWAY: the printer heated but the temperature didn't follow. Common causes: the thermistor has fallen out of "
     "its hole in the heater block, a loose heater cartridge, a draught or the part fan blowing on the nozzle. Fix: push the thermistor fully in and "
     "tighten its screw, check the heater cartridge. Do this with the plug out and the printer cold; never switch this protection off, and stay with the printer for the first print afterwards."),
    (r"(?i)heating failed", "Heating failed: the heater couldn't reach the temperature in time: heater cartridge or its wire/plug is broken, or the power supply is weak."),
    (r"[Pp]rinter halted|kill\(\) called|Printer stopped", "The printer stopped itself for safety. It must be switched off and on after the cause is fixed."),
    (r"[Ss]hutdown|MCU .* shutdown", "Klipper shut down: read the reason above, fix it, then FIRMWARE_RESTART."),
]

def temps(lines):
    t = {}
    for l in lines or []:
        for k, v, tgt in re.findall(r"\b(T\d?|B):\s*(-?[\d.]+)\s*/\s*(-?[\d.]+)", l):
            t.setdefault(k, (float(v), float(tgt)))
    return t

def check_temps(t):
    bad = 0
    names = {"T": "nozzle", "T0": "nozzle", "T1": "second nozzle", "B": "bed"}
    if not t: warn("the printer didn't report temperatures"); return 1
    if not any(k.startswith("T") for k in t): warn("the printer didn't report a nozzle temperature, so the nozzle sensor wasn't checked")
    for k, (v, tgt) in t.items():
        n = names.get(k, k)
        if v <= -10:
            found(f"{n} reads {v:.0f} C: that nearly always means an UNPLUGGED or broken temperature sensor (thermistor). "
                  "Pull the plug, then push the sensor's plug back in on the board and at the heater; check the wire."); bad += 1
            worst(1, f"the {n}'s temperature sensor is unplugged or broken", "pull the plug from the wall, let it cool, then push the sensor's plug back in")
        elif v == 0 or v >= 400:
            found(f"{n} reads {v:.0f} C: the sensor is shorted or the board can't read it. If the {n} really is hot, pull the plug from the wall. Then check the sensor's (thermistor's) wires."); bad += 1
            worst(1, f"the {n}'s temperature reading can't be right", "pull the plug from the wall, let it cool, then check the sensor's wires. Don't print until it reads room temperature")
        elif tgt > 0 and v > tgt + 25:
            worst(2, f"the {n} is much hotter than it was asked to be", "watch it now: if the temperature keeps rising, switch off at the wall")
            warn(f"{n} is {v:.0f} C, much hotter than the {tgt:.0f} C asked for: it may be cooling down, or the heater is stuck on. If it keeps rising, switch off at the wall.")
        elif v > 60 and tgt == 0:
            worst(2, f"the {n} is {v:.0f} C while switched off", "check again in 5 minutes. If it isn't cooling down, switch off at the wall")
            warn(f"{n} is {v:.0f} C while switched off: it may be cooling down, or the heater is stuck on. If it keeps rising, switch off at the wall.")
        else: note(f"{n}: {v:.0f} C, sensor working")
    return bad

def check_endstops(lines):
    bad = 0; seen = False; free = []
    for m in [m for l in lines or [] for m in re.finditer(r"(\w+):\s*(TRIGGERED|open)\b", l, re.I)]:   # Klipper puts them all on one line
        seen = True; name, st = m.group(1), m.group(2).lower()
        if "filament" in name.lower():
            # Marlin prints TRIGGERED while there IS filament and open when it has run out (endstops.cpp)
            note(f"filament sensor: {'filament present' if st == 'triggered' else 'no filament in it (normal if none is loaded)'}")
        elif st == "triggered":
            warn(f"{name} is pressed. That is normal if the head or bed is parked against it. If nothing is touching that switch, it is stuck, "
                 "broken or wired wrong: move the head away by hand (printer off), then run the check again: it should say open.")
        else: free.append(name)
    if free: note(f"not pressed: {', '.join(free)} (normal when the head is away from them)")
    if not seen: warn("the printer didn't report its end-stop switches")
    return bad

# ------------------------------------------------------------------ settings backup / restore
SETTING_CMDS = {"M92", "M203", "M201", "M204", "M205", "M206", "M851", "M301", "M304", "M900", "M145", "M200", "M413",
                "M414", "M420", "M907", "M913", "M914", "M906", "M209", "M218", "M306", "M569", "M603", "M593", "M220", "M221", "M666", "M665", "M149"}

def settings_lines(m503):
    out = []
    for l in m503 or []:
        l = re.sub(r"^echo:\s*", "", l).strip()
        if l and l.split()[0] in SETTING_CMDS: out.append(l)
    return out

def is_defaults(m503): return any(re.search(r"EEPROM|error", l, re.I) and "version" in l.lower() for l in m503 or [])
def machine(info): m = re.search(r"MACHINE_TYPE:\s*(.+?)(?:\s+\w+:|$)", info); return m.group(1).strip() if m else ""

def backup_settings(pr, m115, m503):
    d = os.path.join(PRINTER_DIR, "Backups"); os.makedirs(d, exist_ok=True)
    name = re.search(r"MACHINE_TYPE:([^:]+?)(?:\s+\w+:|$)", " ".join(m115 or []))
    tag = re.sub(r"[^A-Za-z0-9-]+", "-", (name.group(1) if name else "printer").strip())[:40]
    if is_defaults((m503 or []) + pr.transcript): tag += "-DEFAULTS"      # the printer lost its settings: never pick this one by itself for a restore
    p = os.path.join(d, f"{tag}-{time.strftime('%Y%m%d-%H%M%S')}.gcode")
    with open(p, "w", encoding="utf-8", errors="replace", newline="\n") as f:
        f.write("; Unbrick backup of the printer's settings (M503). Restore with: printerdoctor.py restore \"" + p + "\"\n")
        f.write("; " + " ".join(m115 or []) + "\n")
        f.write("\n".join(settings_lines(m503)) + "\n")
    return p

def restore(path=None, port=None, baud=None, yes=False):
    d = os.path.join(PRINTER_DIR, "Backups")
    if not path:
        bk = sorted((x for x in glob.glob(os.path.join(glob.escape(d), "*.gcode")) if "-DEFAULTS-" not in os.path.basename(x)), key=os.path.getmtime)
        if not bk: raise Stop("There is no saved settings file on the stick yet. Run the printer check first: it saves them.")
        path = bk[-1]
    note(f"using the saved settings in {path}")
    try:
        with open(path, encoding="utf-8", errors="replace") as f: text = f.read().splitlines()
    except OSError: raise Stop("That settings file can't be opened.")
    cmds = [l.strip() for l in text if l.strip() and not l.startswith(";")]
    cmds = [c for c in cmds if c.split()[0] in SETTING_CMDS]
    if not cmds: raise Stop("That backup holds no settings.")
    pr, p, b, m115 = connect(port, baud)
    was, now = machine(" ".join(l for l in text if l.startswith(";"))), machine(" ".join(m115))
    if was and now and was != now:
        pr.ser.close(); raise Stop(f"Those settings were saved from a '{was}', but this printer is a '{now}'. Another printer's settings can crash the nozzle into the bed or overheat it, so nothing was sent.")
    busy = " ".join(pr.ask("M27", 3) or []); hot = [v for v, tgt in temps(pr.ask("M105", 3)).values() if tgt > 0]
    if hot or re.search(r"SD printing byte", busy, re.I):      # new speeds or a new nozzle height in mid print can crash the nozzle
        pr.ser.close(); raise Stop("Result: the printer is heating or printing, so nothing was sent. Next: wait until it has finished and cooled down, then try again.")
    cur = pr.ask("M503", 6)
    if not settings_lines(cur): pr.ser.close(); raise Stop("The printer didn't list its current settings, so they couldn't be saved first. Nothing was changed.")
    before = backup_settings(pr, m115, cur)
    note(f"the printer's current settings were saved first: {before} (restore that file to undo)")
    failed = []
    for c in cmds:
        r = pr.ask(c, 4)
        if r is None or any(re.search(r"Unknown command|^Error|^!!", l) for l in r): failed.append(c)
        if len(failed) >= 5: break
    if failed:
        for c in failed[:10]: warn(f"the printer didn't accept: {c}")
        pr.ser.close(); raise Stop("Not every setting was accepted, so nothing was stored permanently. Switch the printer off and on to get its old settings back.")
    fixed(f"{len(cmds)} settings from {os.path.basename(path)} sent; they are active now but NOT saved (switching off forgets them)")
    if MODE == "auto" and not yes and not sys.stdin.isatty():
        note("To make them permanent, run this in a terminal: printerdoctor.py restore --yes"); pr.ser.close(); return
    ok = yes
    if not ok:
        try: ok = input("  Type SAVE to store them permanently in the printer (M500), or press Enter to leave them temporary: ").strip() == "SAVE"
        except EOFError: ok = False
    if ok:
        r = pr.ask("M500", 6)
        if r is None or any(re.search(r"Unknown command|^Error|^!!|disabled", l, re.I) for l in r): warn("the printer didn't confirm it stored them. Switch it off and on, then run the check to see which settings it kept.")
        else: fixed("settings stored permanently (M500)")
    else: note("not stored: switching the printer off and on brings the old settings back")
    pr.ser.close()

# ------------------------------------------------------------------ the doctor
def scan(port=None, baud=None):
    say("Printer doctor: talking to the 3D printer on the USB cable"); FOUND.clear()
    say("1 port: looking for the printer")
    pr, p, b, m115 = connect(port, baud)
    note(f"the printer answered on {p}")
    say("2 firmware: asking what the printer runs")
    info = " ".join(m115)
    fwn = re.search(r"FIRMWARE_NAME:\s*(.+?)(?:\s+\w+:|$)", info); mt = re.search(r"MACHINE_TYPE:\s*(.+?)(?:\s+\w+:|$)", info)
    note(f"firmware: {fwn.group(1) if fwn else 'unknown'}; machine: {mt.group(1) if mt else 'unknown'}")
    klipper = "klipper" in info.lower()
    problems = 0
    say("3 settings: saving a copy of the printer's settings to the stick")
    m503 = pr.ask("M503", 6)
    if klipper: note("Klipper keeps its settings in printer.cfg, not in the board: use 'printerdoctor.py klipper' to check it")
    elif settings_lines(m503):
        bk = backup_settings(pr, m115, m503); note(f"settings saved to {bk}")
        if is_defaults((m503 or []) + pr.transcript):
            worst(3, "the printer has lost its own settings and is using factory ones", "restore an older backup with Undo if you have one; otherwise set the Z-offset and levelling again before you print")
            warn("the printer says its stored settings don't match its firmware, so it is using factory defaults. The copy just saved holds those defaults, not your own settings. "
                 "If you have an older backup in Printer/Backups, restore that one; otherwise set the Z-offset and levelling again before you print.")
    else: warn("the printer didn't list its settings (M503 may be switched off in this firmware)")
    say("4 heaters: reading the temperatures")
    problems += check_temps(temps(pr.ask("M105", 3)))
    say("5 switches: reading the end-stops")
    problems += check_endstops(pr.ask("M119", 3))
    say("6 errors: anything the printer reported by itself")
    errs = list(dict.fromkeys(pr.unsolicited))
    for e in errs:
        found(f"the printer said: {e}")
        for rx, why in EXPLAIN:
            if re.search(rx, e):
                note(why)
                if re.search(r"MAXTEMP|runaway", e, re.I): worst(0, "the printer stopped because its heating went wrong" if "MAXTEMP" not in e else "the printer read a dangerously high temperature", "pull the plug from the wall, let it cool, then check the heater and its sensor as described above. Don't leave it alone on the first print afterwards")
                elif re.search(r"MINTEMP|heating failed", e, re.I): worst(1, "the printer can't heat safely", "pull the plug from the wall, let it cool, then check the heater and its sensor's plugs")
                else: worst(4, "the printer stopped itself for safety", "find the cause above, then switch it off and on")
                break
        else: worst(4, f"the printer reported an error ({e[:80]})", "look that message up for your model, then switch the printer off and on")
    problems += len(errs)
    if not errs: note("no errors reported")
    log("transcript:\n" + "\n".join(pr.transcript))
    pr.ser.close()
    say()
    if MODE == "auto": write_selftests(); say()
    result("no fault found in its sensors and switches (this can't test loose parts or wiring under load). Next: " + ("print the self-test file for your model and compare it with Guide/Printers.md."
           if MODE == "auto" else "press Fix to put a test print on the stick; Guide/Printers.md shows how to read it."))
    return problems

def klipper_cmd(argv):
    import subprocess
    return subprocess.call([sys.executable, os.path.join(HERE, "fixers", "gadgets", "gadgets.py"), "klipper", *argv])

def opt(argv, name):
    if name in argv:
        i = argv.index(name)
        if i + 1 < len(argv): v = argv[i + 1]; del argv[i:i + 2]; return v
        del argv[i]
    return None

def main(argv):
    argv = list(argv); cmd = argv.pop(0) if argv and not argv[0].startswith("-") else "scan"
    port, baud = opt(argv, "--port") or os.environ.get("PRINTER_PORT"), opt(argv, "--baud")
    baud = int(baud) if baud and baud.isdigit() else None
    if cmd == "scan": return 1 if scan(port, baud) else 0
    if cmd in ("selftest-files", "selftest"): write_selftests(); return 0
    if cmd == "models":
        for k, f in FAMILIES.items(): say(f"  {k:16} {f['name']} ({f['fw']}, bed {f['bed'][0]}x{f['bed'][1]}x{f['bed'][2]} mm)")
        return 0
    if cmd == "prepare-firmware":
        f, u, h = opt(argv, "--file"), opt(argv, "--url"), opt(argv, "--sha256")
        if not argv: raise Stop("Say which printer: printerdoctor.py prepare-firmware <model> (see: printerdoctor.py models)")
        prepare_firmware(argv[0], f, u, h); return 0
    if cmd in ("restore", "undo"):
        yes = "--yes" in argv; argv = [a for a in argv if a != "--yes"]
        restore(argv[0] if argv else None, port, baud, yes); return 0
    if cmd == "klipper": return klipper_cmd(argv)
    say(__doc__); return 2

if __name__ == "__main__":
    try: sys.exit(main(sys.argv[1:]))
    except Stop as e: say(("" if str(e).startswith("Result:") else "  ") + str(e)); sys.exit(1)
    except KeyboardInterrupt: say("  Stopped."); sys.exit(130)
    except Exception:
        log(traceback.format_exc()); say(f"  Something unexpected went wrong. Details are in {LOG}"); sys.exit(1)
