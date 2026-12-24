#!/usr/bin/env python3
"""Unbrick BadUSB guard: stop "USB sticks" that are secretly keyboards.
  sudo python3 badusb_guard.py watch [--strict] [--json] [--seconds N] [--log FILE] [--no-popup]
  sudo python3 badusb_guard.py list              what is plugged in, and what is blocked
  sudo python3 badusb_guard.py allow <number>    switch a blocked device back on (number from the alert, or "all")
  sudo python3 badusb_guard.py restore           undo --strict if the guard was killed
A BadUSB device looks like a memory stick but also tells the computer it is a keyboard, then types commands
far faster than a person can. Linux / Raspberry Pi, while "watch" runs:
  - a new device that is storage (or a network adapter) AND a keyboard has its keyboard part switched off
  - a new keyboard from an unknown maker, or from a programmable board, has its keyboard part switched off
    (from an unknown maker: only when another keyboard is there to type on, and never one that was in use before)
  - a new keyboard that types faster than a person (more than 30 keys in one second) or with machine-perfect
    timing is grabbed so its keys go nowhere, and its USB keyboard part is switched off
  --strict goes further: new devices' parts stay off until the guard has checked them, so a bad one can't
    type even one key. It is undone when the guard stops (or with "restore").
Keyboards plugged in before the guard started, and built-in keyboards, are never touched. Storage keeps
working, nothing on any disk is changed, and "allow" undoes every block. Mac: reports what's plugged in and
warns (macOS doesn't let a script block a keyboard). Every message is one plain line; --json gives one JSON
object per line for the app. Standard library only.
"""
import os, sys, time, json, glob, re, shlex, struct, select, socket, signal, platform, subprocess, collections, statistics, hashlib, shutil

OS = platform.system()
HERE = os.path.dirname(os.path.abspath(__file__))
SELF = "sudo python3 " + shlex.quote(os.path.join(HERE, "badusb_guard.py"))
USB = "/sys/bus/usb/devices"
STATE = os.environ.get("UNBRICK_BADUSB_STATE", "/run/unbrick-badusb")
RATE_KEYS, RATE_WINDOW = 30, 1.0           # more than 30 key presses inside one second is not a person
REGULAR_N, REGULAR_SD, REGULAR_MEAN = 20, 0.003, 0.5   # 20 gaps whose spread is under 3 ms: a machine
SETTLE = 4.0                               # seconds to keep re-checking a new device while its drivers load

# Makers whose keyboards are common. A vendor number can be faked, so these keyboards are still speed-checked.
KNOWN_VENDORS = {
    0x05ac: "Apple", 0x046d: "Logitech", 0x045e: "Microsoft", 0x413c: "Dell", 0x17ef: "Lenovo", 0x03f0: "HP",
    0x046a: "Cherry", 0x1532: "Razer", 0x1b1c: "Corsair", 0x1038: "SteelSeries", 0x047d: "Kensington",
    0x04f2: "Chicony", 0x04ca: "Lite-On", 0x0458: "Genius", 0x04d9: "Holtek", 0x0c45: "Microdia", 0x1a2c: "China Resource Semico",
    0x258a: "Sino Wealth", 0x3434: "Keychron", 0x0951: "HyperX", 0x2516: "Cooler Master", 0x24ae: "Rapoo",
    0x093a: "Pixart", 0x0b05: "ASUS", 0x1ea7: "SHARKOON", 0x04b4: "Cypress", 0x0e8f: "GreenAsia", 0x1c4f: "SiGma Micro",
    0x062a: "MosArt", 0x05af: "Jing-Mold", 0x0603: "Novatek", 0x0d62: "Darfon", 0x04e8: "Samsung", 0x054c: "Sony",
    0x1050: "Yubico", 0x056a: "Wacom", 0x24f0: "Das Keyboard", 0x3297: "ZSA", 0x0853: "Topre", 0x31e3: "Wooting", 0x1e7d: "ROCCAT", 0x0c2e: "Honeywell", 0x05e0: "Zebra",
    0x0b38: "Gear Head", 0x18f8: "Maxxter", 0x1d57: "Xenta", 0x320f: "Evision", 0x3151: "YICHIP", 0x05e3: "Genesys",
}
# Programmable boards that are the usual base for keystroke-injection gadgets.
MAKER_VENDORS = {
    0x2341: "Arduino", 0x2a03: "Arduino", 0x1b4f: "SparkFun", 0x239a: "Adafruit", 0x16c0: "Teensy / V-USB",
    0x16d0: "Digispark / MCS", 0x2e8a: "Raspberry Pi Pico", 0x303a: "Espressif", 0x0483: "STMicro",
    0x1209: "pid.codes (hobby boards)", 0x1d6b: "Linux gadget", 0x0525: "Linux gadget (Netchip)", 0x03eb: "Atmel",
    0x1781: "hobby boards", 0x10c4: "Silicon Labs", 0x1a86: "WCH (CH55x boards)", 0x2fe3: "Zephyr boards",
}
CLASS_HID, CLASS_STORAGE = 0x03, 0x08
NET_CLASSES = {0x02, 0x0a, 0xe0}           # communications, CDC data, wireless (RNDIS)

JSON_OUT = False; LOGFILE = None; POPUP = True

def plain(name):
    """Device names can carry an owner's name ("Sam's Keyboard"): drop that, keep it short and printable."""
    name = re.sub(r"^\S+?['’]s\s+", "", (name or "").strip())
    name = "".join(c for c in name if c.isprintable())[:60].strip()
    return name or "unnamed device"

def say(message, event="info", **extra):
    if JSON_OUT:
        rec = {"time": time.strftime("%H:%M:%S"), "event": event, "message": message}; rec.update(extra)
        line = json.dumps(rec)
    else:
        line = time.strftime("%H:%M:%S ") + message
    try:
        try:
            print(line, flush=True)
        except UnicodeEncodeError:              # a terminal that can't show a device's name: show it plainly
            print(line.encode("ascii", "replace").decode("ascii"), flush=True)
    except (OSError, ValueError):
        # Whoever was reading the output has gone (closed pipe): keep guarding, stop printing.
        try:
            devnull = os.open(os.devnull, os.O_WRONLY); os.dup2(devnull, sys.stdout.fileno())
        except (OSError, ValueError, AttributeError): pass
    if LOGFILE:
        try:
            with open(LOGFILE, "a") as f: f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + message + "\n")
        except OSError: pass

def alert(message, event, **extra):
    say(message, event, **extra)
    if POPUP: popup(message)

def popup(message):
    """Best effort desktop pop-up for everyone signed in to a desktop. Never fails the guard."""
    try:
        if OS == "Darwin":
            m = message.replace("\\", "").replace('"', "'")
            subprocess.run(["osascript", "-e", 'display notification "%s" with title "Unbrick"' % m], capture_output=True, timeout=5)
            return
        if not (shutil.which("notify-send") and shutil.which("runuser")): return
        import pwd
        for bus in glob.glob("/run/user/*/bus"):
            uid = int(bus.split("/")[3])
            if uid == 0: continue
            user = pwd.getpwuid(uid).pw_name
            subprocess.Popen(["runuser", "-u", user, "--", "env", "DBUS_SESSION_BUS_ADDRESS=unix:path=" + bus,
                              "notify-send", "-u", "critical", "-a", "Unbrick", "Unbrick", message],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass

def rd(path, default=""):
    try:
        with open(path) as f: return f.read().strip()
    except (OSError, UnicodeDecodeError):
        return default

def wr(path, value):
    try:
        with open(path, "w") as f: f.write(value)
        return True
    except OSError:
        return False

def hexint(s, default=0):
    try: return int(s, 16)
    except (TypeError, ValueError): return default

# ---------------------------------------------------------------- what is plugged in (Linux sysfs)
KERNEL_WORD = 64 if platform.machine().endswith("64") or platform.machine() in ("x86_64", "aarch64", "arm64", "s390x") else 32
LETTERS = list(range(16, 26)) + list(range(30, 39)) + list(range(44, 51))   # Q..P, A..L, Z..M

def keymask(input_dir):
    n = 0
    for w in rd(os.path.join(input_dir, "capabilities", "key")).split():
        n = (n << KERNEL_WORD) | hexint(w)
    return n

def has_letters(mask): return sum((mask >> k) & 1 for k in LETTERS) >= 10
def has_keys(mask): return bool(mask & ((1 << 0x100) - 2))   # any keyboard key (mouse buttons start at 0x100)

def hid_descriptor_is_keyboard(desc):
    """Walk a HID report descriptor: does it declare a keyboard (Generic Desktop/Keyboard or the key-code page)?"""
    i, page = 0, 0
    while i < len(desc):
        b = desc[i]
        if b == 0xFE:                      # long item
            if i + 1 >= len(desc): break
            i += 3 + desc[i + 1]; continue
        size = (0, 1, 2, 4)[b & 3]; kind = (b >> 2) & 3; tag = b >> 4
        val = int.from_bytes(desc[i + 1:i + 1 + size], "little")
        if kind == 1 and tag == 0: page = val
        elif kind == 2 and tag in (0, 1, 2):   # usage, usage minimum, usage maximum
            p, u = (val >> 16, val & 0xFFFF) if size == 4 else (page, val)
            if p == 7 or (p == 1 and tag == 0 and u in (6, 7)): return True
        i += 1 + size
    return False

def intf_is_keyboard(path):
    if rd(path + "/bInterfaceClass") == "03" and rd(path + "/bInterfaceProtocol") == "01": return True
    for d in glob.glob(path + "/*:*.*/report_descriptor"):
        try:
            with open(d, "rb") as f:
                if hid_descriptor_is_keyboard(f.read()): return True
        except OSError: pass
    return any(has_letters(keymask(i)) for i in glob.glob(path + "/*:*.*/input/input*"))

def usb_devices():
    out = {}
    for d in glob.glob(USB + "/*"):
        name = os.path.basename(d)
        if ":" in name or name.startswith("usb") or not os.path.exists(d + "/idVendor"): continue
        intfs = []
        for i in sorted(glob.glob(d + "/" + name + ":*")):
            drv = os.path.basename(os.path.realpath(i + "/driver")) if os.path.exists(i + "/driver") else ""
            intfs.append({"name": os.path.basename(i), "cls": hexint(rd(i + "/bInterfaceClass"), 0xff),
                          "sub": hexint(rd(i + "/bInterfaceSubClass")), "proto": hexint(rd(i + "/bInterfaceProtocol")),
                          "driver": drv, "authorized": rd(i + "/authorized", "1")})
        out[name] = {"port": name, "vid": hexint(rd(d + "/idVendor")), "pid": hexint(rd(d + "/idProduct")),
                     "devnum": rd(d + "/devnum"), "product": plain(rd(d + "/product") or rd(d + "/manufacturer")),
                     "fixed": rd(d + "/removable") == "fixed", "intfs": intfs}
    return out

def usb_key(dev): return "usb:%04x:%04x@%s" % (dev["vid"], dev["pid"], dev["port"])

UNKNOWN_MAKER = "is a keyboard from an unknown maker"

def judge(dev):
    """Return (reason, interfaces to switch off) for a newly attached device, or (None, [])."""
    hid = [i for i in dev["intfs"] if i["cls"] == CLASS_HID]
    if not hid or dev["fixed"]: return None, []
    classes = {i["cls"] for i in dev["intfs"]}
    kb = [i for i in hid if intf_is_keyboard(USB + "/" + i["name"])]
    unread = any(i["authorized"] == "0" for i in hid)      # --strict: still off, so its description can't be read yet
    if CLASS_STORAGE in classes and (kb or unread):
        return "is a storage stick that also says it is a keyboard", hid
    if kb and classes & NET_CLASSES:
        return "is a network adapter that also says it is a keyboard", hid
    if kb and dev["vid"] in MAKER_VENDORS:
        return "is a programmable board (%s) acting as a keyboard, a common BadUSB trick" % MAKER_VENDORS[dev["vid"]], hid
    if kb and dev["vid"] not in KNOWN_VENDORS:
        return UNKNOWN_MAKER, hid
    return None, []

def input_devices():
    """New-style input devices: inputN name -> details. inputN numbers are never reused until reboot."""
    out = {}
    for ev in glob.glob("/sys/class/input/event*"):
        dev = os.path.realpath(ev + "/device")
        mask = keymask(dev)
        if not has_keys(mask): continue
        m = re.search(r"/(\d+-[\d.]+):(\d+\.\d+)/", dev)
        if m: where = "usb"
        elif "/virtual/" in dev: where = "virtual"
        else: where = "builtin"                # PS/2, i2c, spi, platform: a laptop's own keyboard
        idd = dev + "/id/"
        out[os.path.basename(dev)] = {
            "input": os.path.basename(dev), "event": "/dev/input/" + os.path.basename(ev), "where": where,
            "name": plain(rd(dev + "/name")), "intf": (m.group(1) + ":" + m.group(2)) if m else "",
            "port": m.group(1) if m else "", "letters": has_letters(mask),
            "id": "%s:%s:%s" % (rd(idd + "bustype"), rd(idd + "vendor"), rd(idd + "product"))}
    return out

def input_key(d):
    if d["where"] == "usb":
        dev = usb_devices().get(d["port"])
        if dev: return usb_key(dev)
    return "input:%s:%s" % (d["id"], hashlib.sha1(d["name"].encode()).hexdigest()[:8])

# ---------------------------------------------------------------- blocking and the allow list
INTF_NAME = re.compile(r"\d+-[\d.]+:\d+\.\d+$")
HUB_PATH = re.compile(re.escape(USB) + r"/usb\d+$")

def valid(name, data):
    """State files are only ever written by this script, but a damaged one must never crash the guard or
    make it write somewhere it shouldn't. Keep only well-formed entries."""
    if name == "blocked.json":
        if not isinstance(data, list): return []
        out = []
        for b in data:
            if not (isinstance(b, dict) and isinstance(b.get("id"), int) and isinstance(b.get("key"), str)
                    and isinstance(b.get("intfs"), list)): continue
            b["intfs"] = [i for i in b["intfs"] if isinstance(i, str) and INTF_NAME.match(i)]
            for k in ("device", "reason", "kind", "when"): b[k] = plain(str(b.get(k, "")))
            out.append(b)
        return out
    if name == "allowed.json":
        return [a for a in data if isinstance(a, str)] if isinstance(data, list) else []
    if name == "strict.json":
        if not isinstance(data, dict): return {}
        return {h: v for h, v in data.items() if HUB_PATH.match(str(h)) and v in ("0", "1")}
    if name == "last_id.json":
        return data if isinstance(data, int) else 0
    return data

def load(name, default):
    try:
        with open(os.path.join(STATE, name)) as f: return valid(name, json.load(f))
    except (OSError, ValueError): return default

def save(name, data):
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    tmp = os.path.join(STATE, name + ".tmp")
    with open(tmp, "w") as f: json.dump(data, f, indent=1)
    os.replace(tmp, os.path.join(STATE, name))

def switch_off(intf):
    """Unbind the HID driver from one USB interface and keep it from coming back until allowed."""
    path = USB + "/" + intf
    if os.path.exists(path + "/driver"):
        drv = os.path.basename(os.path.realpath(path + "/driver"))
        wr("/sys/bus/usb/drivers/%s/unbind" % drv, intf)
    ok = wr(path + "/authorized", "0")      # kernel 4.4+: the interface stays off, even if something re-probes
    return ok or not os.path.exists(path + "/driver")

def switch_on(intf):
    path = USB + "/" + intf
    if not os.path.exists(path): return False
    wr(path + "/authorized", "1")
    if not os.path.exists(path + "/driver"): wr("/sys/bus/usb/drivers_probe", intf)
    return os.path.exists(path + "/driver") or rd(path + "/authorized") == "1"

def record_block(key, device, reason, intfs, kind):
    blocked = load("blocked.json", [])
    for b in blocked:
        if b["key"] == key and b["kind"] == kind:
            b["intfs"] = sorted(set(b["intfs"]) | set(intfs)); save("blocked.json", blocked); return b["id"]
    n = max([b["id"] for b in blocked] + [load("last_id.json", 0)]) + 1
    save("last_id.json", n)                 # numbers are never reused, so an old alert can't allow the wrong device
    blocked.append({"id": n, "key": key, "device": device, "reason": reason, "intfs": intfs, "kind": kind,
                    "when": time.strftime("%Y-%m-%d %H:%M:%S")})
    save("blocked.json", blocked)
    return n

# ---------------------------------------------------------------- keystroke speed
EV_KEY = 1
EVENT = struct.Struct("llHHi")              # struct input_event for this platform's C long
EVIOCGRAB = 0x40044590

class Typing:
    def __init__(self, d, fd):
        self.d, self.fd = d, fd
        self.window = collections.deque(); self.gaps = collections.deque(maxlen=REGULAR_N); self.last = None

    def press(self, t):
        self.window.append(t)
        while self.window and t - self.window[0] > RATE_WINDOW: self.window.popleft()
        if self.last is not None: self.gaps.append(t - self.last)
        self.last = t
        if len(self.window) > RATE_KEYS:
            return "typed %d keys in under a second, faster than any person" % len(self.window)
        if len(self.gaps) == REGULAR_N:
            mean, sd = statistics.mean(self.gaps), statistics.pstdev(self.gaps)
            if mean <= REGULAR_MEAN and sd < REGULAR_SD:
                return "typed %d keys with machine-perfect timing (%.0f ms apart, varying by %.1f ms)" % (REGULAR_N, mean * 1000, sd * 1000)
        return None

# ---------------------------------------------------------------- the Linux guard
class Guard:
    def __init__(self, strict):
        self.strict = strict
        self.base_usb = {(d["port"], d["vid"], d["pid"]) for d in usb_devices().values()}
        self.base_ids = {(d["vid"], d["pid"]) for d in usb_devices().values()}
        self.base_input = set(input_devices())
        self.seen = {}           # port#devnum -> first seen time (USB devices already judged or being judged)
        self.done = set()        # port#devnum judged for good
        self.watching = {}       # inputN -> Typing
        self.grabbed = {}        # inputN -> (Typing, block id)
        self.skip_input = set()  # inputN we decided never to watch
        self.allowed, self.allowed_mtime = set(), None
        self.defaults = {}
        self.sock = None

    # -- allow list, re-read whenever "allow" changes it
    def refresh_allowed(self):
        p = os.path.join(STATE, "allowed.json")
        try: m = os.stat(p).st_mtime
        except OSError: m = None
        if m == self.allowed_mtime: return
        self.allowed_mtime = m; self.allowed = set(load("allowed.json", []))
        for inp, (t, n) in list(self.grabbed.items()):
            if input_key(t.d) in self.allowed or not any(b["id"] == n for b in load("blocked.json", [])):
                self.release(inp); say("Switched back on: '%s'." % t.d["name"], "allowed", device=t.d["name"])

    def release(self, inp):
        t, _ = self.grabbed.pop(inp)
        try:
            import fcntl; fcntl.ioctl(t.fd, EVIOCGRAB, 0)
        except OSError: pass
        try: os.close(t.fd)
        except OSError: pass

    # -- strict mode: new interfaces start switched off
    def strict_on(self):
        before = load("strict.json", {})          # left by a guard that was killed: those are the real originals
        for hub in glob.glob(USB + "/usb*"):
            v = rd(hub + "/interface_authorized_default")
            if v == "": continue
            self.defaults[hub] = before.get(hub, v)
        save("strict.json", self.defaults)        # saved first, so "restore" can undo it even if we're killed next
        for hub in self.defaults: wr(hub + "/interface_authorized_default", "0")

    def strict_off(self):
        for hub, v in self.defaults.items(): wr(hub + "/interface_authorized_default", v)
        try: os.remove(os.path.join(STATE, "strict.json"))
        except OSError: pass

    # -- USB devices
    def check_usb(self):
        now = time.time()
        for dev in usb_devices().values():
            tag = dev["port"] + "#" + dev["devnum"]
            if tag in self.done: continue
            first = self.seen.setdefault(tag, now)
            if (dev["port"], dev["vid"], dev["pid"]) in self.base_usb or usb_key(dev) in self.allowed or dev["fixed"]:
                self.authorize_rest(dev, []); self.done.add(tag); continue
            if first == now:
                say("New USB device: '%s' (%04x:%04x)." % (dev["product"], dev["vid"], dev["pid"]), "new-device",
                    device=dev["product"], usb="%04x:%04x" % (dev["vid"], dev["pid"]))
            hid = [i for i in dev["intfs"] if i["cls"] == CLASS_HID]
            reason, off = judge(dev)
            if reason == UNKNOWN_MAKER and not self.strict and ((dev["vid"], dev["pid"]) in self.base_ids or not self.other_keyboard(dev)):
                # the same keyboard in another socket, or the only one there is: blocking it would lock the person out.
                # It is still watched for inhuman typing below.
                say("'%s' is from a maker Unbrick doesn't know. It is left on and watched for inhuman typing." % dev["product"], "info", device=dev["product"])
                self.done.add(tag); continue
            if not reason and self.strict and hid and dev["vid"] not in KNOWN_VENDORS:
                reason, off = "is an input device from an unknown maker (strict mode checks these first)", hid
            if reason:
                self.block_usb(dev, reason, off); self.done.add(tag); continue
            # Not (yet) suspicious. Its parts and drivers may still be loading, so look again for a few seconds.
            young = now - first < SETTLE
            unsure = young and (not dev["intfs"] or (not self.strict and hid and
                                                      not any(intf_is_keyboard(USB + "/" + i["name"]) for i in hid)))
            if not unsure:
                self.authorize_rest(dev, []); self.done.add(tag)

    def other_keyboard(self, dev):
        """Is there another real keyboard to type "allow" on?"""
        return any(d["letters"] and d["where"] != "virtual" and d["port"] != dev["port"] for d in input_devices().values())

    def authorize_rest(self, dev, keep_off):
        if not self.strict: return
        keep = set(keep_off) | {i for b in load("blocked.json", []) for i in b["intfs"]}
        for i in dev["intfs"]:
            if i["name"] not in keep and i["authorized"] == "0": switch_on(i["name"])

    def block_usb(self, dev, reason, off):
        names = [i["name"] for i in off]
        ok = all([switch_off(n) for n in names])
        self.authorize_rest(dev, names)
        n = record_block(usb_key(dev), dev["product"], reason, names, "usb")
        if ok:
            alert("BLOCKED: '%s' %s. Its keyboard part is switched off%s. If you trust it: %s allow %d" %
                  (dev["product"], reason, ", its storage still works" if any(i["cls"] == CLASS_STORAGE for i in dev["intfs"]) else "",
                   SELF, n), "blocked", id=n, device=dev["product"], usb="%04x:%04x" % (dev["vid"], dev["pid"]), reason=reason)
        else:
            alert("WARNING: '%s' %s, but it couldn't be switched off. Unplug it now." % (dev["product"], reason), "warning",
                  id=n, device=dev["product"], reason=reason)

    # -- keyboards: watch new ones for inhuman typing
    def check_inputs(self):
        cur = input_devices()
        for inp in list(self.watching):
            if inp not in cur: self.drop(inp)
        for inp in list(self.grabbed):
            if inp not in cur: self.release(inp)
        for inp, d in cur.items():
            if inp in self.base_input or inp in self.watching or inp in self.grabbed or inp in self.skip_input: continue
            if d["where"] == "builtin":
                self.skip_input.add(inp); continue
            if d["where"] == "usb":
                dev = usb_devices().get(d["port"])
                if not dev or dev["fixed"] or (dev["port"], dev["vid"], dev["pid"]) in self.base_usb:
                    self.skip_input.add(inp); continue
            if input_key(d) in self.allowed:
                self.skip_input.add(inp); continue
            try:
                fd = os.open(d["event"], os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                continue                       # node not created yet: try again next round
            self.watching[inp] = Typing(d, fd)
            say("Watching new keyboard '%s' for inhuman typing." % d["name"], "watching", device=d["name"])

    def drop(self, inp):
        t = self.watching.pop(inp, None)
        if t:
            try: os.close(t.fd)
            except OSError: pass

    def read_keys(self, inp):
        t = self.watching.get(inp)
        if not t: return
        try:
            data = os.read(t.fd, EVENT.size * 128)
        except BlockingIOError:
            return
        except OSError:
            self.drop(inp); return
        for off in range(0, len(data) - EVENT.size + 1, EVENT.size):
            sec, usec, typ, code, value = EVENT.unpack_from(data, off)
            if typ == EV_KEY and value == 1 and code < 0x100:
                why = t.press(sec + usec / 1e6)
                if why:
                    self.stop_typing(inp, t, why); return

    def stop_typing(self, inp, t, why):
        import fcntl
        grabbed = True
        try: fcntl.ioctl(t.fd, EVIOCGRAB, 1)       # from now on its keys reach nothing but this guard
        except OSError: grabbed = False
        self.watching.pop(inp, None)
        d = t.d; intfs = []
        if d["where"] == "usb" and d["intf"]:
            dev = usb_devices().get(d["port"])
            hid = [i["name"] for i in (dev or {}).get("intfs", []) if i["cls"] == CLASS_HID] or [d["intf"]]
            intfs = [i for i in hid if switch_off(i)]
        n = record_block(input_key(d), d["name"], why, intfs, "typing")
        if grabbed: self.grabbed[inp] = (t, n)
        else:
            try: os.close(t.fd)
            except OSError: pass
        if grabbed or intfs:
            alert("BLOCKED: keyboard '%s' %s. It is switched off. If it's yours (a barcode scanner, say): %s allow %d" %
                  (d["name"], why, SELF, n), "typing-blocked", id=n, device=d["name"], reason=why)
        else:
            alert("WARNING: keyboard '%s' %s, but it couldn't be switched off. Unplug it now." % (d["name"], why), "warning",
                  id=n, device=d["name"], reason=why)

    # -- main loop
    def open_uevents(self):
        try:
            s = socket.socket(socket.AF_NETLINK, socket.SOCK_DGRAM, 15)   # NETLINK_KOBJECT_UEVENT
            s.bind((0, 1)); s.setblocking(False); self.sock = s
        except (OSError, AttributeError):
            self.sock = None                    # fall back to looking 4 times a second

    def run(self, seconds):
        os.makedirs(STATE, mode=0o700, exist_ok=True)
        with open(os.path.join(STATE, "guard.pid"), "w") as f: f.write(str(os.getpid()))
        try:                                      # from here on, a stop at any moment still runs the clean-up below
            if self.strict: self.strict_on()
            elif load("strict.json", None):
                undo_strict(quiet=True)           # a killed --strict guard left new devices switched off
            self.open_uevents()
            kb = sum(1 for d in input_devices().values() if d["letters"])
            say("BadUSB guard is on%s. %d keyboard(s) already plugged in are trusted. New USB devices and keyboards are checked."
                % (" (strict)" if self.strict else "", kb), "started", strict=self.strict)
            end = time.time() + seconds if seconds else None
            while end is None or time.time() < end:
                self.refresh_allowed(); self.check_usb(); self.check_inputs()
                fds = {t.fd: inp for inp, t in self.watching.items()}
                r = list(fds) + ([self.sock] if self.sock else [])
                try: ready, _, _ = select.select(r, [], [], 0.25)
                except (OSError, ValueError): ready = []
                for x in ready:
                    if x is self.sock:
                        try:
                            while self.sock.recv(65536): pass
                        except OSError: pass
                    else:
                        self.read_keys(fds[x])
        finally:
            for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):   # a second Ctrl+C must not cut the clean-up short
                try: signal.signal(s, signal.SIG_IGN)
                except (OSError, ValueError): pass
            for inp in list(self.watching): self.drop(inp)
            for inp in list(self.grabbed): self.release(inp)
            if self.strict: self.strict_off()
            try: os.remove(os.path.join(STATE, "guard.pid"))
            except OSError: pass
            say("BadUSB guard stopped. Blocked USB parts stay off until you allow them or replug the device.", "stopped")

# ---------------------------------------------------------------- commands
def need_root():
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        say("This needs admin rights. Run: " + SELF + " " + " ".join(sys.argv[1:]), "error"); sys.exit(1)

def cmd_allow(what):
    blocked = load("blocked.json", [])
    if not blocked:
        say("Nothing is blocked, so there's nothing to allow.", "info"); return
    pick = blocked if what == "all" else [b for b in blocked if str(b["id"]) == str(what)]
    if not pick:
        say("There is no block number %s. Run '%s list' to see the numbers." % (what, SELF), "error"); sys.exit(1)
    allowed = set(load("allowed.json", []))
    save("allowed.json", sorted(allowed | {b["key"] for b in pick}))     # first, so a running guard doesn't block it again as it wakes up
    for b in pick:
        back = [i for i in b["intfs"] if switch_on(i)]
        allowed.add(b["key"])
        gone = b["intfs"] and not back
        say("Allowed '%s'.%s" % (b["device"], " Unplug it and plug it back in to use it." if gone else " It works again."),
            "allowed", id=b["id"], device=b["device"])
    save("allowed.json", sorted(allowed))
    save("blocked.json", [b for b in blocked if b not in pick])

def guard_running():
    """Process number of a guard that is running now, or None. Checks it really is this guard (numbers get reused)."""
    try: pid = int(rd(os.path.join(STATE, "guard.pid"), "0"))
    except ValueError: return None
    if pid <= 0 or pid == os.getpid(): return None
    cmdline = rd("/proc/%d/cmdline" % pid).replace("\0", " ")
    return pid if "badusb_guard" in cmdline and " watch" in " " + cmdline else None

def undo_strict(quiet=False):
    """Put back what --strict changed. Only interfaces that strict mode left off are switched on, and only when
    strict mode was actually on, so parts that other tools (USBGuard, an admin) switched off are left alone."""
    saved = load("strict.json", {})
    for hub, v in saved.items(): wr(hub + "/interface_authorized_default", v)
    n = 0
    if saved:
        blocked = {i for b in load("blocked.json", []) for i in b["intfs"]}
        for dev in usb_devices().values():
            for i in dev["intfs"]:
                if i["authorized"] == "0" and i["name"] not in blocked and switch_on(i["name"]): n += 1
    try: os.remove(os.path.join(STATE, "strict.json"))
    except OSError: pass
    if not quiet or n:
        say("USB is back to normal%s. Blocked devices stay off until you allow them." % (" (%d part(s) switched back on)" % n if n else ""), "restored")

def cmd_restore():
    if guard_running():
        say("The guard is still running. Stop it first (Ctrl+C in its window); it puts USB back to normal itself.", "error"); sys.exit(1)
    undo_strict()

def verdict_line(shown, bad, unknown):
    """The last line of the list: what was found and what to do."""
    if bad: say("WARNING: %s behaves like a fake keyboard. Unplug it now unless you built or bought it as one." % " and ".join("'%s'" % b for b in bad), "warning")
    elif unknown: say("Nothing here is a known trick. Unbrick doesn't know who made %s: fine if that is your keyboard, but unplug it if it looks like a memory stick."
                      % " and ".join("'%s'" % u for u in unknown), "result")
    elif shown: say("OK Nothing plugged in looks like a fake keyboard.", "result")

def flag_text(why):
    return "" if not why else " - from a maker Unbrick doesn't know" if why == UNKNOWN_MAKER else " - SUSPICIOUS: it " + why

def cmd_list_linux():
    devs = usb_devices()
    shown, bad, unknown = 0, [], []
    for d in devs.values():
        if not any(i["cls"] == CLASS_HID for i in d["intfs"]): continue
        kinds = []
        if any(intf_is_keyboard(USB + "/" + i["name"]) for i in d["intfs"] if i["cls"] == CLASS_HID): kinds.append("keyboard")
        if any(i["cls"] == CLASS_STORAGE for i in d["intfs"]): kinds.append("storage")
        if any(i["cls"] in NET_CLASSES for i in d["intfs"]): kinds.append("network")
        off = [i for i in d["intfs"] if i["cls"] == CLASS_HID and i["authorized"] == "0"]
        maker = KNOWN_VENDORS.get(d["vid"]) or MAKER_VENDORS.get(d["vid"]) or "unknown maker"
        why = judge(d)[0]; flag = flag_text(why)
        if why: (unknown if why == UNKNOWN_MAKER else bad).append(d["product"])
        say("USB: '%s' (%04x:%04x, %s): %s%s%s" % (d["product"], d["vid"], d["pid"], maker, " + ".join(kinds) or "input device",
            ", switched off" if off else "", flag), "device", device=d["product"], usb="%04x:%04x" % (d["vid"], d["pid"]),
            kinds=kinds, off=bool(off))
        shown += 1
    for d in input_devices().values():
        if d["where"] != "usb" and d["letters"]:
            say("Keyboard: '%s' (%s)" % (d["name"], "built in" if d["where"] == "builtin" else "virtual or Bluetooth"), "device",
                device=d["name"]); shown += 1
    if not shown: say("No USB keyboards or other input devices are plugged in.", "info")
    for b in load("blocked.json", []):
        say("Blocked #%d: '%s' %s (since %s). To switch it back on: %s allow %d" % (b["id"], b["device"], b["reason"], b["when"], SELF, b["id"]),
            "blocked-entry", id=b["id"], device=b["device"])
    if guard_running(): say("The guard is running.", "info")
    verdict_line(shown, bad, unknown)
    if hasattr(os, "geteuid") and os.geteuid() != 0 and os.path.isdir(STATE) and not os.access(STATE, os.R_OK):
        say("Run with sudo to also see which devices the guard has blocked.", "info")

# ---------------------------------------------------------------- Mac: report and warn, no blocking
def mac_usb():
    import plistlib
    try:
        r = subprocess.run(["/usr/sbin/ioreg", "-a", "-r", "-c", "IOUSBHostDevice", "-l", "-w0"], capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None                             # caller says so in one line
    if r.returncode != 0: return None
    try: roots = plistlib.loads(r.stdout) if r.stdout.strip() else []
    except Exception: return None
    found = {}
    def walk(n, dev):
        cls = n.get("IOObjectClass", "")
        if cls == "IOUSBHostDevice" and "idVendor" in n:
            dev = {"vid": int(n.get("idVendor", 0)), "pid": int(n.get("idProduct", 0)), "loc": n.get("locationID", 0),
                   "product": plain(n.get("USB Product Name") or n.get("IORegistryEntryName", "")), "classes": set(),
                   "keyboard": False, "builtin": bool(n.get("Built-In") or n.get("non-removable") == "yes")}
            found[(dev["loc"], dev["vid"], dev["pid"])] = dev
        if dev is not None:
            if "bInterfaceClass" in n and cls == "IOUSBHostInterface":
                dev["classes"].add(int(n["bInterfaceClass"]))
                if int(n["bInterfaceClass"]) == 3 and int(n.get("bInterfaceProtocol", 0)) == 1: dev["keyboard"] = True
            if n.get("PrimaryUsagePage") == 1 and n.get("PrimaryUsage") in (6, 7): dev["keyboard"] = True
        for c in n.get("IORegistryEntryChildren", []) or []: walk(c, dev)
    for n in roots if isinstance(roots, list) else [roots]: walk(n, None)
    return found

def mac_judge(d):
    if CLASS_HID not in d["classes"] or d["builtin"]: return None
    if CLASS_STORAGE in d["classes"]: return "is a storage stick that also says it is a keyboard or other input device"
    if d["keyboard"] and d["classes"] & NET_CLASSES: return "is a network adapter that also says it is a keyboard"
    if d["keyboard"] and d["vid"] in MAKER_VENDORS: return "is a programmable board (%s) acting as a keyboard" % MAKER_VENDORS[d["vid"]]
    if d["keyboard"] and d["vid"] not in KNOWN_VENDORS: return UNKNOWN_MAKER
    return None

MAC_ADVICE = ("Unplug it unless you know it. If a 'Keyboard Setup Assistant' window opened, close it "
              "(don't press keys it asks for). macOS doesn't let Unbrick block it automatically.")

def cmd_list_mac():
    devs = mac_usb()
    if devs is None:
        say("Couldn't read the list of USB devices on this Mac. Restart the Mac and try again.", "error"); sys.exit(1)
    shown, bad, unknown = 0, [], []
    for d in devs.values():
        if CLASS_HID not in d["classes"]: continue
        why = mac_judge(d); maker = KNOWN_VENDORS.get(d["vid"]) or MAKER_VENDORS.get(d["vid"]) or "unknown maker"
        kinds = (["keyboard"] if d["keyboard"] else ["input device"]) + (["storage"] if CLASS_STORAGE in d["classes"] else [])
        say("USB: '%s' (%04x:%04x, %s): %s%s" % (d["product"], d["vid"], d["pid"], maker, " + ".join(kinds),
            flag_text(why)), "device", device=d["product"], usb="%04x:%04x" % (d["vid"], d["pid"]), kinds=kinds)
        shown += 1
        if why: (unknown if why == UNKNOWN_MAKER else bad).append(d["product"])
    if not shown: say("No USB keyboards or other input devices are plugged in.", "info")
    verdict_line(shown, bad, unknown)

def cmd_watch_mac(seconds):
    base = mac_usb()
    if base is None:
        say("Couldn't read the list of USB devices on this Mac. Restart the Mac and try again.", "error"); sys.exit(1)
    base = set(base); prev = set(base)
    say("BadUSB guard is on (Mac: it warns, it can't block). %d USB device(s) already plugged in are trusted." % len(base), "started")
    end = time.time() + seconds if seconds else None
    try:
        while end is None or time.time() < end:
            time.sleep(1.5)
            cur = mac_usb()
            if cur is None: continue            # a hiccup reading the list: try again next round
            for k, d in cur.items():
                if k in prev: continue
                why = mac_judge(d)
                say("New USB device: '%s' (%04x:%04x)." % (d["product"], d["vid"], d["pid"]), "new-device",
                    device=d["product"], usb="%04x:%04x" % (d["vid"], d["pid"]))
                if why:
                    alert("WARNING: '%s' %s. %s" % (d["product"], why, MAC_ADVICE), "warning", device=d["product"], reason=why)
            prev = set(cur)
    finally:
        say("BadUSB guard stopped.", "stopped")

# ---------------------------------------------------------------- entry point
def main(argv):
    global JSON_OUT, LOGFILE, POPUP
    args = list(argv)
    JSON_OUT = "--json" in args; POPUP = "--no-popup" not in args
    strict = "--strict" in args
    seconds = 0
    if "--seconds" in args:
        try: seconds = float(args[args.index("--seconds") + 1])
        except (IndexError, ValueError): seconds = 0
    if "--log" in args and args.index("--log") + 1 < len(args): LOGFILE = args[args.index("--log") + 1]
    words = [a for i, a in enumerate(args) if not a.startswith("--") and (i == 0 or args[i - 1] not in ("--seconds", "--log"))]
    cmd = words[0] if words else "list"
    if cmd in ("-h", "help"):
        print(__doc__.strip()); return
    if OS == "Darwin":
        if cmd == "watch": cmd_watch_mac(seconds)
        elif cmd == "list": cmd_list_mac()
        elif cmd in ("allow", "restore"): say("On a Mac the guard only warns, so there is nothing to %s." % cmd, "info")
        else: say("Unknown command '%s'. Use watch or list." % plain(cmd), "error"); sys.exit(1)
        return
    if OS != "Linux":
        say("The BadUSB guard runs on Linux, Raspberry Pi and Mac. On Windows, unplug any 'USB stick' that opens windows by itself.", "info")
        return
    if cmd == "watch":
        need_root()
        if guard_running():
            say("The BadUSB guard is already running, so this second copy won't start.", "error", running=True); sys.exit(1)
        def stop(*_): raise KeyboardInterrupt
        signal.signal(signal.SIGTERM, stop); signal.signal(signal.SIGHUP, stop)
        if LOGFILE is None: LOGFILE = os.path.join(STATE, "alerts.log")
        Guard(strict).run(seconds)
    elif cmd == "allow":
        need_root()
        if len(words) < 2:
            say("Say which block to switch back on, for example: %s allow 1  (or: allow all)" % SELF, "error"); sys.exit(1)
        cmd_allow(words[1])
    elif cmd == "restore":
        need_root(); cmd_restore()
    elif cmd == "list":
        cmd_list_linux()
    else:
        say("Unknown command '%s'. Use watch, list, allow or restore." % plain(cmd), "error"); sys.exit(1)

if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except KeyboardInterrupt:
        pass
    except SystemExit:
        raise
    except PermissionError:
        say("This needs admin rights. Run it again with sudo.", "error"); sys.exit(1)
    except Exception:
        say("The BadUSB guard stopped unexpectedly. Run it again; until then, unplug any USB device you don't know.", "error")
        sys.exit(1)
