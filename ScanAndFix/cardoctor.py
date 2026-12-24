#!/usr/bin/env python3
"""Unbrick car doctor: plug a cheap ELM327 OBD-II adapter into the car, the other end into this computer.

The car is checked as a chain, stopping where it breaks (like the network doctor):
  1 adapter    is there an OBD adapter on a USB, Bluetooth or Wi-Fi port?
  2 talks      does it answer like an ELM327 (the chip in nearly every cheap adapter)?
  3 car        is the ignition on and does the car's engine computer answer, and in which "language" (protocol)?
  4 battery    is the battery voltage healthy (and is the alternator charging when the engine runs)?
  5 codes      is the check-engine light on, and which fault codes are stored, pending or permanent?
  6 live data  do the sensors make sense: engine warming up, fuel trims within +-10%, misfire counters?
  7 readiness  would the car pass the emissions part of an MOT / inspection?
MODE=scan reads and explains. MODE=auto also tries every adapter speed and protocol by hand and records a longer
live-data sample. Nothing in either mode changes the car. Clearing codes (OBD mode 04) only happens with --clear
and a typed CLEAR, after the codes and freeze frame are saved, because it can't be undone.
Every run saves a report and a CSV of live data in the stick's Reports folder; raw adapter traffic goes to a log.

Usage: cardoctor.py [--port /dev/cu.xxx | COM5 | 192.168.0.10:35000] [--samples N] [--clear] [--out DIR]
"""
import os, sys, re, time, glob, socket, platform, select, csv

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cardtc

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
OUT_LINES = []; LOG = []
def say(s=""): print(s, flush=True); OUT_LINES.append(s)
def log(s): LOG.append(f"{time.strftime('%H:%M:%S')} {s}")
def note(s): OUT_LINES.append(s)                          # for the saved report only: the screen stays short
def how(s): note(f"  (How it works: {s})")
FOUND = []                                                # (urgency, what was found, what to do): the most urgent one ends the run
def worst(rank, what, todo): FOUND.append((rank, what, todo))


# ------------------------------------------------------------------ links: serial (Mac/Linux/Windows) and Wi-Fi
class PosixSerial:
    def __init__(self, path, baud):
        import termios
        self.name = path
        self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            a = termios.tcgetattr(self.fd)
            speed = getattr(termios, f"B{baud}", None) or termios.B38400
            a[0] = 0; a[1] = 0                                     # iflag, oflag: raw
            a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL    # 8N1, ignore modem lines
            a[3] = 0; a[4] = speed; a[5] = speed                   # lflag raw; speeds
            a[6][termios.VMIN] = 0; a[6][termios.VTIME] = 0
            termios.tcsetattr(self.fd, termios.TCSANOW, a)
        except Exception as e:
            log(f"termios setup on {path}: {e}")                  # ptys and some BT ports refuse speeds; harmless
    def write(self, b): os.write(self.fd, b)
    def read(self, t):
        r, _, _ = select.select([self.fd], [], [], t)
        if not r: return b""
        try: return os.read(self.fd, 4096)
        except (BlockingIOError, InterruptedError): return b""
        except OSError: time.sleep(min(t, 0.05)); return b""     # unplugged: don't spin
    def drain(self):
        end = time.time() + 1                                  # a gadget that never stops talking must not hold us here
        while time.time() < end and self.read(0.05): pass
    def close(self):
        try: os.close(self.fd)
        except OSError: pass


class WinSerial:
    def __init__(self, port, baud):
        import ctypes
        from ctypes import wintypes as W
        self.c, self.name = ctypes, port
        k = self.k = ctypes.windll.kernel32
        k.CreateFileW.restype = ctypes.c_void_p
        k.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, ctypes.c_void_p, W.DWORD, W.DWORD, ctypes.c_void_p]
        for f in ("ReadFile", "WriteFile", "GetCommState", "SetCommState", "SetCommTimeouts", "CloseHandle", "PurgeComm"):
            getattr(k, f).argtypes = None
        h = k.CreateFileW("\\\\.\\" + port, 0xC0000000, 0, None, 3, 0, None)
        if h is None or h == ctypes.c_void_p(-1).value: raise OSError(f"can't open {port}")
        self.h = ctypes.c_void_p(h)

        class DCB(ctypes.Structure):
            _fields_ = [("DCBlength", W.DWORD), ("BaudRate", W.DWORD), ("fBits", W.DWORD), ("wReserved", W.WORD),
                        ("XonLim", W.WORD), ("XoffLim", W.WORD), ("ByteSize", W.BYTE), ("Parity", W.BYTE),
                        ("StopBits", W.BYTE), ("XonChar", ctypes.c_char), ("XoffChar", ctypes.c_char),
                        ("ErrorChar", ctypes.c_char), ("EofChar", ctypes.c_char), ("EvtChar", ctypes.c_char),
                        ("wReserved1", W.WORD)]
        class TO(ctypes.Structure):
            _fields_ = [(n, W.DWORD) for n in ("RI", "RTM", "RTC", "WTM", "WTC")]
        d = DCB(); d.DCBlength = ctypes.sizeof(DCB)
        k.GetCommState(self.h, ctypes.byref(d))
        d.BaudRate, d.ByteSize, d.Parity, d.StopBits, d.fBits = baud, 8, 0, 0, 0x1 | 0x10   # binary, DTR on
        k.SetCommState(self.h, ctypes.byref(d))
        to = TO(0xFFFFFFFF, 0, 0, 0, 2000)                    # reads return at once with whatever has arrived
        k.SetCommTimeouts(self.h, ctypes.byref(to))
    def write(self, b):
        n = self.c.c_ulong(0); self.k.WriteFile(self.h, b, len(b), self.c.byref(n), None)
    def read(self, t):
        end = time.time() + t; buf = self.c.create_string_buffer(4096); n = self.c.c_ulong(0)
        while True:
            self.k.ReadFile(self.h, buf, 4096, self.c.byref(n), None)
            if n.value: return buf.raw[:n.value]
            if time.time() >= end: return b""
            time.sleep(0.02)
    def drain(self):
        end = time.time() + 1                                  # a gadget that never stops talking must not hold us here
        while time.time() < end and self.read(0.05): pass
    def close(self): self.k.CloseHandle(self.h)


class TcpLink:
    def __init__(self, host, port):
        self.name = f"{host}:{port}"
        self.s = socket.create_connection((host, port), 3)
    def write(self, b): self.s.sendall(b)
    def read(self, t):
        self.s.settimeout(max(t, 0.01))
        try: return self.s.recv(4096)
        except (socket.timeout, OSError): return b""
    def drain(self):
        end = time.time() + 1                                  # a gadget that never stops talking must not hold us here
        while time.time() < end and self.read(0.05): pass
    def close(self): self.s.close()


WIFI = [("192.168.0.10", 35000), ("192.168.0.123", 35000), ("192.168.4.1", 35000)]
SKIP_MAC = ("Bluetooth-Incoming-Port", "debug-console", "wlan-debug", "BLTH", "Bluetooth-Modem")

ADAPTER = re.compile(r"OBD|ELM|V-?LINK|veepeak|konnwei", re.I)
OTHER = re.compile(r"marlin|klipper|creality|prusa|3d_?print|arduino|grbl", re.I)     # opening these restarts them

def candidate_ports():
    """USB-serial and Bluetooth serial ports an adapter can appear as. Ones that name themselves as a 3D printer or Arduino are left alone."""
    if OS == "Windows":
        try:
            import ctypes
            from printerdoctor import built_in_ports
            b = ctypes.create_unicode_buffer(256); own = built_in_ports()
            return [f"COM{i}" for i in range(1, 257) if f"COM{i}" not in own and ctypes.windll.kernel32.QueryDosDeviceW(f"COM{i}", b, 256)]
        except Exception: return [f"COM{i}" for i in range(1, 41)]
    if OS == "Darwin":
        out = [p for p in sorted(glob.glob("/dev/cu.*")) if not any(s in os.path.basename(p)[3:] for s in SKIP_MAC)]
        def rank(p):    # real adapters first; 'usbmodem' is mostly 3D printers and Arduinos, so those come last
            return (0 if re.search(r"usbserial|SLAB", p) else 1 if ADAPTER.search(p) else 3 if "usbmodem" in p else 2)
        return sorted(out, key=rank)
    named = {os.path.realpath(d): os.path.basename(d) for d in glob.glob("/dev/serial/by-id/*")}
    out = [p for k in ("/dev/ttyUSB*", "/dev/rfcomm*", "/dev/ttyACM*") for p in sorted(glob.glob(k))]
    return [p for p in out if not OTHER.search(named.get(os.path.realpath(p), ""))]


def open_link(spec, baud=38400):
    m = re.fullmatch(r"(\d+\.\d+\.\d+\.\d+):(\d+)", spec or "")
    if m: return TcpLink(m.group(1), int(m.group(2)))
    return WinSerial(spec, baud) if OS == "Windows" else PosixSerial(spec, baud)


# ------------------------------------------------------------------ the ELM327 conversation
NOISE = ("SEARCHING...", "SEARCHING", "BUS INIT", "OK")
ERRORS = {"NO DATA": "nodata", "UNABLE TO CONNECT": "noconnect", "CAN ERROR": "error", "BUS ERROR": "error",
          "BUS BUSY": "error", "FB ERROR": "error", "DATA ERROR": "error", "STOPPED": "error", "BUFFER FULL": "error",
          "?": "error", "ERROR": "error", "LV RESET": "error", "ACT ALERT": "error"}

class ELM:
    def __init__(self, link): self.link, self.can = link, True

    def raw(self, cmd, t=4.0):
        """Send one command, read until the '>' prompt. -> list of non-empty text lines (echo removed)."""
        self.link.drain()
        self.link.write((cmd + "\r").encode())
        buf, end = b"", time.time() + t
        while time.time() < end:
            chunk = self.link.read(min(0.25, max(0.01, end - time.time())))
            if chunk:
                buf += chunk
                if b">" in buf: break
        txt = buf.replace(b"\x00", b"").decode("ascii", "replace")
        log(f">> {cmd!r}  << {txt!r}")
        lines = [l.strip() for l in re.split(r"[\r\n]+", txt.replace(">", "")) if l.strip()]
        if lines and lines[0].replace(" ", "").upper() == cmd.replace(" ", "").upper(): lines = lines[1:]
        if not buf: return None
        return lines

    def query(self, cmd, t=6.0):
        """OBD request -> (status, [payload bytes per ECU]). status: ok, nodata, noconnect, error, timeout."""
        lines = self.raw(cmd, t)
        if lines is None: return "timeout", []
        status = None; hexl = []
        for l in lines:
            u = re.sub(r"^SEARCHING\.*\s*", "", l.upper())        # some adapters put the answer on the same line
            if not u or any(u.startswith(n) for n in NOISE): continue
            for k, v in ERRORS.items():
                if u == k or u.startswith(k + " ") or (k != "?" and k in u): status = status or v; break
            else:
                h = u.replace(" ", "")
                if re.fullmatch(r"([0-9A-F]:)?[0-9A-F]+", h): hexl.append(h)
        if not hexl: return status or "nodata", []
        return "ok", self._frames(hexl)

    @staticmethod
    def _frames(hexl):
        """Join ISO-TP multi-frame CAN replies ('014', '0:...', '1:...') and split single-frame lines per ECU."""
        out, cur, want = [], None, None
        for h in hexl:
            m = re.fullmatch(r"([0-9A-F]):([0-9A-F]+)", h)
            if m:
                if m.group(1) == "0" and cur is not None: out.append(cur[:want] if want else cur); cur = None
                cur = (cur or b"") + bytes.fromhex(m.group(2) if len(m.group(2)) % 2 == 0 else m.group(2)[:-1])
            elif len(h) == 3:                              # byte count that precedes a multi-frame reply
                if cur is not None: out.append(cur[:want] if want else cur); cur = None
                want = int(h, 16)
            else:
                if cur is not None: out.append(cur[:want] if want else cur); cur = None; want = None
                if len(h) % 2: h = h[:-1]
                out.append(bytes.fromhex(h))
        if cur is not None: out.append(cur[:want] if want else cur)
        return out

    def mode01(self, pid):
        """-> data bytes after '41 pid' from the first ECU that answered, or None."""
        st, fr = self.query(f"01{pid:02X}")
        for f in fr:
            if len(f) >= 2 and f[0] == 0x41 and f[1] == pid: return f[2:]
        return None


def init_adapter(elm):
    """Reset and set the adapter up for clean machine-readable replies. -> version text or None."""
    r = elm.raw("ATZ", 3)                                      # a reset takes an ELM327 about a second
    if r is None: return None
    ident = " ".join(r)
    if "ELM" not in ident.upper():
        r = elm.raw("ATI", 2) or []; ident = " ".join(r)
        if "ELM" not in ident.upper(): return None
    for c in ("ATE0", "ATL0", "ATS0", "ATH0", "ATAT1", "ATSP0"): elm.raw(c, 2)
    return re.search(r"ELM327\s*v?[\d.]+\w*", ident, re.I).group(0) if re.search(r"ELM327\s*v?[\d.]+\w*", ident, re.I) else ident.strip()


def reachable(spots):
    """The addresses that take a connection. Asked all at once: one that isn't there takes seconds to say so."""
    import threading
    up = []
    def knock(a):
        try: socket.create_connection(a, 2).close(); up.append(a)
        except OSError: pass
    ts = [threading.Thread(target=knock, args=(a,), daemon=True) for a in spots]
    for t in ts: t.start()
    for t in ts: t.join(3)
    return [a for a in spots if a in up]

BLOCKED = {}   # port: errno, for ports that exist but would not open

def find_adapter(port_arg, thorough):
    """-> (elm, link name, version) or (None, tried list, None)."""
    tried = []
    specs = [port_arg] if port_arg else candidate_ports()
    bauds = [38400, 9600, 115200] + ([57600, 230400, 500000] if thorough else [])
    for p in specs:
        is_tcp = bool(re.fullmatch(r"[\d.]+:\d+", p))
        say(f"  Trying {p} ...")
        for b in ([0] if is_tcp else bauds):
            try: link = open_link(p, b or 38400)
            except Exception as e:
                log(f"open {p}@{b}: {e}")
                if isinstance(e, PermissionError) or getattr(e, "errno", 0) in (13, 16): BLOCKED[p] = e.errno
                break
            tried.append(p); elm = ELM(link)
            try: v = init_adapter(elm)
            except OSError as e: log(f"talk {p}@{b}: {e}"); link.close(); break     # one bad port must not stop the search
            if v: return elm, link.name, v
            link.close()
            if re.search(r"Bluetooth|rfcomm|OBD|ELM|V-?LINK", p, re.I): break   # BT ignores baud; no point repeating
    if not port_arg:
        say("  Trying Wi-Fi adapters ...")
        for host, port in reachable(WIFI):
            try: link = TcpLink(host, port)
            except OSError: continue
            tried.append(f"Wi-Fi {host}:{port}"); elm = ELM(link)
            try: v = init_adapter(elm)
            except OSError as e: log(f"talk {host}: {e}"); v = None
            if v: return elm, link.name, v
            link.close()
    return None, sorted(set(tried)), None


# ------------------------------------------------------------------ decoding
PIDS = {  # pid: (name, unit, decode(bytes))
    0x04: ("Engine load", "%", lambda d: d[0] * 100 / 255),
    0x05: ("Coolant temperature", "C", lambda d: d[0] - 40),
    0x06: ("Short-term fuel trim bank 1", "%", lambda d: (d[0] - 128) * 100 / 128),
    0x07: ("Long-term fuel trim bank 1", "%", lambda d: (d[0] - 128) * 100 / 128),
    0x08: ("Short-term fuel trim bank 2", "%", lambda d: (d[0] - 128) * 100 / 128),
    0x09: ("Long-term fuel trim bank 2", "%", lambda d: (d[0] - 128) * 100 / 128),
    0x0B: ("Manifold pressure", "kPa", lambda d: d[0]),
    0x0C: ("Engine speed", "rpm", lambda d: (d[0] * 256 + d[1]) / 4),
    0x0D: ("Road speed", "km/h", lambda d: d[0]),
    0x0E: ("Ignition timing", "deg", lambda d: d[0] / 2 - 64),
    0x0F: ("Intake air temperature", "C", lambda d: d[0] - 40),
    0x10: ("Air flow (MAF)", "g/s", lambda d: (d[0] * 256 + d[1]) / 100),
    0x11: ("Throttle position", "%", lambda d: d[0] * 100 / 255),
    0x14: ("O2 sensor bank 1 sensor 1", "V", lambda d: d[0] / 200),
    0x15: ("O2 sensor bank 1 sensor 2", "V", lambda d: d[0] / 200),
    0x18: ("O2 sensor bank 2 sensor 1", "V", lambda d: d[0] / 200),
    0x19: ("O2 sensor bank 2 sensor 2", "V", lambda d: d[0] / 200),
    0x1F: ("Time since engine start", "s", lambda d: d[0] * 256 + d[1]),
    0x21: ("Distance driven with check-engine light on", "km", lambda d: d[0] * 256 + d[1]),
    0x2F: ("Fuel level", "%", lambda d: d[0] * 100 / 255),
    0x30: ("Warm-ups since codes cleared", "", lambda d: d[0]),
    0x31: ("Distance since codes cleared", "km", lambda d: d[0] * 256 + d[1]),
    0x42: ("Control module voltage", "V", lambda d: (d[0] * 256 + d[1]) / 1000),
    0x46: ("Outside air temperature", "C", lambda d: d[0] - 40),
}
LIVE = [0x0C, 0x0D, 0x05, 0x0F, 0x04, 0x11, 0x10, 0x0B, 0x06, 0x07, 0x08, 0x09, 0x14, 0x15, 0x18, 0x19, 0x1F, 0x42]

def decode_pid(pid, d):
    try: return round(PIDS[pid][2](d), 2)
    except Exception: return None


def supported_pids(elm, mode="01"):
    """Ask the car which PIDs it supports (bitmasks at 00, 20, 40 ...). -> set of ints."""
    sup, base = set(), 0
    while base <= 0xA0:
        st, fr = elm.query(f"{mode}{base:02X}", t=15 if base == 0 else 6)
        mask = 0; got = False
        for f in fr:
            if len(f) >= 6 and f[0] == int(mode, 16) + 0x40 and f[1] == base:
                mask |= int.from_bytes(f[2:6], "big"); got = True
        if not got: break
        for i in range(32):
            if mask & (1 << (31 - i)): sup.add(base + i + 1)
        if not (mask & 1): break
        base += 0x20
    return sup


SPARK = ["Catalyst", "Heated catalyst", "Fuel vapour (EVAP)", "Secondary air", "A/C refrigerant", "Oxygen sensor",
         "Oxygen sensor heater", "EGR / VVT"]
DIESEL = ["NMHC catalyst", "NOx / SCR (AdBlue)", None, "Boost pressure", None, "Exhaust gas sensor", "Particulate filter (DPF)",
          "EGR / VVT"]
COMMON = ["Misfire", "Fuel system", "Components"]

def decode_status(d):
    """PID 01 -> dict(mil, count, diesel, monitors=[(name, complete)])."""
    a, b, c, dd = d[0], d[1], d[2], d[3]
    diesel = bool(b & 0x08); mons = []
    for i, n in enumerate(COMMON):
        if b & (1 << i): mons.append((n, not (b & (1 << (i + 4)))))
    names = DIESEL if diesel else SPARK
    for i, n in enumerate(names):
        if n and c & (1 << i): mons.append((n, not (dd & (1 << i))))
    return dict(mil=bool(a & 0x80), count=a & 0x7F, diesel=diesel, monitors=mons)


def read_dtcs(elm, mode):
    """Mode 03/07/0A -> (status, [codes])."""
    st, fr = elm.query(mode, t=8)
    resp = int(mode, 16) + 0x40; codes = []
    if st == "ok" and not any(f and f[0] == resp for f in fr): st = "refused"    # e.g. 7F: the car said no, which isn't "no codes"
    for f in fr:
        if not f or f[0] != resp: continue
        body = f[1:]
        if len(body) % 2 == 1: body = body[1:]                  # CAN replies start with a count byte (older cars always send 6)
        for i in range(0, len(body) - 1, 2):
            c = cardtc.decode_bytes(body[i], body[i + 1])
            if c and c not in codes: codes.append(c)
    return st, codes


def read_vin(elm):
    st, fr = elm.query("0902", t=8)
    for f in fr:
        if len(f) > 3 and f[0] == 0x49 and f[1] == 0x02:
            txt = "".join(chr(x) for x in f[2:] if 0x30 <= x <= 0x5A)
            txt = re.sub(r"[^A-HJ-NPR-Z0-9]", "", txt)
            if len(txt) >= 17: return txt[-17:]
    return None


def misfire_counts(elm):
    """Mode 06 misfire monitor (CAN cars): MID A2.. = cylinder 1.., TID 0C = misfires this/last drive cycle."""
    if not elm.can: return None
    st, fr = elm.query("06A0")
    mask = 0
    for f in fr:
        if len(f) >= 6 and f[0] == 0x46 and f[1] == 0xA0: mask |= int.from_bytes(f[2:6], "big")
    if not mask: return None
    out = {}
    for cyl in range(1, 13):
        mid = 0xA1 + cyl
        if not mask & (1 << (31 - (mid - 0xA1))): continue
        st, fr = elm.query(f"06{mid:02X}")
        for f in fr:
            if len(f) < 2 or f[0] != 0x46: continue
            recs = f[1:]
            for i in range(0, len(recs) - 8, 9):
                if recs[i] == mid and recs[i + 1] == 0x0C: out[cyl] = recs[i + 3] * 256 + recs[i + 4]
    return out or None


# ------------------------------------------------------------------ the steps
class Car: pass

def step1_adapter(port_arg, thorough):
    say(""); say("1. Is an OBD adapter plugged in?")
    how("the adapter turns the car's diagnostic socket into a serial port; USB ones appear as a 'usbserial' or COM port, "
        "Bluetooth ones once paired, Wi-Fi ones at 192.168.0.10 after you join their network.")
    ports = [port_arg] if port_arg else candidate_ports()
    if port_arg: say(f"  Using the port you gave: {port_arg}")
    else: say(f"  {len(ports)} place(s) to look on USB and Bluetooth, then Wi-Fi." if ports else "  Nothing on USB or Bluetooth; looking for a Wi-Fi adapter.")
    return ports

def step2_talks(port_arg, thorough):
    say(""); say("2. Does the adapter answer?")
    how("we send ATZ (reset); a working adapter replies 'ELM327 v1.5' or similar. We try the usual speeds 38400, 9600 and 115200.")
    elm, name, ver = find_adapter(port_arg, thorough)
    if not elm:
        say("  BROKEN: no OBD adapter answered.")
        if name: note(f"  Tried: {', '.join(name)}.")
        for p, n in sorted(BLOCKED.items()):
            say(f"  {p} is there but " + ("this account isn't allowed to open it. Run Unbrick as administrator (sudo), or add yourself to the 'dialout' group and sign in again."
                if n == 13 else "another program is using it. Close other car or serial programs and try again."))
        say("  - Its light should be on: it gets its power from the car's socket.")
        say("  - USB: try another port. Windows may need the CH340 or CP210x driver from the chip maker.")
        say("  - Bluetooth: pair it with this computer first (PIN 1234 or 0000).")
        say("  - Wi-Fi: join the adapter's own network first (often called WiFi_OBDII).")
        busy = next((p for p, n in BLOCKED.items()), None)
        worst(0, "no car adapter answered, so the car was not checked",
              f"free up {busy} as described above, then press Check again" if busy else "push the adapter fully into the car's socket, check its light is on, then press Check again. Guide/Cars.md shows how")
        return None
    say(f"  ok: {ver} on {name}")
    if re.search(r"v2\.[1-9]", ver or ""): say("  NOTE: 'v2.1' adapters are usually poor clones that drop commands; if readings fail, a v1.5 adapter works better.")
    return elm

def step3_car(elm, thorough):
    say(""); say("3. Is the ignition on and does the car answer?")
    how("we ask the engine computer which readings it supports (OBD 0100). The adapter tries each of the 9 OBD 'languages' "
        "(CAN, KWP, ISO 9141, PWM, VPW) until one answers; cars from 2001 (petrol) / 2004 (diesel) in the UK/EU and 1996 in the US have this.")
    say("  Asking the car; this can take 15 seconds ...")
    sup = supported_pids(elm)
    if not sup and thorough:
        say("  No answer yet. Trying each car language by hand; this can take 3 minutes. Is the key turned to ON?")
        for p in "6789ABC12345":
            elm.raw(f"ATSP{p}", 2); sup = supported_pids(elm)
            if sup: break
        if not sup: elm.raw("ATSP0", 2)
    if not sup:
        st, _ = elm.query("0100", 3)
        if st == "noconnect" or st == "nodata":
            say("  BROKEN: the adapter works but the car's computer isn't answering ('UNABLE TO CONNECT').")
            say("  Turn the key to ON (dashboard lights on). Push-button cars: press START twice without touching the brake.")
            worst(0, "the adapter works but the car isn't answering", "turn the key to ON so the dashboard lights come on, then press Check again")
            say("  If it still fails: check the cigarette-lighter fuse (it often also powers the OBD socket) and that the plug is fully in.")
        else:
            say("  BROKEN: the car's replies came back garbled.")
            worst(0, "the car's replies came back garbled, so it was not checked", "push the adapter fully in and press Check again; if it repeats, try another adapter (Guide/Cars.md)")
        return None
    dp = " ".join(elm.raw("ATDPN", 2) or []).strip().upper().lstrip("A")
    name = " ".join(elm.raw("ATDP", 2) or []).strip()
    elm.can = dp[:1] in ("6", "7", "8", "9", "A", "B", "C")
    say("  ok: the car answers.")
    note(f"  Protocol: {name or 'auto'}; it supports {len(sup)} live readings.")
    return sup

def step4_battery(elm, sup):
    say(""); say("4. Battery and charging")
    how("ATRV reads the voltage on the OBD socket, which is wired straight to the battery. Engine off a healthy battery shows "
        "12.4-12.8 V; engine running the alternator should push it to 13.5-14.7 V.")
    v = None
    r = elm.raw("ATRV", 2)
    if r:
        m = re.search(r"(\d+(\.\d+)?)\s*V?", " ".join(r))
        if m: v = float(m.group(1))
    if v is not None and not 6 <= v <= 32: log(f"ATRV {v} is not a believable voltage"); v = None    # some clones always say 0.0V
    if v is None and 0x42 in sup:
        d = elm.mode01(0x42); v = decode_pid(0x42, d) if d else None
    rpm = None
    if 0x0C in sup:
        d = elm.mode01(0x0C); rpm = decode_pid(0x0C, d) if d else None
    running = bool(rpm and rpm > 300)
    if v is None or v < 6: say("  NOTE: this adapter can't read the voltage."); return dict(volts=None, running=running, rpm=rpm, ok=None)
    if v > 18: say(f"  NOTE: {v:.1f} V: this looks like a 24 V vehicle, which this check can't judge."); return dict(volts=v, running=running, rpm=rpm, ok=None)
    if rpm is None and v >= 11.8: say(f"  NOTE: {v:.1f} V, but the car didn't say if the engine is running, so this can't be judged."); return dict(volts=v, running=False, rpm=None, ok=None)
    state = "engine running" if running else "engine off" if rpm is not None else "engine state unknown"
    ok = True
    if running:
        if v < 12.5:
            say(f"  PROBLEM: {v:.1f} V with the {state}: the alternator doesn't seem to be charging. Check the battery light, and the alternator belt with the engine OFF."); ok = False
            worst(2, f"the battery isn't being charged ({v:.1f} V with the engine running)", "don't set off on a long trip: the car can stop when the battery runs down. Have the alternator tested")
        elif v < 13.2: say(f"  NOTE: {v:.1f} V with the {state}: on the low side. Many newer cars do this on purpose (smart charging); on an older car, or with the battery light on, have the alternator tested."); ok = None
        elif v > 15.0:
            say(f"  PROBLEM: {v:.1f} V with the {state}: higher than normal. Overcharging can damage the battery; have the alternator tested (cheap adapters can also read a little high)."); ok = False
            worst(3, f"the charging voltage is too high ({v:.1f} V)", "have the alternator tested soon")
        else: say(f"  ok: {v:.1f} V with the {state}: charging normally.")
    else:
        if v < 11.8:
            say(f"  PROBLEM: {v:.1f} V with the {state}: the battery is flat or failing; the car may not start. Charge it, then have it tested."); ok = False
            worst(3, f"the battery is flat or failing ({v:.1f} V)", "charge it, then have it tested")
        elif v < 12.3:
            say(f"  NOTE: {v:.1f} V with the {state}: the battery is low. A long drive or a charger will help; if it keeps happening, it's worn."); ok = False
            worst(5, f"the battery is low ({v:.1f} V)", "take a long drive or use a charger, then check again")
        else: say(f"  ok: {v:.1f} V with the {state}: well charged. (Voltage alone can't show how worn a battery is.)")
    return dict(volts=v, running=running, rpm=rpm, ok=ok)

def explain_code(c, kind):
    e = cardtc.explain(c)
    say(f"   {c} ({kind}): {e['meaning']}.")
    say(f"      Keep driving? {e['drive_text']}")
    say(f"      Check first: {e['check']}.")
    return e

def step5_codes(elm, sup):
    say(""); say("5. Check-engine light and fault codes")
    how("the engine computer stores a code (like P0420) when a test fails. 'Stored' codes lit the light; 'pending' failed once "
        "and are waiting to see if it happens again; 'permanent' ones only go away once the car proves itself fixed.")
    res = dict(mil=None, stored=[], pending=[], permanent=[], status=None, explained={}, unread=[])
    ds = [f[2:] for f in elm.query("0101")[1] if len(f) >= 6 and f[0] == 0x41 and f[1] == 0x01] if 0x01 in sup else []
    if ds:   # more than one computer can answer (engine and gearbox): any of them can switch the light on
        al = [decode_status(d) for d in ds]; s = max(al, key=lambda x: len(x["monitors"]))
        s["mil"] = any(x["mil"] for x in al); s["count"] = sum(x["count"] for x in al); res["status"] = s; res["mil"] = s["mil"]
        say(f"  Check-engine light: {'ON' if s['mil'] else 'off'}; the car says {s['count']} code(s) are stored.")
    for mode, key, kind in (("03", "stored", "stored"), ("07", "pending", "pending"), ("0A", "permanent", "permanent")):
        st, codes = read_dtcs(elm, mode); res[key] = codes
        if st not in ("ok", "nodata"):
            log(f"mode {mode}: {st}")
            if mode != "0A" and not (mode == "07" and st == "refused"): res["unread"].append(kind)   # older cars have no permanent list
    if res["status"] and res["status"]["count"] > len(res["stored"]) and "stored" not in res["unread"]:
        if res["stored"]: say(f"  NOTE: the car counts {res['status']['count']} stored code(s) but only {len(res['stored'])} came through. Run Check again to catch the rest.")
        elif not res["mil"]: res["unread"].append("stored")
    if res["unread"]:
        say(f"  NOTE: the {' and '.join(res['unread'])} fault codes could NOT be read, so this check can't say the car has none. Try again; if it repeats, try another adapter.")
        worst(7, "some of the car's fault codes could not be read", "press Check again; if it repeats, try another adapter")
        if res["mil"] and not res["stored"]: worst(4, "the check-engine light is on, but its code could not be read", "press Check again, or have a garage read it; if the light FLASHES, stop driving")
    if res["mil"] is not None and res["mil"] and not res["stored"] and not res["unread"]:
        say("  NOTE: the light is on but no codes came back. Run Check again; if it's the same, a garage or brand-specific scanner can read more.")
        worst(4, "the check-engine light is on, but the car gave no code", "have a garage read it; if the light FLASHES, stop driving")
    if 0x21 in sup:
        d = elm.mode01(0x21); km = decode_pid(0x21, d) if d else None
        if km: say(f"  Driven {km:.0f} km ({km * 0.621:.0f} miles) with the light on.")
    allc = [(c, "stored") for c in res["stored"]] + [(c, "pending") for c in res["pending"] if c not in res["stored"]] + \
           [(c, "permanent") for c in res["permanent"] if c not in res["stored"] and c not in res["pending"]]
    if not allc:
        if not res["unread"] and not res["mil"]: say("  ok: no fault codes in the engine computer. (Airbag, ABS and other computers need a brand-specific scanner.)")
        return res
    urgent = {cardtc.NO: 0, cardtc.SOON: 1, cardtc.YES: 2}
    allc.sort(key=lambda x: (urgent[cardtc.explain(x[0])["drive"]], x[0] not in cardtc.STOP))            # the most serious first (the order is kept within a level)
    lvl = cardtc.explain(allc[0][0])["drive"]; first = allc[0][0]; more = f" and {len(allc) - 1} more" if len(allc) > 1 else ""
    if lvl == cardtc.NO:
        say(f"  WARNING: {cardtc.STOP.get(first) or 'Do not keep driving this car if you can avoid it.'} If the engine light FLASHES, ease off and stop as soon as it's safe.")
    say(f"  {len(allc)} code(s) found" + (", most serious first:" if len(allc) > 1 else ":"))
    for c, k in allc: res["explained"][c] = explain_code(c, k)
    what = f"{first}{more}: {res['explained'][first]['meaning'][0].lower() + res['explained'][first]['meaning'][1:]}"
    if lvl == cardtc.NO: worst(0 if first in cardtc.STOP else 1, what, (cardtc.STOP.get(first) or "don't drive it if you can avoid it. Show a garage this report").rstrip("."))
    elif lvl == cardtc.SOON: worst(4, what, "drive gently and have it checked within days. Show the garage this report" if first in cardtc.T else "look the code up with your car's make and model, or show a garage this report, before you drive far")
    else: worst(6, what, "it's usually safe to drive; have it looked at when convenient")
    if any(c.startswith("P03") for c in res["stored"] + res["pending"]) and any(c in ("P0420", "P0430") for c in res["stored"]):
        say("  NOTE: fix the misfire before replacing the catalyst; unburnt fuel from misfires is what kills catalysts.")
    lean = {"P0171", "P0174"} & set(res["stored"] + res["pending"])
    if len(lean) == 2: say("  NOTE: lean on both banks points at something shared: a vacuum leak, dirty MAF or weak fuel pump, not one sensor.")
    return res


def sample_live(elm, sup, n, csv_path):
    pids = [p for p in LIVE if p in sup]
    rows = []
    for i in range(n):
        row = {"time": time.strftime("%H:%M:%S")}; t0 = time.time()
        for p in pids:
            d = elm.mode01(p)
            row[PIDS[p][0] + (f" ({PIDS[p][1]})" if PIDS[p][1] else "")] = "" if not d or decode_pid(p, d) is None else decode_pid(p, d)
        rows.append(row); took = time.time() - t0
        if i == 0 and max(took, 0.5) * n > 5: say(f"  Reading the sensors {n} times; about {max(took, 0.5) * n:.0f} seconds ...")
        if i < n - 1: time.sleep(max(0, 0.5 - took))
    if rows and csv_path:
        try:
            with open(csv_path, "w", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
        except OSError as e: log(f"csv: {e}")
    return pids, rows

def col(rows, pid):
    k = PIDS[pid][0] + (f" ({PIDS[pid][1]})" if PIDS[pid][1] else "")
    return [r[k] for r in rows if isinstance(r.get(k), (int, float))]

def step6_live(elm, sup, n, csv_path):
    say(""); say("6. Live data: do the sensors make sense?")
    how(f"we read each sensor {n} times about half a second apart. Fuel trims are how much the computer is correcting the fuel: "
        "within +-10% is normal; more than +10% means it's adding fuel to make up for extra air (a leak), less than -10% means too much fuel.")
    pids, rows = sample_live(elm, sup, n, csv_path)
    if not rows or not any(col(rows, p) for p in pids): say("  NOTE: the car offers no live readings."); return dict(ok=None)
    ok = True
    rpm = col(rows, 0x0C); running = bool(rpm and max(rpm) > 300)
    last = rows[-1]
    for p in pids:
        k = PIDS[p][0] + (f" ({PIDS[p][1]})" if PIDS[p][1] else "")
        if last.get(k) != "": note(f"   {PIDS[p][0]}: {last[k]} {PIDS[p][1]}")
    if not running: say("  NOTE: the engine isn't running, so live checks are limited. Start the engine and run Check again for the full test.")
    ct = col(rows, 0x05); rt = col(rows, 0x1F)
    if ct:
        if max(ct) >= 115:
            say(f"  PROBLEM: coolant at {max(ct)} C is overheating. Stop the engine and let it cool for an hour. Never open the coolant cap while it's hot: it can scald you. Then check the coolant level and the fan."); ok = False
            worst(0, f"the engine is overheating ({max(ct)} C)", "stop the engine now, let it cool for an hour, and never open the coolant cap while it's hot")
        elif max(ct) <= -38:
            say(f"  PROBLEM: the coolant sensor reads {max(ct)} C, which means it's unplugged or its wire is broken, not that the engine is that cold. Watch the temperature gauge."); ok = False
            worst(4, "the engine's temperature sensor is unplugged or broken", "watch the temperature gauge and have the sensor's plug checked")
        elif running and rt and max(rt) > 900 and max(ct) < 70:
            say(f"  PROBLEM: after {int(max(rt) // 60)} minutes running the engine is only {max(ct)} C. The thermostat is probably stuck open (P0128)."); ok = False
            worst(6, "the engine isn't warming up", "have the thermostat checked; it's a common, cheap part")
        elif running and max(ct) < 70: say(f"  ok: engine still warming up ({ct[0]} -> {ct[-1]} C). Let it reach 80-100 C for the trim checks to mean much.")
        elif running: say(f"  ok: engine at normal temperature ({ct[-1]} C).")
    for bank, (s, l) in ((1, (0x06, 0x07)), (2, (0x08, 0x09))):
        st, lt = col(rows, s), col(rows, l)
        if not (st or lt) or not running: continue
        tot = (sum(st) / len(st) if st else 0) + (sum(lt) / len(lt) if lt else 0)
        if abs(tot) > 10 and ct and max(ct) < 70 and not (rt and max(rt) > 900): say(f"  NOTE: bank {bank} fuel trims total {tot:+.0f}%, but the engine is still cold, so they don't mean much yet. Warm it up and check again.")
        elif tot > 10:
            say(f"  PROBLEM: bank {bank} fuel trims total {tot:+.0f}%: running lean (adding fuel). Look for air leaks in the intake hoses, a dirty air flow sensor (MAF) or a weak fuel pump."); ok = False
            worst(5, "the engine is getting too much air or too little fuel (running lean)", "have the intake hoses checked for a split or a leak first")
        elif tot < -10:
            say(f"  PROBLEM: bank {bank} fuel trims total {tot:+.0f}%: running rich (taking fuel away). Look for a leaking injector or a stuck purge valve."); ok = False
            worst(5, "the engine is getting too much fuel (running rich)", "have the injectors and purge valve checked")
        else: say(f"  ok: bank {bank} fuel trims total {tot:+.0f}% (within +-10%).")
    o2 = col(rows, 0x14)
    if running and o2 and len(o2) >= 6 and ct and min(ct) >= 70:
        if max(o2) - min(o2) < 0.3: say(f"  NOTE: front oxygen sensor stays at {min(o2):.2f}-{max(o2):.2f} V; a healthy one swings 0.1-0.9 V. It may be lazy (or this car uses a wideband sensor).")
        else: say("  ok: front oxygen sensor is switching normally.")
    maf = col(rows, 0x10)
    if running and maf and max(maf) < 0.5: say("  PROBLEM: air flow sensor reads almost zero with the engine running: unplugged or dead MAF."); ok = False; worst(5, "the air flow sensor reads almost nothing", "check the plug on the air flow sensor (MAF), with the engine off")
    mf = misfire_counts(elm)
    if mf is not None:
        bad = {c: n for c, n in mf.items() if n > 0}
        if bad:
            many = max(bad.values()) >= 20      # a handful over a whole drive is normal; the car stores a P03xx code when it's too many
            if many: ok = False; worst(1, f"cylinder {max(bad, key=bad.get)} is misfiring", "don't drive it if you can avoid it: a misfire can ruin the catalyst. If the engine light FLASHES, stop")
            say(f"  {'PROBLEM' if many else 'NOTE'}: misfires counted: " + ", ".join(f"cylinder {c}: {n}" for c, n in sorted(bad.items())) +
                (". On a petrol engine, with it OFF and cool, swap that cylinder's coil with a neighbour's; if the misfire moves, it's probably the coil, otherwise the plug or injector."
                 if many else ". A few are normal; it only matters if there is also a P03xx code or the engine shakes."))
        else: say(f"  ok: no misfires counted on {len(mf)} cylinders.")
    else: note("  (Misfire counters: this car doesn't share them over generic OBD.)")
    return dict(ok=ok if running or not ok else None, rows=rows, running=running)

def step7_readiness(codes):
    say(""); say("7. Ready for an MOT / emissions inspection?")
    how("after codes are cleared or the battery is disconnected, the car re-runs its self-tests ('monitors') over a few days of normal driving. "
        "Inspections check the check-engine light is off and (in the US, and some EU tests) that the monitors have finished.")
    s = codes.get("status")
    if not s: say("  NOTE: the car didn't report its monitors."); return None
    done = [n for n, c in s["monitors"] if c]; todo = [n for n, c in s["monitors"] if not c]
    note(f"  Engine type: {'diesel' if s['diesel'] else 'petrol'}. Self-tests finished: {', '.join(done) or 'none'}.")
    if todo: say(f"  Self-tests not finished yet: {', '.join(todo)}.")
    ok = True
    if s["mil"]: say("  WOULD FAIL: the check-engine light is on. A UK MOT fails a lit engine warning light."); ok = False
    if len(todo) > 1:
        say(f"  NOT READY: {len(todo)} self-tests unfinished. US inspections allow at most 1 (2 for 1996 to 2000 cars). A UK MOT doesn't check this.")
        ok = False; worst(8, f"{len(todo)} of the car's self-tests aren't finished", "drive normally for a few days, in town and 20 minutes on a main road, then check again")
    elif ok and not done: say("  NOTE: the car lists no finished self-tests, so this can't be judged."); return None
    elif ok: say(f"  ok: the light is off and {'the emissions self-tests are done' if not todo else 'only one self-test is unfinished, which is allowed'}.")
    return ok


# ------------------------------------------------------------------ clearing codes (mode 04): typed confirm only
def clear_codes(elm, sup, codes, save_report):
    say(""); say("Clearing fault codes (turning off the check-engine light)")
    say("  WARNING: this does NOT fix anything. If the cause is still there the light comes back.")
    say("  It also erases the freeze frame (the snapshot of when it happened) and resets ALL readiness monitors,")
    say("  so the car will FAIL an inspection until it's been driven for a few days. Do it after a repair, not before an MOT.")
    say("  It can't be undone, so the codes and freeze frame are saved in the report first.")
    ff = {}
    st, fr = elm.query("020200")
    for f in fr:
        if len(f) >= 5 and f[0] == 0x42 and f[1] == 0x02 and cardtc.decode_bytes(f[3], f[4]): ff["caused by"] = cardtc.decode_bytes(f[3], f[4])
    for p in (0x04, 0x05, 0x0C, 0x0D, 0x06, 0x07):
        if p in sup:
            st, fr = elm.query(f"02{p:02X}00")
            for f in fr:
                if len(f) >= 4 and f[0] == 0x42 and f[1] == p: ff[PIDS[p][0]] = decode_pid(p, f[3:])
    if ff:
        say("  Freeze frame: " + "; ".join(f"{k}: {v}" for k, v in ff.items()))
    else: say("  Freeze frame: the car didn't give one.")
    path = save_report()
    if not path: say("  Stopped: the codes couldn't be saved first (is the stick full or write-protected?), so nothing was cleared."); return False
    say(f"  Saved first: {path}")
    try: ans = input('  Type CLEAR (in capitals) to clear the codes, anything else to stop: ').strip()
    except EOFError: ans = ""
    if ans != "CLEAR": say("  Stopped. Nothing was cleared."); return False
    st, fr = elm.query("04", t=10)
    ok = st == "ok" and any(f and f[0] == 0x44 for f in fr)
    st2, left = read_dtcs(elm, "03")
    if ok and st2 not in ("ok", "nodata"): say("  The car accepted the clear, but the codes couldn't be read back to prove it. Run Check again."); return True
    if ok and left: say(f"  The car cleared the codes, but {', '.join(left)} came straight back: that fault is still there and needs repairing."); return False
    if ok:
        say("  Cleared. The light should be off now; codes listed as 'permanent' stay until the car proves the fault fixed.")
        return True
    say("  The car didn't clear the codes. The engine must be OFF with the ignition ON for most cars to accept this; try again like that.")
    return False


# ------------------------------------------------------------------ main
def parse(argv):
    a = dict(port=os.environ.get("CAR_PORT") or None, samples=None, clear=False, out=None)
    it = iter(argv)
    for x in it:
        if x == "--port": a["port"] = next(it, None)
        elif x == "--samples":
            n = next(it, "10"); a["samples"] = max(1, min(600, int(n))) if n.isdigit() else None
        elif x == "--clear": a["clear"] = True
        elif x == "--out": a["out"] = next(it, None)
        elif x in ("-h", "--help"): print(__doc__); sys.exit(0)
    return a

def main(argv):
    a = parse(argv); thorough = MODE == "auto"
    n = a["samples"] or (40 if thorough else 10)
    out = a["out"] or os.path.join(STICK, "Reports")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    try: os.makedirs(out, exist_ok=True)
    except OSError: out = os.environ.get("UNBRICK_HOME") or os.path.expanduser("~")
    rep, csvp, logp = (os.path.join(out, f"car-{stamp}{x}") for x in (".txt", "-live.csv", "-log.txt"))
    def save():
        try:
            with open(rep, "w", encoding="utf-8", errors="replace") as f: f.write("\n".join(OUT_LINES) + "\n")
        except OSError: return None
        try:
            with open(logp, "w", encoding="utf-8", errors="replace") as f: f.write("\n".join(LOG) + "\n")
        except OSError: pass
        if hasattr(os, "geteuid") and os.geteuid() == 0 and out == os.environ.get("UNBRICK_HOME"):      # made as admin in someone's own folder: theirs
            o = os.stat(out)
            for x in (rep, csvp, logp):
                if os.path.isfile(x): os.lchown(x, o.st_uid, o.st_gid)
        return rep

    def end(report=True):                  # the answer comes last, on one line, where the eye stops
        if report: say(f"Report: {rep}")
        f = min(FOUND, key=lambda x: x[0]) if FOUND else None
        extra = f" {len(FOUND) - 1} more thing(s) above." if len(FOUND) > 1 else ""
        say(f"Result: {f[1]}.{extra} Next: {f[2]}." if f else "Result: all checks passed. Next: nothing to do." if not unsure else
            f"Result: no problems found, but not fully checked: {', '.join(unsure)}. Next: " + ("start the engine (outdoors) and press Check again." if live.get("running") is False else "see the notes above."))
    unsure = []; live = {}; FOUND.clear()
    say("SAFETY: only do this parked, in neutral or Park with the handbrake on. If the engine runs, be outdoors: exhaust gas in a garage can kill.")
    say("Car doctor: checking the car through its diagnostic socket. Nothing on the car is changed" + (" until you type CLEAR." if a["clear"] else "."))
    elm = None
    try:
        step1_adapter(a["port"], thorough)
        elm = step2_talks(a["port"], thorough)
        if not elm: say(""); end(); save(); return 1
        sup = step3_car(elm, thorough)
        if not sup: say(""); end(); save(); return 1
        vin = read_vin(elm)
        if vin: say(f"  Vehicle ID (VIN): {vin}")
        bat = step4_battery(elm, sup)
        codes = step5_codes(elm, sup)
        live = step6_live(elm, sup, n, csvp)
        ready = step7_readiness(codes)
        if a["clear"]:
            if not (codes["stored"] or codes["pending"] or codes["mil"]): say(""); say("No codes to clear.")
            else: clear_codes(elm, sup, codes, save)
        say("")
        checks = (("battery", bat.get("ok")), ("fault codes", False if codes["stored"] or codes["pending"] or codes["mil"] else None if codes["unread"] else True),
                                    ("live data", live.get("ok")), ("inspection readiness", ready))
        problems = [x for x, ok in checks if ok is False]; unsure = [x for x, ok in checks if ok is None]
        if os.path.isfile(csvp): say(f"Live readings (opens in Excel or Numbers): {csvp}")
        saved = save()
        if not saved: say("The report couldn't be saved (is the stick full or write-protected?).")
        if FOUND and unsure: say(f"Not fully checked: {', '.join(unsure)} (see the notes above).")
        if problems and not FOUND: worst(5, f"look at: {', '.join(problems)}", "read the notes above")      # never "all passed" next to a problem
        end(bool(saved)); save()
        return 1 if problems else 0
    except KeyboardInterrupt:
        say("Stopped."); save(); return 2
    except Exception as e:
        import traceback; log(traceback.format_exc())
        say("The car doctor hit something unexpected and stopped. The adapter may have been unplugged; plug it back in and try again.")
        say(f"Details for whoever helps you: {logp}"); save(); return 2
    finally:
        if elm:
            try: elm.link.close()
            except Exception: pass

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
