#!/usr/bin/env python3
"""Disk guard: check a drive's health before heavy repairs, and save your files first if it is failing.

  python3 diskguard.py check [--disk NAME]... [--no-probe] [--json]
        healthy / worn / failing for each drive this computer uses (SMART or NVMe health, the system log's read
        errors, and a short read test for drives that don't report SMART). Saves the verdict for 'gate'.
        Exit 0 healthy, 1 worn (repairs may go ahead), 3 failing (write-heavy repairs are paused),
        4 couldn't check (no drive found, the system drive wouldn't say, or this tool itself failed), 2 wrong command.
  python3 diskguard.py gate "<repair>"
        Ask before a write-heavy repair (fsck, chkdsk, DISM, sfc, big scans). Exit 0 = go ahead, 3 = paused.
        Uses the verdict from the last hour, otherwise checks quickly first. Prints one plain line.
  python3 diskguard.py grab [--disk NAME]... [--from FOLDER]... [--to FOLDER] [--timeout SEC] [--countdown SEC]
        Emergency grab: copy Documents, Desktop, Pictures, Videos, Downloads, browser bookmarks and password
        files and email to the stick (or the drive with the most room), newest and smallest first, with a
        manifest and SHA-256 checksums. A file that doesn't answer within --timeout seconds (default 10) is
        skipped, never retried, so a dying drive isn't hammered. Run it again to continue where it stopped.
  python3 diskguard.py image NAME [--to FOLDER] [--thorough] [--builtin]
        Full copy of a failing drive to an image file on another drive (GNU ddrescue when it is there, else a
        built-in copier that writes a ddrescue-compatible map). Repair the copy, never the dying original.
  python3 diskguard.py auto [--countdown SEC]
        All of it in one go: check; if a drive is failing, pause heavy repairs, count down, grab, offer an image.
  python3 diskguard.py allow          after you have a copy: let repairs run on the failing drive anyway (asks)
  python3 diskguard.py status         the saved verdict, as JSON, for the app

Nothing is written to a failing drive by this tool, nothing is deleted, and nothing leaves the computer.
MODE=scan changes nothing (no grab); MODE=auto never waits for a person; MODE=ask (default) counts down first.
Python 3 standard library only. Mac, Linux / Raspberry Pi and Windows. Raw drive access needs admin rights.
"""
import json, os, sys, time

# ================================================================== the worker (a separate process)
# Reads from a failing drive can hang for minutes inside the operating system. Every read of the drive is
# done by this small helper process, so the main program can give up on it after a short silence and go on.

def _code(e, side="src"):
    import errno
    n = getattr(e, "errno", None)
    words = {errno.EIO: "unreadable", errno.EACCES: "denied", errno.EPERM: "denied", errno.ENOENT: "gone",
             errno.ENOSPC: "full", errno.ENAMETOOLONG: "name", errno.EINVAL: "name", errno.EROFS: "readonly",
             errno.EFBIG: "toobig", errno.ENXIO: "gone", errno.ENODEV: "gone"}
    if isinstance(e, MemoryError): w = "memory"
    else: w = words.get(n, "error%s" % ("-%d" % n if n else ""))
    return ("dst_" + w) if side == "dst" else w

def _worker():
    import hashlib, mmap, stat as st_
    win = os.name == "nt"
    BIN = getattr(os, "O_BINARY", 0)
    out = sys.stdout

    def emit(o):
        out.write(json.dumps(o, separators=(",", ":")) + "\n"); out.flush()

    def w_list(c):
        try: it = list(os.scandir(c["path"]))
        except OSError as e: return emit({"err": _code(e)})
        ents = []
        for e in it:
            try:
                if e.is_symlink(): ents.append([e.name, "l", 0, 0, 0]); continue
                s = e.stat(follow_symlinks=False)
                if st_.S_ISDIR(s.st_mode): ents.append([e.name, "d", 0, int(s.st_mtime), 0]); continue
                if not st_.S_ISREG(s.st_mode): ents.append([e.name, "o", 0, 0, 0]); continue
                cloud = 0
                if win and getattr(s, "st_file_attributes", 0) & (0x400000 | 0x40000 | 0x1000): cloud = 1   # online-only
                if getattr(s, "st_flags", 0) & 0x40000000: cloud = 1                                          # Mac: dataless
                ents.append([e.name, "f", s.st_size, s.st_mtime, cloud])
            except OSError as x:
                ents.append([e.name, "e", 0, 0, _code(x)])
        emit({"ok": 1, "entries": ents})

    def w_copy(c):
        src, tmp = c["src"], c["tmp"]
        fl = os.O_RDONLY | BIN
        na = getattr(os, "O_NOATIME", 0)             # Linux: don't even write a "last read" time to the dying drive
        try:
            try: fd = os.open(src, fl | na)
            except OSError: fd = os.open(src, fl)
        except OSError as e: return emit({"err": _code(e), "n": 0})
        try:
            if hasattr(os, "posix_fadvise"):
                try: os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_SEQUENTIAL)
                except OSError: pass
            emit({"ph": "w"})                    # from here the destination may be the slow one, not the drive
            try: wd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | BIN, 0o644)
            except OSError as e: return emit({"err": _code(e, "dst"), "n": 0})
            h = hashlib.sha256(); n = 0; last = time.time()
            try:
                while True:
                    emit({"ph": "r"})
                    try: b = os.read(fd, 1 << 20)
                    except OSError as e: return emit({"err": _code(e), "n": n})
                    if not b: break
                    emit({"ph": "w"})
                    try:
                        mv = memoryview(b)
                        while mv:
                            k = os.write(wd, mv); mv = mv[k:]
                    except OSError as e: return emit({"err": _code(e, "dst"), "n": n})
                    h.update(b); n += len(b)
                    if time.time() - last > 0.5: emit({"p": n}); last = time.time()
                emit({"ph": "w"})
                if n >= 8 << 20:
                    try: os.fsync(wd)
                    except OSError: pass
            finally:
                os.close(wd)
            try: os.utime(tmp, (c["mtime"], c["mtime"]))
            except (OSError, TypeError, ValueError): pass
            emit({"ok": 1, "sha": h.hexdigest(), "n": n})
        finally:
            os.close(fd)

    bufs = {}

    def w_read(c):
        dev, start, end, chunk = c["dev"], int(c["start"]), int(c["end"]), int(c["chunk"])
        fd = None; direct = False
        try:
            if hasattr(os, "O_DIRECT"):
                try: fd = os.open(dev, os.O_RDONLY | os.O_DIRECT); direct = True
                except OSError: fd = None
            if fd is None: fd = os.open(dev, os.O_RDONLY | BIN)
        except OSError as e: return emit({"err": _code(e)})
        wd = None
        try:
            if c.get("img"):
                try: wd = os.open(c["img"], os.O_RDWR | BIN)
                except OSError as e: return emit({"err": _code(e, "dst")})
            off = start
            while off < end:
                n = min(chunk, end - off)
                try:
                    if direct:
                        if n not in bufs: bufs[n] = mmap.mmap(-1, n)
                        b = bufs[n]; got = os.preadv(fd, [b], off); data = b[:got]
                    else:
                        os.lseek(fd, off, 0); data = b""
                        while len(data) < n:
                            x = os.read(fd, n - len(data))
                            if not x: break
                            data += x
                    if len(data) < n: raise OSError(5, "short read")
                except OSError as e:
                    return emit({"bad": [off, n], "e": _code(e)})
                if wd is not None:
                    emit({"ph": "w"})
                    try:
                        os.lseek(wd, off, 0); mv = memoryview(data)
                        while mv:
                            k = os.write(wd, mv); mv = mv[k:]
                    except OSError as e: return emit({"err": _code(e, "dst")})
                emit({"c": [off, n]})
                off += n
            if wd is not None:
                emit({"ph": "w"})
                try: os.fsync(wd)
                except OSError: pass
            emit({"done": 1})
        finally:
            os.close(fd)
            if wd is not None: os.close(wd)

    for line in sys.stdin:
        try: c = json.loads(line)
        except ValueError: continue
        op = c.get("op")
        try:
            if op == "list": w_list(c)
            elif op == "copy": w_copy(c)
            elif op == "read": w_read(c)
            elif op == "quit": break
        except Exception as e:                   # the main program is waiting for an answer: always give one
            try: emit({"err": _code(e)})
            except Exception: break


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "_worker":
    try: _worker()
    except (KeyboardInterrupt, BrokenPipeError, OSError): pass
    sys.exit(0)

# ================================================================== the main program

import fnmatch, glob, hashlib, platform, queue, re, shutil, subprocess, threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import drivetools as dt
except Exception:                    # shipped side by side on the stick; without it we can't list drives
    dt = None

OS = "mac" if sys.platform == "darwin" else "windows" if os.name == "nt" else "linux"
MODE = (os.environ.get("MODE") or "ask").strip().lower()
if MODE not in ("ask", "auto", "scan"): MODE = "ask"
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
HOST = re.sub(r"[^A-Za-z0-9._-]", "_", platform.node().split(".")[0] or "computer")[:40] or "computer"
GiB, MiB = 1 << 30, 1 << 20
REPORT = []
QUIET = [False]


class Stop(Exception):
    """A plain-English reason to stop. Printed as-is, never as a traceback."""


def say(msg=""):
    REPORT.append(msg)
    if QUIET[0]: return
    try: print(msg, flush=True)
    except UnicodeEncodeError: print(msg.encode("ascii", "replace").decode(), flush=True)
    except (BrokenPipeError, OSError): pass

def ts(): return time.strftime("%H:%M:%S")
def step(n, m, title): say(""); say(f"[{n}/{m}] {title}")
def warn(msg): say(f"{ts()} WARNING {msg}")
def alert(msg): say(f"{ts()} ALERT {msg}")
def found(msg): say(f"FOUND: {msg}")

def hsize(n):
    n = float(n or 0)
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return f"{int(n)} bytes" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1000.0

def hdur(sec):
    sec = int(max(0, sec))
    if sec < 90: return f"{sec} s"
    if sec < 5400: return f"{sec // 60} min"
    return f"{sec // 3600} h {sec % 3600 // 60} min"

def run(cmd, timeout=60):
    """(exit code, output text). Never raises: missing program 127, too slow 124."""
    kw = {}
    if OS == "windows": kw["creationflags"] = 0x08000000
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                           timeout=timeout, universal_newlines=True, errors="replace", **kw)
        return p.returncode, p.stdout or ""
    except subprocess.TimeoutExpired:
        return 124, ""
    except (OSError, ValueError):
        return 127, ""

def ps_json(script, timeout=90):
    rc, out = run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script], timeout)
    try: j = json.loads(out.strip() or "null")
    except ValueError: return []
    if j is None: return []
    return j if isinstance(j, list) else [j]

def is_admin():
    if OS == "windows":
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return os.geteuid() == 0

def need_drivetools():
    if dt is None:
        raise Stop("A part of Unbrick is missing from the stick (drivetools.py). Run 'selfcheck.py verify' to repair the stick.")
    dt.STICK = STICK

def reports_dir():
    for d in (os.path.join(STICK, "Reports"),
              os.path.join(os.environ.get("TEMP", "C:\\Windows\\Temp"), "unbrick-reports") if OS == "windows" else "/var/tmp/unbrick-reports"):
        try:
            os.makedirs(d, exist_ok=True)
            t = os.path.join(d, ".dg-write-test"); open(t, "w").close(); os.remove(t)
            return d
        except OSError:
            continue
    return None

def state_path():
    d = reports_dir()
    return os.path.join(d, f"diskguard-{HOST}.json") if d else None

def save_report(kind):
    d = reports_dir()
    if not d or not REPORT: return
    try:
        with open(os.path.join(d, f"{HOST}-{time.strftime('%Y-%m-%d_%H%M')}-diskguard-{kind}.txt"), "a", encoding="utf-8") as f:
            f.write("\n".join(REPORT) + "\n")
    except OSError:
        pass


# ------------------------------------------------------------------ worker handle

DEST_TIMEOUT = 120          # the stick or backup drive may pause for a while when flushing: that's not the failing drive

class Silence(Exception):
    """The drive stopped answering (no progress for the whole timeout)."""

class Worker:
    STUCK = []                     # helpers that were stopped while the drive held them

    def __init__(self):
        kw = {}
        if OS == "windows": kw["creationflags"] = 0x08000000
        self.p = subprocess.Popen([sys.executable, "-I", os.path.abspath(__file__), "_worker"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True,
                                  encoding="utf-8", bufsize=1, **kw)
        self.q = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        try:
            for line in self.p.stdout:
                try: self.q.put(json.loads(line))
                except ValueError: pass
        except (OSError, ValueError):
            pass
        self.q.put(None)

    def send(self, **cmd):
        try: self.p.stdin.write(json.dumps(cmd) + "\n"); self.p.stdin.flush()
        except (OSError, ValueError): pass

    def get(self, timeout):
        try: m = self.q.get(timeout=timeout)
        except queue.Empty: raise Silence()
        if m is None: return {"err": "crashed"}
        return m

    def kill(self):
        try: self.p.kill()
        except OSError: pass
        Worker.STUCK.append(self.p)
        threading.Thread(target=self.p.wait, daemon=True).start()

    def close(self):
        self.send(op="quit")
        try: self.p.stdin.close()
        except OSError: pass
        try: self.p.wait(5)
        except subprocess.TimeoutExpired: self.kill()
        try: self.p.stdout.close()
        except (OSError, ValueError): pass

    @classmethod
    def stuck(cls):
        cls.STUCK = [p for p in cls.STUCK if p.poll() is None]
        return len(cls.STUCK)

def wait_for_stuck(limit):
    end = time.time() + limit
    while Worker.stuck() and time.time() < end: time.sleep(0.5)
    return Worker.stuck() == 0


# ================================================================== health: SMART / NVMe

def smartctl_path():
    """smartctl from the computer, else the stick's portable copy for this system."""
    p = shutil.which("smartctl")
    if p: return p
    m = platform.machine().lower()
    arch = {"amd64": "x86_64", "x64": "x86_64", "arm64": "aarch64", "armv7l": "armhf", "armv6l": "armhf"}.get(m, m)
    T = os.path.join(STICK, "Tools")
    c = {"linux": [os.path.join(T, "Linux", "smartmontools", arch, "smartctl"), os.path.join(T, "Linux", "smartmontools", "bin", "smartctl")],
         "mac": [os.path.join(T, "Mac", "smartmontools", "bin", "smartctl")],
         "windows": [os.path.join(T, "Windows", "smartmontools", "bin", "smartctl.exe")]}[OS]
    for f in c:
        if os.path.isfile(f):
            if OS != "windows" and not os.access(f, os.X_OK):
                try: os.chmod(f, 0o755)
                except OSError: pass
            return f
    return ""

def smart_json(disk):
    """smartctl -x as a dict, trying the device types USB adapters need. {} if the drive won't say."""
    sm = smartctl_path()
    if not sm: return {}
    dev = disk.node if OS != "windows" else f"/dev/pd{disk.extra.get('number')}"
    for extra in ([], ["-d", "sat"], ["-d", "sntjmicron"], ["-d", "sntasmedia"], ["-d", "sntrealtek"]):
        rc, out = run([sm, "-x", "-j"] + extra + [dev], 90)
        try: j = json.loads(out or "{}")
        except ValueError: j = {}
        if j and any(k in j for k in ("smart_status", "nvme_smart_health_information_log", "ata_smart_attributes",
                                       "scsi_grown_defect_list", "scsi_error_counter_log")):
            return j
        if rc == 124: break            # the drive is too slow even to answer: don't keep asking
    return {}

def recent_read_errors(table, hours):
    """How many entries of the drive's own error log are an area it couldn't read, in its last 30 days of running.
    The log is never emptied, so older ones (and refused commands or cable blips) say nothing about today. None: it doesn't say when."""
    if not table or not isinstance(hours, int): return None
    n = 0
    for e in table:
        at = e.get("lifetime_hours")
        if not isinstance(at, int): return None
        age = (hours - at) % 65536 if hours > 65535 else hours - at          # the drive notes the hour in 16 bits
        what = e.get("error_description") or ""; reg = (e.get("completion_registers") or {}).get("error") or 0
        if age <= 720 and (re.search(r"\b(UNC|IDNF|AMNF)\b", what) or not what and reg & 0x51): n += 1
    return n

def facts_from_smartctl(j):
    """The few numbers that matter, from smartctl's JSON."""
    f = {"source": "SMART"}
    if "smart_status" in j: f["passed"] = (j.get("smart_status") or {}).get("passed")   # None: the drive didn't say
    attrs = {}
    for a in ((j.get("ata_smart_attributes") or {}).get("table") or []):
        if "bogus" in (a.get("name") or "").lower(): continue      # smartctl knows this model reports nonsense here (Crucial MX500 pending sectors)
        try:
            raw = (a.get("raw") or {}); wf = (a.get("when_failed") or "").strip().lower()
            rv = raw.get("value", 0)
            # some drives pack several counters in the raw value; the low 16/32 bits are the count
            if a.get("id") in (5, 196, 197, 198, 187, 199) and isinstance(rv, int) and rv > 0xFFFFFFFF: rv &= 0xFFFF
            attrs[int(a["id"])] = {"value": a.get("value"), "thresh": a.get("thresh"), "raw": int(rv or 0),
                                   "failing": bool(wf), "worn": bool(wf) and ("past" in wf or (a.get("flags") or {}).get("prefailure") is False)}
        except (KeyError, TypeError, ValueError):
            pass
    if attrs: f["attr"] = attrs
    nv = j.get("nvme_smart_health_information_log")
    if isinstance(nv, dict): f["nvme"] = nv
    st = ((j.get("ata_smart_self_test_log") or {}).get("standard") or {}).get("table") or []
    for t in st[:5]:                                      # newest first
        s = (t.get("status") or {})
        if s.get("passed") is False and "read" in (s.get("string") or "").lower():
            f["selftest_read_failure"] = True; break
        if s.get("passed") and "extended" in ((t.get("type") or {}).get("string") or "").lower(): break      # the whole drive read fine since
    nst = (j.get("nvme_self_test_log") or {}).get("table") or []
    for t in nst[:5]:
        res = t.get("self_test_result") or {}; r = (res.get("string") or "").lower()
        # 5, 6, 7 = failed. "Completed without error" (0) is a pass, although it has the word "error" in it
        if res["value"] in (5, 6, 7) if isinstance(res.get("value"), int) else "without error" not in r and ("fail" in r or "error" in r): f["selftest_read_failure"] = True; break
        if res.get("value") == 0 and "extended" in ((t.get("self_test_code") or {}).get("string") or "").lower(): break
    if (j.get("power_on_time") or {}).get("hours") is not None: f["hours"] = j["power_on_time"]["hours"]
    el = j.get("ata_smart_error_log") or {}
    for part in (el.get("extended") or {}, el.get("summary") or {}):
        if part.get("count"): f["ata_errors"] = int(part["count"]); f["ata_recent"] = recent_read_errors(part.get("table"), f.get("hours")); break
    if "scsi_grown_defect_list" in j: f["scsi_defects"] = int(j.get("scsi_grown_defect_list") or 0)
    sc = j.get("scsi_error_counter_log") or {}
    unc = sum(int((sc.get(k) or {}).get("total_uncorrected_errors") or 0) for k in ("read", "write", "verify"))
    if sc: f["scsi_uncorrected"] = unc
    if (j.get("temperature") or {}).get("current") is not None: f["temp"] = j["temperature"]["current"]
    eu = j.get("endurance_used") or {}
    if eu.get("current_percent") is not None and not f.get("nvme"): f["wear_pct"] = eu["current_percent"]
    return f

def facts_from_mac(disk):
    info = disk.extra.get("info") or {}
    f = {"source": "macOS"}
    if info.get("SMARTStatus") in ("Verified", "Failing"): f["passed"] = info["SMARTStatus"] == "Verified"
    k = info.get("SMARTDeviceSpecificKeysMayVaryNotGuaranteed") or {}
    if k:
        f["nvme"] = {"percentage_used": k.get("PERCENTAGE_USED"), "available_spare": k.get("AVAILABLE_SPARE"),
                     "available_spare_threshold": k.get("AVAILABLE_SPARE_THRESHOLD"),
                     "media_errors": (k.get("MEDIA_ERRORS_0") or 0), "critical_warning": 0}
        if k.get("POWER_ON_HOURS_0") is not None: f["hours"] = k["POWER_ON_HOURS_0"]
    return f if len(f) > 1 else {}

WIN_HEALTH = r"""$ErrorActionPreference='SilentlyContinue'
$o=@(); foreach($p in Get-PhysicalDisk){ $r=$p | Get-StorageReliabilityCounter
$o+=[pscustomobject]@{N="$($p.DeviceId)";Health="$($p.HealthStatus)";Op="$($p.OperationalStatus)";Wear=$r.Wear;
RU=$r.ReadErrorsUncorrected;WU=$r.WriteErrorsUncorrected;RT=$r.ReadErrorsTotal;Temp=$r.Temperature;Hours=$r.PowerOnHours} }
$o | ConvertTo-Json -Compress"""

_WIN_ROWS = None
def facts_from_windows(disk):
    global _WIN_ROWS
    if _WIN_ROWS is None: _WIN_ROWS = ps_json(WIN_HEALTH)
    n = str(disk.extra.get("number"))
    for r in _WIN_ROWS:
        if not isinstance(r, dict) or str(r.get("N")) != n: continue
        f = {"source": "Windows"}
        h = r.get("Health") or ""
        if h == "Unhealthy" or "Predictive Failure" in (r.get("Op") or ""): f["passed"] = False
        elif h == "Healthy": f["passed"] = True
        if h == "Warning": f["win_warning"] = True
        nv = {}
        if r.get("Wear") is not None: nv["percentage_used"] = r["Wear"]
        unc = (r.get("RU") or 0) + (r.get("WU") or 0)
        if unc: f["win_uncorrected"] = unc
        if nv: f["nvme"] = dict(nv, media_errors=0, critical_warning=0)
        if r.get("Hours"): f["hours"] = r["Hours"]
        if r.get("Temp"): f["temp"] = r["Temp"]
        return f
    return {}


def grade_facts(f, log, probe):
    """(grade, reasons, notes, cable). grade: healthy / worn / failing / unknown. Reasons are plain English."""
    bad, worn, notes = [], [], []
    cable = False
    if f.get("passed") is False: bad.append("the drive's own self-check (SMART) says it is failing")
    A = f.get("attr") or {}
    def raw(i): return (A.get(i) or {}).get("raw", 0) or 0
    for i, a in A.items():
        if a.get("failing") and not a.get("worn") and i not in (190, 194):
            bad.append(f"the drive marks one of its health values (attribute {i}) as past its failure limit"); break
    else:
        old = [i for i, a in A.items() if a.get("worn") and i not in (190, 194)]
        if old: worn.append(f"one of the drive's health values (attribute {old[0]}) has reached the end of its normal range")
    if raw(197): bad.append(f"{raw(197)} areas couldn't be read and are waiting to be replaced (pending sectors)")
    if raw(198): bad.append(f"{raw(198)} areas could not be read at all (uncorrectable sectors)")
    if raw(187): bad.append(f"the drive has reported {raw(187)} read errors it couldn't correct")
    r5 = raw(5) or raw(196)
    if r5 >= 50: bad.append(f"{r5} worn-out areas have already been swapped for spares (reallocated sectors)")
    elif r5: worn.append(f"{r5} worn-out areas have been swapped for spares (reallocated sectors)")
    if raw(199): notes.append(f"{raw(199)} data-transfer (CRC) errors over the drive's life: a sign of a loose or poor cable, not the drive itself")
    for i in (177, 231, 233, 202, 169):
        a = A.get(i)
        if a and isinstance(a.get("value"), int) and 0 < a["value"] <= 10:
            worn.append("the SSD is near the end of its rated life"); break
    nv = f.get("nvme") or {}
    if nv:
        cw = nv.get("critical_warning") or 0
        try: cw = int(cw)
        except (TypeError, ValueError): cw = 0
        if cw & 0x04: bad.append("the SSD says its reliability is degraded")
        if cw & 0x08: bad.append("the SSD has switched itself to read-only to protect your data")
        if cw & 0x01: bad.append("the SSD has run out of spare space")
        if cw & 0x02: notes.append("the SSD has been too hot")
        sp, th = nv.get("available_spare"), nv.get("available_spare_threshold")
        if isinstance(sp, int) and isinstance(th, int) and th > 0 and sp < th and not cw & 0x01:
            bad.append(f"the SSD is running out of spare space ({sp}% left)")
        me = nv.get("media_errors") or 0
        if me: bad.append(f"the SSD has recorded {me} data errors it could not fix (media errors)")
        pu = nv.get("percentage_used")
        if isinstance(pu, (int, float)):
            if pu > 90: worn.append(f"the SSD has used {pu}% of its rated life")
            else: notes.append(f"SSD wear: {pu}% of its rated life used")
    if isinstance(f.get("wear_pct"), (int, float)) and f["wear_pct"] > 90: worn.append(f"the drive has used {f['wear_pct']}% of its rated life")
    if f.get("selftest_read_failure"): bad.append("the drive's last self-test hit an area it could not read")
    if f.get("win_uncorrected"): bad.append(f"Windows has counted {f['win_uncorrected']} errors on this drive that couldn't be corrected")
    if f.get("win_warning"): worn.append("Windows rates this drive's health as 'Warning'")
    if f.get("scsi_uncorrected"): bad.append(f"the drive has {f['scsi_uncorrected']} errors it couldn't correct")
    sd = f.get("scsi_defects") or 0
    if sd >= 50: bad.append(f"{sd} damaged areas have been found and set aside")
    elif sd: worn.append(f"{sd} damaged areas have been found and set aside")
    ae, new = f.get("ata_errors"), f.get("ata_recent")
    if ae and new is None: worn.append(f"the drive's own error log has {ae} entr{'ies' if ae != 1 else 'y'}")
    elif ae and new: worn.append(f"the drive couldn't read an area {new} time{'s' if new != 1 else ''} in its last 30 days of use")
    elif ae: notes.append(f"its own error log has {ae} old or minor entr{'ies' if ae != 1 else 'y'}: nothing to worry about")
    h = f.get("hours")
    if isinstance(h, int) and h > 50000: notes.append(f"it has been running for {h:,} hours (over 5 years)")
    t = f.get("temp")
    if isinstance(t, (int, float)) and t > 60: notes.append(f"it's running hot ({t} C)")

    # the system log: what actually happened when the computer read the drive
    if log:
        if log.get("medium"):
            bad.append(f"the system log shows the drive couldn't read some of its areas ({log['medium']} time{'s' if log['medium'] != 1 else ''} recently)")
        io = log.get("io", 0)
        if io >= 10: bad.append(f"the system log shows {io} read or write errors from this drive recently")
        elif io: worn.append(f"the system log shows {io} read or write error{'s' if io != 1 else ''} from this drive recently")
        if log.get("link"):
            cable = True
            notes.append(f"the system log shows {log['link']} connection (cable) error{'s' if log['link'] != 1 else ''} since the computer started: "
                         "reseat or replace the drive's cable (or try another port) before repairing anything")
    # a short read test, for drives that don't report SMART (SD cards, USB sticks)
    if probe:
        if probe.get("errors"):
            bad.append(f"{probe['errors']} of {probe['done']} test reads spread over the drive failed")
        if probe.get("stalled"):
            bad.append("the drive stopped answering during a short read test")
        if probe.get("slow", 0) >= 3:
            worn.append(f"{probe['slow']} of {probe['done']} test reads took over 3 seconds (the drive is struggling)")
    if bad: g = "failing"
    elif worn: g = "worn"
    elif f or probe or log is not None: g = "healthy"
    else: g = "unknown"
    return g, bad + worn, notes, cable


# ================================================================== health: the system log

MEDIUM = re.compile(r"medium error|unrecovered read error|\bUNC\b|uncorrect|critical medium error|media error|"
                    r"sense key\s*:\s*medium|auto reallocate failed|read error -", re.I)
LINK = re.compile(r"\bICRC\b|BadCRC|interface CRC|hard resetting link|SATA link down|"
                  r"COMRESET failed|limiting SATA link speed|SError:.*(?:CommWake|10B8B|Dispar|LinkSeq|Handshk)", re.I)
IO = re.compile(r"I/O error|Buffer I/O error|critical target error|blk_update_request|end_request|failed command: "
                r"(?:READ|WRITE)|timed? ?out|error -\d+ (?:sending|transferring)|reset controller|"
                r"metadata I/O error|csum failed|read-error|lost (?:async )?page write|0xe00002ca", re.I)

# said by healthy drives too: a start-up setting, clean-up commands a drive or USB adapter doesn't know, waking from sleep.
# (Damage in a file system, like "EXT4-fs error", isn't here either: a power cut does that, and the repair must not be held back.)
HARMLESS = re.compile(r"timeout set to|\((?:DISCARD|WRITE_ZEROES|SECURE_ERASE)\)|operation not supported|link is slow to respond", re.I)

def classify(line):
    if HARMLESS.search(line): return ""
    if LINK.search(line): return "link"
    if MEDIUM.search(line): return "medium"
    if IO.search(line): return "io"
    return ""

def lx_names(k):
    """Every name the Linux kernel uses for disk k in its messages."""
    alts = [re.escape(k) + r"(?:p?\d+)?", r"\[" + re.escape(k) + r"\]"]
    dev = os.path.realpath(f"/sys/block/{k}/device") if os.path.exists(f"/sys/block/{k}/device") else ""
    m = re.findall(r"/(ata\d+)/", dev)
    if m: alts.append(re.escape(m[-1]) + r"(?:\.\d\d)?")
    m = re.search(r"/(\d+:\d+:\d+:\d+)$", dev)
    if m: alts.append(r"sd " + re.escape(m.group(1)))
    m = re.search(r"/(nvme\d+)$", dev) or re.search(r"/(nvme\d+)/", dev)
    if m: alts.append(re.escape(m.group(1)))
    m = re.search(r"/(mmc\d+):", dev)
    if m: alts.append(re.escape(m.group(1)))
    return re.compile(r"(?<![\w-])(?:" + "|".join(alts) + r")(?![\w-])")

_LOGS = {}
_LOG_LOCK = threading.Lock()

def lx_log():
    """(lines from the last 7 days, lines from this boot): kernel messages only."""
    with _LOG_LOCK:
        if "lx" not in _LOGS: _LOGS["lx"] = _lx_log()
        return _LOGS["lx"]

def _lx_log():
    week = boot = ""
    if shutil.which("journalctl"):
        # not "-k": that only shows the time since the last restart, and a dying drive often causes one
        rc, week = run(["journalctl", "_TRANSPORT=kernel", "-q", "--no-pager", "-o", "cat", "--since", "-7d"], 90)
        rc2, boot = run(["journalctl", "-k", "-q", "--no-pager", "-o", "cat", "-b", "0"], 60)
    if not boot.strip():
        rc, boot = run(["dmesg"], 30)
        boot = re.sub(r"(?m)^\[\s*[\d.]+\]\s?", "", boot)
    if not week.strip(): week = boot
    return week.splitlines(), boot.splitlines()

def count_lines(lines, pat):
    c = {"medium": 0, "io": 0, "link": 0}
    for line in lines:
        if pat is not None and not pat.search(line): continue
        k = classify(line)
        if k: c[k] += 1
    return c

def lx_same_drive(lines, disk):
    """Drop lines about another drive that had this name earlier (sda and sdb can swap after a restart, a card gets replaced).
    The kernel announces the drive behind a name each time: its size (sda), its slot (nvme0) or the card's own name (mmcblk0)."""
    k = re.escape(disk.name); nv = re.match(r"nvme\d+", disk.name)
    if disk.name.startswith("sd") and disk.size:
        said = re.compile(r"\[" + k + r"\] (\d+) (\d+)-byte logical blocks"); same = lambda m: int(m.group(1)) * int(m.group(2)) == disk.size
    elif nv or disk.name.startswith("mmcblk"):
        me = dt.readf(f"/sys/class/nvme/{nv.group()}/address" if nv else f"/sys/block/{disk.name}/device/name").strip()
        if not me: return lines
        said = re.compile(r"nvme " + nv.group() + r": pci function (\S+)" if nv else k + r": mmc\w+:\w+ (.*?) ?[\d.]+ [KMGT]iB"); same = lambda m: m.group(1).strip() == me
    else: return lines
    out, mine = [], True
    for line in lines:
        m = said.search(line)
        if m: mine = same(m)
        if mine: out.append(line)
    return out

def mac_log():
    with _LOG_LOCK:
        if "mac" not in _LOGS: _LOGS["mac"] = _mac_log()
        return _LOGS["mac"]

def _mac_log():
    rc, out = run(["/usr/bin/log", "show", "--last", "3h", "--style", "compact", "--predicate",
                   'process == "kernel" AND (eventMessage CONTAINS[c] "I/O error" OR eventMessage CONTAINS[c] "media error" '
                   'OR eventMessage CONTAINS[c] "uncorrect" OR eventMessage CONTAINS[c] "0xe00002ca")'], 75)
    return None if rc == 124 else out.splitlines()

WIN_EVENTS = r"""$ErrorActionPreference='SilentlyContinue'
$s=(Get-Date).AddDays(-7); $p='disk','storahci','stornvme','iaStorA','iaStorAC','iaStorAVC','iaStorVD','UASPStor','USBSTOR'
Get-WinEvent -FilterHashtable @{LogName='System';StartTime=$s;Id=7,11,51,129,153,154} -MaxEvents 3000 | Where-Object { $p -contains $_.ProviderName } |
 ForEach-Object { [pscustomobject]@{Id=$_.Id;P="$($_.ProviderName)";M=("$($_.Message)" -replace '\s+',' ').Substring(0,[Math]::Min(300,("$($_.Message)" -replace '\s+',' ').Length))} } | ConvertTo-Json -Compress"""

def win_log():
    with _LOG_LOCK:
        if "win" not in _LOGS: _LOGS["win"] = ps_json(WIN_EVENTS, 120)
        return _LOGS["win"]

def win_log_counts(n):
    c = {"medium": 0, "io": 0, "link": 0}; retried = 0
    for e in win_log():
        if not isinstance(e, dict): continue
        # "\Device\Harddisk0\DR0", or in 153 and 154 "... for Disk 0 (PDO name: ...)", in the computer's own language
        m = re.search(r"Harddisk(\d+)", e.get("M") or "") or re.search(r".*\b(\d+)\W{1,4}(?:\w+\W+){0,3}?PDO", e.get("M") or "")
        if not m or str(m.group(1)) != str(n): continue
        i = e.get("Id"); p = (e.get("P") or "").lower()
        if p == "disk" and i == 7: c["medium"] += 1               # "has a bad block"
        elif p == "disk" and i in (51, 154): c["io"] += 1         # paging error, failed
        elif p == "disk" and i == 153: retried += 1               # slow, but it worked the second time
        elif p == "disk" and i == 11: c["link"] += 1              # controller error (cable, port, adapter)
        elif i == 129: c["io"] += 1                               # reset to device
    c["io"] = max(c["io"], min(retried, 9))                       # retries alone never make a drive "failing"
    return c

def log_counts(disk):
    """Counts of medium / io / link errors for this drive. None if the log couldn't be read."""
    if OS == "linux":
        week, boot = lx_log()
        if not week and not boot: return None
        pat = lx_names(disk.name)
        c = count_lines(lx_same_drive(week, disk), pat)
        c["link"] = count_lines(lx_same_drive(boot, disk), pat)["link"]
        return c
    if OS == "mac":
        lines = mac_log()
        if lines is None: return None
        names = [disk.name] + [p["name"] for p in disk.parts]
        model = (disk.model or "").lower()
        c = {"medium": 0, "io": 0, "link": 0}
        for line in lines:
            br = re.search(r"\[([^\]]+)\]", line)
            mine = any(re.search(r"(?<![\w])" + re.escape(n) + r"(?![\w])", line) for n in names)
            if not mine and br and model and br.group(1).strip().lower()[:12] in model: mine = True
            if not mine and disk.system and re.search(r"AppleANS|IONVMe|AppleNVMe", line): mine = True
            if mine:
                k = classify(line)
                if k: c[k] += 1
        return c
    return win_log_counts(disk.extra.get("number"))


# ================================================================== health: a short read test

def probe(disk, samples=24, stall=8.0):
    """Read samples spread over the drive through the helper. Nothing is written."""
    size = disk.size or 0
    if size <= 0: return {}
    chunk = MiB if size >= 64 * MiB else 64 * 1024
    n = max(1, size // chunk)
    idx = sorted(set([0, n - 1] + [int(i * (n - 1) / max(1, samples - 1)) for i in range(samples)]))
    w = Worker(); res = {"done": 0, "errors": 0, "slow": 0, "stalled": 0}
    try:
        for i in idx:
            off = i * chunk; t0 = time.time()
            w.send(op="read", dev=disk.raw, start=off, end=min(size, off + chunk), chunk=chunk)
            try:
                while True:
                    m = w.get(stall if res["done"] else max(stall, 20.0))     # a sleeping drive needs time to spin up
                    if "c" in m or "ph" in m: continue
                    break
            except Silence:
                res["stalled"] += 1; res["done"] += 1; w.kill(); w = Worker()
                if res["stalled"] >= 2: break
                continue
            res["done"] += 1
            if "bad" in m: res["errors"] += 1
            elif m.get("err") in ("unreadable",): res["errors"] += 1
            elif m.get("err"): res["denied"] = True; break      # no permission, unplugged, helper stopped: says nothing about the drive
            if time.time() - t0 > 3: res["slow"] += 1
    finally:
        try: w.close()
        except Exception: pass
    if res.get("denied"): return {}
    return res


# ================================================================== check / gate

def only_the_stick(d):
    """The Unbrick stick, which isn't checked. An installed app sits on the computer's own drive: that one is."""
    return d.stick and (not d.system or os.environ.get("UNBRICK_RESCUE") == "1")

def pick_disks(names):
    need_drivetools()
    if names:
        out = []
        for n in names:
            try: d, _ = dt.find_disk(n)
            except dt.Stop as e: raise Stop(str(e))
            if d not in out: out.append(d)
        return out
    disks = dt.all_disks()
    out = []
    for d in disks:
        if only_the_stick(d): continue
        if d.bus == "virtual" and not d.system: continue
        if d.system or (not d.removable and d.bus not in ("usb", "virtual")): out.append(d)
    # a mapping (LVM, encryption) is checked through the physical drives underneath it
    if OS == "linux":
        phys = [d for d in out if not glob.glob(f"/sys/block/{d.name}/slaves/*")]
        under = set()
        for d in out:
            for s in glob.glob(f"/sys/block/{d.name}/slaves/*"):
                under.add(dt.lx_parent(os.path.basename(s)))
        for d in disks:
            if d.name in under and d not in phys and not only_the_stick(d): phys.append(d)
        out = phys or out
    return out

def check_disk(d, do_probe=True):
    f = {}
    j = smart_json(d)
    if j: f = facts_from_smartctl(j)
    if not f and OS == "mac": f = facts_from_mac(d)
    if not f and OS == "windows": f = facts_from_windows(d)
    if OS == "windows" and f.get("source") == "SMART":     # Windows' own counters add what smartctl can't see via RAID
        w = facts_from_windows(d)
        for k in ("win_uncorrected", "win_warning"):
            if k in w: f[k] = w[k]
    log = log_counts(d)
    told = f.get("passed") is not None or any(k in f for k in ("attr", "nvme", "wear_pct", "scsi_defects", "scsi_uncorrected"))
    pr = {}
    if do_probe and not told and is_admin(): pr = probe(d)
    g, reasons, notes, cable = grade_facts(f, log, pr)
    if g == "healthy" and not told and not pr: g = "unknown"      # a quiet system log alone doesn't prove a drive is healthy
    return {"name": d.name, "desc": d.desc(), "system": bool(d.system), "grade": g, "reasons": reasons, "notes": notes,
            "cable": cable, "smart": bool(f), "log": log, "probe": pr or None, "size": d.size or 0}

def overall(rows):
    order = {"failing": 3, "worn": 2, "healthy": 1, "unknown": 0}
    g = max((r["grade"] for r in rows), key=lambda x: order[x], default="unknown")
    pause = any(r["grade"] == "failing" or r["cable"] for r in rows)
    return g, pause

LAST = [None]                  # this run's verdict, for when the stick can't be written
def save_state(rows):
    g, pause = overall(rows)
    st = {"time": time.time(), "host": HOST, "grade": g, "pause_heavy": pause,
          "failing": [r["name"] for r in rows if r["grade"] == "failing"], "disks": rows}
    old = load_state() or {}
    who = lambda s: {(r["name"], r["desc"]) for r in s.get("disks") or [] if r["grade"] == "failing"}      # names can swap between drives
    if old.get("allow") and who(old) == who(st): st["allow"] = old["allow"]
    LAST[0] = st; p = state_path()
    if p:
        try:
            with open(p + ".tmp", "w", encoding="utf-8") as fh: json.dump(st, fh, indent=1)
            os.replace(p + ".tmp", p)
        except OSError:
            pass
    return st

def load_state():
    p = state_path()
    if not p: return None
    try:
        with open(p, encoding="utf-8") as fh: return json.load(fh)
    except (OSError, ValueError):
        return None

def called(r):
    """What a person would call this drive."""
    return ("this computer's main drive" if r["system"] else f"the drive {r['name']}") + f" ({r['desc']})"

def explain(rows):
    for r in sorted(rows, key=lambda r: ("failing", "worn", "unknown", "healthy").index(r["grade"])):
        label = {"failing": "FAILING", "worn": "worn", "healthy": "healthy", "unknown": "couldn't tell"}[r["grade"]]
        say(f"  {r['name']} ({r['desc']}{', the main drive' if r['system'] else ''}): {label}")
        for x in r["reasons"]: say(f"   - {x}")
        for x in r["notes"]: say(f"   . {x}")
        if r["grade"] == "unknown":
            say("   . it doesn't report its health in a way Unbrick can read" + ("" if smartctl_path() else " without the free program smartctl, which isn't on this stick")
                + ("" if is_admin() else ", and a read test needs admin rights"))

def cmd_check(args, flags, quiet=False):
    names = [a for a in args]
    if not is_admin() and OS != "mac":
        say("  (Without admin rights some drives can't be asked. Run with sudo / as administrator for the full check.)")
    step(1, 2, "Asking each drive about its health (reading only" + (", under a minute for most drives)" if "--no-probe" not in flags else ")"))
    # another Unbrick tool that has only just had this checked says so, instead of making a tired drive go through it again
    st = load_state() if os.environ.get("UNBRICK_DISK_RECENT") == "1" and not names else None
    if st and st.get("host") == HOST and st.get("disks") and 0 <= time.time() - st.get("time", 0) < 180:
        rows = st["disks"]; say("  (checked a moment ago)")
    else:
        pre = threading.Thread(target={"linux": lx_log, "mac": mac_log, "windows": win_log}[OS], daemon=True)
        pre.start()                                      # reading the system log is slow: start it now, use it later
        disks = pick_disks(names)
        if not disks:
            save_state([])
            say("  No drive to check was found (USB sticks and the Unbrick stick itself aren't checked)."); return 4, None
        rows = []
        for d in disks:
            say(f"  checking {d.name} ({d.desc()})...")
            rows.append(check_disk(d, "--no-probe" not in flags))
        st = save_state(rows)
    step(2, 2, "Result")
    explain(rows)
    g, pause = st["grade"], st["pause_heavy"]
    if "--json" in flags: print(json.dumps(st))
    dying = [called(r) for r in rows if r["grade"] == "failing"]
    if dying:
        alert(f"{dying[0][0].upper() + dying[0][1:]} is failing{''.join(', and so is ' + x for x in dying[1:])}. Press 'Copy my files off' now, then replace it. "
              "Don't repair it first: a repair writes a lot and could finish it off.")
        return 3, st
    if pause:
        warn("A drive's cable or connection keeps dropping out. Before any repair, reseat or replace the cable (or use another port), then run this check again.")
        return 3, st
    if g == "worn":
        old = [called(r) for r in rows if r["grade"] == "worn"]
        warn(f"{old[0][0].upper() + old[0][1:]} is wearing out but still works{''.join(', and so is ' + x for x in old[1:])}. Back up your files soon and plan to replace it.")
        return 1, st
    unk = [r["name"] for r in rows if r["grade"] == "unknown"]
    if g == "healthy" and unk: say(f"  No problems found, but {', '.join(unk)} couldn't be checked, so keep a backup.")
    elif g == "healthy": say("  The drives are healthy. Nothing to do.")
    else: say("  Couldn't tell how healthy the drives are. That isn't a bad sign, but keep a backup.")
    return (4 if g == "unknown" or any(r["system"] and r["grade"] == "unknown" for r in rows) else 0), st

def cmd_gate(args, flags):
    what = " ".join(args).strip() or "this repair"
    st = load_state()
    if not st or time.time() - st.get("time", 0) > 3600 or st.get("host") != HOST:
        QUIET[0] = True                                  # a quick check, quietly
        try: _, st = cmd_check([], flags + ["--no-probe"])
        finally: QUIET[0] = False
    if not st: say(f"  Drive health couldn't be checked. Going ahead with {what}."); return 0
    if st.get("pause_heavy"):
        if st.get("allow"):
            say(f"  {what}: going ahead on a failing drive because you said so (you have a copy)."); return 0
        why = "is failing" if st.get("failing") else "has a loose or bad connection"
        say(f"{ts()} WARNING PAUSED {what}: the drive ({', '.join(st.get('failing') or [r['name'] for r in st.get('disks') or [] if r.get('cable')])}) {why}. "
            + ("This repair writes a lot and could finish it off. Copy your files off first ('Copy my files off'), or repair a copy of the drive instead."
               if st.get("failing") else "Repairing now could damage files. Reseat or replace its cable (or use another port), then run the disk health check again."))
        return 3
    return 0



# ================================================================== where things are: drives behind folders

def lx_mounts():
    rows = []
    try:
        with open("/proc/self/mounts") as fh:
            for line in fh:
                f = line.split()
                if len(f) < 4: continue
                mp = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), f[1])
                rows.append((f[0], mp, f[2], f[3].split(",")))
    except OSError:
        pass
    return rows

def lx_disks_of_dev(k):
    out = set()
    def up(n, depth=0):
        base = f"/sys/class/block/{n}"
        if depth > 8 or not os.path.exists(base): return
        try:
            with open(base + "/loop/backing_file") as fh: back = fh.read().strip()
            if back: out.update(disks_of_path(os.path.dirname(back) or "/")); out.add(n); return
        except OSError:
            pass
        sl = glob.glob(base + "/slaves/*")
        if sl:
            out.add(n)
            for s in sl: up(os.path.basename(s), depth + 1)
            return
        if os.path.exists(base + "/partition"): out.add(os.path.basename(os.path.dirname(os.path.realpath(base))))
        else: out.add(n)
    up(k)
    return out

_MAC_INFO = {}
def mac_info(x):
    if x not in _MAC_INFO:
        import plistlib
        try:
            p = subprocess.run(["diskutil", "info", "-plist", x], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30)
            _MAC_INFO[x] = plistlib.loads(p.stdout) if p.returncode == 0 and p.stdout else {}
        except Exception:
            _MAC_INFO[x] = {}
    return _MAC_INFO[x]

_WIN_PARTS = None
def disks_of_path(path):
    """Names of the physical drives (as drivetools names them) that hold a folder. Empty set: not on a drive."""
    global _WIN_PARTS
    path = os.path.abspath(path)
    if OS == "linux":
        try:
            st = os.stat(path)
            k = os.path.basename(os.path.realpath(f"/sys/dev/block/{os.major(st.st_dev)}:{os.minor(st.st_dev)}"))
            if os.path.exists("/sys/class/block/" + k): return lx_disks_of_dev(k)
        except OSError:
            pass
        best = ("", "")
        for dev, mp, fs, opts in lx_mounts():
            if (path == mp or path.startswith(mp.rstrip("/") + "/")) and len(mp) >= len(best[1]): best = (dev, mp)
        if best[0].startswith("/dev/"):
            return lx_disks_of_dev(os.path.basename(os.path.realpath(best[0])))
        return set()
    if OS == "mac":
        mp = os.path.realpath(path)
        while not os.path.ismount(mp) and os.path.dirname(mp) != mp: mp = os.path.dirname(mp)
        i = mac_info(mp)
        out = set()
        for s in i.get("APFSPhysicalStores") or []:
            m = re.match(r"(disk\d+)", s.get("APFSPhysicalStore", ""))
            if m: out.add(m.group(1))
        if not out:
            m = re.match(r"(disk\d+)", i.get("ParentWholeDisk") or i.get("DeviceIdentifier") or "")
            if m: out.add(m.group(1))
        return out
    letter = os.path.splitdrive(path)[0].rstrip(":").upper()
    if _WIN_PARTS is None:
        _WIN_PARTS = {}
        if dt is not None:
            for d in dt.all_disks():
                for p in d.parts:
                    if p.get("letter"): _WIN_PARTS[p["letter"].upper()] = d.name
    return {_WIN_PARTS[letter]} if letter in _WIN_PARTS else set()


# ================================================================== Emergency grab: what to save

SKIP_DIRS = {"$recycle.bin", "system volume information", ".trashes", ".trash", ".spotlight-v100", ".fseventsd",
             "lost+found", ".cache", "cache", "caches", "cache2", "code cache", "gpucache", "service worker",
             "node_modules", "$windows.~bt", "$windows.~ws", "windows.old", ".documentrevisions-v100", ".temporaryitems"}
VOL_SKIP = {"windows", "program files", "program files (x86)", "programdata", "system", "library", "usr", "bin", "sbin",
            "lib", "lib64", "etc", "var", "proc", "sys", "dev", "boot", "run", "snap", "opt", "applications",
            "private", "cores", "efi", "recovery", "perflogs", "$sysreset", "msocache", "intel", "amd", "nvidia"}

CHROMIUM = ["AppData/Local/Google/Chrome/User Data", "AppData/Local/Microsoft/Edge/User Data",
            "AppData/Local/BraveSoftware/Brave-Browser/User Data", "AppData/Local/Vivaldi/User Data",
            "Library/Application Support/Google/Chrome", "Library/Application Support/Microsoft Edge",
            "Library/Application Support/BraveSoftware/Brave-Browser", "Library/Application Support/Vivaldi",
            ".config/google-chrome", ".config/chromium", ".config/microsoft-edge", ".config/BraveSoftware/Brave-Browser",
            ".config/vivaldi", "snap/chromium/common/chromium"]
CHROMIUM_FILES = ["Local State", "*/Bookmarks", "*/Bookmarks.bak", "*/Login Data", "*/Login Data For Account"]
FIREFOX = ["AppData/Roaming/Mozilla/Firefox", "Library/Application Support/Firefox", ".mozilla/firefox",
           "snap/firefox/common/.mozilla/firefox", ".var/app/org.mozilla.firefox/.mozilla/firefox"]
FIREFOX_FILES = ["profiles.ini", "*/places.sqlite", "*/logins.json", "*/key4.db", "*/bookmarkbackups/*",
                 "Profiles/*/places.sqlite", "Profiles/*/logins.json", "Profiles/*/key4.db", "Profiles/*/bookmarkbackups/*"]
SAFARI = [("Library/Safari", ["Bookmarks.plist"]), ("Library/Keychains", ["login.keychain-db", "login.keychain"])]
EMAIL_TREES = ["AppData/Roaming/Thunderbird", "Library/Thunderbird", ".thunderbird", "snap/thunderbird/common/.thunderbird",
               "AppData/Local/Microsoft/Windows Live Mail", "Library/Mail", ".local/share/evolution/mail"]
EMAIL_FILES = [("AppData/Local/Microsoft/Outlook", ["*.pst"]), ("AppData/Roaming/Microsoft/Outlook", ["*.pst"])]
FOLDERS = ["Documents", "Desktop", "Pictures", "Videos", "Movies", "Downloads"]
XDG = {"XDG_DOCUMENTS_DIR": "Documents", "XDG_DESKTOP_DIR": "Desktop", "XDG_PICTURES_DIR": "Pictures",
       "XDG_VIDEOS_DIR": "Videos", "XDG_DOWNLOAD_DIR": "Downloads"}

def user_folders(home):
    """(path, label) of the folders worth saving in one home folder."""
    out, seen = [], set()
    def add(p, label):
        rp = os.path.realpath(p)
        if rp in seen or not os.path.isdir(p) or rp == os.path.realpath(home): return
        seen.add(rp); out.append((p, label))
    try:
        with open(os.path.join(home, ".config", "user-dirs.dirs"), encoding="utf-8", errors="replace") as fh:
            for line in fh:
                m = re.match(r'\s*(XDG_\w+_DIR)="\$HOME/([^"]+)"', line)
                if m and m.group(1) in XDG: add(os.path.join(home, m.group(2)), XDG[m.group(1)])
    except OSError:
        pass
    for f in FOLDERS: add(os.path.join(home, f), f)
    for od in sorted(glob.glob(os.path.join(home, "OneDrive*"))):
        for f in ("Documents", "Desktop", "Pictures"):
            add(os.path.join(od, f), f"{os.path.basename(od)}/{f}")
    return out

def find_homes(root):
    """Home folders under a volume's top folder (Windows, Mac and Linux layouts)."""
    homes = []
    for base in ("Users", "home"):
        b = os.path.join(root, base)
        try: names = sorted(os.listdir(b))
        except OSError: continue
        for n in names:
            if n.lower() in ("public", "default", "default user", "all users", "shared", "guest", ".localized", "lost+found"): continue
            p = os.path.join(b, n)
            if os.path.isdir(p) and not os.path.islink(p): homes.append(p)
    if os.path.isdir(os.path.join(root, "root", ".mozilla")) or os.path.isdir(os.path.join(root, "root", "Documents")):
        homes.append(os.path.join(root, "root"))
    return homes

class Item:
    __slots__ = ("src", "rel", "size", "mtime", "tier", "cloud")
    def __init__(self, src, rel, size, mtime, tier, cloud=0):
        self.src, self.rel, self.size, self.mtime, self.tier, self.cloud = src, rel, size, mtime, tier, cloud

def bucket(size):
    for i, lim in enumerate((1 * MiB, 16 * MiB, 128 * MiB, 1 * GiB)):
        if size <= lim: return i
    return 4

def order(items):
    """Bookmarks and passwords first; then newest and smallest first (small size bands, newest first in each)."""
    return sorted(items, key=lambda it: (0 if it.tier == 0 else 1, bucket(it.size), -it.mtime, it.size))


class Walker:
    """Lists folders through the helper, giving up on a folder the drive won't answer for."""
    def __init__(self, timeout):
        self.timeout = timeout; self.w = None; self.unreadable = []; self.stalls = 0; self.entries = 0

    def listdir(self, path):
        if self.w is None: self.w = Worker()
        self.w.send(op="list", path=lp(path))
        try:
            m = self.w.get(self.timeout)
        except Silence:
            self.w.kill(); self.w = None; self.stalls += 1
            self.unreadable.append((path, "the drive didn't answer")); return []
        self.stalls = 0
        if m.get("err"):
            if m["err"] not in ("gone",): self.unreadable.append((path, m["err"]))
            return []
        return m.get("entries") or []

    def walk(self, root, rel, tier, match=None, depth=0, max_depth=64, skip=SKIP_DIRS, top_skip=(), sub=""):
        """Files under root. rel: where they go in the copy. match() sees the path below the walk's root."""
        out = []
        if depth > max_depth or self.stalls >= 8: return out
        for name, kind, size, mtime, extra in self.listdir(root):
            p = os.path.join(root, name); r = rel + "/" + name if rel else name; s = sub + "/" + name if sub else name
            if kind == "d":
                if name.lower() in skip or (depth == 0 and name.lower() in top_skip): continue
                out += self.walk(p, r, tier, match, depth + 1, max_depth, skip, top_skip, s)
            elif kind == "f":
                self.entries += 1
                if match is not None and not match(s): continue
                out.append(Item(p, r, size, mtime, tier, extra))
            elif kind == "e" and (match is None or match(s)):
                self.unreadable.append((p, extra))
        return out

    def close(self):
        if self.w: self.w.close()

def lp(path):
    """Windows: allow paths longer than 260 characters."""
    if OS == "windows" and not path.startswith("\\\\?\\"):
        a = os.path.abspath(path)
        return "\\\\?\\UNC\\" + a[2:] if a.startswith("\\\\") else "\\\\?\\" + a
    return path

def matcher(patterns):
    pats = [p.lower() for p in patterns]
    def m(rel):
        rel = rel.lower(); n = rel.count("/")
        return any(p.count("/") == n and fnmatch.fnmatch(rel, p) for p in pats)   # '*' stays within one folder
    return m

def plan_home(walker, home, label):
    items = []
    def under(rel): return os.path.join(home, *rel.split("/"))
    for base in CHROMIUM:
        p = under(base)
        if os.path.isdir(p):
            nm = "Browsers/" + base.replace("AppData/Local/", "").replace("Library/Application Support/", "").replace(".config/", "").replace("/User Data", "").replace("/", "-")
            items += walker.walk(p, f"{label}/{nm}", 0, matcher(CHROMIUM_FILES), max_depth=1)
    for base in FIREFOX:
        p = under(base)
        if os.path.isdir(p):
            items += walker.walk(p, f"{label}/Browsers/Firefox", 0, matcher(FIREFOX_FILES), max_depth=3)
    for base, files in SAFARI:
        p = under(base)
        if os.path.isdir(p):
            items += walker.walk(p, f"{label}/Browsers/{os.path.basename(base)}", 0, matcher(files), max_depth=0)
    for base in EMAIL_TREES:
        p = under(base)
        if os.path.isdir(p):
            items += walker.walk(p, f"{label}/Email/{os.path.basename(base).lstrip('.') or 'mail'}", 1)
    for base, files in EMAIL_FILES:
        p = under(base)
        if os.path.isdir(p):
            items += walker.walk(p, f"{label}/Email/Outlook", 1, matcher(files), max_depth=2)
    for p, name in user_folders(home):
        items += walker.walk(p, f"{label}/{name}", 2)
    return items


# ---------------------------------------------------------- Linux rescue: open the failing drive read-only

MOUNTED = []
def lx_mount_ro(disk):
    """Partitions of a drive that aren't open yet, opened read-only (no journal replay) under /run/unbrick-grab."""
    roots = []
    if OS != "linux" or not is_admin(): return roots
    parts = disk.parts or [{"name": disk.name, "node": disk.node, "fs": disk.whole_fs, "mount": disk.whole_mount}]
    for p in parts:
        if p.get("mount"): continue
        fs = (p.get("fs") or "").lower()
        opts = {"ext4": "ro,noload", "ext3": "ro,noload", "ext2": "ro", "xfs": "ro,norecovery", "btrfs": "ro,rescue=nologreplay",
                "vfat": "ro", "exfat": "ro", "ntfs": "ro", "ntfs3": "ro", "hfsplus": "ro"}.get(fs)
        if not opts: continue
        mp = f"/run/unbrick-grab/{p['name']}"
        try: os.makedirs(mp, exist_ok=True)
        except OSError: continue
        tries = [["mount", "-o", opts, "-t", fs, p["node"], mp]]
        if fs == "ntfs": tries = [["mount", "-o", "ro", "-t", "ntfs3", p["node"], mp], ["mount", "-o", "ro", "-t", "ntfs-3g", p["node"], mp]]
        if fs == "btrfs": tries.append(["mount", "-o", "ro,nologreplay", "-t", fs, p["node"], mp])
        for t in tries:
            rc, _ = run(t, 60)
            if rc == 0:
                MOUNTED.append(mp); roots.append((mp, p["name"])); break
        else:
            try: os.rmdir(mp)
            except OSError: pass
    return roots

def unmount_all():
    for mp in reversed(MOUNTED):
        rc, _ = run(["umount", mp], 60)
        if rc != 0: run(["umount", "-l", mp], 30)
        try: os.rmdir(mp)
        except OSError: pass
    MOUNTED.clear()

def volumes_of(disk):
    """(mount point, label) of every open volume on a drive."""
    out = []
    if OS == "mac":
        for p in disk.parts:
            if p.get("mount"): out.append((p["mount"], p["name"]))
        # APFS: the volumes live in a container whose physical store is this drive
        for m in ["/"] + sorted(glob.glob("/Volumes/*")):
            if disk.name in disks_of_path(m) and all(m != o[0] for o in out):
                out.append(("/System/Volumes/Data" if m == "/" and os.path.isdir("/System/Volumes/Data/Users") else m,
                            os.path.basename(m) or "Macintosh HD"))
        return out
    for p in disk.parts:
        if p.get("mount"): out.append((p["mount"], p["name"]))
    if disk.whole_mount: out.append((disk.whole_mount, disk.name))
    if OS == "linux":                    # an encrypted or LVM system is open under another name (dm-0), not the drive's own
        for dev, mp, fs, opts in lx_mounts():
            k = os.path.basename(os.path.realpath(dev))
            if dev.startswith("/dev/") and k.startswith(("dm-", "md")) and all(mp != o[0] for o in out) and disk.name in lx_disks_of_dev(k): out.append((mp, k))
    return out

def disk_is_system(d): return bool(getattr(d, "system", False))

def plan_sources(disks, froms):
    """[(root, label, kind)] kind: home (save the usual folders) / folder / volume (save everything on it)."""
    src = []
    for f in froms:
        f = os.path.abspath(f)
        if not os.path.isdir(f): raise Stop(f"Couldn't find the folder '{os.path.basename(f)}' to save. Check the spelling.")
        src.append((f, os.path.basename(f.rstrip("/\\")) or "folder", "folder"))
    if froms: return src
    for d in disks:
        vols = volumes_of(d) + lx_mount_ro(d)
        for root, name in vols:
            homes = find_homes(root)
            if OS == "linux" and root == "/home":                  # /home on its own partition
                homes = [os.path.join(root, n) for n in sorted(os.listdir(root))
                         if n != "lost+found" and os.path.isdir(os.path.join(root, n))]
            if homes:
                for h in homes: src.append((h, os.path.basename(h), "home"))
            elif not (root in ("/", "/System/Volumes/Data") or root.rstrip("\\").endswith(":") and disk_is_system(d)
                      or re.match(r"^/(boot|efi|var|usr|opt|tmp|srv|snap|nix)(/|$)", root)):
                src.append((root, f"{d.name}-{name}", "volume"))
    seen, out = set(), []
    for s in src:
        rp = os.path.realpath(s[0])
        if rp not in seen: seen.add(rp); out.append(s)
    return out


# ---------------------------------------------------------- where to put it

FAT = ("vfat", "msdos", "fat", "fat32", "fat16", "ms-dos")

def fs_type(path):
    if OS == "linux":
        best = ("", "")
        rp = os.path.realpath(path)
        for dev, mp, fs, opts in lx_mounts():
            if (rp == mp or rp.startswith(mp.rstrip("/") + "/")) and len(mp) >= len(best[1]): best = (fs, mp)
        return best[0]
    if OS == "mac":
        return (mac_info(path).get("FilesystemType") or "").lower()
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(64)
        root = os.path.splitdrive(os.path.abspath(path))[0] + "\\"
        if ctypes.windll.kernel32.GetVolumeInformationW(root, None, 0, None, None, None, buf, 64): return buf.value.lower()
    except Exception:
        pass
    return ""

def writable(d):
    try:
        os.makedirs(d, exist_ok=True)
        t = os.path.join(d, ".dg-write-test"); open(t, "w").close(); os.remove(t)
        return True
    except OSError:
        return False

def candidates(bad):
    """Folders on other drives that could take a copy: [(path, free bytes, fs, is_stick)]."""
    roots = []
    if OS == "linux":
        for dev, mp, fs, opts in lx_mounts():
            if not dev.startswith("/dev/") or "ro" in opts or fs in ("squashfs", "iso9660", "udf", "erofs"): continue
            if mp.startswith(("/run/unbrick-grab", "/boot", "/efi", "/snap/")): continue
            roots.append(mp)
    elif OS == "mac":
        roots = ["/System/Volumes/Data"] + sorted(glob.glob("/Volumes/*"))
    else:
        roots = [f"{c}:\\" for c in "CDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.isdir(f"{c}:\\")]
    stick_root = STICK
    system = set()
    if dt is not None:
        try: system = {d.name for d in dt.all_disks() if d.system and not only_the_stick(d)}
        except Exception: system = set()
    out, seen = [], set()
    for r in [stick_root] + roots:
        try:
            ds = disks_of_path(r)
            if ds & system or r != stick_root and (not ds or not os.access(r, os.W_OK)): continue
            if r != stick_root and any(x.startswith(("loop", "ram", "zram")) for x in ds): continue   # disk images, RAM
            if ds & bad: continue
            key = tuple(sorted(ds)) or (r,)
            if key in seen: continue
            free = shutil.disk_usage(r).free
        except OSError:
            continue
        seen.add(key)
        out.append((r, free, fs_type(r), r == stick_root))
    return out

def choose_dest(bad, need, to=None):
    if to:
        to = os.path.abspath(to)
        if disks_of_path(os.path.dirname(to) if not os.path.exists(to) else to) & bad:
            raise Stop("That folder is on the failing drive. Writing there could destroy what's left: choose another drive.")
        if not writable(to): raise Stop("Couldn't write to that folder (full, read-only, or no permission). Choose another one.")
        return to, shutil.disk_usage(to).free, fs_type(to), False
    c = candidates(bad)
    c = [x for x in c if x[3] and writable(os.path.join(x[0], "Rescued"))] + [x for x in c if not x[3]]
    if not c:
        raise Stop("There's nowhere safe to copy your files to yet. Plug in a USB drive with enough free space, then press "
                   "'Copy my files off' again.")
    stick = [x for x in c if x[3]]
    if stick and stick[0][1] >= need: return stick[0]
    for best in sorted(c, key=lambda x: (x[1], x[3]), reverse=True):
        if writable(os.path.join(best[0], "Rescued")): return best
    raise Stop("None of the drives plugged in can be written to. Plug in a USB drive with free space and try again.")


# ---------------------------------------------------------- copying

BAD_CH = re.compile(r'[<>:"\\|?*\x00-\x1f]')
def safe_part(name):
    s = BAD_CH.sub("_", name).rstrip(" .") or "_"
    if s.upper().split(".")[0] in ("CON", "PRN", "AUX", "NUL") or re.match(r"^(COM|LPT)\d$", s.upper().split(".")[0]): s = "_" + s
    b = s.encode("utf-8", "surrogateescape")
    if len(b) > 200:
        root, ext = os.path.splitext(s); s = root[:150] + "~" + hashlib.sha1(b).hexdigest()[:8] + ext[:20]
    return s

def safe_rel(rel):
    return "/".join(safe_part(x) for x in rel.split("/") if x not in ("", ".", ".."))

FDA = "allow Unbrick in System Settings > Privacy & Security > Full Disk Access"

def readable_reason(code):
    return {"unreadable": "the drive couldn't read it", "stalled": "the drive didn't answer in time",
            "denied": "the computer wouldn't let Unbrick read it" + (f" ({FDA})" if OS == "mac" else ""),
            "gone": "it disappeared while copying", "crashed": "the copy stopped unexpectedly",
            "cloud": "it's only in the cloud (not on this drive), so it's safe there",
            "nofit": "there wasn't room for it", "toobig": "it's over 4 GB, too big for the way that drive is formatted (FAT32)",
            "dst_full": "the copy filled the destination", "dst_stalled": "the drive the copy goes to stopped answering (it is tried again next time)", "dst_name": "its name isn't allowed on the destination drive",
            "memory": "the computer ran out of memory"}.get(code, "it couldn't be copied")


class Grab:
    def __init__(self, dest_root, timeout):
        self.root = dest_root; self.timeout = timeout
        self.man_path = os.path.join(dest_root, "manifest.jsonl")
        self.done = {}             # source path -> record, from an earlier run
        self.w = None
        self.copied = self.skipped = self.bytes = 0
        self.stalls = 0
        try:
            with open(self.man_path, encoding="utf-8") as fh:
                for line in fh:
                    try: r = json.loads(line)
                    except ValueError: continue
                    self.done[r.get("src")] = r
        except OSError:
            pass
        self.man = open(self.man_path, "a", encoding="utf-8")
        self.sums = open(os.path.join(dest_root, "SHA256SUMS"), "a", encoding="utf-8", newline="\n")
        self.nlog = 0

    def record(self, r):
        self.man.write(json.dumps(r) + "\n"); self.nlog += 1
        if r.get("status") == "ok": self.sums.write(f"{r['sha256']}  {r['dst']}\n")
        if self.nlog % 50 == 0:
            for f in (self.man, self.sums):
                f.flush()
                try: os.fsync(f.fileno())
                except OSError: pass

    def close(self):
        if self.w: self.w.close(); self.w = None
        for f in (self.man, self.sums):
            try:
                f.flush(); os.fsync(f.fileno()); f.close()
            except OSError:
                pass

    def unique(self, rel):
        p = os.path.join(self.root, *rel.split("/"))
        if not os.path.lexists(p): return rel
        base, ext = os.path.splitext(rel); n = 2
        while os.path.lexists(os.path.join(self.root, *f"{base} ({n}){ext}".split("/"))): n += 1
        return f"{base} ({n}){ext}"

    def copy(self, it, fat):
        prev = self.done.get(it.src)
        if prev and prev.get("status") == "ok" and os.path.lexists(os.path.join(self.root, *str(prev.get("dst")).split("/"))) and prev.get("size") == it.size and abs((prev.get("mtime") or 0) - it.mtime) < 2:
            return "already"
        if prev and prev.get("status") == "skipped" and prev.get("why") in ("unreadable", "stalled") and not RETRY:
            return "already"                # never hammer an area that already failed
        rec = {"src": it.src, "size": it.size, "mtime": it.mtime}
        if it.cloud:
            rec.update(status="skipped", why="cloud"); self.record(rec); return "cloud"
        if fat and it.size >= 4 * GiB:
            rec.update(status="skipped", why="toobig"); self.record(rec); self.skipped += 1; return "toobig"
        try: free = shutil.disk_usage(self.root).free
        except OSError: free = 0
        if it.size + max(64 * MiB, free // 100) > free:
            rec.update(status="skipped", why="nofit"); self.record(rec); return "nofit"
        rel = self.unique(safe_rel(it.rel))
        dst = os.path.join(self.root, *rel.split("/"))
        try: os.makedirs(os.path.dirname(dst), exist_ok=True)
        except OSError:
            rel = self.unique(safe_rel(re.sub(r"[^\x20-\x7e/]", "_", it.rel))); dst = os.path.join(self.root, *rel.split("/"))
            try: os.makedirs(os.path.dirname(dst), exist_ok=True)
            except OSError:
                rec.update(status="skipped", why="dst_name"); self.record(rec); self.skipped += 1; return "dst_name"
        tmp = dst + ".unbrick-part"
        if self.w is None: self.w = Worker()
        self.w.send(op="copy", src=lp(it.src), tmp=lp(tmp), mtime=it.mtime)
        n = 0; ph = "r"
        try:
            while True:
                m = self.w.get(self.timeout if ph == "r" else DEST_TIMEOUT)
                if "ph" in m: ph = m["ph"]; continue
                if "p" in m: n = m["p"]; continue
                break
        except Silence:
            self.w.kill(); self.w = None
            if ph == "r": self.stalls += 1; m = {"err": "stalled", "n": n}
            else: m = {"err": "dst_stalled", "n": n}
        if m.get("ok"):
            try: os.rename(tmp, dst)
            except OSError:
                rec.update(status="skipped", why="dst_name"); self.record(rec); self.skipped += 1; return "dst_name"
            self.stalls = 0
            rec.update(status="ok", dst=rel, sha256=m["sha"], n=m["n"])
            self.record(rec); self.copied += 1; self.bytes += m["n"]
            return "ok"
        if m.get("err") != "stalled": self.stalls = 0
        why = m.get("err") or "error"
        got = m.get("n") or n
        rec.update(status="skipped", why=why)
        # keep what could be read of a big file (the start of a video is still worth having)
        if got >= MiB and not why.startswith("dst_"):
            part = self.unique(rel + ".partial")
            try:
                os.rename(tmp, os.path.join(self.root, *part.split("/")))
                rec.update(partial=part, partial_bytes=got)
            except OSError:
                pass
        else:
            try: os.remove(tmp)            # our own unfinished temporary file, never anything of yours
            except OSError: pass
        self.record(rec); self.skipped += 1
        return why


RETRY = False

def countdown(what, secs):
    """True to go ahead. MODE=scan: no. MODE=auto or nobody at the keyboard: yes after the countdown."""
    if MODE == "scan":
        say(f"  {what}: skipped (scan only)"); return False
    if secs <= 0: return True
    tty = None
    if MODE == "ask":
        if OS == "windows":
            try:
                import msvcrt
                if sys.stdin and sys.stdin.isatty(): tty = "win"
            except ImportError:
                pass
        else:
            try: tty = open("/dev/tty", "r+")
            except OSError: tty = None
    if tty is None:
        say(f"  {what} starts in {secs} seconds (Stop now if you don't want it).")
        time.sleep(secs); return True
    say(f"  {what} starts in {secs} seconds. Press Enter to start now, or type n and Enter to skip.")
    end = time.time() + secs
    try:
        if tty == "win":
            import msvcrt
            buf = ""
            while time.time() < end:
                if msvcrt.kbhit():
                    ch = msvcrt.getwch()
                    if ch in "\r\n": break
                    buf += ch
                time.sleep(0.1)
            ans = buf
        else:
            import select
            ans = ""
            r, _, _ = select.select([tty], [], [], secs)
            if r: ans = tty.readline()
    finally:
        if tty not in (None, "win"): tty.close()
    if ans.strip().lower().startswith("n"):
        say(f"  {what}: skipped (you said no)"); return False
    return True

def ask(question, auto_ok=False):
    if MODE == "scan": say(f"  {question} -> skipped (scan only)"); return False
    if MODE == "auto":
        if auto_ok: say(f"  {question} -> yes (automatic)"); return True
        say(f"  {question} -> left for you to decide"); return False
    try:
        if sys.stdin and sys.stdin.isatty(): a = input(f"  {question} [y/N] ")
        elif OS != "windows" and os.path.exists("/dev/tty"):
            with open("/dev/tty", "r+") as t:
                t.write(f"  {question} [y/N] "); t.flush(); a = t.readline()
        else: raise OSError
    except (OSError, EOFError):
        say(f"  {question} -> skipped (no one here to answer)"); return False
    return a.strip().lower() in ("y", "yes")


def failing_disks(names, again=False):
    """The drives to rescue: named ones, else the failing ones from the last check (checking now if needed)."""
    need_drivetools()
    if names: return pick_disks(names)
    st = load_state()
    if not st or time.time() - st.get("time", 0) > 3600 or st.get("host") != HOST:
        _, st = cmd_check([], [])
    out = []
    for r in (st or {}).get("disks") or []:
        if r.get("grade") != "failing": continue
        try: d = dt.find_disk(r["name"])[0]
        except Exception: continue
        if d.desc() != r["desc"] or (d.size or 0) != r["size"]:
            if again: continue
            say("  The drives have changed since the last check, so they are checked again first.")
            cmd_check([], []); return failing_disks(names, again=True)
        out.append(d)
    return out

def cmd_grab(args, flags, opts):
    global RETRY
    RETRY = "--retry-skipped" in flags
    timeout = float(opts.get("timeout") or 10)
    froms = opts.get("from") or []
    disks = failing_disks(args) if not froms else []
    rows = (load_state() or LAST[0] or {}).get("disks") or []
    dying = {r["name"] for r in rows if r.get("grade") == "failing"}
    main = {r["name"]: r.get("grade") for r in rows if r.get("system")}
    if not froms and not disks:          # none is known to be failing, but someone who asks for a copy of a worn or silent drive is right to
        disks = [d for d in pick_disks([]) if d.system and main.get(d.name, "healthy") != "healthy"]
    if MODE == "scan" and (froms or disks):
        say("  Copying your files: skipped (scan only)"); return 0
    if not froms and not disks:
        say("  " + ("This computer's own drive looks healthy" if main else "This computer's own drive wasn't found") + ", so nothing was copied. To copy your files anyway, use 'Move to a new computer'.")
        return 0 if main else 1
    bad = set()
    for d in disks: bad |= {d.name} | (lx_disks_of_dev(d.name) if OS == "linux" else set())
    for f in froms: bad |= disks_of_path(f)
    secs = int(opts.get("countdown") or (0 if MODE == "auto" else 15))
    if "--now" in flags: secs = 0
    step(1, 4, "Finding your files (reading only, nothing is changed)")
    if disks and not is_admin() and OS == "linux":
        say("  (Without admin rights, only folders you can already open are saved.)")
    try:
        sources = plan_sources(disks, froms)
        if not sources:
            say("  Couldn't find any folders to save on " + ", ".join(d.name for d in disks) +
                (". Its partitions couldn't be opened." if OS == "linux" else ". Is it open (mounted)?"))
            return 1
        if not countdown("Copying your files", secs): return 0
        walker = Walker(timeout); items = []
        try:
            for root, label, kind in sources:
                say(f"  looking in {'a home folder' if kind == 'home' else 'a folder' if kind == 'folder' else 'a drive'} ({label})")
                if kind == "home": items += plan_home(walker, root, label)
                elif kind == "volume": items += walker.walk(root, label, 2, top_skip=VOL_SKIP)
                else: items += walker.walk(root, label, 2)
                if walker.stalls >= 8:
                    alert("The drive has stopped answering. Saving what was found so far."); break
        finally:
            walker.close()
        seen, uniq = set(), []
        for it in items:
            if it.src not in seen: seen.add(it.src); uniq.append(it)
        items = order(uniq)
        total = sum(i.size for i in items if not i.cloud)
        say(f"  found {len(items):,} files ({hsize(total)})" + (f"; {len(walker.unreadable)} folders or files couldn't be read" if walker.unreadable else ""))
        shut = [p for p, why in walker.unreadable if why == "denied"]
        lost = [p for p, why in walker.unreadable if why != "denied"]
        def not_saved():
            """Whole folders that are missing from the copy: said last, so nobody wipes the old drive thinking they are safe."""
            names = lambda ps: ", ".join(dict.fromkeys(os.path.basename(p.rstrip("/\\")) or p for p in ps[:5])) + (f" and {len(ps) - 5} more" if len(ps) > 5 else "")
            if lost: warn(f"The drive couldn't read {names(lost)}, so what's inside is NOT in the copy.")
            if shut: warn(f"The computer wouldn't let Unbrick open {names(shut)}, so what's inside is NOT in the copy. "
                          + (f"To include it, {FDA}, then press 'Copy my files off' again." if OS == "mac" else "To include it, open Unbrick with admin rights and press 'Copy my files off' again."))
        if not items: say("  Nothing to save was found."); not_saved(); return 1 if walker.unreadable else 0

        step(2, 4, "Choosing where to put the copy")
        dest, free, fs, is_stick = choose_dest(bad, total + 256 * MiB, opts.get("to"))
        root = os.path.join(dest, "Rescued", HOST) if not opts.get("to") else os.path.join(dest, f"Rescued-{HOST}")
        try: os.makedirs(root, exist_ok=True)
        except OSError: raise Stop("Couldn't create the folder for the copy. Is the destination full or read-only?")
        where = "the Unbrick stick" if is_stick else f"the drive with the most room ({dest})"
        say(f"  copying to {where}: {hsize(free)} free" + ("" if free > total else f", not enough for everything ({hsize(total)}): newest and smallest files go first"))

        step(3, 4, "Copying, newest and smallest first (a file that doesn't answer within "
             f"{int(timeout)} s is skipped, never retried)")
        g = Grab(root, timeout); fat = fs.lower() in FAT
        result = {}; t0 = last = time.time(); stopped = False; rested = 0
        for u, why in walker.unreadable:
            g.record({"src": u, "status": "skipped", "why": why if why in ("denied",) else "unreadable", "size": 0, "mtime": 0})
        try:
            for i, it in enumerate(items):
                result[it.src] = g.copy(it, fat)
                if g.stalls >= 3 and rested < g.stalls // 3:
                    rested = g.stalls // 3
                    say("  The drive is struggling. Giving it a moment to recover...")
                    wait_for_stuck(30)
                if g.stalls >= 8:
                    alert("The drive has stopped answering. Stopping here so it isn't pushed further; what was copied is safe.")
                    stopped = True; break
                if time.time() - last > 15:
                    last = time.time()
                    say(f"  {i + 1:,} of {len(items):,} files done ({hsize(g.bytes)} copied, {g.skipped} skipped)")
            # a file can stall because the whole computer was busy: try those once more, once, at the end
            again = [it for it in items if result.get(it.src) in ("stalled", "crashed", "dst_stalled")]
            if again and not stopped and len(again) <= 50 and g.stalls < 3:
                say(f"  Trying the {len(again)} file(s) that didn't answer once more...")
                wait_for_stuck(15)
                for it in again:
                    r = g.copy(it, fat)
                    if r == "ok": g.skipped -= 1
                    result[it.src] = r
                    if g.stalls >= 3: break
        except KeyboardInterrupt:
            stopped = True; say(""); say("  Stopped. What was copied so far is safe; press 'Copy my files off' again to continue.")
        finally:
            g.close()
        reasons = {}; had = 0
        for src, r in result.items():
            old = g.done.get(src) or {}
            if r == "already" and old.get("status") == "skipped": r = old.get("why")      # still missing from the copy: say so
            had += r == "already"
            if r not in ("ok", "already"): reasons[r] = reasons.get(r, 0) + 1
        write_readme(root, g)
        step(4, 4, "Done")
        for k, n in sorted(reasons.items(), key=lambda x: -x[1]):
            say(f"   - {n:,} not copied: {readable_reason(k)}")
        say("  A list of every file, with a fingerprint to check it by, is next to the copy (manifest.jsonl, SHA256SUMS).")
        if any(i.tier == 0 for i in items): say("  The copy includes your browser's saved-password files: keep it safe, and delete it once your files are back.")
        not_saved(); left = len(items) - len(result)
        if left: warn(f"{left:,} file{'s were' if left != 1 else ' was'} not reached, so {'they are' if left != 1 else 'it is'} NOT in the copy.")
        if reasons.get("nofit"): warn("Some files didn't fit. Plug in a bigger drive and press 'Copy my files off' again: it copies everything there.")
        if g.copied or had:
            say((f"  Saved {g.copied:,} file{'s' if g.copied != 1 else ''} ({hsize(g.bytes)}) in {hdur(time.time() - t0)} to {root}" if g.copied else f"  Nothing new to copy: {had:,} file{'s are' if had != 1 else ' is'} already saved in {root}")
                + (f"; {had:,} more {'were' if had != 1 else 'was'} already there" if had and g.copied else "")
                + ". Open a few to check them" + (", then replace the drive." if dying & {d.name for d in disks} else "."))
        else: say("  Nothing was copied. The lines above say why.")
        return 1 if stopped or walker.unreadable or any(reasons.get(k) for k in ("nofit", "toobig", "denied", "dst_full", "dst_stalled")) else 0
    finally:
        unmount_all()

README = """Files copied off by Unbrick
===========================
These are copies of files from a drive that may be failing. Nothing on that drive was changed or deleted.

  manifest.jsonl   one line per file: where it came from, where it is here, its size, date and SHA-256 fingerprint,
                   or why it was skipped ("unreadable": the drive couldn't read it; "stalled": the drive didn't answer)
  SHA256SUMS       fingerprints of every copied file. To check the copy later:
                     Mac:     shasum -a 256 -c SHA256SUMS
                     Linux:   sha256sum -c SHA256SUMS
                     Windows: python diskguard.py verify <this folder>
  *.partial        the part of a big file that could be read before the drive gave up

Press "Copy my files off" again to continue (it skips files already saved, and doesn't touch unreadable ones again).
The Browsers folder holds your bookmarks and saved-password files. Browsers encrypt the passwords, but keep this
copy safe and delete it once your files are back.
"""

def write_readme(root, g):
    try:
        with open(os.path.join(root, "README.txt"), "w", encoding="utf-8") as fh: fh.write(README)
    except OSError:
        pass

def cmd_verify(args, flags):
    if not args: raise Stop("Say which folder to check, for example: diskguard.py verify Rescued/<computer>")
    root = os.path.abspath(args[0]); p = os.path.join(root, "SHA256SUMS")
    try:
        with open(p, encoding="utf-8") as fh: lines = [l.rstrip("\n") for l in fh if l.strip()]
    except OSError:
        raise Stop("There's no SHA256SUMS file in that folder. Choose the folder with your copied files (inside Rescued).")
    ok = bad = miss = 0
    for line in lines:
        h, _, rel = line.partition("  ")
        f = os.path.join(root, *rel.split("/"))
        try:
            s = hashlib.sha256()
            with open(lp(f), "rb") as fh:
                for b in iter(lambda: fh.read(MiB), b""): s.update(b)
            if s.hexdigest() == h: ok += 1
            else: bad += 1
        except OSError:
            miss += 1
    say(f"  {ok:,} files match their fingerprint, {bad} changed, {miss} missing.")
    return 0 if not bad and not miss else 1


# ================================================================== image (ddrescue, or the built-in copier)

class Map:
    """A ddrescue-compatible map: which parts of the drive are copied (+), not tried (?), or bad (*, -)."""
    def __init__(self, size, path):
        self.size, self.path = size, path; self.blocks = [[0, size, "?"]]; self.pos = 0; self.status = "?"; self.pass_ = 1
        self.load()

    def load(self):
        try:
            with open(self.path) as fh: lines = [l.split("#")[0].split() for l in fh]
        except OSError:
            return
        lines = [l for l in lines if l]
        if not lines: return
        try:
            self.pos = int(lines[0][0], 0)
            blocks = [[int(a, 0), int(b, 0), c] for a, b, c in (l[:3] for l in lines[1:])]
        except (ValueError, IndexError):
            return
        if blocks and blocks[0][0] == 0 and sum(b[1] for b in blocks) == self.size: self.blocks = blocks

    def set(self, start, n, st):
        end = start + n; out = []
        for a, ln, s in self.blocks:
            b = a + ln
            if b <= start or a >= end: out.append([a, ln, s]); continue
            if a < start: out.append([a, start - a, s])
            out.append([max(a, start), min(b, end) - max(a, start), st])
            if b > end: out.append([end, b - end, s])
        merged = []
        for blk in out:
            if merged and merged[-1][2] == blk[2] and merged[-1][0] + merged[-1][1] == blk[0]: merged[-1][1] += blk[1]
            elif blk[1] > 0: merged.append(blk)
        self.blocks = merged

    def regions(self, st):
        return [(a, ln) for a, ln, s in self.blocks if s == st]

    def count(self, st): return sum(ln for a, ln, s in self.blocks if s == st)

    def save(self):
        t = self.path + ".tmp"
        try:
            with open(t, "w") as fh:
                fh.write("# Mapfile. Created by Unbrick diskguard (GNU ddrescue can continue from it)\n")
                fh.write("# current_pos  current_status  current_pass\n")
                fh.write(f"0x{self.pos:08X}     {self.status}               {self.pass_}\n")
                fh.write("#      pos        size  status\n")
                for a, ln, s in self.blocks: fh.write(f"0x{a:08X}  0x{ln:08X}  {s}\n")
                fh.flush(); os.fsync(fh.fileno())
            os.replace(t, self.path)
        except OSError:
            pass

def py_image(disk, img, mp, sector, stall, thorough):
    """Copy the good parts first, jumping over bad areas (bigger jumps each time), then come back for what was
    jumped over. Bad areas are never read again unless --thorough. The map is ddrescue-compatible."""
    size = disk.size; m = Map(size, mp)
    for a, ln in m.regions("/"): m.set(a, ln, "*")      # ddrescue's "tried, not trimmed yet": unreadable so far
    chunk = 1 * MiB if size >= 16 * MiB else 64 * 1024
    st = {"w": None, "stalls": 0, "last": 0.0}; t0 = time.time()

    def progress(force=False):
        if force or time.time() - st["last"] > 20:
            st["last"] = time.time(); m.save()
            done = m.count("+"); bad = m.count("*") + m.count("-")
            rate = done / max(1, time.time() - t0)
            say(f"  {100.0 * done / size:.1f}% copied ({hsize(done)} of {hsize(size)}), {hsize(bad)} unreadable so far"
                + (f", about {hdur((size - done - bad) / rate)} left" if rate > 0 and not force else ""))

    def read_region(a, end, blk, jump=True, bad_status="*"):
        skip = blk; pos = a
        while pos < end:
            if st["w"] is None: st["w"] = Worker()
            w = st["w"]; cur = pos
            w.send(op="read", dev=disk.raw, start=pos, end=end, chunk=blk, img=img)
            ph = "r"
            try:
                while True:
                    msg = w.get(stall if ph == "r" else DEST_TIMEOUT)
                    if "ph" in msg: ph = msg["ph"]; continue
                    if "c" in msg: ph = "r"
                    if "c" in msg:
                        o, n = msg["c"]; m.set(o, n, "+"); m.pos = cur = o + n; skip = blk; st["stalls"] = 0
                        progress(); continue
                    break
            except Silence:
                w.kill(); st["w"] = None
                if ph != "r":
                    raise Stop("The drive the copy goes to stopped answering. The part already copied is kept with its map; "
                               "check that drive, then run the same command again to continue.")
                st["stalls"] += 1
                msg = {"bad": [cur, min(blk, end - cur)]}
                if st["stalls"] == 3: say("  The drive is struggling. Giving it a moment to recover..."); wait_for_stuck(30)
                if st["stalls"] >= 10:
                    raise Stop("The drive has stopped answering. The copy so far is kept with its map; run the same "
                               "command again later to continue from where it stopped.")
            if msg.get("done"): return
            if str(msg.get("err", "")).startswith("dst_"):
                raise Stop("Writing the copy failed (the destination is full or was unplugged). The part already copied is kept.")
            if "bad" in msg:
                bo, bn = msg["bad"]; bn = max(0, min(bn, end - bo))
                m.set(bo, bn, bad_status); nxt = bo + bn
                if jump:                                     # the area jumped over stays "not tried" for the next pass
                    pos = nxt + min(skip, end - nxt); skip = min(skip * 2, 64 * MiB)
                else:
                    pos = nxt
                continue
            if msg.get("err"):
                raise Stop("The drive couldn't be read for copying (" + readable_reason(msg["err"]) + ").")
            return

    try:
        m.status, m.pass_ = "?", 1
        say("  pass 1: copying everything that reads easily, jumping over bad areas")
        for a, ln in list(m.regions("?")): read_region(a, a + ln, chunk)
        m.pass_ = 2
        left = m.regions("?")
        if left:
            say(f"  pass 2: going back for {hsize(sum(x[1] for x in left))} that was jumped over, in small pieces")
            for a, ln in left: read_region(a, a + ln, 64 * 1024)
        for a, ln in m.regions("?"): m.set(a, ln, "*")
        if thorough and m.regions("*"):
            m.status, m.pass_ = "*", 3
            say("  pass 3 (thorough): reading what's left of the bad areas sector by sector")
            for a, ln in list(m.regions("*")): read_region(a, a + ln, max(sector, 4096), jump=False, bad_status="-")
        m.status = "+"
    finally:
        if st["w"]: st["w"].close()
        progress(True)
    return m.count("+"), size - m.count("+")

def used(path):
    """Room a file really takes up (an unfinished image is mostly holes)."""
    try: s = os.stat(path)
    except OSError: return 0
    return s.st_blocks * 512 if hasattr(s, "st_blocks") else s.st_size

def image_folder(dest, disk):
    """The folder for this drive's image. Names like sda move between drives, so an image of another drive is never touched."""
    me = {"size": disk.size, "vendor": disk.vendor, "model": disk.model, "serial": disk.serial}
    base = os.path.join(dest, "Rescued", f"{HOST}-{disk.name}-image"); n = 1
    while True:
        folder = base if n == 1 else f"{base}-{n}"
        if not os.path.exists(os.path.join(folder, f"{disk.name}.img")): return folder, me
        try:
            with open(os.path.join(folder, "drive.json"), encoding="utf-8") as fh:
                if json.load(fh) == me: return folder, me
        except (OSError, ValueError):
            try:                                          # made before drive.json existed: the README names the drive
                with open(os.path.join(folder, "README.txt"), encoding="utf-8") as fh:
                    if f"({disk.desc()})" in fh.readline() and os.path.getsize(os.path.join(folder, f"{disk.name}.img")) == disk.size: return folder, me
            except OSError: pass
        n += 1

def ddrescue_image(dd, disk, img, mp, thorough):
    sec = str(disk.sector or 512)
    passes = [[dd, "-d", "-n", "-b", sec, "-q", disk.node, img, mp]]     # -d: straight from the drive, no cache
    if thorough: passes.append([dd, "-d", "-r1", "-b", sec, "-q", disk.node, img, mp])
    for i, cmd in enumerate(passes, 1):
        say(f"  ddrescue pass {i}: " + ("copying what reads easily" if i == 1 else "trimming bad areas, one retry"))
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        except OSError:
            return None
        last = shown = time.time(); prev = None
        try:
            while p.poll() is None:
                time.sleep(1)
                if time.time() - last > 20:
                    last = time.time(); m = Map(disk.size, mp)
                    now = (m.count("+"), m.count("-") + m.count("*") + m.count("/"))
                    if now != prev or time.time() - shown > 120:
                        slow = now == prev; prev, shown = now, time.time()
                        say(f"  {100.0 * now[0] / max(1, disk.size):.1f}% copied, {hsize(now[1])} unreadable so far"
                            + (" (the drive is slow here)" if slow else ""))
        except KeyboardInterrupt:
            p.send_signal(2); p.wait(); raise
        if p.returncode not in (0,):
            say("  ddrescue stopped early; the built-in copier carries on from its map.")
            return None
    m = Map(disk.size, mp)
    return m.count("+"), disk.size - m.count("+")

def cmd_image(args, flags, opts):
    need_drivetools()
    if not args: raise Stop("Say which drive to copy, for example: diskguard.py image sda   ('drivetools.py list' shows the names).")
    try: disk, part = dt.find_disk(args[0])
    except dt.Stop as e: raise Stop(str(e))
    if part: raise Stop(f"{part['name']} is one partition. Image the whole drive: {disk.name}.")
    if only_the_stick(disk): raise Stop("That's the Unbrick stick itself.")
    if not is_admin():
        raise Stop("Copying a whole drive needs admin rights. Run it again with sudo (Mac, Linux) or as administrator (Windows).")
    size = disk.size or 0
    if size <= 0: raise Stop(f"{disk.name} reports no size, so it can't be copied.")
    bad = {disk.name} | (lx_disks_of_dev(disk.name) if OS == "linux" else set())
    step(1, 3, f"Finding room for a full copy of {disk.name} ({hsize(size)})")
    to = opts.get("to")
    if to:
        dest, free, fs, _ = choose_dest(bad, size, to)
    else:
        c = [x for x in candidates(bad) if x[1] + used(os.path.join(image_folder(x[0], disk)[0], f"{disk.name}.img")) >= size + 64 * MiB and writable(os.path.join(x[0], "Rescued"))]
        if not c:
            say(f"  No drive here has {hsize(size + 64 * MiB)} free. Plug in a drive at least that big, then run:")
            say(f"    diskguard.py image {disk.name}")
            return 1
        dest, free, fs, _ = max(c, key=lambda x: (os.path.exists(image_folder(x[0], disk)[0]), x[1]))      # carry on with one already started
    if fs.lower() in FAT and size >= 4 * GiB:
        raise Stop("That drive is formatted FAT32, which can't hold a file over 4 GB. Use a drive formatted exFAT, NTFS, APFS or ext4.")
    folder, me = image_folder(dest, disk)
    try:
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "drive.json"), "w", encoding="utf-8") as fh: json.dump(me, fh)
    except OSError: raise Stop("Couldn't create the folder for the copy there. Is it full or read-only?")
    img, mp = os.path.join(folder, f"{disk.name}.img"), os.path.join(folder, f"{disk.name}.map")
    if shutil.disk_usage(folder).free + used(img) < size:
        raise Stop(f"Not enough room there ({hsize(shutil.disk_usage(folder).free)} free, {hsize(size)} needed).")
    say(f"  copying to {folder} ({hsize(free)} free)")
    if disk.system:
        warn("This is the drive the computer is running from, so the copy can't be perfectly consistent. For the best "
             "copy, start the computer from the Unbrick stick (SystemRescue) and run this from there.")
    if not os.path.exists(img):
        try:
            with open(img, "wb") as fh: fh.truncate(size)
        except OSError:
            raise Stop("Couldn't create the image file there (the drive's format may not allow a file this big).")
    step(2, 3, "Copying (the failing drive is only read)")
    stall = float(opts.get("timeout") or 10)
    res = None
    dd = shutil.which("ddrescue")
    if dd and OS == "linux" and "--builtin" not in flags: res = ddrescue_image(dd, disk, img, mp, "--thorough" in flags)
    if res is None: res = py_image(disk, img, mp, disk.sector or 512, stall, "--thorough" in flags)
    good, badb = res
    step(3, 3, "Done")
    say(f"  Copied {hsize(good)} of {hsize(size)} ({100.0 * good / size:.2f}%); {hsize(badb)} couldn't be read.")
    try:
        with open(os.path.join(folder, "README.txt"), "w", encoding="utf-8") as fh:
            fh.write(f"Full copy of {disk.name} ({disk.desc()}), made by Unbrick.\n{disk.name}.img is the copy; {disk.name}.map "
                     "says which parts were read (+) and which couldn't be (- or *). GNU ddrescue can continue from the map:\n"
                     f"  ddrescue -d -r3 /dev/{disk.name} {disk.name}.img {disk.name}.map\n"
                     "Repair or recover from the copy, never the failing drive:\n"
                     f"  Linux: sudo losetup -r -P -f --show {disk.name}.img   (then open its partitions read-only)\n"
                     f"  Mac:   hdiutil attach -readonly -imagekey diskimage-class=CRawDiskImage {disk.name}.img\n")
    except OSError:
        pass
    say("  Repair or recover from the copy, never from the failing drive. How to open it: README.txt next to the copy.")
    return 0


# ================================================================== auto / allow / status

def cmd_auto(args, flags, opts):
    rc, st = cmd_check(args, flags)
    if rc != 3 or not st or not st.get("failing"):
        return 0
    say("")
    say("  Your files come first: Unbrick will copy them off the failing drive before anything else.")
    grc = cmd_grab(args or st["failing"], flags, opts)
    disks = [r for r in st["disks"] if r["grade"] == "failing"]
    for r in disks:
        if MODE == "scan": break
        need = r["size"] + 64 * MiB
        bad = {r["name"]} | (lx_disks_of_dev(r["name"]) if OS == "linux" else set())
        room = [c for c in candidates(bad) if c[1] >= need]
        say("")
        if not room:
            say(f"  A full copy of {r['name']} (an 'image', so repairs can be tried on the copy) needs a drive with "
                f"{hsize(need)} free. Plug one in and run: diskguard.py image {r['name']}")
            continue
        if ask(f"Make a full copy of {r['name']} ({hsize(r['size'])}) on the drive with {hsize(max(c[1] for c in room))} free "
               f"before any repair touches it? It can take hours.", auto_ok=False):
            cmd_image([r["name"]], flags, opts)
    say("")
    say("  Don't repair the failing drive until your files are safe: a repair writes a lot and could finish it off.")
    return 0 if grc == 0 else 1

def cmd_allow(args, flags):
    st = load_state()
    if not st or not st.get("pause_heavy"):
        say("  Nothing is paused."); return 0
    if not ask("Repairs write a lot to the failing drive and could finish it off. Do you have a copy of your files and "
               "want to repair it anyway?"):
        say("  Still paused."); return 0
    st["allow"] = time.time()
    p = state_path()
    try:
        with open(p, "w", encoding="utf-8") as fh: json.dump(st, fh, indent=1)
    except (OSError, TypeError):
        raise Stop("Couldn't save that choice (the stick may be read-only).")
    say("  OK: repairs will go ahead on the failing drive. If another drive starts failing, they are paused again.")
    return 0

def cmd_status(args, flags):
    st = load_state()
    print(json.dumps(st or {"grade": "unknown", "pause_heavy": False}))
    return 0


# ================================================================== main

def parse(argv):
    pos, flags, opts = [], [], {}
    takes = {"--to": "to", "--from": "from", "--timeout": "timeout", "--countdown": "countdown", "--disk": "disk"}
    i = 0
    while i < len(argv):
        a = argv[i]
        k = a.split("=", 1)[0]
        if k in takes:
            v = a.split("=", 1)[1] if "=" in a else (argv[i + 1] if i + 1 < len(argv) else None)
            if v is None: raise Stop(f"{k} needs a value.")
            if "=" not in a: i += 1
            if takes[k] in ("from", "disk"): opts.setdefault(takes[k], []).append(v)
            else: opts[takes[k]] = v
        elif a.startswith("--"): flags.append(a.lower())
        else: pos.append(a)
        i += 1
    for k in ("timeout", "countdown"):
        if k in opts:
            try: float(opts[k])
            except ValueError: raise Stop(f"--{k} needs a number of seconds.")
    return pos, flags, opts

def main(argv):
    if not argv or argv[0] in ("-h", "--help", "help"):
        for line in __doc__.strip().splitlines()[2:26]: print(line)
        return 0 if argv else 2
    cmd = argv[0].lower()
    pos, flags, opts = parse(argv[1:])
    disks = (opts.get("disk") or []) + pos
    if cmd == "check": rc, _ = cmd_check(disks, flags); save_report("check"); return rc
    if cmd == "gate": return cmd_gate(pos, flags)
    if cmd == "grab": rc = cmd_grab(opts.get("disk") or pos, flags, opts); save_report("grab"); return rc
    if cmd == "image": rc = cmd_image(disks, flags, opts); save_report("image"); return rc
    if cmd == "auto": rc = cmd_auto(disks, flags, opts); save_report("auto"); return rc
    if cmd == "allow": return cmd_allow(pos, flags)
    if cmd == "status": return cmd_status(pos, flags)
    if cmd == "verify": return cmd_verify(pos, flags)
    say(f"'{argv[0][:30]}' isn't something diskguard knows. It knows: check, gate, grab, image, auto, allow, status, verify.")
    return 2

def entry():
    try: sys.stdout.reconfigure(errors="replace")
    except Exception: pass
    failed = 4 if sys.argv[1:2] == ["check"] else 1       # a check that broke must never look like "worn" (1)
    try:
        rc = main(sys.argv[1:])
    except Stop as e:
        say(str(e)); rc = failed
    except KeyboardInterrupt:
        say(""); say("Stopped. Nothing on the failing drive was changed; anything already copied is kept."); rc = 130
    except BrokenPipeError:
        rc = failed if failed == 4 else 0
    except MemoryError:
        say("This computer ran out of memory. Close other programs and try again."); rc = failed
    except Exception as e:
        if dt is not None and isinstance(e, dt.Stop): say(str(e)); rc = failed
        else:
            say(f"Something unexpected went wrong ({type(e).__name__}). Nothing on the failing drive was changed. Try again.")
            rc = failed
    finally:
        unmount_all()
    try: sys.stdout.flush()
    except Exception: pass
    sys.exit(rc)

if __name__ == "__main__":
    entry()
