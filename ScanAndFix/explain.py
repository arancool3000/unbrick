#!/usr/bin/env python3
"""What broke? Reads this computer's last serious errors and explains them, fully offline.

  python3 explain.py [--json] [--no-ai] [--max-seconds 150] [--report <scan report>] [--log <file> ...]
                     [--dump <minidump> ...] [--no-save] [--stick <dir>]

Where the errors come from:
  Windows  the crash dumps in C:\\Windows\\Minidump (stop code and parameters read straight from the dump
           header, no debugger needed), the System and Application logs' critical and error events of the
           last 14 days, and Windows Error Reporting's records of crashed programs.
  Linux    journalctl -p err for this start-up and the one before (a crash happens before the restart),
           the kernel's own error messages (dmesg), or /var/log when there is no journal.
  Mac      kernel panic reports and crash reports in DiagnosticReports, and the last shutdown cause.

Then the stick's own small AI model (Qwen 2.5 via llama.cpp, from Tools/AI) reads the most important lines
and must answer in exactly this shape, which a grammar forces and this program checks again:
  What broke: <one plain sentence>
  Confidence: low | medium | high
  Action: <one name from ACTIONS below>
If the model or llama.cpp isn't on the stick, there isn't enough free memory, it takes longer than the time
limit, or its answer fails the checks, a built-in rules-based explainer answers instead. The model runs on
one or a few cores at low priority, with a short context, so it is usable on a slow computer.

Nothing leaves this computer. The result is printed and saved next to the scan reports
(Reports/<name>-ai-explain.txt and .json; "-ai" keeps it out of the app's report count).
Standard library only. Every failure ends in a plain sentence, never a traceback.
"""
import base64, glob, json, os, platform, re, shutil, socket, struct, subprocess, sys, tarfile, tempfile, time, zipfile

OS = platform.system()                       # Linux / Darwin / Windows
LLAMA = "b13535"                             # the llama.cpp release build.sh puts on the stick
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import learnhw                            # hardware tag + anonymiser (same folder)
except Exception:                             # pragma: no cover - the stick always has it
    learnhw = None

# The fixed list of things Unbrick can do about a fault. The names that match the app's buttons
# (auto, scan, drivetools, recover, decrypt) are the app's own action names; the rest are guidance.
ACTIONS = {
    "auto": "Run Repair (Scan & Fix, automatic). It checks and repairs system files, the file system, services and settings, and keeps a copy of everything it changes.",
    "scan": "Run Check only, to look closer without changing anything.",
    "drivetools": "Open Drive tools and run the health check on the disk. Copy important files off first if it says the disk is failing.",
    "recover": "Copy your important files off this computer now (Recover files, or any backup), because the disk looks like it is failing. Repair comes after.",
    "memtest": "Test the memory: restart from the Unbrick stick and choose MemTest86+ in its menu (on Apple silicon Macs: Apple Diagnostics, hold the power button at start-up).",
    "drivers": "Update or roll back the driver that crashes (Windows: Tools/Drivers on the stick, or Device Manager > Roll Back Driver; Mac: install the latest macOS update; Linux: the system's driver or kernel updates).",
    "reinstall-app": "Update or reinstall the program that keeps crashing. Your files are not affected.",
    "rescue-boot": "Restart from the Unbrick stick and use the rescue system (Hiren's BootCD PE for Windows, SystemRescue for Linux).",
    "hardware": "A part looks faulty, too hot or short of power. Check the power supply or charger, clean the fans and vents, reseat cables; if it continues, take it to a repair shop.",
    "decrypt": "Run Unlock files: it tries to get locked (ransomware) files back without paying.",
    "none": "Nothing to do right now: these errors are harmless or one-off. Run Check only again if the problem comes back.",
}
CONF = ("low", "medium", "high")
NEAR = {frozenset(p) for p in (("recover", "drivetools"), ("memtest", "hardware"), ("auto", "scan"),
                                ("auto", "rescue-boot"))}   # answers that agree in substance


class Plain(Exception):
    """A plain-English reason something could not be done."""


def say(t=""):
    try: print(t, flush=True)
    except (BrokenPipeError, OSError, UnicodeEncodeError):
        try: print(t.encode("ascii", "replace").decode(), flush=True)
        except Exception: pass


def anon(s):
    if learnhw:
        try: return learnhw.anon(s)
        except Exception: pass
    s = re.sub(r"/(Users|home)/[^/ ]+", r"/\1/USER", s)
    s = re.sub(r"[A-Za-z]:\\Users\\(?:[^\\\n\"'<>|:*?]{1,64}(?=\\)|[^\\\s\"']+)", r"C:\\Users\\USER", s)
    return re.sub(r"([0-9]{1,3}\.){3}[0-9]{1,3}", "IP", s)


LOOKED = set()          # programs that answered: silence from a log nobody could open isn't "no errors"


def run(cmd, t=20, data=None):
    try:
        kw = {"creationflags": 0x08000000} if OS == "Windows" else {}
        r = subprocess.run(cmd, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           stdin=None if data is not None else subprocess.DEVNULL, timeout=t, **kw)
        if r.returncode == 0: LOOKED.add(cmd[0])
        return r.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""


def find_stick():
    if os.environ.get("UNBRICK_STICK"): return os.environ["UNBRICK_STICK"]
    p = HERE
    for _ in range(6):
        if os.path.isdir(os.path.join(p, "ScanAndFix")): return p
        p = os.path.dirname(p)
    return os.path.dirname(HERE)


def _owned_safely(path):
    """True when path (and every folder above it) can only be changed by this user or the administrator, so a
    program run from it, or a file written into it, can't have been planted or swapped by another account.
    A world-writable folder is accepted only with the sticky bit (like /tmp), where others can't rename our files."""
    if OS == "Windows" or not hasattr(os, "geteuid"):
        return True                          # per-user %TEMP%; Windows ACLs aren't readable with the stdlib
    me = os.geteuid()
    try:
        p = os.path.realpath(path)
        first = True
        while True:
            st = os.lstat(p)
            if st.st_uid not in (0, me): return False
            if first and st.st_mode & 0o022: return False           # the thing itself: only its owner may change it
            if not first and st.st_mode & 0o002 and not st.st_mode & 0o1000: return False
            first = False
            up = os.path.dirname(p)
            if up == p: return True
            p = up
    except OSError:
        return False


def _private_dir(path):
    """path as a folder only this user can write to (made if missing), or None if someone else got there first."""
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass
    except OSError:
        return None
    try:
        if os.path.islink(path) or not os.path.isdir(path) or not _owned_safely(path): return None
    except OSError:
        return None
    return path


def _write_new(path, text):
    """Write a file without following a link someone may have put in its place."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    if os.path.islink(path): os.remove(path)
    fd = os.open(path, flags, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


# =========================================================================================== collecting errors
class Ev:
    __slots__ = ("src", "text", "prev")

    def __init__(self, src, text, prev=False):
        self.src, self.text, self.prev = src, text, prev


JOURNAL_PREFIX = re.compile(r"^\d{4}-\d\d-\d\dT[\d:.]+(?:[+-]\d{2}:?\d{2}|Z)?\s+\S+\s+")
SYSLOG_PREFIX = re.compile(r"^(?:[A-Z][a-z]{2}\s+\d+\s+[\d:]+|\d{4}-\d\d-\d\dT[\d:.+-]+)\s+\S+\s+")
DMESG_PREFIX = re.compile(r"^\[\s*[\d.]+\]\s*|^\[[A-Z][a-z]{2} [A-Z][a-z]{2}\s+\d+ [\d:]+ \d{4}\]\s*")


def collect_linux():
    evs, srcs = [], []
    if shutil.which("journalctl"):
        for boot, prev, pri in (("0", False, "err"), ("-1", True, "err")):
            out = run(["journalctl", "-b", boot, "-p", pri, "--no-pager", "-q", "-o", "short-iso", "-n", "250"], 25)
            lines = [JOURNAL_PREFIX.sub("", l) for l in out.splitlines() if l.strip() and not l.startswith("--")]
            if lines:
                srcs.append("system log, this start-up" if not prev else "system log, the start-up before")
                evs += [Ev("journal", l, prev) for l in lines]
    out = run(["dmesg", "--level=emerg,alert,crit,err", "--nopager"], 15) or ""
    if not out.strip():
        # no errors at all, or an old dmesg that can't sort by seriousness: then go by the words
        words = r"temperature above|under-?voltage|clock throttled|I/O error|remount\w* .*read-only" if "dmesg" in LOOKED else \
            r"error|fail|panic|oom|voltage|thermal|I/O"
        out = "\n".join(l for l in run(["dmesg"], 15).splitlines() if re.search(words, l, re.I) and not re.search(r"Kernel command line|Registered thermal", l, re.I))
    lines = [DMESG_PREFIX.sub("", l) for l in out.splitlines() if l.strip()]
    if lines:
        srcs.append("kernel messages")
        evs += [Ev("kernel", "kernel: " + l) for l in lines[-200:]]
    if not evs:
        for f in ("/var/log/syslog", "/var/log/messages", "/var/log/kern.log"):
            tail = _tail(f, 400000)
            lines = [SYSLOG_PREFIX.sub("", l) for l in tail.splitlines()
                     if re.search(r"\b(error|fail(ed|ure)?|panic|oom|under-?voltage|I/O|corrupt|critical)\b", l, re.I)]
            if lines:
                srcs.append(os.path.basename(f))
                evs += [Ev("syslog", l) for l in lines[-250:]]
    return evs, srcs


def _tail(path, n):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2); size = f.tell(); f.seek(max(0, size - n))
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def parse_ips(path):
    """A Mac crash or panic report, or None (also for a damaged or unusual one)."""
    try:
        t = _parse_ips(path)
        return t if isinstance(t, str) else None
    except Exception:
        return None


def _parse_ips(path):
    """A Mac crash or panic report (.ips = one JSON header line + a JSON body, or older plain text)."""
    try:
        with open(path, "rb") as f:
            raw = f.read(4 * 1024 * 1024).decode("utf-8", "replace")
    except OSError:
        return None
    name = os.path.basename(path)
    head, _, body = raw.partition("\n")
    try:
        h = json.loads(head)
    except ValueError:
        h = None
    if isinstance(h, dict):
        bt = str(h.get("bug_type", ""))
        try:
            b = json.loads(body)
        except ValueError:
            b = {}
        if bt == "210" or "panic" in name.lower():
            ps = str((b.get("panicString") if isinstance(b, dict) else "") or body[:600])
            ps = re.sub(r"\s+", " ", ps)[:260]
            return "kernel panic: " + ps
        if bt in ("309", "109", "308"):
            if not isinstance(b, dict): b = {}
            app = h.get("app_name") or b.get("procName") or name.split("-")[0]
            app = app if isinstance(app, str) else name.split("-")[0]
            exc = b.get("exception") or {}
            et = "%s %s" % (exc.get("type", ""), exc.get("signal", "")) if isinstance(exc, dict) else ""
            mod = ""
            try:
                ft = b.get("faultingThread", 0)
                frames = b["threads"][ft]["frames"]
                imgs = b.get("usedImages") or []
                for fr in frames[:6]:
                    nm = imgs[fr.get("imageIndex", -1)].get("name") if 0 <= fr.get("imageIndex", -1) < len(imgs) else ""
                    if nm:
                        mod = nm; break
            except (KeyError, IndexError, TypeError, AttributeError):
                pass
            return ("app crash: %s crashed (%s)%s" % (app, et.strip() or "crash", (" in " + mod) if mod else ""))[:260]
        if bt in ("288", "211", "151", "145", "185"):
            return None                         # stackshots, analytics, spin reports: not faults
        return "%s report: %s" % (h.get("name") or h.get("app_name") or "system", name)[:200]
    if name.endswith(".panic") or "panic(cpu" in raw[:4000]:
        m = re.search(r"panic\(cpu[^\n]{0,240}", raw)
        return "kernel panic: " + (m.group(0) if m else raw[:200].replace("\n", " "))
    m = re.search(r"^Process:\s*(.+?)\s*\[", raw, re.M)
    e = re.search(r"^Exception Type:\s*(.+)$", raw, re.M)
    if m:
        return "app crash: %s crashed (%s)" % (m.group(1), e.group(1).strip() if e else "crash")
    return None


SHUTDOWN = {"0": "power was cut", "3": "hard shutdown (power button held)", "-60": "bad disk structure (master directory block)",
            "-62": "overheating or a watchdog restart", "-71": "memory overheating", "-74": "battery overheating",
            "-75": "power adapter problem", "-78": "power current problem", "-86": "proximity temperature too high",
            "-95": "CPU too hot", "-100": "power supply too hot", "-101": "temperature sensor problem",
            "-102": "overvoltage", "-103": "battery cell undervoltage", "-104": "battery problem",
            "-112": "memory problem or kernel panic", "-128": "memory problem or kernel panic"}


def collect_mac():
    evs, srcs = [], []
    dirs = ["/Library/Logs/DiagnosticReports", "/Library/Logs/DiagnosticReports/Retired",
            os.path.expanduser("~/Library/Logs/DiagnosticReports")]
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        dirs += glob.glob("/Users/*/Library/Logs/DiagnosticReports")
    cutoff = time.time() - 30 * 86400
    files = []
    for d in dict.fromkeys(dirs):
        for pat in ("*.ips", "*.panic", "*.crash"):
            for f in glob.glob(os.path.join(d, pat)):
                try:
                    m = os.path.getmtime(f)
                except OSError:
                    continue
                if m >= cutoff: files.append((m, f))
    seen = 0
    for _, f in sorted(files, reverse=True)[:40]:
        t = parse_ips(f)
        if t:
            evs.append(Ev("diag", t)); seen += 1
        if seen >= 15: break
    if seen: srcs.append("crash and panic reports")
    out = run(["log", "show", "--style", "syslog", "--last", "1d", "--predicate",
               'eventMessage CONTAINS "Previous shutdown cause"'], 20)
    for m in re.finditer(r"Previous shutdown cause:\s*(-?\d+)", out):
        c = m.group(1)
        if c in ("5", "7"): continue          # normal shut down / restart
        evs.append(Ev("shutdown", "Previous shutdown cause: %s (%s)" % (c, SHUTDOWN.get(c, "unexpected"))))
        if "shutdown cause" not in srcs: srcs.append("shutdown cause")
    return evs, srcs


# --- Windows -----------------------------------------------------------------------------------------------
PS_EVENTS = r"""
$ErrorActionPreference='SilentlyContinue'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
$since=(Get-Date).AddDays(-14)
if (Get-WinEvent -LogName System -MaxEvents 1) { 'LOOKED' }
$ev = @(Get-WinEvent -FilterHashtable @{LogName='System';Level=1,2;StartTime=$since} -MaxEvents 80)
$ev += @(Get-WinEvent -FilterHashtable @{LogName='Application';Level=1,2;StartTime=$since} -MaxEvents 40)
foreach ($e in $ev) { if (-not $e) { continue }
  $m = ''; try { $m = (($e.Message -split "`r?`n" | Where-Object { $_.Trim() }) | Select-Object -First 2) -join ' ' } catch {}
  "EV`t{0}`t{1}`t{2}`t{3}" -f $e.Level, $e.ProviderName, $e.Id, ($m -replace "`t", ' ') }
"""


def parse_minidump(path):
    try:
        return _parse_minidump(path)
    except Exception:
        return None


def _parse_minidump(path):
    """Stop code and parameters from a Windows kernel crash dump header (no debugger needed).
    64-bit dumps start PAGEDU64: bug check code at 0x38, four 8-byte parameters from 0x40.
    32-bit dumps start PAGEDUMP: code at 0x20, four 4-byte parameters from 0x24."""
    try:
        with open(path, "rb") as f:
            h = f.read(0x100)
    except OSError:
        return None
    if len(h) >= 0x60 and h[:8] == b"PAGEDU64":
        code = struct.unpack_from("<I", h, 0x38)[0]
        params = struct.unpack_from("<4Q", h, 0x40)
    elif len(h) >= 0x34 and h[:8] == b"PAGEDUMP":
        code = struct.unpack_from("<I", h, 0x20)[0]
        params = struct.unpack_from("<4I", h, 0x24)
    else:
        return None
    if code == 0 or code > 0xFFFFFFFF:
        return None
    return {"code": code, "params": list(params)}


def parse_wer(path):
    try:
        return _parse_wer(path)
    except Exception:
        return None


def _parse_wer(path):
    try:
        with open(path, "rb") as f:
            raw = f.read(256 * 1024)
        txt = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8", "replace")
    except (OSError, UnicodeDecodeError):
        return None
    kv = {k: v.strip() for k, v in re.findall(r"^([\w.\[\]]+)=(.*)$", txt.replace("\r", ""), re.M)}
    et = kv.get("EventType", "")
    if not et or et.lower() in ("cbsmanifest", "windowsupdatefailure3", "storeagentscanforupdatesfailure0"):
        return None
    app = kv.get("AppName") or kv.get("Sig[0].Value", "")
    mod = kv.get("Sig[3].Value", "")
    code = kv.get("Sig[6].Value", "")
    if et.upper().startswith("APPCRASH") or et.upper().startswith("BEX"):
        return ("app crash: %s crashed%s%s" % (app or "a program", (" in " + mod) if mod and mod != app else "",
                                               (" (code 0x%s)" % code) if code else ""))[:220]
    if et.upper().startswith("APPHANG"):
        return "app hang: %s stopped responding" % (app or "a program")
    if et.lower().startswith("bluescreen") or et.lower() == "livekernelevent":
        return "%s %s %s" % (et, kv.get("Sig[0].Value", ""), kv.get("Sig[1].Value", ""))
    return None


def collect_windows():
    evs, srcs = [], []
    sysroot = os.environ.get("SystemRoot", r"C:\Windows")
    cutoff = time.time() - 30 * 86400
    dumps = []
    for f in glob.glob(os.path.join(sysroot, "Minidump", "*.dmp")) + [os.path.join(sysroot, "MEMORY.DMP")]:
        try:
            if os.path.getmtime(f) >= cutoff: dumps.append((os.path.getmtime(f), f))
        except OSError:
            pass
    for _, f in sorted(dumps, reverse=True)[:8]:
        d = parse_minidump(f)
        if d:
            evs.append(Ev("dump", dump_text(d)));
    if any(e.src == "dump" for e in evs): srcs.append("crash dumps")
    enc = base64.b64encode(PS_EVENTS.encode("utf-16-le")).decode()
    out = run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc], 60)
    n = 0
    if not out.startswith("LOOKED"): LOOKED.discard("powershell")
    for line in out.splitlines():
        p = line.split("\t")
        if len(p) >= 5 and p[0] == "EV":
            evs.append(Ev("event", "%s %s: %s" % (p[2].replace("Microsoft-Windows-", ""), p[3], p[4]))); n += 1
    if n: srcs.append("event log (critical and error, 14 days)")
    pd = os.environ.get("ProgramData", r"C:\ProgramData")
    wers = []
    for f in glob.glob(os.path.join(pd, "Microsoft", "Windows", "WER", "Report*", "*", "Report.wer")):
        try:
            if os.path.getmtime(f) >= cutoff: wers.append((os.path.getmtime(f), f))
        except OSError:
            pass
    k = 0
    for _, f in sorted(wers, reverse=True)[:30]:
        t = parse_wer(f)
        if t:
            evs.append(Ev("wer", t)); k += 1
        if k >= 12: break
    if k: srcs.append("crashed-program records")
    return evs, srcs


def could_look():
    """Could the logs that matter be opened at all?"""
    if OS == "Darwin": return "log" in LOOKED or os.access("/Library/Logs/DiagnosticReports", os.R_OK)
    if OS == "Windows": return "powershell" in LOOKED
    return "dmesg" in LOOKED or ("journalctl" in LOOKED and os.geteuid() == 0) or \
        any(os.access(f, os.R_OK) for f in ("/var/log/syslog", "/var/log/messages", "/var/log/kern.log"))


def dump_text(d):
    name = learnhw.STOP_NAMES.get(d["code"], "") if learnhw else ""
    return "crash dump: blue screen, stop code 0x%08X%s, parameters %s" % (
        d["code"], (" " + name.upper()) if name else "", ", ".join("0x%X" % p for p in d["params"]))


def from_files(paths, dumps):
    evs, srcs = [], []
    for p in dumps:
        d = parse_minidump(p)
        if d: evs.append(Ev("dump", dump_text(d)))
        else: say("That file isn't a Windows crash dump Unbrick can read, so it was skipped: " + os.path.basename(p))
    if evs: srcs.append("crash dumps")
    for p in paths:
        if p.lower().endswith((".ips", ".panic", ".crash")):
            t = parse_ips(p)
            if t: evs.append(Ev("diag", t))
            continue
        if p.lower().endswith(".wer"):
            t = parse_wer(p)
            if t: evs.append(Ev("wer", t))
            continue
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                lines = f.read(2 * 1024 * 1024).splitlines()
        except OSError:
            say("Couldn't open the log file %s, so it was skipped." % os.path.basename(p)); continue
        for l in lines:
            l = DMESG_PREFIX.sub("", JOURNAL_PREFIX.sub("", l)).strip()
            if l and not l.startswith("-- "): evs.append(Ev("file", l))
        srcs.append("log file " + os.path.basename(p))
    return evs, srcs


def from_report(path):
    """Problem lines from a scan report (the Windows scan lists recent blue screens, for example)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return []
    out = []
    for l in text.splitlines():
        if re.search(r"\b(ALERT|WARNING|FOUND)\b|blue screen|stop code|bugcheck|crash|panic|I/O error|EXT4-fs error|under-voltage|throttl", l, re.I) \
                and not re.search(r"no problems|nothing found|found no|\bOK\b", l, re.I):
            out.append(Ev("report", re.sub(r"^\s*(\d\d:\d\d:\d\d\s+)?", "", l).strip()))
    return out[:60]


# ====================================================================================== compacting the errors
NOISE = re.compile(
    r"ACPI (BIOS )?(Error|Warning)|ACPI Exception|AE_NOT_FOUND|AE_ALREADY_EXISTS|\[Firmware Bug\]|firmware bug|"
    r"Bluetooth: hci\d+: (Opcode|Malformed|unexpected)|gnome-shell|gkr-pam|pulseaudio|pipewire|wireplumber|"
    r"snapd|tracker-miner|gdm-password|Couldn't (open|read) .*\.desktop|DistributedCOM 100(16|05)|"
    r"Service Control Manager 7031.*(OneSync|CDPUserSvc|WpnUserService)|Schannel 36(874|887|882)|"
    r"usb \d+-[\d.]+: device descriptor read|cfg80211|PCIe Bus Error: severity=Corrected|AER: Corrected|"
    r"sshd.*(Invalid user|authentication failure|Connection closed)|bpfilter|Unknown key name|"
    r"report: (stacks|analytics)|nvidia-persistenced|systemd-resolved.*(DNSSEC|Using degraded)", re.I)
STRONG = re.compile(
    r"panic|bug ?check|blue screen|stop code|I/O error|EXT4-fs error|XFS.*corrupt|BTRFS (error|critical)|"
    r"Out of memory|oom-kill|under-?voltage|Machine Check|Hardware Error|WHEA|Kernel-Power 41|bad block|"
    r"temperature above threshold|thermal|segfault|general protection|Oops|kernel BUG|GPU hang|"
    r"crash dump|app crash|Previous shutdown cause|medium error|timeout", re.I)


def norm(line):
    s = line.lower()
    s = re.sub(r"\b0x[0-9a-f]+\b", "#", s)
    s = re.sub(r"\[\d+\]", "", s)
    s = re.sub(r"\d+", "#", s)
    return re.sub(r"\s+", " ", s).strip()[:160]


BUGCHECK = re.compile(r"\b(?:bug ?check(?: was| code)?|stop code|stop error)[:\s]+(0x[0-9a-f]{1,8})\b", re.I)


def canon(t):
    """Write every Windows stop code one way ("stop code 0x0000007A KERNEL_DATA_INPAGE_ERROR") so one rule fits
    the crash dump, the event log and the scan report."""
    def rep(m):
        code = int(m.group(1), 16)
        name = learnhw.STOP_NAMES.get(code, "") if learnhw else ""
        return "stop code 0x%08X%s" % (code, (" " + name.upper()) if name and name.upper() not in t.upper() else "")
    return BUGCHECK.sub(rep, t)


def compact(evs, max_chars=3000, max_lines=28):
    """Distinct error lines, most important first, each with how often it appeared."""
    groups = {}
    for i, e in enumerate(evs):
        t = canon(anon(re.sub(r"\s+", " ", e.text).strip()))[:240]
        if len(t) < 6: continue
        k = norm(t)
        g = groups.get(k)
        if g: g[1] += 1; g[2] = i
        else: groups[k] = [t, 1, i, e]
    rows = []
    for k, (t, n, last, e) in groups.items():
        imp = 0 if NOISE.search(t) else (3 if STRONG.search(t) else 1)
        if e.src in ("dump", "diag", "wer", "shutdown"): imp += 1
        rows.append((imp, min(n, 50), last, t, n, e))
    rows.sort(key=lambda r: (-r[0], -r[1], -r[2]))
    out, size = [], 0
    for imp, _, _, t, n, e in rows:
        line = "x%d %s%s" % (n, t, " (before the last restart)" if e.prev else "")
        if size + len(line) > max_chars or len(out) >= max_lines: break
        out.append((imp, n, line, t))
        size += len(line) + 1
    return out


# ================================================================================ the rules-based explainer
def R(rx, what, action, strength):
    return (re.compile(rx, re.I), what, action, strength)


RULES = [
    R(r"under-?voltage|undervoltage", "The power supply isn't giving the computer enough power (under-voltage). That causes freezes, crashes and SD card damage.", "hardware", 3),
    R(r"temperature above threshold|cpu clock throttled|thermal (shutdown|trip|critical)|critical temperature|too hot|"
      r"Previous shutdown cause: -(62|71|74|86|95|100|101)\b", "The computer is overheating, so it slows down or switches itself off.", "hardware", 3),
    R(r"Previous shutdown cause: -(75|78|102|103|104)\b|over-?current", "A power or battery fault made the computer switch off.", "hardware", 3),
    R(r"Machine Check|mce: \[Hardware Error\]|\bHardware Error\b|WHEA-Logger (1|18|20|46|47)\b|EDAC .*(error|UE)|"
      r"Uncorrected (memory|hardware) error|stop code 0x00000124|WHEA_UNCORRECTABLE", "The processor or memory reported a hardware error.", "memtest", 3),
    R(r"(EXT[234]-fs error|EXT4-fs \([^)]*\): (error|warning)|XFS .*(corrupt|metadata I/O error|Internal error)|"
      r"BTRFS (error|critical)|FAT-fs \(.*\): error|exFAT-fs .*error|F2FS.*(error|inconsistent)|"
      r"Ntfs (55|98|137)\b|file system (structure )?(is )?(corrupt|damaged)|Volume was not properly unmounted|"
      r"Previous shutdown cause: -60\b|NTFS_FILE_SYSTEM|stop code 0x00000024)",
      "The file system on the disk is damaged, which often follows a power cut or a worn-out SD card or disk.", "auto", 3),
    R(r"I/O error|Buffer I/O error|blk_update_request|critical medium error|Medium Error|\bUNC\b|Unrecovered read error|"
      r"failed command: (READ|WRITE)|nvme\d*:? .*(timeout|controller is down|I/O \d+ QID \d+ timeout)|"
      r"mmc\d+: (timeout|error|card .* removed)|has a bad block|(disk|stornvme|storahci|iaStor\w*) (7|11|51|129|153)\b|"
      r"KERNEL_DATA_INPAGE_ERROR|stop code 0x0000007A|AppleNVMe|IONVMe.*(fail|timeout|error)",
      "The disk (or SD card) is failing to read or write some of its data. It may be wearing out.", "recover", 3),
    R(r"INACCESSIBLE_BOOT_DEVICE|stop code 0x0000007B|UNMOUNTABLE_BOOT_VOLUME|stop code 0x000000ED|"
      r"emergency mode|Failed to mount /(boot|$)|Timed out waiting for device",
      "Windows or Linux can't reach the disk it starts from (missing driver, changed storage setting or damaged boot files).", "rescue-boot", 3),
    R(r"MEMORY_MANAGEMENT|stop code 0x0000001A|PAGE_FAULT_IN_NONPAGED_AREA|stop code 0x00000050|PFN_LIST_CORRUPT|"
      r"stop code 0x0000004E|Bad page state|kernel BUG at|Oops:|Unable to handle kernel|-112 \(memory|-128 \(memory",
      "The system's core crashed in a way that faulty memory (RAM) or a bad driver often causes.", "memtest", 2),
    R(r"VIDEO_TDR|stop code 0x0000011[6-9]|Display driver .* stopped responding|nvlddmkm|atikmpag|amdkmdag|igdkmd|"
      r"LiveKernelEvent 1(17|41|93)|GPU hang|\*ERROR\* .*(ring|hang|timeout)|NVRM: Xid|amdgpu.*(timeout|fault|hang)|"
      r"i915.*(GPU HANG|error)|nouveau.*(fault|error|timeout)|kernel panic.*(GPU|AGX|AMDRadeon|IOGPU)",
      "The graphics driver crashed or stopped responding.", "drivers", 3),
    R(r"DRIVER_IRQL_NOT_LESS_OR_EQUAL|stop code 0x000000D1|IRQL_NOT_LESS_OR_EQUAL|stop code 0x0000000A|"
      r"SYSTEM_SERVICE_EXCEPTION|stop code 0x0000003B|SYSTEM_THREAD_EXCEPTION|stop code 0x0000007E|"
      r"KMODE_EXCEPTION|stop code 0x0000001E|DRIVER_POWER_STATE_FAILURE|stop code 0x0000009F|"
      r"DPC_WATCHDOG_VIOLATION|stop code 0x00000133|DRIVER_VERIFIER|stop code 0x000000C4|"
      r"ATTEMPTED_WRITE_TO_READONLY|stop code 0x000000BE|stop code 0x000000FC|"
      r"Direct firmware load .* failed|firmware: failed to load|iwlwifi.*(error|failed)|brcmfmac.*error|"
      r"(rtw|rtl|ath\d+k)\w*.*(error|failed|timeout)",
      "A driver (the small program that runs a piece of hardware) crashed or is missing.", "drivers", 2),
    R(r"CRITICAL_PROCESS_DIED|stop code 0x000000EF|KERNEL_SECURITY_CHECK_FAILURE|stop code 0x00000139|"
      r"KERNEL_MODE_HEAP_CORRUPTION|0xc000021a|Windows Update.*(fail|error)|WindowsUpdateClient 20\b|"
      r"dpkg: error|dpkg was interrupted|unpacked but not yet configured|Sub-process /usr/bin/dpkg returned an error|"
      r"changed file|missing file",
      "Some of the system's own files are damaged or half-installed.", "auto", 2),
    R(r"CLOCK_WATCHDOG_TIMEOUT|stop code 0x00000101|watchdog timeout|userspace watchdog|"
      r"kernel panic|panic\(cpu",
      "The system froze and restarted itself (a kernel panic or watchdog timeout).", "auto", 2),
    R(r"Out of memory|oom-kill|invoked oom-killer|Killed process \d+|Resource-Exhaustion-Detector|low on virtual memory",
      "The computer ran out of memory and had to close programs.", "scan", 2),
    R(r"Kernel-Power 41\b|rebooted without cleanly shutting down|EventLog 6008\b|Previous shutdown cause: (0|3)\b",
      "The computer switched off without shutting down properly (power cut, power button held, or a freeze).", "hardware", 1),
    R(r"app crash: |Application Error 1000\b|Application Hang 1002\b|app hang: |segfault at|traps: .*general protection",
      "A program keeps crashing.", "reinstall-app", 1),
    R(r"Failed to start|failed with result|Main process exited, code=(killed|dumped)|Service Control Manager 70(00|09|11|23|24|31|34)\b|"
      r"Dependency failed for", "A background service failed to start or keeps stopping.", "auto", 1),
    R(r"\.locked\b|ransom|encrypted files", "Some files look locked by ransomware.", "decrypt", 3),
]


def rules_explain(rows):
    """rows from compact(): pick the best-supported known fault."""
    best = {}
    for imp, n, line, t in rows:
        if imp == 0: continue
        for rx, what, action, strength in RULES:
            if rx.search(t):
                b = best.setdefault(what, {"what": what, "action": action, "strength": strength, "count": 0, "lines": []})
                b["count"] += n
                if len(b["lines"]) < 4: b["lines"].append(line)
                break
    if not best:
        if not rows:
            return {"what": "No recent serious errors were found in this computer's logs.", "confidence": "medium",
                    "action": "none", "lines": []}
        if all(r[0] == 0 for r in rows):
            return {"what": "Only routine warnings were logged; none of them points to a fault.", "confidence": "medium",
                    "action": "none", "lines": [r[2] for r in rows[:3]]}
        return {"what": "Errors were logged, but none of them matches a known fault.", "confidence": "low",
                "action": "scan", "lines": [r[2] for r in rows[:4]]}
    pick = max(best.values(), key=lambda b: (b["strength"] * min(b["count"], 6), b["strength"]))
    s, c = pick["strength"], pick["count"]
    conf = "high" if s == 3 and c >= 2 else "medium" if s >= 2 or c >= 4 else "low"
    action = pick["action"]
    if action == "recover" and c < 3:
        action, conf = "drivetools", ("medium" if conf == "high" else conf)    # a single read error: test first
    what = pick["what"]
    m = re.search(r"app crash: (.+?) crashed", " ".join(pick["lines"]))
    if action == "reinstall-app" and m:
        what = "The program %s keeps crashing." % m.group(1)[:60]
    return {"what": what, "confidence": conf, "action": action, "lines": pick["lines"]}


# ==================================================================================== the offline AI (llama.cpp)
def _mem_available():
    try:
        if OS == "Linux":
            m = re.search(r"MemAvailable:\s+(\d+)", open("/proc/meminfo").read())
            return int(m.group(1)) * 1024 if m else 0
        if OS == "Darwin":
            total = int(run(["sysctl", "-n", "hw.memsize"], 5).strip() or 0)
            vm = run(["vm_stat"], 5)
            page = int((re.search(r"page size of (\d+)", vm) or [0, 4096])[1])
            free = sum(int(x) for x in re.findall(r"Pages (?:free|inactive|speculative|purgeable):\s+(\d+)", vm)) * page
            return free or total // 2
        if OS == "Windows":
            import ctypes
            class MS(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("avail", ctypes.c_ulonglong), ("a", ctypes.c_ulonglong), ("b", ctypes.c_ulonglong),
                            ("c", ctypes.c_ulonglong), ("d", ctypes.c_ulonglong), ("e", ctypes.c_ulonglong)]
            st = MS(); st.l = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
            return int(st.avail)
    except Exception:
        pass
    return 0


def find_model(stick, big=False):
    """The model to use, or (None, reason). Biggest that fits in free memory; 3B only with --big or lots of room."""
    ai = os.path.join(stick, "Tools", "AI")
    env = os.environ.get("UNBRICK_MODEL")
    cands = [env] if env and _owned_safely(env) else sorted(glob.glob(os.path.join(ai, "*.gguf")))
    cands = [c for c in cands if os.path.isfile(c)]
    if not cands:
        return None, "the offline AI model isn't on this stick (Tools/AI)"
    def size_rank(p):
        n = os.path.basename(p).lower()
        m = re.search(r"(\d+(?:\.\d+)?)b", n)
        return float(m.group(1)) if m else 1.0
    cands.sort(key=size_rank, reverse=True)
    avail = _mem_available()
    cpus = os.cpu_count() or 1
    for c in cands:
        need = os.path.getsize(c) * 1.1 + 200 * 1024 * 1024
        if size_rank(c) >= 3 and not big and (cpus < 4 or avail < 6 * 1024 ** 3):
            continue                                # the 3B model is slow on small computers; 1.5B is enough here
        if avail and need > avail:
            continue
        return c, ""
    return None, "there isn't enough free memory for the offline AI right now"


def _plat():
    m = platform.machine().lower()
    if OS == "Linux" and m in ("x86_64", "amd64"): return "ubuntu-x64"
    if OS == "Linux" and m in ("aarch64", "arm64"): return "ubuntu-arm64"
    if OS == "Darwin" and m == "arm64": return "macos-arm64"
    if OS == "Windows" and m in ("amd64", "x86_64"): return "win-cpu-x64"
    return ""


def _safe_extract(archive, dest):
    if archive.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for n in z.namelist():
                if n.startswith(("/", "\\")) or ".." in n.replace("\\", "/").split("/") or ":" in n:
                    raise Plain("the AI runner archive looks damaged")
            z.extractall(dest)
        return
    with tarfile.open(archive, "r:gz") as t:
        if hasattr(tarfile, "data_filter"):
            t.extractall(dest, filter="data")
            return
        ok = []
        for m in t.getmembers():
            n = m.name
            if n.startswith("/") or ".." in n.split("/") or not (m.isfile() or m.isdir() or m.issym()):
                continue
            if m.issym():
                tgt = os.path.normpath(os.path.join(os.path.dirname(n), m.linkname))
                if m.linkname.startswith("/") or tgt.startswith(".."):
                    continue
            ok.append(m)
        t.extractall(dest, members=ok)


def _exe_in(d):
    name = "llama-completion.exe" if OS == "Windows" else "llama-completion"
    for root, _, files in os.walk(d):
        if name in files:
            return os.path.join(root, name)
    return None


def _works(exe):
    try:
        env = _env_for(exe)
        kw = {"creationflags": 0x08000000} if OS == "Windows" else {}
        r = subprocess.run([exe, "--version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                           timeout=20, env=env, **kw)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _env_for(exe):
    env = dict(os.environ)
    d = os.path.dirname(exe)
    for k in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
        env[k] = d + (os.pathsep + env[k] if env.get(k) else "")
    if OS == "Windows": env["PATH"] = d + os.pathsep + env.get("PATH", "")
    return env


def find_runner(stick):
    """llama.cpp's llama-completion for this computer, unpacked from the stick's archive if needed."""
    if os.environ.get("UNBRICK_LLAMA"):
        p = os.environ["UNBRICK_LLAMA"]
        exe = _exe_in(p) if os.path.isdir(p) else p
        if exe and _owned_safely(exe) and _works(exe): return exe, ""
    plat = _plat()
    if not plat:
        return None, "there is no offline AI runner for this kind of processor"
    ai = os.path.join(stick, "Tools", "AI")
    ready = os.path.join(ai, "llama-" + plat)
    # the unpack cache is in the shared temp folder, so it is per account and must be ours alone: another
    # account must never be able to put a program there that this one (often the administrator) then runs
    uid = os.geteuid() if hasattr(os, "geteuid") else os.environ.get("USERNAME", "u")
    cache = _private_dir(os.path.join(tempfile.gettempdir(), "unbrick-llama-%s-%s-%s" % (LLAMA, plat, uid)))
    if not cache:
        try: cache = tempfile.mkdtemp(prefix="unbrick-llama-")          # someone else took the name: a fresh one
        except OSError: cache = None
    for d in [x for x in (ready, cache) if x]:
        if d == cache: d = os.path.join(cache, "llama")
        exe = _exe_in(d) if os.path.isfile(os.path.join(d, ".complete")) or d == ready else None
        if exe and _works(exe): return exe, ""
    arcs = sorted(glob.glob(os.path.join(ai, "llama-*-bin-%s.*" % plat)), reverse=True)
    if not arcs:
        exe = shutil.which("llama-completion")
        if exe and _works(exe): return exe, ""
        return None, "the offline AI runner (llama.cpp) isn't on this stick"
    for dest in [x for x in (cache, ready) if x]:   # unpack on this computer first; the stick may be mounted no-exec
        if dest == cache: dest = os.path.join(cache, "llama")       # inside our private folder
        tmp = dest + ".part-%d" % os.getpid()
        try:
            shutil.rmtree(tmp, ignore_errors=True)
            os.makedirs(tmp)
            _safe_extract(arcs[0], tmp)
            open(os.path.join(tmp, ".complete"), "w").close()
            shutil.rmtree(dest, ignore_errors=True)
            os.replace(tmp, dest)
        except (OSError, tarfile.TarError, zipfile.BadZipFile, Plain, EOFError):
            shutil.rmtree(tmp, ignore_errors=True)
            continue
        exe = _exe_in(dest)
        if exe and _works(exe): return exe, ""
    return None, "the offline AI runner couldn't start on this computer"


SYSTEM = """You read error logs from a computer and tell a non-technical person what most likely broke.
Reply with exactly three lines and nothing else:
What broke: <one short plain-English sentence, at most 25 words, no jargon, no file names>
Confidence: <low, medium or high>
Action: <exactly one action name from the list>
Actions:
%s
Use only the errors given. Errors marked x1 may be one-off. Lines about ACPI, Bluetooth or firmware bugs are usually harmless.
The action must fix what you wrote after "What broke".
Choose high confidence only when the errors name the fault directly. If nothing points to a real fault, choose none."""

ACTION_HINTS = {
    "auto": "use when system files, the file system, settings or a service are damaged (the automatic repair fixes those)",
    "scan": "use when the errors are unclear and need a closer look",
    "drivetools": "use when the disk or SD card shows read/write errors or timeouts (test its health)",
    "recover": "use only when the disk is clearly dying: many read errors, bad sectors (save the files first)",
    "memtest": "use when memory (RAM) errors, machine checks or random kernel crashes appear",
    "drivers": "use when a graphics, Wi-Fi or other device driver crashes, hangs or fails to load",
    "reinstall-app": "use when one program keeps crashing",
    "rescue-boot": "use when the computer cannot start its system",
    "hardware": "use for overheating, under-voltage, power or battery faults, or a part that stopped responding",
    "decrypt": "use when files were locked by ransomware",
    "none": "use when the errors are harmless or one-off",
}


def grammar():
    acts = " | ".join('"%s"' % a for a in sorted(ACTIONS, key=len, reverse=True))
    return ('root ::= "What broke: " line "\\nConfidence: " conf "\\nAction: " act "\\n"\n'
            'line ::= [^\\n.:;<>]{12,170} "."\n'
            'conf ::= "low" | "medium" | "high"\n'
            'act ::= ' + acts + "\n")


def prompt(rows, computer):
    sysmsg = SYSTEM % "\n".join("%s: %s" % (a, ACTION_HINTS[a]) for a in ACTIONS)
    user = "Computer: %s\nErrors (most important first, xN = how many times):\n%s" % (
        computer or OS, "\n".join(r[2] for r in rows) or "(no errors were logged)")
    turn = lambda role, t: "<|im_start|>%s\n%s<|im_end|>\n" % (role, t)
    shots = (turn("user", EXAMPLE_Q) + turn("assistant", EXAMPLE_A)) if os.environ.get("UNBRICK_EXPLAIN_EXAMPLE") == "1" else ""
    return turn("system", sysmsg) + shots + turn("user", user) + "<|im_start|>assistant\n"


EXAMPLE_Q = """Computer: Linux x86_64, Dell OptiPlex 7050, intel CPU, intel graphics, hdd disk
Errors (most important first, xN = how many times):
x9 kernel: blk_update_request: I/O error, dev sda, sector 123456 op 0x0:(READ)
x4 kernel: ata1.00: failed command: READ FPDMA QUEUED
x1 kernel: ACPI BIOS Error (bug): Could not resolve symbol"""
EXAMPLE_A = """What broke: The hard disk is failing to read some of its data and may be wearing out.
Confidence: high
Action: recover"""


def run_model(exe, model, text, seconds):
    """Raw model output, or (None, reason)."""
    threads = max(1, min(4, (os.cpu_count() or 1) // 2))
    work = tempfile.mkdtemp(prefix="unbrick-explain-")
    try:
        pf, gf = os.path.join(work, "prompt.txt"), os.path.join(work, "answer.gbnf")
        with open(pf, "w", encoding="utf-8") as f: f.write(text)
        with open(gf, "w", encoding="utf-8") as f: f.write(grammar())
        cmd = [exe, "-m", model, "-f", pf, "-no-cnv", "--no-display-prompt", "--grammar-file", gf, "-n", "96",
               "--temp", "0", "--seed", "7", "-c", "2048", "-t", str(threads), "-tb", str(threads),
               "--simple-io", "--no-warmup", "-lv", "0"]
        if OS != "Darwin": cmd += ["-ngl", "0"]
        kw = {}
        if OS == "Windows":
            kw["creationflags"] = 0x08000000 | 0x00004000 | 0x00000200   # no window, below-normal priority, own group
        else:
            kw["start_new_session"] = True
            kw["preexec_fn"] = lambda: os.nice(10)
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                 env=_env_for(exe), **kw)
        except OSError:
            return None, "the offline AI runner couldn't start on this computer"
        try:
            out, _ = p.communicate(timeout=seconds)
        except subprocess.TimeoutExpired:
            _kill(p)
            return None, "the offline AI took longer than %d seconds" % seconds
        if p.returncode != 0:
            return None, "the offline AI stopped before answering"
        return out.decode("utf-8", "replace").replace("[end of text]", "").strip(), ""
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _kill(p):
    try:
        if OS == "Windows":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=15, creationflags=0x08000000)
        else:
            os.killpg(p.pid, 9)
    except (OSError, subprocess.SubprocessError):
        try: p.kill()
        except OSError: pass
    try: p.wait(5)
    except subprocess.SubprocessError: pass


CATEGORY = [   # words in the sentence -> actions that fit them (a sentence about overheating can't end in "none")
    (re.compile(r"overheat|too hot|temperature|\bfan\b|power supply|under-?voltage|charger|battery", re.I), {"hardware", "memtest"}),
    (re.compile(r"\b(memory|ram)\b", re.I), {"memtest", "hardware", "scan", "auto", "reinstall-app"}),
    (re.compile(r"\b(disk|drive|ssd|hard disk|sd card|storage|file system)\b", re.I), {"drivetools", "recover", "auto", "rescue-boot", "scan"}),
    (re.compile(r"\b(driver|graphics|display|video card|gpu|wi-?fi)\b", re.I), {"drivers", "auto", "scan", "reinstall-app"}),
    (re.compile(r"ransom|locked files|encrypted", re.I), {"decrypt", "scan"}),
]


def validate(raw):
    """The model's answer as a dict, or (None, reason) if it doesn't meet the rules."""
    if not raw:
        return None, "empty answer"
    m = re.search(r"What broke:[ \t]*([^\n]+)\nConfidence:[ \t]*(low|medium|high)[ \t]*\nAction:[ \t]*([a-z-]+)[ \t]*(?:\n|$)", raw)
    if not m:
        return None, "the answer wasn't in the required shape"
    what, conf, action = m.group(1).strip(), m.group(2), m.group(3)
    if action not in ACTIONS:
        return None, "unknown action"
    if not 12 <= len(what) <= 200:
        return None, "sentence too short or too long"
    letters = sum(ch.isalpha() for ch in what)
    if letters < 0.6 * len(what.replace(" ", "")):
        return None, "sentence isn't plain words"
    if re.search(r"[<>{}\[\]|\\]|one short plain|exactly one|https?:|/[a-z]+/|confidence|action:|\w\.(dylib|dll|sys|so|exe|kext)\b", what, re.I):
        return None, "sentence copied the instructions or a path"
    if re.sub(r"\W", "", what.lower()) == re.sub(r"\W", "", EXAMPLE_A.split("\n")[0][len("What broke:"):].lower()):
        return None, "the answer copied the worked example"
    words = re.findall(r"[a-z']+", what.lower())
    grams = [" ".join(words[i:i + 3]) for i in range(len(words) - 2)]
    if grams and max(grams.count(g) for g in grams) >= 3:
        return None, "sentence repeats itself"
    if re.search(r"\b(?=\w*[a-z])(?=\w*\d)\w+\b|[\"`]|\b(kernel|hwmon|nvrm|xid|dmesg|journal|errno|inode)\b", what, re.I):
        return None, "sentence uses log jargon"
    if sum(ch.isupper() for ch in what) > 0.5 * letters:
        what = what[:1].upper() + what[1:].lower()
    if not what.endswith((".", "!", "?")): what += "."
    for rx, fits in CATEGORY:
        if rx.search(what) and action not in fits and action != "none":
            return None, "the action doesn't fit the sentence"
        if rx.search(what) and action == "none" and conf != "low":
            return None, "a fault was named but no action was given"
    return {"what": what, "confidence": conf, "action": action}, ""


def combine(ai, rules):
    """The final answer. A small model is checked against the rules: where a known fault matches (medium or
    high), a disagreeing model is overruled and its view kept as a note; where the rules are unsure, the model's
    reading is used, but never with high confidence on its own."""
    if not ai:
        return dict(rules, source="rules")
    same = ai["action"] == rules["action"] or frozenset((ai["action"], rules["action"])) in NEAR
    if rules["confidence"] in ("medium", "high") and not same:
        r = dict(rules, source="rules")
        r["note"] = ("The offline AI suggested '%s' (%s), but the error messages match a known fault, so the built-in "
                     "checks were followed." % (ai["action"], ai["what"].rstrip(".")))
        return r
    out = dict(ai, source="ai", lines=rules.get("lines", []))
    if same and rules["confidence"] != "low":
        # both found the same fault: the checked wording of the rules, the stronger of the two confidences
        out = dict(rules, source="both", confidence=max(ai["confidence"], rules["confidence"], key=CONF.index))
        out["note"] = "The offline AI and the built-in checks agree."
    elif same:
        if ai["confidence"] == "high": out["confidence"] = "medium"     # agreeing on "look closer" proves little
    else:
        if ai["confidence"] == "high": out["confidence"] = "medium"
        out["note"] = "The built-in checks would suggest '%s' (%s)." % (rules["action"], rules["confidence"])
    return out


# =========================================================================================== output
def reports_dir(stick):
    """The stick's Reports folder, or (stick read-only) a folder of this account's own on the computer. The
    fallback is in a shared place, so it is per account and refused if anyone else made it first."""
    uid = os.geteuid() if hasattr(os, "geteuid") else ""
    fallback = ("/var/tmp/unbrick-reports-%s" % uid) if OS != "Windows" else \
        os.path.join(tempfile.gettempdir(), "unbrick-reports")
    for d in (os.path.join(stick, "Reports"), fallback):
        try:
            if d == fallback:
                if not _private_dir(d): continue
            else:
                os.makedirs(d, exist_ok=True)
            fd, t = tempfile.mkstemp(prefix=".write-test-", dir=d)       # a new file: never follows a planted link
            os.close(fd); os.remove(t)
            return d
        except OSError:
            continue
    return None


def save(stick, result, report):
    d = reports_dir(stick)
    if not d: return None
    if report:
        stem = re.sub(r"\.txt$", "", os.path.basename(report))
    else:
        host = (socket.gethostname().split(".")[0] or "computer") if OS != "Windows" else os.environ.get("COMPUTERNAME", "computer")
        stem = "%s-%s" % (re.sub(r"[^A-Za-z0-9_.-]", "_", host), time.strftime("%Y-%m-%d_%H%M"))
    base = os.path.join(d, stem + "-ai-explain")
    try:
        _write_new(base + ".json", json.dumps(result, indent=1))
        _write_new(base + ".txt", as_text(result) + "\n")
        return base + ".txt"
    except OSError:
        return None


def as_text(r):
    src = {"ai": "the stick's offline AI (%s), checked against built-in rules" % r.get("model", ""),
           "both": "the stick's offline AI (%s) and built-in checks, which agree" % r.get("model", "")}.get(
        r["source"], "the stick's built-in checks")
    lines = ["What probably broke: " + r["what"],
             "How sure: " + r["confidence"],
             "What to do: " + ACTIONS[r["action"]],
             "Worked out by: " + src + (" (%s)" % r["ai_skipped"] if r.get("ai_skipped") and
                                        not re.search(r"isn't on this stick|switched off|nothing for the AI", r["ai_skipped"]) else "")]
    if r.get("note"): lines.append("Note: " + r["note"])
    if r.get("sources"): lines.append("Looked at: " + ", ".join(r["sources"]) + " (%d messages)" % r.get("messages", 0))
    if r.get("lines"):
        lines.append("The errors behind this:")
        lines += ["  " + l for l in r["lines"][:5]]
    return "\n".join(lines)


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(add_help=True, description="Explain this computer's last serious errors, offline.")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-ai", action="store_true")
    ap.add_argument("--big", action="store_true", help="allow the 3B model on small computers")
    ap.add_argument("--max-seconds", type=int, default=int(os.environ.get("UNBRICK_EXPLAIN_SECONDS", "150")))
    ap.add_argument("--report")
    ap.add_argument("--log", action="append", default=[])
    ap.add_argument("--dump", action="append", default=[])
    ap.add_argument("--no-save", action="store_true")
    ap.add_argument("--stick")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    stick = a.stick or find_stick()
    t0 = time.time()
    if not a.json: say("Reading this computer's recent errors...")
    if a.log or a.dump:
        evs, srcs = from_files(a.log, a.dump)
    else:
        evs, srcs = collect_linux() if OS == "Linux" else collect_mac() if OS == "Darwin" else \
            collect_windows() if OS == "Windows" else ([], [])
    if a.report:
        r_ev = from_report(a.report)
        if r_ev: evs += r_ev; srcs.append("the scan report")
    rows = compact(evs)
    rules = rules_explain(rows)
    if not rows and not (a.log or a.dump) and not could_look():
        rules = {"what": "This computer's logs couldn't be opened, so this can't say whether anything is wrong. Open Unbrick with admin rights and try again.",
                 "confidence": "low", "action": "scan", "lines": []}
    ai, model_name, skipped, rejected = None, "", "", ""
    if a.no_ai:
        skipped = "offline AI switched off"
    elif not rows:
        skipped = "nothing for the AI to read"
    else:
        model, why = find_model(stick, a.big)
        exe, why2 = find_runner(stick) if model else (None, "")
        if not model or not exe:
            skipped = why or why2
        else:
            model_name = os.path.basename(model).replace("-instruct-q4_k_m.gguf", "").replace(".gguf", "")
            if not a.json: say("Asking the stick's offline AI (%s); this can take a minute on a slow computer..." % model_name)
            hw = ""
            if learnhw:
                try: hw = learnhw.hw_text(learnhw.hardware())
                except Exception: hw = ""
            raw, why = run_model(exe, model, prompt(rows, "%s %s, %s" % (OS, platform.machine(), hw)),
                                 max(5, a.max_seconds))
            if raw is None:
                skipped = why
            else:
                ai, why = validate(raw)
                if not ai: skipped, rejected = "the AI's answer didn't pass the checks (%s)" % why, raw[:400]
    result = combine(ai, rules)
    result.update({"action_text": ACTIONS[result["action"]], "sources": srcs, "messages": len(evs),
                   "seconds": round(time.time() - t0, 1), "os": "%s %s" % (OS, platform.machine())})
    if ai: result["model"] = model_name
    if skipped: result["ai_skipped"] = skipped
    if rejected: result["ai_rejected_answer"] = rejected       # kept in the JSON for whoever improves the prompt
    if learnhw:
        try: result["signature"] = learnhw.signature("\n".join(r[3] for r in rows))
        except Exception: pass
    saved = None if a.no_save else save(stick, result, a.report)
    if saved: result["saved"] = saved
    if a.json:
        say(json.dumps(result, indent=1))
    else:
        say(""); say(as_text(result))
        if saved: say("Saved: " + saved)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        say("Stopped."); sys.exit(130)
    except Exception:
        say("The error explainer hit an unexpected problem and stopped. Nothing on this computer was changed. "
            "The scan report still has everything the scan found.")
        sys.exit(1)
