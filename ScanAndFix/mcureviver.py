#!/usr/bin/env python3
"""Unbrick microcontroller reviver: an ESP32 / ESP32-S2 / S3 / C3, an Arduino Uno / Nano / Mega / Leonardo or a
Raspberry Pi Pico (RP2040 / RP2350) that "won't upload", "isn't found" or "does nothing", brought back over USB.

A board is almost never really dead: its first program (the bootloader) lives in memory that uploads don't touch.
The reviver works in layers and stops at the first one that answers:
  1 usb         is the board (or its USB-serial chip) seen at all? found by its USB maker/model number
  2 port        does it have a serial port, and is the port free (not held by the Arduino IDE or a serial monitor)?
  3 bootloader  does the board's first program answer? (ESP ROM sync, Arduino STK500 / Caterina, Pico drive)
  4 chip        which chip is it really, and what does it say about itself? (chip type, MAC, signature)
  5 test        put a known-good "hello / blink" program on it to prove the board works
MODE=scan explains only and never opens a port (that would restart the board). MODE=auto opens it, saves the board's current program to the stick (so it can be put back)
and wakes the board back into its normal program, then tests again. Changing what is on the board is never
automatic; each needs a typed word:
  mcureviver.py flash-test [PORT|DRIVE] --confirm FLASH   put the known-good test program on (old one saved first)
  mcureviver.py erase [PORT|DRIVE] --confirm ERASE        wipe the board's memory (old one saved first)
    (if the old program can't be saved, both stop and say so; adding --no-backup goes ahead without a copy)
  mcureviver.py undo [PORT|DRIVE] --confirm RESTORE       put the saved program back
  mcureviver.py doctor | info [PORT]                      list what is plugged in; no port is opened
  mcureviver.py doctor [PORT] --restart-board             closer look: RESTARTS whatever is on the port
"""
import os, sys, re, json, glob, time, shutil, struct, hashlib, platform, subprocess, traceback, urllib.request, urllib.parse

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
HOME = os.environ.get("UNBRICK_HOME") or os.path.expanduser("~")     # the app may run this as admin: "~" would be the admin's
REPORTS = os.path.join(STICK, "Reports") if os.access(STICK, os.W_OK) else os.path.join(HOME, ".unbrick")
LOG = os.path.join(REPORTS, "mcureviver.log"); BACKUPS = os.path.join(REPORTS, "mcu-backups")
FW = os.path.join(HERE, "fixers", "mcu", "firmware")            # known-good test programs built for the stick
DL = os.path.join(STICK, "Tools", "MCU")                         # official downloads land here
sys.path.insert(0, HERE)

def say(s=""): print(s, flush=True)
def note(s): say(f"  - {s}")
def found(s): say(f"  PROBLEM {s}")
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
def log(s):
    try:
        os.makedirs(REPORTS, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f: f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + s + "\n")
    except OSError: pass
class Stop(Exception): pass

# ------------------------------------------------------------------ 1 usb: who is plugged in
BOARDS = {   # (vid, pid or None for any) -> (family, plain name)
    ("303a", "1001"): ("esp", "Espressif ESP32-S3 / C3 (built-in USB)"), ("303a", "0002"): ("esp", "Espressif ESP32-S2 (built-in USB, download mode)"),
    ("303a", None): ("esp", "Espressif board"),
    ("1a86", "7523"): ("serial", "CH340 USB-serial chip (cheap Nano clone, ESP32 dev board)"), ("1a86", "55d4"): ("serial", "CH9102 USB-serial chip (ESP32 dev board)"),
    ("10c4", "ea60"): ("serial", "CP210x USB-serial chip (most ESP32 dev boards)"),
    ("0403", None): ("serial", "FTDI USB-serial chip (old Nano, Pro Mini adapter)"),
    ("2341", "0043"): ("avr", "Arduino Uno"), ("2341", "0001"): ("avr", "Arduino Uno"), ("2341", "0243"): ("avr", "Arduino Uno"),
    ("2341", "0010"): ("avr2", "Arduino Mega 2560"), ("2341", "0042"): ("avr2", "Arduino Mega 2560"),
    ("2341", "8036"): ("leo", "Arduino Leonardo"), ("2341", "0036"): ("leo", "Arduino Leonardo (in its bootloader now)"),
    ("2341", "8037"): ("leo", "Arduino Micro"), ("2341", "0037"): ("leo", "Arduino Micro (in its bootloader now)"),
    ("2341", None): ("avr", "Arduino board"), ("2a03", None): ("avr", "Arduino board (arduino.org)"),
    ("2e8a", "0003"): ("rp2", "Raspberry Pi RP2040 in BOOTSEL mode"), ("2e8a", "000f"): ("rp2", "Raspberry Pi RP2350 in BOOTSEL mode"),
    ("2e8a", "0005"): ("rp2run", "Raspberry Pi Pico running MicroPython"), ("2e8a", "000a"): ("rp2run", "Raspberry Pi Pico running a program"),
    ("2e8a", None): ("rp2run", "Raspberry Pi Pico running a program"),
}
def classify(vid, pid):
    vid, pid = vid.lower(), pid.lower()
    return BOARDS.get((vid, pid)) or BOARDS.get((vid, None))

def usb_devices():
    """[(vid, pid, name)] of everything on USB. MCU_FAKE_USB='[["2e8a","0003","x"]]' replaces it for tests."""
    if os.environ.get("MCU_FAKE_USB"): return [tuple(d) for d in json.loads(os.environ["MCU_FAKE_USB"])]
    out = []
    try:
        if OS == "Darwin":
            t = subprocess.run(["ioreg", "-p", "IOUSB", "-l", "-w0"], capture_output=True, text=True, timeout=20).stdout
            for blk in re.split(r"\+-o ", t):
                v = re.search(r'"idVendor" = (\d+)', blk); p = re.search(r'"idProduct" = (\d+)', blk)
                n = re.search(r'"USB Product Name" = "([^"]*)"', blk)
                if v and p: out.append(("%04x" % int(v.group(1)), "%04x" % int(p.group(1)), n.group(1) if n else ""))
        elif OS == "Linux":
            for d in glob.glob("/sys/bus/usb/devices/*/idVendor"):
                b = os.path.dirname(d); rd = lambda f: open(os.path.join(b, f)).read().strip() if os.path.exists(os.path.join(b, f)) else ""
                out.append((rd("idVendor"), rd("idProduct"), rd("product")))
        else:
            t = subprocess.run(["powershell", "-NoProfile", "-Command",
                                "Get-PnpDevice -PresentOnly | ForEach-Object { $_.InstanceId + '|' + $_.FriendlyName + '|' + $_.Status }"],
                               capture_output=True, text=True, timeout=60).stdout
            for l in t.splitlines():
                m = re.search(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", l, re.I)
                if m: out.append((m.group(1).lower(), m.group(2).lower(), l.split("|")[1] if "|" in l else ""))
    except Exception: log("usb listing failed:\n" + traceback.format_exc())
    return list(dict.fromkeys(out))

# ------------------------------------------------------------------ 2 port
def ports():
    if os.environ.get("MCU_FAKE_PORTS") is not None: return [p for p in os.environ["MCU_FAKE_PORTS"].split(",") if p]
    try:
        from printerdoctor import candidate_ports
        return candidate_ports()
    except Exception: log("ports:\n" + traceback.format_exc()); return []

def port_busy(port):
    """The program holding the port, "" if none does, None if this computer can't tell."""
    if OS == "Windows" or not shutil.which("lsof"): return None
    try:
        r = subprocess.run(["lsof", "-t", port], capture_output=True, text=True, timeout=10)
        pids = [x for x in r.stdout.split() if x != str(os.getpid())]
        if not pids: return ""
        n = subprocess.run(["ps", "-o", "comm=", "-p", pids[0]], capture_output=True, text=True, timeout=5).stdout.strip()
        return os.path.basename(n) or "another program"
    except Exception: return None

def open_serial(port, baud):
    from printerdoctor import Serial
    s = Serial(port, baud)
    def lines(dtr=None, rts=None):   # DTR/RTS wires: how a PC resets a board into its bootloader
        try:
            if OS == "Windows":
                if dtr is not None: s.k.EscapeCommFunction(s.h, 5 if dtr else 6)
                if rts is not None: s.k.EscapeCommFunction(s.h, 3 if rts else 4)
            else:
                import fcntl, termios
                for on, bit in ((dtr, termios.TIOCM_DTR), (rts, termios.TIOCM_RTS)):
                    if on is not None: fcntl.ioctl(s.fd, termios.TIOCMBIS if on else termios.TIOCMBIC, struct.pack("I", bit))
        except Exception: pass   # a pty or an adapter without those wires: the user presses the buttons instead
    def read(n, timeout):
        end = time.time() + timeout
        while len(s.buf) < n and time.time() < end:
            d = s._read()
            if d: s.buf += d
            else: time.sleep(0.005)
        r, s.buf = s.buf[:n], s.buf[n:]; return r
    def drain(): time.sleep(0.05); s._read(); s.buf = b""
    s.set_lines, s.readn, s.drain = lines, read, drain
    return s

# ------------------------------------------------------------------ 3/4 ESP ROM bootloader (SLIP), stdlib only
ESP_MAGIC = {0xfff0c101: "ESP8266", 0x00f01d83: "ESP32", 0x000007c6: "ESP32-S2", 0x00000009: "ESP32-S3",
             0x6921506f: "ESP32-C3", 0x1b31506f: "ESP32-C3", 0x4881606f: "ESP32-C3", 0x4361606f: "ESP32-C3",
             0x2ce0806f: "ESP32-C6", 0x6f51306f: "ESP32-C2", 0x7c41a06f: "ESP32-C2", 0xd7b73e80: "ESP32-H2"}
ESP_CHIP_ID = {0: "ESP32", 2: "ESP32-S2", 9: "ESP32-S3", 5: "ESP32-C3", 12: "ESP32-C2", 13: "ESP32-C6", 16: "ESP32-H2", 18: "ESP32-P4"}
def slip(b): return b"\xc0" + b.replace(b"\xdb", b"\xdb\xdd").replace(b"\xc0", b"\xdb\xdc") + b"\xc0"
def unslip(b): return b.replace(b"\xdb\xdc", b"\xc0").replace(b"\xdb\xdd", b"\xdb")

class EspRom:
    def __init__(self, s): self.s = s
    def frame(self, timeout):
        end = time.time() + timeout; buf = b""
        while time.time() < end:
            c = self.s.readn(1, max(0.01, end - time.time()))
            if not c: continue
            if c == b"\xc0":
                if buf: return unslip(buf)
                continue
            buf += c
        return None
    def cmd(self, op, data=b"", chk=0, timeout=1.0):
        self.s.write(slip(struct.pack("<BBHI", 0, op, len(data), chk) + data))
        end = time.time() + timeout
        while time.time() < end:
            f = self.frame(end - time.time())
            if f and len(f) >= 8 and f[0] == 1 and f[1] == op:
                val = struct.unpack("<I", f[4:8])[0]; body = f[8:]
                sl = 2 if len(body) in (2, 18) else 4          # ESP8266 ROM sends 2 status bytes, ESP32 family 4
                if len(body) >= sl and body[-sl] != 0: raise Stop(f"the board refused command {op:#x}")
                return val, body[:-sl] if len(body) >= sl else body
        return None
    def sync(self, tries=7):
        for _ in range(tries):
            self.s.drain()
            if self.cmd(0x08, b"\x07\x07\x12\x20" + b"\x55" * 32, timeout=0.3):
                time.sleep(0.05); self.s.drain(); return True
        return False
    def reg(self, addr):
        r = self.cmd(0x0A, struct.pack("<I", addr))
        if not r: raise Stop("the board stopped answering")
        return r[0]
    def chip(self):
        r = None
        try: r = self.cmd(0x14, timeout=0.5)   # GET_SECURITY_INFO: newer chips say their id directly
        except Stop: pass
        if r and len(r[1]) >= 16:
            cid = struct.unpack("<I", r[1][12:16])[0]
            if cid in ESP_CHIP_ID: return ESP_CHIP_ID[cid]
        return ESP_MAGIC.get(self.reg(0x40001000), "unknown Espressif chip")
    def mac(self, chip):
        base = {"ESP32": 0x3FF5A004, "ESP32-S2": 0x3F41A044, "ESP32-S3": 0x60007044, "ESP32-C3": 0x60008844}.get(chip)
        if not base: return None
        lo, hi = self.reg(base), self.reg(base + 4)
        b = struct.pack(">II", hi, lo)[2:] if chip == "ESP32" else struct.pack(">II", hi & 0xFFFF, lo)[2:]
        return ":".join("%02x" % x for x in b)

def esp_reset_to_boot(s):
    """The classic auto-reset circuit on dev boards: EN low, then IO0 low while EN comes back up."""
    s.set_lines(dtr=False, rts=True); time.sleep(0.1)
    s.set_lines(dtr=True, rts=False); time.sleep(0.05)
    s.set_lines(dtr=False)
def esp_reset_run(s): s.set_lines(dtr=False, rts=True); time.sleep(0.1); s.set_lines(rts=False)

def esp_probe(port, wake=False):
    """wake: start the board's own program again afterwards, so a check doesn't leave it sitting in its bootloader."""
    s = open_serial(port, 115200)
    try:
        esp_reset_to_boot(s); rom = EspRom(s)
        if not rom.sync(): return None
        chip = rom.chip()
        try: mac = rom.mac(chip)
        except Stop: mac = None
        return {"chip": chip, "mac": mac}
    finally:
        if wake: esp_reset_run(s)
        s.close()

# ------------------------------------------------------------------ 3/4 Arduino bootloaders
def stk500v1(port):
    """Uno (optiboot 115200) and Nano (old bootloader 57600): reset with DTR, then STK500 'get in sync'."""
    for baud in (115200, 57600):
        s = open_serial(port, baud)
        try:
            for _ in range(2):
                s.set_lines(dtr=False, rts=False); time.sleep(0.05); s.set_lines(dtr=True, rts=True); time.sleep(0.12); s.drain()
                for _ in range(5):
                    s.write(b"\x30\x20")
                    if s.readn(2, 0.25) == b"\x14\x10":
                        s.write(b"\x75\x20"); r = s.readn(5, 0.5)
                        sig = r[1:4].hex() if len(r) == 5 and r[0] == 0x14 else None
                        s.write(b"\x51\x20"); s.readn(2, 0.3)   # leave the bootloader: the sketch starts again
                        return {"baud": baud, "signature": sig, "chip": AVR_SIG.get(sig, "unknown AVR chip")}
        finally: s.close()
    return None
AVR_SIG = {"1e950f": "ATmega328P", "1e9514": "ATmega328", "1e9587": "ATmega32U4", "1e9801": "ATmega2560", "1e9406": "ATmega168"}

def stk500v2(port):
    """Mega 2560: the bootloader speaks STK500 version 2 at 115200; SIGN_ON answers 'AVRISP_2'."""
    s = open_serial(port, 115200)
    try:
        s.set_lines(dtr=False, rts=False); time.sleep(0.05); s.set_lines(dtr=True, rts=True); time.sleep(0.12); s.drain()
        body = b"\x01"; m = b"\x1b\x01" + struct.pack(">H", len(body)) + b"\x0e" + body
        ck = 0
        for x in m: ck ^= x
        for _ in range(5):
            s.write(m + bytes([ck])); r = s.readn(5 + 11 + 1, 0.4)
            if b"AVRISP" in r: return {"baud": 115200, "chip": "ATmega2560", "signature": None}
        return None
    finally: s.close()

def caterina(port):
    """Leonardo / Micro: opening the port at 1200 baud asks the board to jump to its bootloader for 8 seconds;
    the bootloader then appears as a new port and answers 'CATERIN' to the AVR109 'S' command."""
    before = set(ports())
    try: open_serial(port, 1200).close()
    except OSError: pass
    end = time.time() + 6; new = port
    while time.time() < end:
        now = set(ports()); add = now - before
        if add: new = sorted(add)[0]; break
        time.sleep(0.25)
    try:
        s = open_serial(new, 57600)
        try:
            s.drain(); s.write(b"S"); r = s.readn(7, 1.0)
            if r.startswith(b"CATERIN"):
                s.write(b"E"); s.readn(1, 0.3)     # exit bootloader: the sketch starts again
                return {"port": new, "chip": "ATmega32U4"}
        finally: s.close()
    except OSError: pass
    return None

# ------------------------------------------------------------------ Pico: the RPI-RP2 drive
def rp2_drives():
    if os.environ.get("MCU_RP2_DIR"): return [d for d in os.environ["MCU_RP2_DIR"].split(os.pathsep) if os.path.isdir(d)]
    c = []
    if OS == "Darwin": c = glob.glob("/Volumes/RPI-RP2*") + glob.glob("/Volumes/RP2350*")
    elif OS == "Linux": c = glob.glob("/media/*/RPI-RP2*") + glob.glob("/run/media/*/RPI-RP2*") + glob.glob("/media/*/RP2350*") + glob.glob("/run/media/*/RP2350*")
    else: c = [f"{chr(l)}:\\" for l in range(68, 91) if os.path.exists(f"{chr(l)}:\\INFO_UF2.TXT")]
    return [d for d in c if is_rp2(d)]

def is_rp2(d):
    """A real Pico drive. Other boards (Adafruit, micro:bit-like) also have an INFO_UF2.TXT, and need other firmware."""
    try:
        with open(os.path.join(d, "INFO_UF2.TXT"), errors="replace") as f: t = f.read()
    except OSError: return False
    return bool(re.search(r"RPI-RP2|RP2350|Raspberry Pi RP2", t))

def rp2_info(d):
    try:
        with open(os.path.join(d, "INFO_UF2.TXT"), errors="replace") as f: t = f.read()
    except OSError: t = ""
    board = re.search(r"Board-ID:\s*(\S+)", t); model = re.search(r"Model:\s*(.+)", t)
    return {"board": board.group(1) if board else "?", "model": model.group(1).strip() if model else "Raspberry Pi RP2",
            "rp2350": "RP2350" in t or "RP2350" in d}

UF2_MAGIC = (0x0A324655, 0x9E5D5157)
def uf2_ok(path):
    try:
        with open(path, "rb") as f: h = f.read(512)
        a, b = struct.unpack("<II", h[:8]); size = os.path.getsize(path)   # every block is 512 bytes and says how many there are
        return len(h) == 512 and (a, b) == UF2_MAGIC and h[-4:] == b"\x30\x6f\xb1\x0a" and size % 512 == 0 and size >= 512 * struct.unpack("<I", h[24:28])[0]
    except (OSError, struct.error): return False

OFFICIAL = {"datasheets.raspberrypi.com", "github.com", "objects.githubusercontent.com", "downloads.arduino.cc"}
RP2_FILES = {"nuke": "https://datasheets.raspberrypi.com/soft/flash_nuke.uf2", "blink": "https://datasheets.raspberrypi.com/soft/blink.uf2"}
def official_get(name, url):
    os.makedirs(DL, exist_ok=True); dst = os.path.join(DL, os.path.basename(url))
    if os.path.exists(dst) and uf2_ok(dst): return dst
    if urllib.parse.urlparse(url).hostname not in OFFICIAL: raise Stop("That download isn't from an official site. Stopped.")
    say(f"  downloading {os.path.basename(url)} from the official Raspberry Pi site...")
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            if urllib.parse.urlparse(r.geturl()).hostname not in OFFICIAL: raise Stop("The download was redirected away from the official site. Stopped.")
            data = r.read()
    except Stop: raise
    except Exception as e:
        log(f"download {url}: {e!r}")
        raise Stop(f"Couldn't download {os.path.basename(url)} (no internet?). Put it in {DL} by hand from {url}")
    open(dst + ".part", "wb").write(data)
    if not uf2_ok(dst + ".part"): os.remove(dst + ".part"); raise Stop("The downloaded file isn't a Pico program. Stopped.")
    os.replace(dst + ".part", dst); log(f"downloaded {url} sha256={hashlib.sha256(data).hexdigest()}"); return dst

def rp2_backup(d):
    """The RPI-RP2 drive offers the whole memory as CURRENT.UF2: copying it off is a full backup."""
    src = os.path.join(d, "CURRENT.UF2")
    if not os.path.exists(src): return None
    os.makedirs(BACKUPS, exist_ok=True); dst = os.path.join(BACKUPS, time.strftime("pico-%Y%m%d-%H%M%S.uf2"))
    shutil.copyfile(src, dst)
    if not uf2_ok(dst): return None
    save_state({"kind": "rp2", "file": dst}); return dst

def rp2_send(d, uf2):
    if not uf2_ok(uf2): raise Stop("That file isn't a Pico program (.uf2). Nothing was copied.")
    shutil.copyfile(uf2, os.path.join(d, os.path.basename(uf2)))   # the board restarts by itself when the copy ends

# ------------------------------------------------------------------ undo state
STATE = os.path.join(REPORTS, "mcureviver-undo.json")
def save_state(x):
    os.makedirs(REPORTS, exist_ok=True); st = load_state(); st.append({**x, "time": time.strftime("%Y-%m-%d %H:%M:%S")})
    with open(STATE + ".new", "w") as f: json.dump(st[-20:], f, indent=1)     # written beside it first: a stick pulled out halfway must not cost the undo
    os.replace(STATE + ".new", STATE)
def load_state():
    try:
        with open(STATE) as f: return json.load(f)
    except (OSError, ValueError): return []

# ------------------------------------------------------------------ esptool / avrdude when present (for writing)
def esptool():
    for c in (["esptool.py"], ["esptool"]):
        if shutil.which(c[0]): return c
    for p in glob.glob(os.path.join(STICK, "Tools", "*", "esptool*", "esptool.py")) + glob.glob(os.path.join(HOME, ".platformio/packages/tool-esptoolpy/esptool.py")):
        return [sys.executable, p]
    try:
        import importlib.util
        if importlib.util.find_spec("esptool"): return [sys.executable, "-m", "esptool"]
    except Exception: pass
    return None

def esp_run(args, t=600):
    et = esptool()
    if not et: raise Stop("Writing to an ESP board needs Espressif's esptool. Install it with:  python3 -m pip install esptool  (Espressif's official tool), then try again.")
    r = subprocess.run(et + args, capture_output=True, text=True, timeout=t, errors="replace"); log(" ".join(args) + "\n" + r.stdout + r.stderr)
    if r.returncode: raise Stop("esptool couldn't finish (details in Reports/mcureviver.log). Hold BOOT, tap RESET (EN), let go of BOOT, and try again.")
    return r.stdout

ESP_FLASH = {"ESP32": 0x1000, "ESP32-S2": 0x1000, "ESP32-S3": 0x0, "ESP32-C3": 0x0}
def esp_firmware(chip):
    d = os.path.join(FW, chip.lower().replace("-", ""))
    parts = [(ESP_FLASH.get(chip, 0), "bootloader.bin"), (0x8000, "partitions.bin"), (0xe000, "boot_app0.bin"), (0x10000, "firmware.bin")]
    if not all(os.path.exists(os.path.join(d, f)) for _, f in parts): return None
    return [x for o, f in parts for x in (hex(o), os.path.join(d, f))]

def esp_backup(port, chip, mac=None):
    os.makedirs(BACKUPS, exist_ok=True); dst = os.path.join(BACKUPS, time.strftime(f"{chip.lower()}-%Y%m%d-%H%M%S.bin"))
    say("  saving the board's whole memory to the stick first. About 2 minutes for most boards, up to 8 for big ones. Leave it plugged in...")
    esp_run(["--port", port, "--baud", "460800", "read_flash", "0", "ALL", dst], 1200)
    if not os.path.isfile(dst) or os.path.getsize(dst) < 1 << 18: raise Stop("The board's memory couldn't be saved, so nothing on it was changed.")
    save_state({"kind": "esp", "file": dst, "chip": chip, "mac": mac}); return dst

# ------------------------------------------------------------------ the doctor
def help_bootloader(fam):
    return {"esp": "ESP boards: hold the BOOT button (sometimes IO0), plug the cable in (or tap RESET / EN), then let go. It is now in download mode and stays there.",
            "serial": "Hold the board's BOOT button while plugging in. Arduino Uno / Nano clones need no button: their bootloader runs for a second after every reset.",
            "avr": "Uno / Nano / Mega: the bootloader runs for about a second after reset; uploading resets the board by itself. If it never answers, the bootloader is gone and needs re-burning with a programmer (see below).",
            "avr2": "Mega: the bootloader runs for about a second after reset; uploading resets the board by itself.",
            "leo": "Leonardo / Micro: double-tap the RESET button. The LED pulses for 8 seconds and a new port appears: upload during those 8 seconds.",
            "rp2run": "Pico: unplug it, hold the BOOTSEL button, plug it back in, then let go. A drive called RPI-RP2 (RP2350 on a Pico 2) appears.",
            "rp2": "The Pico is already in BOOTSEL mode: it shows up as a drive called RPI-RP2."}[fam]

REBURN = ("If the board never answers its bootloader, the bootloader itself is gone (it happens after a bad fuse write or a "
          "failed upload through a programmer). It can't be fixed over USB: you need a second Arduino (File > Examples > "
          "ArduinoISP) or a USBasp programmer wired to the 6-pin ICSP header, then Tools > Burn Bootloader in the Arduino IDE.")

def doctor(target=None, closer=False):
    """closer: may open the ports, which restarts whatever is on them. Without it (a check) no port is touched."""
    closer = closer or MODE == "auto"
    say("Microcontroller reviver: " + ("checking and waking boards" if MODE == "auto" else "checking only, nothing is changed"))
    say("\n[1/5] USB: is the board seen at all?")
    seen = [(v, p, n, classify(v, p)) for v, p, n in usb_devices()]
    boards = [x for x in seen if x[3]]
    for v, p, n, (fam, name) in boards: note(f"{name}  ({v}:{p}{', ' + n if n else ''})")
    drives = rp2_drives()
    if not boards and not drives:
        found("No microcontroller is seen on USB.")
        note("Try another cable: many USB cables only charge and have no data wires. This is the most common cause.")
        note("Plug straight into the computer, not a hub. Try another USB port.")
        note("If the board's power LED is off too, the board isn't getting power (or a short is pulling it down: unplug wires).")
        note("To force the board's bootloader: ESP hold BOOT while plugging in; Pico hold BOOTSEL while plugging in; Leonardo double-tap RESET.")
        if OS == "Windows": note("Windows: a CH340 or CP210x board with a yellow mark in Device Manager needs the maker's driver (wch.cn or silabs.com).")
        say("\nNext: plug the board straight into the computer with a different USB cable, then press Check again."); return 1
    say("\n[2/5] Port: does it have a way to talk, and is it free?")
    pl = [target] if target and not os.path.isdir(target) else ports()
    for p in pl:
        b = port_busy(p)
        if b: found(f"{p} is held open by {b}. Close its serial monitor (or the Arduino IDE) and try again: only one program can use a port.")
        else: note(f"port {p} is there" + (" and free" if b == "" else ". Close the Arduino IDE and any serial monitor first: only one program can use it."))
    locked = OS == "Linux" and bool(pl) and os.path.exists(pl[0]) and not os.access(pl[0], os.R_OK | os.W_OK)
    if locked:
        found(f"This user can't open {pl[0]}. Fix: sudo usermod -aG dialout $USER  then log out and back in.")
    if not pl and not drives:
        fams = {x[3][0] for x in boards}
        if fams <= {"rp2run"}: note("The Pico is running a program and has no port to talk on. That is normal for a C program.")
        else: found("The board is on USB but got no port: its driver is missing (CH340: wch.cn, CP210x: silabs.com).")
    say("\n[3/5] Bootloader: does the board's first program answer?")
    if pl and closer:
        say("  WARNING: this opens " + ", ".join(pl) + " now, which RESTARTS whatever is connected there. A 3D printer or other machine in the middle of a job would stop.")
    elif pl:
        say("  Not looked at: opening a port restarts whatever is connected there, and would stop a 3D print or other running job.")
        note("If nothing plugged in is busy, press Fix, or run:  mcureviver.py doctor --restart-board")
    say("  How it works: the bootloader sits in memory that uploads never touch; if it answers, the board can always be revived.")
    results = []
    fams = {x[3][0] for x in boards}
    for d in drives:
        i = rp2_info(d); results.append(("rp2", d, i)); note(f"{i['model']} answers as drive {d} (board {i['board']}): fully revivable.")
    for p in pl if closer else []:
        if port_busy(p): continue
        r = None
        try:
            if fams & {"esp", "serial"} or not fams:
                r = esp_probe(p, wake=True)
                if r: results.append(("esp", p, r)); note(f"{p}: Espressif ROM bootloader answered."); continue
            if fams & {"leo"}:
                r = caterina(p)
                if r: results.append(("leo", r["port"], r)); note(f"{p}: Leonardo bootloader answered."); continue
            if fams & {"avr2"}:
                r = stk500v2(p)
                if r: results.append(("avr2", p, r)); note(f"{p}: Mega bootloader answered."); continue
            if fams & {"avr", "serial"} or not fams:
                r = stk500v1(p)
                if r: results.append(("avr", p, r)); note(f"{p}: Arduino bootloader answered at {r['baud']} baud" + (" (old Nano bootloader: pick 'ATmega328P (Old Bootloader)' in the IDE)" if r["baud"] == 57600 else "") + "."); continue
        except OSError as e: log(f"{p}: {e!r}"); found(f"{p} couldn't be opened ({e.strerror or 'busy'})."); continue
        except Stop as e: found(str(e)); continue
        found(f"{p}: nothing answered.")
        for fam in sorted(fams) or ["serial"]: note(help_bootloader(fam))
        if fams & {"avr", "avr2", "leo"}: note(REBURN)
    for f in sorted(fams & {"rp2run"}):
        if not drives: note(help_bootloader(f))
    if not results:
        busy = [p for p in pl if port_busy(p)]
        say("\nNext: " + ("close the Arduino IDE or serial monitor that is using the port, then try again." if busy else
                         "give yourself permission to use the port with the line above, log out and back in, then press Check again." if locked else
                         "put the board in its bootloader with the button steps above, then press Fix again." if pl and closer else
                         "the computer sees your board and its port, so the cable and driver are fine. Press Fix to ask the board itself. That restarts it." if pl else
                         "the Pico is alive and running its own program. To load a new one, use the BOOTSEL button as described above." if fams <= {"rp2run"} else
                         "install the driver named above, then plug the board in again."))
        return 0 if (pl and not closer and not busy) or fams <= {"rp2run"} else 1
    say("\n[4/5] Chip: what is it really?")
    for kind, where, r in results:
        if kind == "esp": note(f"{where}: {r['chip']}" + (f", MAC {r['mac']}" if r.get("mac") else ""))
        elif kind == "rp2": note(f"{where}: {'RP2350 (Pico 2)' if r['rp2350'] else 'RP2040 (Pico)'}")
        else: note(f"{where}: {r['chip']}" + (f" (signature {r['signature']})" if r.get("signature") else ""))
        if kind == "avr" and r.get("chip") == "ATmega168": note("This is an older ATmega168 Nano: pick 'ATmega168' under Tools > Processor.")
    say("\n[5/5] What you can do with it now")
    for kind, where, r in results:
        if MODE == "auto":
            try:
                if kind == "rp2":
                    b = rp2_backup(where)
                    if b: fixed(f"saved the Pico's current program to {b} (undo puts it back)")
                    else: note("This Pico doesn't let its program be copied off this way, so it was not saved. Nothing on it was changed.")
                elif kind == "esp" and esptool():
                    b = esp_backup(where, r["chip"], r.get("mac")); fixed(f"saved the board's memory to {b} (undo puts it back)")
                    s = open_serial(where, 115200); esp_reset_run(s); s.close(); fixed("woke the board back into its own program")
                elif kind == "esp": note("Install esptool (python3 -m pip install esptool) so the board's memory can be saved before any change.")
            except Stop as e: found(str(e))
            except Exception: log(traceback.format_exc()); found("Saving the board's program didn't work (details in Reports/mcureviver.log).")
            if kind == "esp" and not esptool():
                try:
                    s = open_serial(where, 115200); esp_reset_run(s); s.close()
                    again = esp_probe(where, wake=True); note("re-test: the bootloader still answers" if again else "re-test: board restarted into its own program")
                except Exception: log(traceback.format_exc())
        if kind == "esp" or (kind == "rp2" and not r["rp2350"]):      # the other boards refuse these two, so they aren't offered
            note(f"In a terminal, to put a known-good test program on:  python3 mcureviver.py flash-test {where} --confirm FLASH")
            note(f"In a terminal, to wipe the board completely:         python3 mcureviver.py erase {where} --confirm ERASE")
    if any(k in ("avr", "avr2", "leo") for k, _, _ in results):
        say("\nNext: the board is alive and takes uploads. In the Arduino IDE pick the right board and port, open File > Examples > 01.Basics > Blink, and press Upload.")
    else: say("\nNext: the board is alive and can take a new program. Upload yours again: if it still fails, the fault is in the program or its settings, not the board.")
    return 0

# ------------------------------------------------------------------ actions that change the board (typed confirm)
def no_backup(argv, what):
    if "--no-backup" not in argv:
        raise Stop(f"{what} can't be saved first, so this can NOT be undone: the program on it now will be gone. Nothing was changed. "
                   "If you have your own copy (or don't need it), run the same command again with  --no-backup  added.")

def pick(target):
    if target and os.path.isdir(target):
        if not is_rp2(target): raise Stop("That folder isn't a Pico in BOOTSEL mode (its drive is called RPI-RP2 or RP2350). Nothing was changed.")
        return "rp2", target, rp2_info(target)
    d = rp2_drives()
    if not target and d: return "rp2", d[0], rp2_info(d[0])
    for p in ([target] if target else ports()):
        r = esp_probe(p)
        if r: return "esp", p, r
        r = stk500v1(p) or stk500v2(p)
        if r: return "avr", p, r
    raise Stop("No board answered. Put it in bootloader mode first (run the check for how), then try again.")

def need(argv, word):
    if "--confirm" not in argv or argv[argv.index("--confirm") + 1:argv.index("--confirm") + 2] != [word]:
        raise Stop('This changes what is on the board, so it needs a typed yes. With the board plugged in, run this in a terminal:\n'
                   f'  python3 "{os.path.abspath(__file__)}" {" ".join(a for a in argv if a != "--confirm" and a not in ("FLASH", "ERASE", "RESTORE"))} --confirm {word}')

def flash_test(target, argv):
    need(argv, "FLASH"); kind, where, r = pick(target)
    if kind == "rp2":
        if r["rp2350"]: raise Stop("The bundled blink is for the RP2040 Pico. For a Pico 2, get blink from raspberrypi.com/documentation/microcontrollers.")
        b = rp2_backup(where); fixed(f"saved the Pico's current program to {b}") if b else no_backup(argv, "This Pico's program")
        rp2_send(where, official_get("blink", RP2_FILES["blink"])); fixed("blink copied: the Pico restarts and its LED blinks (Pico W: LED is on the Wi-Fi chip, use blink_picow)")
    elif kind == "esp":
        fw = esp_firmware(r["chip"])
        if not fw: raise Stop(f"There's no test program for {r['chip']} on the stick yet.")
        esp_backup(where, r["chip"], r.get("mac")); esp_run(["--port", where, "--baud", "460800", "write_flash"] + fw)
        fixed(f"test program written. Open a serial monitor at 115200: it prints 'Unbrick hello' every second.")
    else:
        hexf = os.path.join(FW, {"ATmega2560": "mega", "ATmega32U4": "leonardo"}.get(r["chip"], "uno" if r["baud"] == 115200 else "nanoold"), "firmware.hex")
        avr = shutil.which("avrdude")
        if not (avr and os.path.exists(hexf)):
            raise Stop("The bootloader works, so the easiest test is the Arduino IDE: File > Examples > 01.Basics > Blink, then Upload.")
        no_backup(argv, "An Arduino's sketch")
        part, prog = {"ATmega2560": ("m2560", "wiring"), "ATmega32U4": ("m32u4", "avr109")}.get(r["chip"], ("m328p", "arduino"))
        r2 = subprocess.run([avr, "-p", part, "-c", prog, "-P", where, "-b", str(r["baud"]), "-D", "-U", f"flash:w:{hexf}:i"], capture_output=True, text=True, timeout=120)
        log(r2.stdout + r2.stderr)
        if r2.returncode: raise Stop("avrdude couldn't upload (details in Reports/mcureviver.log).")
        fixed("Blink uploaded: the L LED blinks once a second.")

def erase(target, argv):
    need(argv, "ERASE"); kind, where, r = pick(target)
    if kind == "rp2":
        if r["rp2350"]: raise Stop("flash_nuke is for the RP2040. On a Pico 2 use picotool erase (raspberrypi.com).")
        b = rp2_backup(where); fixed(f"saved the Pico's current program to {b}") if b else no_backup(argv, "This Pico's program")
        rp2_send(where, official_get("nuke", RP2_FILES["nuke"])); fixed("memory wiped; the Pico comes back as the RPI-RP2 drive, ready for a fresh program")
    elif kind == "esp":
        esp_backup(where, r["chip"], r.get("mac")); esp_run(["--port", where, "erase_flash"]); fixed("memory wiped; upload your sketch again")
    else: raise Stop("Wiping an Arduino isn't needed: uploading any sketch replaces the old one. " + REBURN)

def undo(target, argv):
    st = load_state()
    if not st: say("Nothing to undo: no board program was saved yet."); return 0
    last = st[-1]; say(f"Last saved program: {last['file']} ({last['time']})")
    need(argv, "RESTORE")
    if last["kind"] == "rp2":
        d = target if target and os.path.isdir(target) else (rp2_drives() or [None])[0]
        if not d: raise Stop("Hold BOOTSEL and plug the Pico in first.")
        rp2_send(d, last["file"])
    else:
        if not os.path.isfile(last["file"]): raise Stop("The saved program isn't on the stick any more, so nothing was changed.")
        kind, where, r = pick(target)
        if kind != "esp" or r["chip"] != last.get("chip"): raise Stop(f"The saved program came from an {last.get('chip')}, but this board is a different kind. Nothing was changed.")
        if last.get("mac") and r.get("mac") and last["mac"] != r["mac"]: raise Stop("This isn't the board the program was saved from (its built-in number differs). Plug in the right one. Nothing was changed.")
        esp_run(["--port", where, "--baud", "460800", "write_flash", "0", last["file"]], 1200)
    fixed("the saved program was put back"); return 0

def main(argv):
    cmd = argv[0] if argv else "doctor"
    target = next((a for a in argv[1:] if not a.startswith("--") and a not in ("FLASH", "ERASE", "RESTORE")), None)
    try:
        if cmd in ("doctor", "check", "scan", "info"): return doctor(target, "--restart-board" in argv)
        if cmd == "flash-test": flash_test(target, argv); return 0
        if cmd == "erase": erase(target, argv); return 0
        if cmd == "undo": return undo(target, argv)
        say(__doc__); return 2
    except Stop as e: say(f"  STOPPED {e}"); return 1
    except KeyboardInterrupt: return 130
    except Exception:
        log(traceback.format_exc()); say("  Something unexpected went wrong. Details are in Reports/mcureviver.log."); return 1

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
