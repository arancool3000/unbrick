#!/usr/bin/env python3
"""Talk to the optional Unbrick "brain": an ESP32-S3 on the stick with a status light or a small screen.

Standard library only. The brain shows up as a USB serial (CDC) device whose USB product string is
"Unbrick Brain". Nothing is ever written to a device until it has answered PING with PONG, and a device
that isn't a brain only ever sees PING. If no brain is plugged in, or it is pulled out mid-run, every
call quietly does nothing and returns False: the repair carries on exactly as before.

    from brain import Brain
    b = Brain.find()            # a Brain, or None (never raises)
    if b: b.state("fixing", 40); b.text("Repairing")

    python3 brain.py ping | state NAME [PERCENT] | text "MESSAGE" | demo

Protocol (the firmware's hardware/brain/firmware/src/protocol.h; one printable-ASCII line, newline-ended):
    PING                 -> PONG unbrick-brain <version>
    STATE <name> [0-100] -> no reply. name: idle scanning fixing attention done error
    TEXT <message>       -> no reply. TEXT alone clears the message
The brain shows "waiting" if it hears nothing for 10 s while idle/scanning/fixing, so a caller that
wants to look alive repeats its state (brain_hook does this every few seconds).
"""
import os, re, sys, threading, time

PRODUCT = "Unbrick Brain"
STATES = ("idle", "scanning", "fixing", "attention", "done", "error")   # exactly what the firmware accepts
BAUD = 115200
FIND_TIMEOUT = 3.0      # whole search, all candidates
PING_TIMEOUT = 0.8      # per candidate
WRITE_TIMEOUT = 0.3     # per line
TEXT_MAX = 64           # the firmware takes up to 115; short reads better on a tiny screen
WIN_PS_TIMEOUT = 10.0   # PowerShell is slow to start on old PCs; find() is meant to run off the UI thread


class _Gone(Exception):
    """The device stopped answering or disappeared."""


# ------------------------------------------------------------------ ports: one tiny interface per OS
class _PosixPort:
    """A tty opened raw and non-blocking. Mac: /dev/cu.usbmodem*, Linux: /dev/ttyACM*."""
    def __init__(self, path):
        import termios
        self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            a = termios.tcgetattr(self.fd)
            a[0] &= ~(termios.IGNBRK | termios.BRKINT | termios.PARMRK | termios.ISTRIP | termios.INLCR |
                      termios.IGNCR | termios.ICRNL | termios.IXON | termios.IXOFF | getattr(termios, "IXANY", 0))
            a[1] &= ~termios.OPOST
            a[2] &= ~(termios.CSIZE | termios.PARENB | getattr(termios, "CRTSCTS", 0))
            a[2] |= termios.CS8 | termios.CREAD | termios.CLOCAL
            a[3] &= ~(termios.ECHO | termios.ECHONL | termios.ICANON | termios.ISIG | termios.IEXTEN)
            speed = getattr(termios, "B%d" % BAUD, termios.B9600)   # CDC ignores it; never 1200 (that means "reboot")
            a[4] = a[5] = speed
            a[6][termios.VMIN] = 0; a[6][termios.VTIME] = 0
            termios.tcsetattr(self.fd, termios.TCSANOW, a)
        except Exception:
            os.close(self.fd); raise

    def flush_input(self):
        try:
            import termios; termios.tcflush(self.fd, termios.TCIFLUSH)
        except Exception: pass

    def write(self, data, timeout):
        import select
        end = time.monotonic() + timeout
        while data:
            left = end - time.monotonic()
            if left <= 0: raise _Gone()
            try:
                _, w, x = select.select([], [self.fd], [self.fd], left)
                if not w: continue
                n = os.write(self.fd, data)
                data = data[n:]
            except (BlockingIOError, InterruptedError): continue
            except (OSError, ValueError): raise _Gone()

    def read(self, timeout):
        import select
        try:
            r, _, _ = select.select([self.fd], [], [], max(0.0, timeout))
            if not r: return b""
            d = os.read(self.fd, 512)
        except (BlockingIOError, InterruptedError): return b""
        except (OSError, ValueError): raise _Gone()
        if not d: raise _Gone()          # readable but empty: the other end hung up
        return d

    def close(self):
        try: os.close(self.fd)
        except Exception: pass


class _WinPort:
    """A COM port through kernel32 (CreateFileW), no pyserial. Any failure here means "no brain"."""
    def __init__(self, name):
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.restype = wintypes.HANDLE
        k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        for f in ("ReadFile", "WriteFile"):
            getattr(k, f).argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                                      ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.PurgeComm.argtypes = [wintypes.HANDLE, wintypes.DWORD]

        class DCB(ctypes.Structure):
            _fields_ = [("DCBlength", wintypes.DWORD), ("BaudRate", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("wReserved", wintypes.WORD), ("XonLim", wintypes.WORD), ("XoffLim", wintypes.WORD),
                        ("ByteSize", ctypes.c_ubyte), ("Parity", ctypes.c_ubyte), ("StopBits", ctypes.c_ubyte),
                        ("XonChar", ctypes.c_char), ("XoffChar", ctypes.c_char), ("ErrorChar", ctypes.c_char),
                        ("EofChar", ctypes.c_char), ("EvtChar", ctypes.c_char), ("wReserved1", wintypes.WORD)]

        class TIMEOUTS(ctypes.Structure):
            _fields_ = [(n, wintypes.DWORD) for n in ("ReadIntervalTimeout", "ReadTotalTimeoutMultiplier",
                        "ReadTotalTimeoutConstant", "WriteTotalTimeoutMultiplier", "WriteTotalTimeoutConstant")]

        self.k, self.ct, self.wt = k, ctypes, wintypes
        h = k.CreateFileW("\\\\.\\" + name, 0xC0000000, 0, None, 3, 0, None)   # read+write, exclusive, OPEN_EXISTING
        if not h or h == wintypes.HANDLE(-1).value:
            raise OSError("cannot open")
        self.h = h
        try:
            dcb = DCB(); dcb.DCBlength = ctypes.sizeof(DCB)
            if k.GetCommState(h, ctypes.byref(dcb)):
                k.BuildCommDCBW("baud=%d parity=N data=8 stop=1 dtr=on rts=off" % BAUD, ctypes.byref(dcb))
                k.SetCommState(h, ctypes.byref(dcb))
            # reads return at once with whatever is there, or after 50 ms; writes give up after WRITE_TIMEOUT
            to = TIMEOUTS(0xFFFFFFFF, 0xFFFFFFFF, 50, 0, int(WRITE_TIMEOUT * 1000))
            k.SetCommTimeouts(h, ctypes.byref(to))
        except Exception:
            self.close(); raise

    def flush_input(self):
        try: self.k.PurgeComm(self.h, 0x0008)   # PURGE_RXCLEAR
        except Exception: pass

    def write(self, data, timeout):
        n = self.wt.DWORD(0)
        buf = self.ct.create_string_buffer(data, len(data))
        if not self.k.WriteFile(self.h, buf, len(data), self.ct.byref(n), None) or n.value != len(data):
            raise _Gone()

    def read(self, timeout):
        end = time.monotonic() + max(0.0, timeout)
        buf = self.ct.create_string_buffer(512); n = self.wt.DWORD(0)
        while True:
            if not self.k.ReadFile(self.h, buf, 512, self.ct.byref(n), None): raise _Gone()
            if n.value: return buf.raw[:n.value]
            if time.monotonic() >= end: return b""

    def close(self):
        try: self.k.CloseHandle(self.h)
        except Exception: pass


def _open(port):
    return _WinPort(port) if os.name == "nt" else _PosixPort(port)


# ------------------------------------------------------------------ finding the device by its product string
def _run(cmd, timeout):
    import subprocess
    try:
        kw = {"creationflags": 0x08000000} if os.name == "nt" else {}   # no console window flashing up
        # stdin=DEVNULL: a windowed (PyInstaller) app has no console stdin for the child to inherit
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                              timeout=timeout, **kw).stdout or ""
    except Exception:
        return ""


def _mac_ports_from_ioreg(text, product=PRODUCT):
    """Parse `ioreg -r -l -w0 -c IOUSBHostDevice` output: every /dev/cu.* that sits under a USB device with our
    product name. Any ancestor counts, not just the nearest named one: some macOS versions give the CDC
    interface node its own name (the firmware's interface string), which would otherwise hide the device's."""
    out, stack = [], []          # stack of [column, set of product names]
    node = re.compile(r"^([ |]*)\+-o ")
    prop = re.compile(r'"(USB Product Name|kUSBProductString|IOCalloutDevice)" = "([^"]*)"')
    for line in text.splitlines():
        m = node.match(line)
        if m:
            col = len(m.group(1))
            while stack and stack[-1][0] >= col: stack.pop()
            stack.append([col, set()]); continue
        m = prop.search(line)
        if not m or not stack: continue
        key, val = m.groups()
        if key == "IOCalloutDevice":
            if any(product in s[1] for s in stack) and val.startswith("/dev/cu.") and val not in out: out.append(val)
        else:
            stack[-1][1].add(val)
    return out


def _mac_candidates():
    for cls in ("IOUSBHostDevice", "IOUSBDevice"):   # IOUSBDevice: macOS 10.10 and older
        found = _mac_ports_from_ioreg(_run(["ioreg", "-r", "-l", "-w0", "-c", cls], 4))
        if found: return found
    return []


def _linux_candidates(root="/"):
    out = []
    sysd = os.path.join(root, "sys/class/tty")
    try: names = sorted(os.listdir(sysd))
    except OSError: names = []
    for n in names:
        if not (n.startswith("ttyACM") or n.startswith("ttyUSB")): continue
        try:
            with open(os.path.join(sysd, n, "device", "..", "product"), encoding="utf-8", errors="replace") as f:
                if f.read().strip() == PRODUCT: out.append("/dev/" + n)
        except OSError: pass
    byid = os.path.join(root, "dev/serial/by-id")                     # fallback: udev's own names
    try:
        for n in sorted(os.listdir(byid)):
            if PRODUCT.replace(" ", "_") in n:
                p = os.path.realpath(os.path.join(byid, n))
                if root == "/" and p not in out: out.append(p)
    except OSError: pass
    return out


# The COM port's own name, or its parent's (a composite USB device reports the CDC interface's string on the
# child and the product string on the parent). Get-PnpDevice needs Windows 8 or later; on Windows 7 this finds nothing.
_WIN_PS = (
    "$n='%s'; "
    "function D($i){ if($i){ (Get-PnpDeviceProperty -InstanceId $i -KeyName DEVPKEY_Device_BusReportedDeviceDesc "
    "-ErrorAction SilentlyContinue).Data } }; "
    "Get-PnpDevice -Class Ports -PresentOnly -ErrorAction SilentlyContinue | ForEach-Object { "
    "$par=(Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName DEVPKEY_Device_Parent -ErrorAction SilentlyContinue).Data; "
    "if ((D $_.InstanceId) -eq $n -or (D $par) -eq $n -or $_.FriendlyName -like ($n + '*')) { "
    "(Get-ItemProperty -Path ('HKLM:\\SYSTEM\\CurrentControlSet\\Enum\\' + $_.InstanceId + '\\Device Parameters') "
    "-Name PortName -ErrorAction SilentlyContinue).PortName } }" % PRODUCT)


def _windows_has_ports():
    """False only when Windows itself lists no serial port at all, as on most PCs: PowerShell (seconds of work on an old
    PC, at the start of every job) then has nothing to look for."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM") as k:
            return winreg.QueryInfoKey(k)[1] > 0
    except FileNotFoundError: return False
    except Exception: return True


def _windows_candidates():
    if not _windows_has_ports(): return []
    out = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _WIN_PS], WIN_PS_TIMEOUT)
    return [l.strip() for l in out.splitlines() if re.fullmatch(r"COM\d{1,3}", l.strip())]


def candidates():
    """Serial ports whose USB product string is "Unbrick Brain". UNBRICK_BRAIN_PORT forces one (still PING-checked)."""
    forced = os.environ.get("UNBRICK_BRAIN_PORT")
    if forced: return [forced]
    try:
        if sys.platform == "darwin": return _mac_candidates()
        if sys.platform.startswith("linux"): return _linux_candidates()
        if os.name == "nt": return _windows_candidates()
    except Exception:
        pass
    return []


# ------------------------------------------------------------------ the device
def _pong(buf):
    for line in buf.replace(b"\r", b"\n").split(b"\n"):
        line = line.strip()
        if line == b"PONG" or line.startswith(b"PONG "): return True
    return False


def _handshake(port, timeout):
    """Send PING (at most twice) and wait for a PONG line. Nothing else is ever written here."""
    end = time.monotonic() + timeout
    port.flush_input()
    for attempt in range(2):
        port.write(b"PING\n", WRITE_TIMEOUT)
        buf = b""
        stop = min(end, time.monotonic() + timeout / 2)
        while time.monotonic() < stop:
            buf += port.read(min(0.05, max(0.0, stop - time.monotonic())))
            if len(buf) > 4096: buf = buf[-256:]       # a chatty device can't make us hold on to its noise
            if _pong(buf): return True
        if time.monotonic() >= end: break
    return False


def _clean(s, limit):
    s = re.sub(r"[^\x20-\x7e]+", " ", str(s))            # printable ASCII only; no newlines can sneak in a 2nd command
    return re.sub(r" +", " ", s).strip()[:limit]


class Brain:
    """A verified brain. Every method is time-limited, never raises, and returns False once the device is gone."""

    def __init__(self, port, path):
        self._port, self.path = port, path
        self._lock = threading.Lock()

    @classmethod
    def find(cls, ports=None, timeout=FIND_TIMEOUT):
        """The first plugged-in brain that answers PING, or None. ports: test hook to skip discovery."""
        try:
            end = time.monotonic() + timeout
            for p in (candidates() if ports is None else ports):
                left = end - time.monotonic()
                if left <= 0: break
                port = None
                try:
                    port = _open(p)
                    if _handshake(port, min(PING_TIMEOUT, left)):
                        return cls(port, p)
                except Exception:
                    pass
                if port: port.close()
        except Exception:
            pass
        return None

    @property
    def alive(self):
        return self._port is not None

    def _drop(self):
        if self._port: self._port.close()
        self._port = None

    def _send(self, line):
        with self._lock:
            if not self._port: return False
            try:
                for _ in range(8):                  # throw away whatever the device said since last time
                    if not self._port.read(0): break
                self._port.write(line.encode("ascii", "replace") + b"\n", WRITE_TIMEOUT)
                return True
            except Exception:
                self._drop(); return False

    def ping(self):
        with self._lock:
            if not self._port: return False
            try:
                if _handshake(self._port, PING_TIMEOUT): return True
            except Exception:
                pass
            self._drop(); return False

    def state(self, name, percent=None):
        try: name = str(name).strip().lower()
        except Exception: return False
        if name not in STATES: return False
        if percent is None: return self._send("STATE " + name)
        try: pct = max(0, min(100, int(percent)))
        except Exception: return self._send("STATE " + name)     # not a number (or inf): drop the percent
        return self._send("STATE %s %d" % (name, pct))

    def text(self, msg):
        try: msg = _clean(msg.decode("ascii", "replace") if isinstance(msg, bytes) else msg, TEXT_MAX)
        except Exception: return False
        return self._send("TEXT " + msg if msg else "TEXT")     # empty clears the screen's message

    def close(self):
        with self._lock: self._drop()


# ------------------------------------------------------------------ command line
def _cli(argv):
    usage = 'Use: brain.py ping | state NAME [PERCENT] | text "MESSAGE" | demo'
    if not argv or argv[0] not in ("ping", "state", "text", "demo"):
        print(usage); return 2
    if argv[0] == "state" and len(argv) < 2 or argv[0] == "text" and len(argv) < 2:
        print(usage); return 2
    if argv[0] == "state" and argv[1].strip().lower() not in STATES:      # a wrong command is 2 even with no brain
        print("The state must be one of: " + ", ".join(STATES) + "."); return 2
    b = Brain.find()
    if not b:
        print("No Unbrick Brain is plugged in (or it didn't answer)."); return 1
    cmd = argv[0]
    if cmd == "ping":
        print("The Unbrick Brain is plugged in and answering."); ok = True
    elif cmd == "state":
        ok = b.state(argv[1], argv[2] if len(argv) > 2 else None)
        if not ok and b.alive: b.close(); print("The state must be one of: " + ", ".join(STATES) + "."); return 2
    elif cmd == "text":
        ok = b.text(" ".join(argv[1:]))
    else:
        steps = [("scanning", None, "Working"), ("fixing", 5, "Checking and repairing"), ("fixing", 15, "Found 2 to fix"),
                 ("scanning", 20, "Checking again"), ("scanning", 92, "Saving rescue info"), ("done", 100, "All good"),
                 ("attention", 100, "1 problem needs you"), ("error", None, "Couldn't start that tool"), ("idle", None, "")]
        ok = True
        for name, pct, msg in steps:
            print("  " + name + (" %d%%" % pct if pct is not None else "") + (": " + msg if msg else ""))
            ok = b.state(name, pct) and b.text(msg) and ok
            time.sleep(1.5)
    b.close()
    if not ok:
        print("The Unbrick Brain stopped answering."); return 1
    if cmd != "ping": print("Sent.")
    return 0


def _main():
    try:
        rc = _cli(sys.argv[1:]); sys.stdout.flush(); return rc
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:                               # piped into something that quit early
        try: os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except Exception: pass
        return 1
    except Exception:
        try: print("Couldn't talk to the Unbrick Brain.")
        except Exception: pass
        return 1


if __name__ == "__main__":
    sys.exit(_main())
