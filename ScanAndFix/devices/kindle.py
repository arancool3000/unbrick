#!/usr/bin/env python3
"""Unbrick e-reader module: rescue, check and repair a Kindle (and, with the general steps, Kobo and PocketBook).
Works on Mac, Linux / Raspberry Pi and Windows with only the Python standard library.

  python3 kindle.py                      find the e-reader and run every step below, in order
  python3 kindle.py detect               show any e-reader that is plugged in, in plain words
  python3 kindle.py rescue               1. copy books, clippings and collections to the stick (Recovered/)
  python3 kindle.py checkdrive           2. check the drive's file system (repair only after a verified rescue)
  python3 kindle.py clean                3. move known troublemakers (half-copied files, broken caches) to quarantine
  python3 kindle.py addons               4. add-ons from a jailbreak: kept, unless they changed since the known-good list
  python3 kindle.py firmware             5. which software it runs and how to update it from the official page
  python3 kindle.py putback              6. copy rescued books back if any went missing
  python3 kindle.py baseline             remember the add-ons as they are now as "known-good"
  python3 kindle.py bisect start|good|bad|status|stop   find which changed add-on breaks it, half at a time
  python3 kindle.py undo [session|all]   put back what a session moved to quarantine (newest if not given)
  python3 kindle.py unreadable           the e-reader is plugged in but its drive won't open: look at why

Options: --root <folder>  the e-reader's storage (if it isn't found by itself)
         --device <dev>   its partition or disk (/dev/sdb1, disk4s1, E:) for the drive check
         --yes-repair     allow the file system repair without being asked (still only after a verified rescue)
MODE=scan changes nothing; MODE=auto says yes only to steps that can be undone. A repair always needs a person
(or --yes-repair). Nothing is ever deleted from the e-reader: anything removed is moved to quarantine first, with
a log, and 'undo' puts it back.
"""
import datetime, errno, hashlib, json, os, platform, re, secrets, shutil, sqlite3, struct, subprocess, sys, time

OS = "mac" if sys.platform == "darwin" else "windows" if os.name == "nt" else "linux"
MODE = (os.environ.get("MODE") or "ask").strip().lower()
MB = 1024 * 1024
HERE = os.path.dirname(os.path.abspath(__file__))


def _find_stick():
    if os.environ.get("UNBRICK_STICK"): return os.environ["UNBRICK_STICK"]
    p = HERE
    for _ in range(6):
        if os.path.isdir(os.path.join(p, "ScanAndFix")): return p
        p = os.path.dirname(p)
    return os.path.dirname(os.path.dirname(HERE))
STICK = _find_stick()
SCANFIX = os.path.join(STICK, "ScanAndFix")
ME = f'{"python" if OS == "windows" else "python3"} "{os.path.abspath(__file__)}"'     # typed as it is, this works from any folder


class Stop(Exception):
    """A plain-English reason to stop. Printed as-is, never as a traceback."""


class DestError(Exception):
    """Writing the copy failed (the stick or this computer is full or read-only), not reading the e-reader."""
    def __init__(self, err=None): super().__init__(err); self.errno = err

UNPLUGGED = ("The e-reader was unplugged (or its drive closed) part way through, so Unbrick stopped there and changed "
             "nothing more. Plug it back in and run this again; anything already moved to quarantine can be put back "
             "with 'undo'.")


# ---------------------------------------------------------------- output the app understands

REPORT = []      # what goes into the saved report. Book and file names are shown on screen but not saved.

def say(msg="", private=False):
    try: print(msg, flush=True)
    except UnicodeEncodeError: print(msg.encode("ascii", "replace").decode(), flush=True)
    if not private: REPORT.append(msg)

def ts(): return time.strftime("%H:%M:%S")
def step(n, m, title): say(""); say(f"[{n}/{m}] {title}")
def fixed(msg, private=False): say(f"{ts()} FIXED {msg}", private)
def warn(msg, private=False): say(f"{ts()} WARNING {msg}", private)
def found(msg): say(f"FOUND: {msg}")

def hsize(n):
    if n is None: return "unknown size"
    n = float(n)
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return f"{int(n)} bytes" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1000.0

def clean(s):
    """Text from a drive or a tool, made safe to print on one line."""
    if s is None: return ""
    if isinstance(s, bytes): s = s.decode("utf-8", "replace")
    return "".join(c if c.isprintable() else "?" for c in str(s)).strip()

def short(rel, n=70):
    rel = clean(rel).replace("\\", "/")
    return rel if len(rel) <= n else "..." + rel[-(n - 3):]

FLAGS = set()

def ask(question, auto_ok=False, flag=None):
    """Yes/no from a person. MODE=scan: always no. MODE=auto: yes only if this step can be undone."""
    if flag and flag in FLAGS: say(f"  {question} -> yes ({flag})"); return True
    if MODE == "scan": say(f"  {question} -> skipped (scan only)"); return False
    if MODE == "auto":
        if auto_ok: say(f"  {question} -> yes (automatic, can be undone)"); return True
        say(f"  {question} -> skipped (a person has to say yes to this one)"); return False
    try:
        if sys.stdin and sys.stdin.isatty():
            a = input(f"  {question} [y/N] ")
        elif OS != "windows" and os.path.exists("/dev/tty"):
            with open("/dev/tty", "r+") as t:
                t.write(f"  {question} [y/N] "); t.flush(); a = t.readline()
        else:
            raise OSError
    except (OSError, EOFError):
        say(f"  {question} -> skipped (no one here to answer)"); return False
    return a.strip().lower() in ("y", "yes")


# ---------------------------------------------------------------- helpers that never raise

def run(cmd, timeout=600, binary=False):
    """Run a command; returns (exit code, stdout, stderr). Missing programs give 127, timeouts 124."""
    kw = {} if binary else {"universal_newlines": True, "errors": "replace"}
    if OS == "windows": kw["creationflags"] = 0x08000000
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                           timeout=timeout, **kw)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, b"" if binary else "", b"" if binary else ""
    except (OSError, ValueError):
        return 127, b"" if binary else "", b"" if binary else ""

def ps_json(script, timeout=120):
    rc, out, _ = run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
                     timeout)
    try: j = json.loads((out or "").strip() or "null")
    except ValueError: return []
    if j is None: return []
    return j if isinstance(j, list) else [j]

def plist(cmd):
    import plistlib
    rc, out, _ = run(cmd, binary=True, timeout=60)
    if rc != 0 or not out: return {}
    try: return plistlib.loads(out)
    except Exception: return {}

def readf(path, limit=65536):
    try:
        with open(path, "rb") as f: return f.read(limit).decode("utf-8", "replace")
    except OSError:
        return ""

def is_admin():
    if OS == "windows":
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return os.geteuid() == 0

def which(*names):
    for n in names:
        p = shutil.which(n) or next((os.path.join(d, n) for d in ("/usr/sbin", "/sbin", "/usr/local/sbin")
                                     if os.path.isfile(os.path.join(d, n))), None)
        if p: return p
    return None

def sha256_file(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for b in iter(lambda: f.read(MB), b""): h.update(b)
        return h.hexdigest()
    except OSError:
        return None

def jload(path, default=None):
    try:
        with open(path, encoding="utf-8") as f: return json.load(f)
    except (OSError, ValueError):
        return default

def jsave(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".new"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=True); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path)

def writable_dir(*cands):
    """The first folder we can really write into (the stick first, then the computer)."""
    for d in cands:
        try:
            os.makedirs(d, exist_ok=True)
            t = os.path.join(d, ".unbrick-write-test")
            with open(t, "w") as f: f.write("ok")
            os.remove(t)
            return d
        except OSError:
            continue
    raise Stop("There's nowhere to save a copy: the stick and this computer's home folder are both read-only or full.")

def home_fallback(name):
    return os.path.join(os.path.expanduser("~"), "Unbrick", name)

def free_space(path):
    try: return shutil.disk_usage(path).free
    except OSError: return None

def inside(root, rel):
    """root/rel, but only if it really stays inside root (logs and manifests are never trusted blindly)."""
    r = os.path.realpath(root)
    p = os.path.realpath(os.path.join(root, rel))
    return p if p == r or p.startswith(r.rstrip(os.sep) + os.sep) else None

def dev_of(path):
    try: return os.stat(path).st_dev
    except OSError: return None

def is_readonly(path):
    """True when nothing can be written in this folder (a locked or read-only drive)."""
    try:
        if hasattr(os, "statvfs") and os.statvfs(path).f_flag & getattr(os, "ST_RDONLY", 1): return True
    except OSError:
        pass
    return OS != "windows" and os.path.isdir(path) and not os.access(path, os.W_OK)

def copy_checked(src, dst, sha):
    """Copy src to dst through a temporary name next to it, so a full or vanishing drive never leaves a half-written
    file under the real name. Only our own temporary file is ever removed."""
    tmp = os.path.join(os.path.dirname(dst), f".unbrick-restore-{secrets.token_hex(4)}.tmp")
    try:
        shutil.copy2(src, tmp)
        if sha256_file(tmp) != sha: raise OSError(errno.EIO, "copy differs")
        os.replace(tmp, dst)
    except OSError:
        try:
            if os.path.lexists(tmp): os.remove(tmp)
        except OSError:
            pass
        raise

# Characters an e-reader's FAT/exFAT drive can't hold. Seeing one means this computer mangled the name (Linux opens
# FAT drives with iso8859-1 names unless told 'utf8', and shows other letters as '?'). Such a file can be read and
# removed, but never created again under that name, so it must never be moved off.
FAT_BAD = re.compile(r'[?*<>|":\\\x00-\x1f]')

def lossy_name(rel):
    return any(FAT_BAD.search(part) for part in re.split(r"[\\/]", rel) if part)

def safe_name(rel):
    """A name any drive can store, for a rescued file whose own name the stick can't hold."""
    base = os.path.basename(rel)
    stem, ext = os.path.splitext(base)
    tag = hashlib.sha256(os.fsencode(rel)).hexdigest()[:10]
    stem = re.sub(r"[^A-Za-z0-9 ._()-]", "_", stem)[:60].strip(" .") or "file"
    ext = re.sub(r"[^A-Za-z0-9.]", "_", ext)[:10]
    return os.path.join("_renamed", f"{stem}-{tag}{ext}")

def u16(b, o): return struct.unpack_from("<H", b, o)[0]
def u32(b, o): return struct.unpack_from("<I", b, o)[0]
def u64(b, o): return struct.unpack_from("<Q", b, o)[0]


# ---------------------------------------------------------------- what an e-reader looks like

# USB vendor IDs. Only used as hints; the storage layout decides what kind of reader it is.
VENDORS = {"1949": ("kindle", "Amazon Kindle"), "2237": ("kobo", "Kobo e-reader"),
           "fffe": ("pocketbook", "PocketBook e-reader")}   # many PocketBook models report fffe
KIND_NAME = {"kindle": "Kindle", "kobo": "Kobo e-reader", "pocketbook": "PocketBook e-reader", "ereader": "e-reader"}
BOOK_EXT = {".azw", ".azw1", ".azw3", ".azw4", ".kfx", ".mobi", ".prc", ".pdb", ".pdf", ".txt", ".epub", ".kepub",
            ".fb2", ".djvu", ".cbz", ".cbr", ".rtf", ".doc", ".docx", ".html", ".htm", ".aax", ".aa", ".tpz", ".azw2"}
SIDE_EXT = {".mbp", ".mbs", ".mbp1", ".azw3f", ".azw3r", ".yjr", ".yjf", ".apnx", ".phl", ".tal", ".ea", ".pds", ".pdt"}
SYSTEM_JUNK = {".spotlight-v100", ".fseventsd", ".trashes", "system volume information", "$recycle.bin",
               ".temporaryitems", ".ds_store", ".metadata_never_index", ".metadata_never_index_unless_rootfs"}


class Reader:
    def __init__(self, kind, root=None, dev=None, whole=None, fs="", label="", via="usb storage", usb=""):
        self.kind, self.root, self.dev, self.whole, self.fs, self.label, self.via, self.usb = \
            kind, root, dev, whole, fs, label, via, usb
        self.mount_opts = ""
        self.anchor = dev_of(root) if root else None      # which drive the folder was on when we found it

    @property
    def name(self): return KIND_NAME.get(self.kind, "e-reader")

    def describe(self):
        bits = [self.name]
        if self.label: bits.append(f"drive '{clean(self.label)}'")
        if self.root: bits.append(f"open at {self.root}")
        return ", ".join(bits) + (f" ({self.dev}" + (f", {self.fs})" if self.fs else ")") if self.dev else "")


def present(reader):
    """Is the e-reader's storage still there? An unplugged drive's folder disappears, or (on Linux) stays behind as an
    empty folder on the computer's own disk; either way nothing must be written there."""
    if not reader.root or not os.path.isdir(reader.root): return False
    return reader.anchor is None or dev_of(reader.root) == reader.anchor

def still_there(reader):
    if not present(reader): raise Stop(UNPLUGGED)


def kind_of_root(root, label=""):
    """kindle / kobo / pocketbook / None, from the folders on the storage (and its name)."""
    lab = (label or os.path.basename(os.path.normpath(root)) or "").strip().lower()
    ex = lambda *p: os.path.exists(os.path.join(root, *p))
    if ex(".kobo") or lab.startswith("kobo"): return "kobo"
    if lab == "kindle" or (ex("documents") and (ex("system") or ex("audible") or ex("documents", "My Clippings.txt"))
                           and not ex("system", "config")):
        return "kindle"
    if "pocketbook" in lab or re.match(r"^pb\d", lab) or (ex("system", "config") and ex("system", "profiles")):
        return "pocketbook"
    return None


def usb_ereaders():
    """[(vendor_hex, kind, product)] for e-readers seen on USB. Serial numbers are never read out or shown."""
    out = []
    if OS == "linux":
        base = "/sys/bus/usb/devices"
        try: names = os.listdir(base)
        except OSError: names = []
        for n in names:
            v = readf(os.path.join(base, n, "idVendor")).strip().lower()
            if v in VENDORS:
                out.append((v, VENDORS[v][0], clean(readf(os.path.join(base, n, "product")).strip())))
        if not out and which("lsusb"):
            rc, txt, _ = run(["lsusb"], timeout=20)
            for line in (txt or "").splitlines():
                m = re.search(r"ID ([0-9a-f]{4}):([0-9a-f]{4})\s*(.*)", line, re.I)
                if m and m.group(1).lower() in VENDORS:
                    out.append((m.group(1).lower(), VENDORS[m.group(1).lower()][0], clean(m.group(3))))
    elif OS == "mac":
        for dt in ("SPUSBHostDataType", "SPUSBDataType"):
            rc, txt, _ = run(["system_profiler", "-json", dt], timeout=60)
            try: data = json.loads(txt or "{}")
            except ValueError: data = {}
            def walk(items):
                for it in items or []:
                    if not isinstance(it, dict): continue
                    vid = str(it.get("vendor_id") or it.get("USBDeviceKeyVendorID") or "")
                    m = re.search(r"0x([0-9a-f]{4})", vid, re.I)
                    if m and m.group(1).lower() in VENDORS:
                        out.append((m.group(1).lower(), VENDORS[m.group(1).lower()][0], clean(it.get("_name", ""))))
                    walk(it.get("_items"))
            for v in data.values(): walk(v if isinstance(v, list) else [])
            if out: break
        if not out:
            rc, txt, _ = run(["ioreg", "-p", "IOUSB", "-l", "-w0"], timeout=30)
            name = ""
            for line in (txt or "").splitlines():
                m = re.search(r'"USB Product Name" = "(.*)"', line)
                if m: name = m.group(1)
                m = re.search(r'"idVendor" = (\d+)', line)
                if m:
                    v = "%04x" % int(m.group(1))
                    if v in VENDORS: out.append((v, VENDORS[v][0], clean(name)))
    else:
        rows = ps_json("Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -match 'VID_(1949|2237|FFFE)' } | "
                       "ForEach-Object { [pscustomobject]@{v=($_.InstanceId -replace '.*VID_([0-9A-F]{4}).*','$1'); "
                       "n=$_.FriendlyName} } | ConvertTo-Json -Compress")
        for r in rows:
            v = str(r.get("v", "")).lower()
            if v in VENDORS: out.append((v, VENDORS[v][0], clean(r.get("n", ""))))
    seen, uniq = set(), []
    for o in out:
        if o[:2] not in seen: seen.add(o[:2]); uniq.append(o)
    return uniq


def _unescape(s): return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), s)

def lx_mounts():
    rows = []
    for line in readf("/proc/self/mounts", 4 * MB).splitlines():
        p = line.split()
        if len(p) >= 4: rows.append((_unescape(p[0]), _unescape(p[1]), p[2], p[3]))
    return rows

def lx_label(dev):
    d = "/dev/disk/by-label"
    try:
        for n in os.listdir(d):
            if os.path.realpath(os.path.join(d, n)) == os.path.realpath(dev): return _unescape(n.replace("\\x", "\\"))
    except OSError:
        pass
    return ""

def lx_whole(dev):
    """/dev/sdb1 -> sdb, /dev/loop0p1 -> loop0, /dev/sdb (no partitions) -> sdb."""
    k = os.path.basename(os.path.realpath(dev))
    sysp = os.path.realpath(f"/sys/class/block/{k}")
    if os.path.exists(os.path.join(sysp, "partition")): return os.path.basename(os.path.dirname(sysp))
    return k

def mac_info(target):
    return plist(["diskutil", "info", "-plist", target])

def find_readers():
    """Every mounted e-reader storage, plus e-readers seen on USB that have no storage open."""
    found_, usb = [], usb_ereaders()
    if OS == "linux":
        for dev, mp, fs, opts in lx_mounts():
            if fs not in ("vfat", "msdos", "exfat", "fuseblk", "ntfs", "ntfs3"): continue
            lab = lx_label(dev) if dev.startswith("/dev/") else ""
            k = kind_of_root(mp, lab or os.path.basename(mp))
            if k:
                r = Reader(k, mp, dev, lx_whole(dev) if dev.startswith("/dev/") else None, fs, lab or os.path.basename(mp))
                r.mount_opts = opts; found_.append(r)
        for gv in [os.path.join("/run/user", u, "gvfs") for u in (os.listdir("/run/user") if os.path.isdir("/run/user") else [])]:
            try: ents = os.listdir(gv)
            except OSError: continue
            for e in ents:
                if not e.startswith("mtp:"): continue
                try: subs = [os.path.join(gv, e, s) for s in os.listdir(os.path.join(gv, e))]
                except OSError: continue
                for s in subs:
                    k = kind_of_root(s) or ("kindle" if re.search("kindle|amazon", e, re.I) else None)
                    if k: found_.append(Reader(k, s, None, None, "", "", via="MTP (media transfer)"))
    elif OS == "mac":
        try: vols = [os.path.join("/Volumes", v) for v in os.listdir("/Volumes")]
        except OSError: vols = []
        for mp in vols:
            if not os.path.isdir(mp) or os.path.realpath(mp) == "/": continue
            k = kind_of_root(mp, os.path.basename(mp))
            if not k: continue
            info = mac_info(mp)
            found_.append(Reader(k, mp, info.get("DeviceIdentifier"), info.get("ParentWholeDisk"),
                                 info.get("FilesystemType", ""), info.get("VolumeName") or os.path.basename(mp)))
    else:
        rows = ps_json("Get-Volume | Where-Object DriveLetter | Select-Object DriveLetter,FileSystemLabel,FileSystem | "
                       "ConvertTo-Json -Compress")
        for r in rows:
            L = str(r.get("DriveLetter") or "")[:1]
            if not L: continue
            root = L + ":\\"
            k = kind_of_root(root, str(r.get("FileSystemLabel") or ""))
            if k: found_.append(Reader(k, root, L + ":", None, str(r.get("FileSystem") or ""), str(r.get("FileSystemLabel") or "")))
    return found_, usb


def pick_reader(args_root=None, args_dev=None, quiet=False):
    """The one e-reader to work on. --root wins; otherwise the only one found; otherwise stop with advice."""
    if args_root:
        root = os.path.abspath(args_root)
        if not os.path.isdir(root): raise Stop(f"{clean(args_root)} isn't a folder that can be opened.")
        k = kind_of_root(root) or "ereader"
        r = Reader(k, root, args_dev, None, "", os.path.basename(os.path.normpath(root)), via="folder you chose")
        if args_dev:
            r.dev = args_dev
            r.whole = lx_whole(args_dev) if OS == "linux" and args_dev.startswith("/dev/") else None
            if OS == "linux":
                for dev, mp, fs, opts in lx_mounts():
                    if os.path.realpath(dev) == os.path.realpath(args_dev): r.fs, r.mount_opts = fs, opts
            elif OS == "mac":
                info = mac_info(args_dev); r.fs = info.get("FilesystemType", ""); r.whole = info.get("ParentWholeDisk")
        else:
            if OS == "linux":
                best = None
                for dev, mp, fs, opts in lx_mounts():
                    if root == mp or root.startswith(mp.rstrip("/") + "/"):
                        if best is None or len(mp) > len(best[1]): best = (dev, mp, fs, opts)
                if best and best[0].startswith("/dev/") and best[1] == root:
                    r.dev, r.fs, r.mount_opts, r.whole = best[0], best[2], best[3], lx_whole(best[0])
            elif OS == "mac" and root.startswith("/Volumes/"):
                info = mac_info(root)
                r.dev, r.whole, r.fs = info.get("DeviceIdentifier"), info.get("ParentWholeDisk"), info.get("FilesystemType", "")
        return r, []
    readers, usb = find_readers()
    if len(readers) == 1: return readers[0], usb
    if len(readers) > 1:
        if not quiet:
            say("  More than one e-reader is open:")
            for r in readers: say(f"    {r.describe()}")
        raise Stop("Unplug all but one, or say which with --root <folder>.")
    return None, usb


# ---------------------------------------------------------------- quarantine: moved, logged, undoable

QROOT = None
SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")

def quarantine_base():
    global QROOT
    if QROOT is None:
        QROOT = writable_dir(os.path.join(STICK, "Quarantine", "e-readers"), home_fallback("Quarantine"))
    return QROOT

def quarantine_bases():
    """Everywhere a quarantine can be (the stick first, then this computer), writable or not: undo only reads."""
    return [os.path.join(STICK, "Quarantine", "e-readers"), home_fallback("Quarantine")]

def sessions():
    """[(made, base, session, log)] oldest first, from every quarantine place."""
    out = []
    for b in quarantine_bases():
        try: names = os.listdir(b)
        except OSError: continue
        for n in names:
            if not SESSION_RE.match(n): continue
            log = jload(os.path.join(b, n, "restore-log.json"), None)
            if isinstance(log, dict) and isinstance(log.get("items"), list):
                out.append((str(log.get("made", "")), b, n, log))
    out.sort(key=lambda x: (x[0], x[2]))
    return out

def outstanding(log):
    return [it for it in log.get("items", []) if not it.get("restored_at")]

class Quarantine:
    """Moves items off the e-reader into a folder on the stick (or this computer), checks every byte arrived,
    writes the restore log, and only then takes the original off. 'undo' reads the log to put it back."""
    def __init__(self, reader, session=None, base=None):
        self.reader = reader
        base = base or quarantine_base()
        self.base = base
        if session:
            self.session = session
        else:
            self.session = f"{reader.kind}-{time.strftime('%Y%m%d-%H%M%S')}"
            n = 2
            while os.path.exists(os.path.join(base, self.session)):
                self.session = f"{reader.kind}-{time.strftime('%Y%m%d-%H%M%S')}-{n}"; n += 1
        self.dir = os.path.join(base, self.session)
        self.logp = os.path.join(self.dir, "restore-log.json")
        self.log = jload(self.logp, None) or {"session": self.session, "kind": reader.kind, "label": reader.label,
                                              "made": datetime.datetime.now().isoformat(timespec="seconds"), "items": []}
        self.gone = False
        self.readonly = False
        self.mangled = False

    def _save(self):
        jsave(self.logp, self.log)
        me = os.path.relpath(os.path.abspath(__file__), STICK)
        try:
            with open(os.path.join(self.dir, "HOW-TO-UNDO.txt"), "w", encoding="utf-8") as f:
                f.write("Everything in files/ was moved here from an e-reader by Unbrick. Nothing was deleted.\n"
                        "Plug the e-reader in, then put it all back with:\n\n"
                        f"  python3 \"{me}\" undo {self.session}\n\n"
                        "(add --root <the e-reader's folder> if it isn't found by itself)\n")
            with open(os.path.join(self.base, "latest.txt"), "w") as f: f.write(self.session + "\n")
        except OSError:
            pass

    def _try_save(self):
        try: self._save(); return True
        except OSError: return False

    def _root_ok(self, root):
        if not os.path.isdir(root): return False
        if os.path.abspath(root) == os.path.abspath(self.reader.root or ""): return present(self.reader)
        return True

    def move(self, rel, reason):
        """Move one file or folder (relative to the e-reader's root). True only when it's safely in quarantine,
        recorded in the restore log, and off the e-reader."""
        src = os.path.join(self.reader.root, rel)
        if not os.path.lexists(src) or not present(self.reader): return False
        if is_readonly(os.path.dirname(src)):
            self.readonly = True
            warn(f"the e-reader is read-only, so {short(rel)} was left where it is", private=True)
            return False
        store, n = "files", 2          # never overwrite an earlier quarantined copy with the same name
        while os.path.lexists(os.path.join(self.dir, store, rel)): store = f"files-{n}"; n += 1
        files, dirs, total = [], [], 0
        is_dir = os.path.isdir(src) and not os.path.islink(src)
        mangled = lossy_name(rel)
        if is_dir:
            for d, ds, fs in os.walk(src):
                for x in ds: dirs.append(os.path.relpath(os.path.join(d, x), self.reader.root))
                for f in fs:
                    p = os.path.join(d, f)
                    files.append(os.path.relpath(p, self.reader.root))
                    try: total += os.path.getsize(p)
                    except OSError: pass
        else:
            files = [rel]
            try: total = os.path.getsize(src)
            except OSError: total = 0
        if mangled or any(lossy_name(x) for x in files + dirs):
            self.mangled = True
            warn(f"{short(rel)} has a name this computer shows wrongly, so it couldn't be put back under the same "
                 "name: left where it is", private=True)
            return False
        free = free_space(os.path.dirname(self.dir) if os.path.exists(os.path.dirname(self.dir)) else self.base)
        if free is not None and free < total + 10 * MB:
            warn(f"not enough room in quarantine for {hsize(total)}; left it where it is")
            return False
        record = {"rel": rel, "type": "dir" if is_dir else "file", "reason": reason, "store": store, "dirs": dirs,
                  "moved_at": datetime.datetime.now().isoformat(timespec="seconds"), "files": {}, "restored_at": None}
        try:
            for x in [rel] + dirs if is_dir else []:
                os.makedirs(os.path.join(self.dir, store, x), exist_ok=True)
            for f in files:
                s, t = os.path.join(self.reader.root, f), os.path.join(self.dir, store, f)
                os.makedirs(os.path.dirname(t), exist_ok=True)
                shutil.copy2(s, t)
                hs, ht = sha256_file(s), sha256_file(t)
                if hs is None or hs != ht:
                    raise OSError("copy differs")
                record["files"][f] = [os.path.getsize(t), ht]
        except OSError:
            warn(f"couldn't make a checked copy of {short(rel)}, so it was left where it is", private=True)
            return False
        # the restore log knows about it before anything leaves the e-reader, so an interrupted move can be undone
        record["state"] = "moving"
        self.log["items"].append(record)
        if not self._try_save():
            self.log["items"].remove(record)
            warn(f"couldn't write the restore log, so {short(rel)} was left where it is (is the stick full or read-only?)", private=True)
            return False
        try:
            if is_dir:
                for d, ds, fs in os.walk(src, topdown=False):
                    for f in fs: os.remove(os.path.join(d, f))
                    for x in ds: os.rmdir(os.path.join(d, x))
                os.rmdir(src)
            else:
                os.remove(src)
        except OSError:
            # couldn't take all of it off: put back whatever did come off, so the e-reader is as it was
            self.restore([rel])
            record["note"] = "couldn't be taken off the e-reader; left in place"
            self._try_save()
            warn(f"{short(rel)} couldn't be taken off the e-reader (read-only or in use), so it was left in place", private=True)
            return False
        record["state"] = "moved"
        self._try_save()
        return True

    def restore(self, rels=None, root=None):
        """Put items back, each file checked byte for byte. Never overwrites a different file already there; that
        one is kept and the quarantined copy goes next to it with '(from quarantine)' in its name. Never creates
        the e-reader's own folder: if it's gone (unplugged), it stops and the rest stays safely in quarantine."""
        root = root or self.reader.root
        done = bad = 0
        for it in reversed(self.log["items"]):
            if it.get("restored_at") or (rels is not None and it["rel"] not in rels): continue
            if not self._root_ok(root):
                self.gone = True; bad += 1; continue
            ok = True
            store = os.path.join(self.dir, it.get("store", "files"))
            for f, (size, sha) in it["files"].items():
                q, t = inside(store, f), inside(root, f)
                try:
                    if not q or not t: raise OSError("outside")
                    if os.path.lexists(t):
                        if os.path.isfile(t) and sha256_file(t) == sha: continue
                        b, e = os.path.splitext(t); t = f"{b} (from quarantine){e}"
                        if os.path.isfile(t) and sha256_file(t) == sha: continue
                    if not self._root_ok(root): self.gone = True; raise OSError("gone")
                    os.makedirs(os.path.dirname(t), exist_ok=True)
                    copy_checked(q, t, sha)
                except OSError:
                    ok = False
            for d in ([it["rel"]] if it["type"] == "dir" else []) + list(it.get("dirs", [])):
                t = inside(root, d)
                try:
                    if not t or not self._root_ok(root): raise OSError("gone")
                    os.makedirs(t, exist_ok=True)
                except OSError:
                    ok = False
            if ok:
                it["restored_at"] = datetime.datetime.now().isoformat(timespec="seconds"); done += 1
            else:
                bad += 1
                if not self.gone:
                    warn(f"couldn't put {short(it['rel'])} back completely (is the e-reader full or read-only?)", private=True)
        if self.gone:
            warn("the e-reader disappeared (unplugged?) while things were going back. The rest is safe in quarantine: "
                 "plug it back in and run undo again")
        if not self._try_save() and done:
            warn("the restore log on the stick couldn't be updated (read-only or full); running undo again is safe")
        return done, bad

    def moved(self):
        return outstanding(self.log)


# ---------------------------------------------------------------- step 1: rescue

KINDLE_RESCUE = ["documents", "audible", "fonts", os.path.join("system", "collections.json"),
                 os.path.join("system", "vocabulary")]
# add-on folders (see step 4) aren't books, so they stay put
SKIP_TOP = {"extensions", "mrpackages", "koreader", "libkh", "linkss", "linkfonts", "usbnet", "python", "python3",
            "launchpad", ".active_content_sandbox", ".adds"}

def rescue_list(reader):
    root, out, errs = reader.root, [], []
    def walk(top):
        for d, dirs, files in os.walk(top, onerror=lambda e: errs.append(os.path.relpath(getattr(e, "filename", top) or top, root))):
            dirs[:] = [x for x in dirs if x.lower() not in SYSTEM_JUNK and not x.lower().startswith(".trash")
                       and not (os.path.relpath(os.path.join(d, x), root).replace("\\", "/") in (".kobo/images", ".kobo-images"))
                       and not (d == root and x in SKIP_TOP)]
            for f in files:
                if f.lower() in SYSTEM_JUNK or f.startswith("._") or os.path.islink(os.path.join(d, f)): continue
                rel = os.path.relpath(os.path.join(d, f), root)
                if d == root and re.match(r"(?i)^update.*\.bin$", f): continue   # firmware files: re-downloadable
                out.append(rel)
    if reader.kind == "kindle":
        for p in KINDLE_RESCUE:
            full = os.path.join(root, p)
            if os.path.isdir(full): walk(full)
            elif os.path.isfile(full): out.append(p)
        try:
            for f in os.listdir(root):   # books or clippings someone left at the top level
                if os.path.isfile(os.path.join(root, f)) and (os.path.splitext(f)[1].lower() in BOOK_EXT or f == "My Clippings.txt"):
                    out.append(f)
        except OSError as e:
            errs.append(".")
    else:
        walk(root)
    return sorted(set(out)), errs

def copy_tolerant(src, dst):
    """Copy a file, reading around bad spots. Returns (sha256 of what was written, size, unreadable bytes).
    Reading the e-reader fails with OSError; writing the copy fails with DestError."""
    h, bad, size = hashlib.sha256(), 0, 0
    with open(src, "rb") as fi:
        try: fo = open(dst, "wb")
        except OSError as e: raise DestError(e.errno)
        try:
            off = 0
            while True:
                try:
                    fi.seek(off); b = fi.read(MB)
                except OSError:
                    b = bytearray()
                    for sub in range(0, MB, 65536):     # one bad spot: save everything around it
                        try:
                            fi.seek(off + sub); piece = fi.read(65536)
                        except OSError:
                            piece = b"\0" * 65536; bad += 65536
                        b += piece
                        if len(piece) < 65536: break
                    b = bytes(b)
                    try:
                        end = os.path.getsize(src)
                        if off + len(b) > end: bad -= max(0, off + len(b) - end); b = b[:max(0, end - off)]
                    except OSError:
                        pass
                if not b: break
                try: fo.write(b)
                except OSError as e: raise DestError(e.errno)
                h.update(b); off += len(b); size += len(b)
                if len(b) < MB and bad == 0: break
            try: fo.flush(); os.fsync(fo.fileno())
            except OSError as e: raise DestError(e.errno)
        finally:
            try: fo.close()
            except OSError: pass
    try: shutil.copystat(src, dst)
    except OSError: pass
    return h.hexdigest(), size, max(0, bad)

def rescue(reader, ctx):
    files, errs = rescue_list(reader)
    total = 0
    for rel in files:
        try: total += os.path.getsize(os.path.join(reader.root, rel))
        except OSError: pass
    date = time.strftime("%Y-%m-%d")
    base = os.path.join(STICK, "Recovered")
    if free_space(STICK) is not None and free_space(STICK) < total + 50 * MB:
        warn(f"the stick has {hsize(free_space(STICK))} free but the books need {hsize(total)}; saving to this computer instead")
        base = home_fallback("Recovered")
    base = writable_dir(base, home_fallback("Recovered"))
    dest = os.path.join(base, f"{reader.kind}-{date}")
    if os.path.exists(dest): dest = os.path.join(base, f"{reader.kind}-{date}_{time.strftime('%H%M%S')}")
    os.makedirs(dest, exist_ok=True)
    if not files and not errs:
        say("  There are no books or notes on the e-reader to copy.")
    else:
        say(f"  Copying {len(files)} file{'s' if len(files) != 1 else ''} ({hsize(total)}) to {dest}")
    man = {"made": datetime.datetime.now().isoformat(timespec="seconds"), "kind": reader.kind, "label": reader.label,
           "files": {}, "unreadable": [], "partial": [], "not_saved": []}
    where = "the stick" if dest.startswith(STICK) else "this computer"
    full = False
    t0 = time.time()
    for i, rel in enumerate(files, 1):
        s, d = os.path.join(reader.root, rel), os.path.join(dest, rel)
        try:
            try:
                try: os.makedirs(os.path.dirname(d), exist_ok=True)
                except OSError as e: raise DestError(e.errno)
                sha, size, bad = copy_tolerant(s, d); saved_as = None
            except DestError as e:
                if e.errno not in (errno.EINVAL, errno.ENAMETOOLONG, getattr(errno, "EILSEQ", -1), errno.ENOENT): raise
                saved_as = safe_name(rel)                 # the stick can't hold this name: keep it under a safe one
                d = os.path.join(dest, saved_as)
                try: os.makedirs(os.path.dirname(d), exist_ok=True)
                except OSError as e2: raise DestError(e2.errno)
                sha, size, bad = copy_tolerant(s, d)
            man["files"][rel] = {"size": size, "sha256": sha, "bad_bytes": bad}
            if saved_as: man["files"][rel]["saved_as"] = saved_as; man.setdefault("renamed", []).append(rel)
            if bad: man["partial"].append(rel)
        except DestError as e:
            man["not_saved"].append(rel)
            full = full or e.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", -1))
            try:
                if os.path.isfile(d): os.remove(d)      # our own half-written copy on the stick, not the e-reader's
            except OSError:
                pass
        except OSError:
            man["unreadable"].append(rel)
        if time.time() - t0 > 15 and i % 50 == 0:
            say(f"  ... {i} of {len(files)} copied"); t0 = time.time()
    unplugged = not present(reader)
    man["unreadable"] += [e for e in errs if e not in man["unreadable"]]
    # verify: read every copy back and compare
    bad_copies = [rel for rel, m in man["files"].items() if sha256_file(os.path.join(dest, m.get("saved_as") or rel)) != m["sha256"]]
    man["verified"] = not bad_copies and not man["not_saved"] and not unplugged and bool(man["files"] or not files)
    man["bad_copies"] = bad_copies
    man["unplugged"] = unplugged
    try:
        jsave(os.path.join(dest, "rescue-manifest.json"), man)
    except OSError:
        man["verified"] = False
        found(f"the list of what was rescued couldn't be written on {where} (is it full?), so the copy can't be counted as checked.")
    ok = len(man["files"]) - len(bad_copies)
    if unplugged:
        found("the e-reader was unplugged (or its drive closed) during the copy, so the rescue copy isn't complete. "
              "Nothing will be repaired on it.")
    elif man["not_saved"]:
        n = len(man["not_saved"])
        found(f"{n} file{'s' if n != 1 else ''} couldn't be saved because {where} "
              + ("is full." if full else "wouldn't accept them (read-only, or a name it can't store)."))
        say("  The drive won't be repaired until every book is safely copied. Make room (or use a bigger stick) and run this again.")
        for r in man["not_saved"][:10]: say(f"    not saved: {short(r)}", private=True)
    elif man["verified"]:
        fixed(f"rescue copy made and checked: {ok} file{'s' if ok != 1 else ''} saved in {os.path.relpath(dest, STICK) if dest.startswith(STICK) else dest}")
    else:
        found(f"the rescue copy didn't check out ({len(bad_copies)} copies differ from what was read). "
              "The drive won't be repaired until a copy checks out.")
    if man.get("renamed"):
        warn(f"{len(man['renamed'])} file(s) have names {where} can't store, so they were saved under safe names in "
             "_renamed/ (rescue-manifest.json lists the real names)")
    if man["partial"]:
        warn(f"{len(man['partial'])} file(s) had unreadable spots; everything around them was saved")
        for r in man["partial"][:10]: say(f"    partly saved: {short(r)}", private=True)
    if man["unreadable"]:
        warn(f"{len(man['unreadable'])} file(s) or folder(s) couldn't be read at all")
        for r in man["unreadable"][:10]: say(f"    couldn't read: {short(r)}", private=True)
    if reader.kind == "kindle":
        have = [x for x in ("documents/My Clippings.txt", "system/collections.json", "system/vocabulary/vocab.db")
                if x.replace("/", os.sep) in man["files"]]
        if "documents/My Clippings.txt".replace("/", os.sep) in man["files"]: say("  Your highlights and notes (My Clippings.txt) are in the copy.")
        if "system/collections.json".replace("/", os.sep) not in man["files"]:
            say("  Collections: newer Kindles keep these inside the device and in your Amazon account, not on the drive,")
            say("  so they come back by themselves when the Kindle syncs.")
    ctx["rescue"] = {"dest": dest, "manifest": man}
    return man["verified"]


# ---------------------------------------------------------------- step 2: check the drive

FSCK_WORDS = [
    (r"dirty bit|not properly unmounted|was not properly|is dirty|marked dirty", "dirty",
     "The drive was unplugged without being ejected, and it's marked as 'not closed properly'."),
    (r"fats differ|fat\[\d\] is incorrect|fats? .*differ", "fats",
     "The two copies of the drive's file table disagree."),
    (r"differences between boot sector and its backup|boot sector.*backup", "boot",
     "The drive's start-up record and its backup copy disagree."),
    (r"free cluster summary|fsinfo", "free", "The free-space count is wrong."),
    (r"reclaim|lost cluster|unused clusters|orphan", "lost", "Some space is marked as used but belongs to no file (lost pieces)."),
    (r"cluster chain length|size of .* should be|truncat", "size",
     "A file's recorded size doesn't match its data (often a copy that didn't finish)."),
    (r"cross-?linked|shared with|claimed by", "cross", "Two files claim the same part of the drive."),
    (r"bad short file name|duplicate directory entry|invalid name|bad file name", "name", "A file or folder name is damaged."),
    (r"free cluster|bad cluster|beyond|invalid cluster|marked free", "chain", "A file points into empty or invalid space."),
]
FSCK_QUIET = re.compile(r"^(fsck\.|dosfsck|\*\* |checking|starting|leaving|performing|\d+ files|/dev/|volume|the volume|"
                        r"file system check exit|  |\s*$|fsck_|repairing|verifying|finished|executing|attempting|perform|"
                        r"this is mostly harmless|not automatically fixing|automatically removing|\d+:[0-9a-f]{2}/[0-9a-f]{2})", re.I)

def explain_fsck(text, mounted_rw=False):
    """Plain sentences for what a file system check printed. Returns (list of sentences, number of other lines)."""
    seen, out, other = set(), [], 0
    # Linux sets the 'dirty' flag (boot sector byte 65) while a FAT drive is open for writing, so that byte then
    # differs from the backup copy. On an open drive, that alone is normal, not damage.
    offs = [int(m.group(1)) for m in re.finditer(r"(?m)^\s*(\d+):[0-9a-f]{2}/[0-9a-f]{2}\s*$", text or "", re.I)]
    only_dirty_byte = mounted_rw and offs and all(o == 65 for o in offs)
    for line in (text or "").splitlines():
        l = line.strip()
        if not l: continue
        hit = False
        for pat, key, sentence in FSCK_WORDS:
            if re.search(pat, l, re.I):
                hit = True
                if key == "dirty" and mounted_rw: break     # Linux marks an open FAT drive like this; it's normal
                if key == "boot" and only_dirty_byte: break
                if key not in seen: seen.add(key); out.append(sentence)
                break
        if not hit and not FSCK_QUIET.match(l) and re.search(r"[a-z]{3}", l, re.I) and not re.match(r"^\d", l):
            if re.search(r"error|bad|wrong|incorrect|invalid|lost|differ|damag|corrupt|fix|repair|not", l, re.I): other += 1
    return out, other

def _mounted_rw(reader):
    return OS == "linux" and reader.mount_opts and "rw" in reader.mount_opts.split(",")

def fs_kind(reader):
    f = (reader.fs or "").lower()
    if "exfat" in f: return "exfat"
    if f in ("vfat", "msdos", "fat", "fat32", "fat16") or "fat" in f: return "fat"
    if "ntfs" in f or f == "fuseblk": return "ntfs"
    return f or "unknown"

def check_fs(reader):
    """('ok'|'errors'|'unknown', [plain sentences])"""
    if not reader.dev:
        if reader.via.startswith("MTP"):
            return "unknown", ["This e-reader connects as a media device (MTP), not as a drive, so its file system "
                               "can't be checked from a computer. The e-reader looks after it itself."]
        return "unknown", ["Couldn't tell which drive this folder is on, so the file system wasn't checked. "
                           "Say it with --device (for example /dev/sdb1 or disk4s1)."]
    kind = fs_kind(reader)
    if OS == "linux":
        if not is_admin():
            return "unknown", [f"Checking the file system needs admin rights. Run it again with sudo."]
        tool = which("fsck.vfat", "fsck.fat", "dosfsck") if kind == "fat" else which("fsck.exfat") if kind == "exfat" else None
        if not tool:
            return "unknown", [f"This computer has no checker for {reader.fs or 'this'} file systems "
                               f"(on Debian, Ubuntu and Raspberry Pi OS it comes with 'dosfstools' / 'exfatprogs')."]
        rc, out, err = run([tool, "-n", reader.dev], timeout=1800)
        sentences, other = explain_fsck((out or "") + "\n" + (err or ""), _mounted_rw(reader))
        if rc == 0 or (rc == 1 and not sentences and not other):
            return "ok", []
        if rc in (1, 4) or sentences:
            if other: sentences.append(f"{other} other problem{'s' if other != 1 else ''} the checker reported.")
            return "errors", sentences or ["The checker found problems it couldn't describe."]
        return "unknown", ["The file system checker couldn't read the drive properly."]
    if OS == "mac":
        rc, out, err = run(["diskutil", "verifyVolume", reader.dev], timeout=1800)
        text = (out or "") + "\n" + (err or "")
        if rc == 0 and not re.search(r"need to be repaired|corrupt|invalid", text, re.I):
            return "ok", []
        if re.search(r"unable to unmount|could not unmount|resource busy", text, re.I):
            return "unknown", ["The drive is busy (a program has a file open on it), so it couldn't be checked. "
                               "Close anything using it and try again."]
        sentences, other = explain_fsck(text)
        if other: sentences.append(f"{other} other problem{'s' if other != 1 else ''} the checker reported.")
        return "errors", sentences or ["macOS says this drive's file system needs repairing."]
    if not is_admin(): return "unknown", ["Checking the file system needs administrator rights. Run Unbrick as administrator."]   # chkdsk's 'access denied' looks like damage
    letter = reader.dev.rstrip("\\")
    rc, out, err = run(["chkdsk", letter], timeout=3600)
    if rc == 0: return "ok", []
    if rc in (2, 3):
        sentences, other = explain_fsck(out)
        return "errors", sentences or ["Windows found problems on the drive."]
    return "unknown", ["Windows couldn't check this drive (try running Unbrick as administrator)."]

def lx_remount(reader):
    """Mount the partition again after a repair, where it was before when possible."""
    mp, dev = reader.root, reader.dev
    if mp.startswith(("/media/", "/run/media/")) and which("udisksctl"):
        run(["udisksctl", "mount", "-b", dev], timeout=60)
    else:
        keep = [o for o in (reader.mount_opts or "").split(",") if o and not o.startswith(("errors=", "seclabel"))
                and o not in ("relatime", "noatime")]
        os.makedirs(mp, exist_ok=True)
        rc, _, _ = run(["mount"] + (["-o", ",".join(keep)] if keep else []) + [dev, mp], timeout=60)
        if rc != 0: run(["mount", dev, mp], timeout=60)
    for d, m, fs, opts in lx_mounts():
        if os.path.realpath(d) == os.path.realpath(dev):
            reader.root, reader.mount_opts = m, opts; return True
    return False

def repair_fs(reader):
    """Repair the file system. Callers make sure a checked rescue copy exists first."""
    kind = fs_kind(reader)
    if OS == "linux":
        tool = which("fsck.vfat", "fsck.fat", "dosfsck") if kind == "fat" else which("fsck.exfat")
        if not tool: return False
        say("  Closing the drive so it can be repaired...")
        run(["sync"])
        rc, _, _ = run(["umount", reader.dev], timeout=120)
        if rc != 0 and any(os.path.realpath(d) == os.path.realpath(reader.dev) for d, *_ in lx_mounts()):
            say("  The drive is in use by a program, so it can't be repaired now. Close anything showing its files and try again.")
            return False
        rc, out, err = run([tool, "-y", reader.dev], timeout=3600)
        if rc == 2 and re.search(r"usage|invalid option", (out or "") + (err or ""), re.I):
            rc, out, err = run([tool, "-a", "-w", reader.dev], timeout=3600)
        if reader.root and not lx_remount(reader):
            warn("the drive was repaired but didn't open again by itself; unplug it and plug it back in")
        else:
            reader.anchor = dev_of(reader.root)
        return rc in (0, 1)
    if OS == "mac":
        rc, out, err = run(["diskutil", "repairVolume", reader.dev], timeout=3600)
        info = mac_info(reader.dev)
        if info.get("MountPoint"): reader.root = info["MountPoint"]
        reader.anchor = dev_of(reader.root)
        return rc == 0
    rc, out, err = run(["chkdsk", reader.dev.rstrip("\\"), "/f", "/x"], timeout=7200)
    return rc in (0, 1)

def checkdrive(reader, ctx):
    state, sentences = check_fs(reader)
    ctx["fs_state"] = state
    if state == "ok":
        say(f"  The file system on the {reader.name} is healthy."); return True
    if state == "unknown":
        for s in sentences: say(f"  {s}")
        return True
    found(f"the {reader.name}'s file system has errors:")
    for s in sentences: say(f"    - {s}")
    r = ctx.get("rescue")
    if not r or not r["manifest"].get("verified"):
        say("  Not repairing: a repair can lose damaged files, so it only runs after a checked rescue copy.")
        say("  Run the rescue step first (it's step 1 of the full run).")
        return False
    m = r["manifest"]
    say(f"  Your books are safe: {len(m['files'])} file(s) were copied and checked before this.")
    if m["unreadable"] or m["partial"]:
        say(f"  Note: {len(m['unreadable']) + len(m['partial'])} file(s) couldn't be fully read. A repair may bring them back or may not.")
    if not ask("Repair the file system now? (the e-reader's drive is closed for a minute)", auto_ok=False, flag="--yes-repair"):
        say("  Not repaired. Your rescue copy is kept. Run this step again when you're ready.")
        return False
    if not repair_fs(reader):
        found("the repair didn't finish. The rescue copy is safe; TestDisk on the stick can look deeper.")
        return False
    state2, s2 = check_fs(reader)
    if state2 == "errors":
        found("the repair ran, but some problems are still there:")
        for s in s2: say(f"    - {s}")
        return False
    fixed(f"the {reader.name}'s file system was repaired" + (" and checks out now" if state2 == "ok" else ""))
    ctx["repaired"] = True
    return True


# ---------------------------------------------------------------- the "won't open at all" case

def probe_fs(b, at=0):
    """File system starting at byte 'at' of b: dict(fs, size) or None. FAT12/16/32 and exFAT."""
    if len(b) < at + 512: return None
    bs = b[at:at + 512]
    if bs[510:512] != b"\x55\xaa": return None
    if bs[3:11] == b"EXFAT   ":
        shift = bs[0x6C]; length = u64(bs, 0x48)
        if 9 <= shift <= 12 and length: return {"fs": "exFAT", "size": length << shift}
    if bs[0] in (0xEB, 0xE9):
        bps, spc, res, nf = u16(bs, 11), bs[13], u16(bs, 14), bs[16]
        total = u16(bs, 19) or u32(bs, 32); fat16 = u16(bs, 22)
        if bps in (512, 1024, 2048, 4096) and spc and not spc & (spc - 1) and res >= 1 and nf in (1, 2) and total:
            if fat16 == 0 and u32(bs, 36) and bs[0x52:0x57] == b"FAT32": return {"fs": "FAT32", "size": total * bps}
            if fat16 and bs[0x36:0x39] == b"FAT": return {"fs": "FAT16", "size": total * bps}
    if bs[3:11] == b"NTFS    ": return {"fs": "NTFS", "size": u64(bs, 0x28) * u16(bs, 11)}
    return None

def raw_path(whole):
    if OS == "mac": return "/dev/r" + os.path.basename(whole)
    if OS == "linux": return whole if whole.startswith("/dev/") else "/dev/" + whole
    return None

def read_at(path, off, n):
    with open(path, "rb", buffering=0) as f:
        f.seek(off); return f.read(n)

def diagnose_raw(whole):
    """Read-only look at the start of a disk. Returns (verdict, sentences, extra) where verdict is one of
    ok / empty-table / gpt / boot-backup / no-fs / unknown / unreadable."""
    p = raw_path(whole)
    if not p: return "unknown", ["Windows: the partition check is done by drivetools."], {}
    try:
        head = read_at(p, 0, 1 * MB)
    except PermissionError:
        raise Stop("Looking at the start of the drive needs admin rights. Run it again with sudo.")
    except OSError:
        return "unreadable", ["Even the drive's first sector can't be read. That's a hardware fault (or a worn-out "
                              "memory chip); no software fix will help. A repair shop or Amazon support is the next step."], {}
    if len(head) < 1024: return "unreadable", ["The drive gives back almost no data."], {}
    s0 = head[:512]
    f0 = probe_fs(head, 0)
    if f0:
        return "ok", [f"The drive has its {f0['fs']} file system right at the start (no partition table, which is "
                      "normal for e-readers) and its start-up record looks fine. The problem is inside the file system: "
                      "the drive check (step 2) is the right fix."], {}
    fb0 = probe_fs(head, 6 * 512)
    if fb0 and fb0["fs"] == "FAT32":       # a FAT32 drive with no partition table whose first sector got damaged
        return "boot-backup", ["The file system starts right at the beginning of the drive, but its start-up record "
                               "(boot sector) is damaged. Its backup copy, kept a few sectors later, is healthy."], \
               {"part_start": 0, "backup": head[6 * 512:7 * 512], "current": s0}
    if s0[510:512] != b"\x55\xaa":
        if not any(s0):
            return "empty-table", ["The drive's first sector is completely blank, so computers see no drive "
                                   "layout at all and call it unreadable."], {}
        return "unknown", ["The drive's first sector holds something that isn't a drive layout Unbrick knows."], {}
    ents = []
    for i in range(4):
        e = s0[446 + 16 * i: 462 + 16 * i]
        if e[4]: ents.append({"type": e[4], "start": u32(e, 8), "count": u32(e, 12)})
    if any(e["type"] == 0xEE for e in ents):
        return "gpt", ["The drive uses the newer GPT layout. TestDisk on the stick can check and repair that."], {}
    if not ents:
        return "empty-table", ["The partition table is there but empty: it lists no partitions, so computers "
                               "think the drive has nothing on it."], {}
    sentences = []
    for e in ents:
        off = e["start"] * 512
        try: bs = read_at(p, off, 4096)
        except OSError:
            return "unreadable", ["The place where the file system should start can't be read: a hardware fault."], {}
        f = probe_fs(bs, 0)
        if f:
            sentences.append(f"The partition entry is fine and points at a healthy {f['fs']} start-up record. "
                             "The problem is inside the file system: the drive check (step 2) is the right fix.")
            return "ok", sentences, {}
        try: backup = read_at(p, off + 6 * 512, 512)
        except OSError: backup = b""
        fb = probe_fs(backup, 0)
        if fb and fb["fs"] == "FAT32":
            return "boot-backup", ["The partition entry is fine, but the file system's start-up record (boot sector) is "
                                   "damaged. Its backup copy, kept a few sectors later, is healthy."], \
                   {"part_start": e["start"], "backup": backup, "current": bs[:512]}
    return "no-fs", ["The partition table points at a place where there's no file system start-up record, "
                     "and no backup copy was found."], {}

def find_whole_for_usb():
    """The whole-disk name of a plugged-in e-reader whose drive didn't open."""
    if OS == "linux":
        try: blocks = os.listdir("/sys/block")
        except OSError: return None
        for b in blocks:
            if b.startswith(("loop", "ram", "zram", "dm-", "md")): continue
            p = os.path.realpath(f"/sys/block/{b}/device")
            for _ in range(10):
                v = readf(os.path.join(p, "idVendor")).strip().lower()
                if v:
                    if v in VENDORS: return "/dev/" + b
                    break
                p = os.path.dirname(p)
                if p in ("/", "/sys"): break
    elif OS == "mac":
        pl = plist(["diskutil", "list", "-plist", "external", "physical"])
        for d in pl.get("WholeDisks", []):
            info = mac_info(d)
            name = " ".join(str(info.get(k, "")) for k in ("MediaName", "IORegistryEntryName", "DeviceModel"))
            if re.search(r"kindle|amazon|kobo|pocketbook", name, re.I): return d
    else:
        rows = ps_json("Get-Disk | Where-Object { $_.FriendlyName -match 'Kindle|Amazon|Kobo|PocketBook' } | "
                       "Select-Object Number | ConvertTo-Json -Compress")
        for r in rows:
            if str(r.get("Number", "")).isdigit(): return f"disk{r['Number']}"
    return None

def drivetools_path():
    for p in (os.path.join(SCANFIX, "drivetools.py"), os.path.join(os.path.dirname(HERE), "drivetools.py")):
        if os.path.isfile(p): return p
    return None

def fix_boot_from_backup(whole, extra):
    """Copy the healthy backup start-up record over the damaged one. Saves the old one on the stick first."""
    p = raw_path(whole)
    start = extra["part_start"]
    bdir = writable_dir(os.path.join(STICK, "Reports", "drive-backups"), home_fallback("drive-backups"))
    bname = os.path.join(bdir, f"boot-sector-{os.path.basename(whole)}-{time.strftime('%Y-%m-%d_%H%M%S')}.bin")
    try:
        with open(bname, "wb") as f:
            f.write(extra["current"]); f.flush(); os.fsync(f.fileno())
        if readf_bytes(bname, 4096) != extra["current"]: raise OSError("backup differs")
    except OSError:
        raise Stop("Couldn't save a backup of the damaged sector on the stick, so nothing was changed.")
    say(f"  saved the damaged sector first: {os.path.relpath(bname, STICK) if bname.startswith(STICK) else bname}")
    if OS != "windows":
        say(f"  to undo later:  sudo dd if=<that file> of={p if OS == 'linux' else '/dev/' + os.path.basename(whole)} "
            f"bs=512 seek={start} count=1 conv=notrunc")
    if OS == "mac": run(["diskutil", "unmountDisk", whole], timeout=60)
    try:
        with open(p, "r+b", buffering=0) as f:
            f.seek(start * 512); f.write(extra["backup"]); os.fsync(f.fileno())
            f.seek(start * 512); back = f.read(512)
    except OSError:
        raise Stop("Writing to the drive failed (it may be write-protected or failing). The backup is on the stick.")
    if back != extra["backup"]:
        raise Stop("The drive didn't keep the change. Drives that ignore writes are usually worn out.")
    return True

def unreadable(reader_whole=None, ctx=None):
    """The e-reader is plugged in but its storage won't open: diagnose, then hand over to the right fixer."""
    whole = reader_whole or find_whole_for_usb()
    if not whole:
        say("  The e-reader is on USB but no drive for it showed up at all.")
        say("  - Unlock it and wake it up (many e-readers only share their storage while awake, on the home screen).")
        say("  - Try a different cable: many cables only charge. Then a different USB port (not a hub).")
        say("  - Kindle Scribe and the 2024 Kindles show up as a media device, not a drive: on a Mac use Amazon's")
        say("    'Send to Kindle' app for Mac, or Android File Transfer / OpenMTP; Windows and Linux open them directly.")
        return 1
    say(f"  Looking at the start of {whole} (read only)...")
    verdict, sentences, extra = diagnose_raw(whole)
    for s in sentences: say(f"  {s}")
    if verdict == "ok": return 0
    if verdict in ("unreadable", "unknown", "gpt", "no-fs"):
        found("the e-reader's drive can't be opened.")
        say("  Your books may still be readable by PhotoRec (on the stick, Tools/): it copies files out without changing the drive.")
        say("  If the e-reader itself still turns on, a factory reset from its own Settings menu rebuilds the drive;")
        say("  books bought from the store come back from your account after that.")
        return 1
    found("the e-reader's drive layout is damaged, which is why it won't open.")
    if verdict == "empty-table":
        dt = drivetools_path()
        name = os.path.basename(whole)
        if dt:
            say("  Unbrick's drive tools can rebuild that one entry (it backs up the first sector first):")
            if ask(f"Hand over to the 'not readable' fixer for {name} now?", auto_ok=False):
                return subprocess.call([sys.executable, dt, "fixunreadable", name])
            say(f"  Later:  sudo python3 {os.path.relpath(dt, STICK)} fixunreadable {name}")
        else:
            say(f"  Run Unbrick's 'Drive unreadable' fix on {name} (drivetools.py fixunreadable), or TestDisk on the stick.")
        return 1
    if verdict == "boot-backup":
        say("  The fix: copy the healthy backup start-up record back over the damaged one. Nothing else changes, and")
        say("  the damaged sector is saved on the stick first so this can be undone.")
        if not is_admin(): raise Stop("Writing to the drive needs admin rights. Run it again with sudo.")
        if ask("Restore the start-up record from its backup?", auto_ok=False, flag="--yes-repair"):
            fix_boot_from_backup(whole, extra)
            fixed("the start-up record was restored from its backup copy")
            say("  Unplug the e-reader and plug it back in; the drive should open now. Then run this again for the rest.")
            return 0
        say("  Nothing was changed.")
    return 1


# ---------------------------------------------------------------- step 3: troublemakers

TEMP_RE = re.compile(r"(?i)(\.(part|partial|tmp|temp|crdownload|download|filepart|!ut|~tmp|swp)$|^\.goutputstream-|"
                     r"^~\$|^\.fuse_hidden|^\.~lock\.|^\.sb-[0-9a-f]+-)")
MOBI_EXT = {".mobi", ".prc", ".azw", ".azw3", ".azw4", ".pdb", ".azw1"}

def book_problem(path, ext, size):
    """Why this book file looks broken or half-copied, or None."""
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
            tail = b""
            if size > 4096:
                f.seek(max(0, size - 65536)); tail = f.read(65536)
    except OSError:
        return "can't be read"
    if head and not any(head):
        return "starts with nothing but empty space (a copy that never got its data)"
    if ext in MOBI_EXT:
        if head[:4] == b"CONT" or head[:3] in (b"\xeaDR", b"TPZ"): return None      # KFX (store) / Topaz books
        if len(head) < 78 or head[60:68] not in (b"BOOKMOBI", b"TEXtREAd") and ext != ".pdb":
            return "isn't a readable Kindle book inside (damaged or half-copied)"
        if head[60:68] in (b"BOOKMOBI", b"TEXtREAd"):
            n = struct.unpack_from(">H", head, 76)[0]
            try:
                with open(path, "rb") as f: rec = f.read(78 + 8 * n)
                offs = [struct.unpack_from(">I", rec, 78 + 8 * i)[0] for i in range(n)]
            except (OSError, struct.error):
                return "its table of contents is damaged"
            if offs and max(offs) >= size:
                return "is cut short: it ends before its last page (a copy that didn't finish)"
    elif ext == ".kfx":
        if head[:4] != b"CONT" and head[:3] != b"\xeaDR": return "isn't a readable Kindle book inside"
    elif ext == ".pdf":
        if b"%PDF" not in head[:1024]: return "isn't a PDF inside (damaged)"
        if b"%%EOF" not in (tail or head): return "is cut short (a copy that didn't finish)"
    elif ext in (".epub", ".kepub", ".cbz", ".docx"):
        if head[:2] != b"PK": return "isn't a readable book inside (damaged)"
        if b"PK\x05\x06" not in (tail or head): return "is cut short (a copy that didn't finish)"
    return None

def troublemakers(reader):
    """[(rel, reason, action)] action: 'move' (safe to quarantine) or 'report' (only mention)."""
    root, out = reader.root, []
    def add(rel, reason, action="move"): out.append((rel, reason, action))
    try: top = os.listdir(root)
    except OSError: return out
    jb_top = set(JB_DIRS.get(reader.kind, ())) | SKIP_TOP
    for t in top:
        full, low = os.path.join(root, t), t.lower()
        if os.path.isdir(full) and (low == ".trashes" or low.startswith(".trash-")):
            n = 0
            for d, ds, fs in os.walk(full): n += len(fs)
            if n: add(t, f"a bin of {n} deleted file(s) that still take up space on the e-reader")
        elif os.path.isfile(full):
            try: size = os.path.getsize(full)
            except OSError: continue
            if re.match(r"(?i)^update.*\.bin$", t) and not JB_FILE_RE.search(t):
                if size < 5 * MB:
                    add(t, "a software update file that never finished copying; the e-reader keeps trying and failing to install it")
                else:
                    add(t, f"a software update file is waiting at the top level ({hsize(size)}); the e-reader installs it "
                           "from its 'Update Your Kindle' menu", "report")
            elif re.match(r"(?i)^fsck\d+\.rec$|^file\d+\.chk$", t):
                add(t, "a piece of a file found by an earlier disk check; open it to see if it's anything you need", "report")
    for d, dirs, files in os.walk(root):
        rel_d = os.path.relpath(d, root)
        parts = [] if rel_d == "." else rel_d.split(os.sep)
        if not parts:
            dirs[:] = [x for x in dirs if x not in jb_top and x.lower() not in SYSTEM_JUNK and not x.lower().startswith(".trash")]
        if parts and parts[0] in (".kobo",) and len(parts) > 1 and parts[1] in ("kepub", "images"):
            dirs[:] = []
        in_sdr = any(p.lower().endswith(".sdr") for p in parts)
        for f in files:
            rel = os.path.join(rel_d, f) if parts else f
            if not parts and (os.path.isfile(os.path.join(root, f)) and (re.match(r"(?i)^update.*\.bin$", f) or JB_FILE_RE.search(f))):
                continue
            full = os.path.join(d, f)
            if os.path.islink(full): continue
            try: size = os.path.getsize(full)
            except OSError: continue
            ext = os.path.splitext(f)[1].lower()
            if f.startswith("._"):
                add(rel, "a hidden leftover a Mac makes when copying files; e-readers can list these as broken books"); continue
            if TEMP_RE.search(f):
                add(rel, f"a temporary file from a copy or download that didn't finish ({hsize(size)})"); continue
            if in_sdr:
                if size == 0 and ext in SIDE_EXT:
                    add(rel, "an empty reading-position file; a known cause of a book that crashes the Kindle when opened")
                continue
            if parts and parts[0].lower() == "system" and len(parts) > 1 and parts[1].lower() == "thumbnails":
                if size == 0 or (ext in (".jpg", ".jpeg") and readf_bytes(full, 3) != b"\xff\xd8\xff"):
                    add(rel, "a broken cover picture; the Kindle makes a new one by itself")
                continue
            if ext in BOOK_EXT:
                if size == 0:
                    add(rel, "an empty book file (a copy that never finished); the e-reader can get stuck indexing it"); continue
                why = book_problem(full, ext, size)
                if why:
                    add(rel, f"this book {why}; the e-reader can get stuck or restart while indexing it"); continue
                if size > 1000 * MB:
                    add(rel, f"a very large book ({hsize(size)}); indexing it can take hours, which looks like a hang", "report")
        for x in list(dirs):
            if x.lower().endswith(".sdr") and reader.kind == "kindle":
                stem = x[:-4]
                if not any(os.path.splitext(f)[0] == stem for f in files):
                    add(os.path.join(rel_d, x) if parts else x,
                        "notes and reading position for a book that's no longer there (kept; your rescue copy has it too)", "report")
    if reader.kind == "kobo":
        db = os.path.join(root, ".kobo", "KoboReader.sqlite")
        if os.path.isfile(db) and not sqlite_ok(db):
            add(os.path.join(".kobo", "KoboReader.sqlite"),
                "the Kobo's library database is damaged; a known cause of endless 'Processing content'. The Kobo "
                "builds a new one (shelves and reading progress are in your rescue copy and your Kobo account)", "ask")
    return out

def readf_bytes(path, n):
    try:
        with open(path, "rb") as f: return f.read(n)
    except OSError:
        return b""

def sqlite_ok(path):
    """Check a database read-only, on a copy, so the e-reader's file is never touched."""
    import tempfile
    try:
        with tempfile.TemporaryDirectory() as t:
            c = os.path.join(t, "check.sqlite"); shutil.copy2(path, c)
            con = sqlite3.connect(c)
            try: r = con.execute("PRAGMA quick_check").fetchone()
            finally: con.close()
            return bool(r) and r[0] == "ok"
    except (OSError, sqlite3.Error):
        return False

def clean_step(reader, ctx):
    items = troublemakers(reader)
    if not items:
        say("  No known troublemakers on the e-reader."); return True
    q = ctx.get("quarantine") or Quarantine(reader); ctx["quarantine"] = q
    moved = asked_no = 0
    for rel, why, action in items:
        if action == "report": warn(f"{short(rel)}: {why}", private=True)
    def do_move(rel, why):
        nonlocal moved
        if q.move(rel, why):
            fixed(f"moved to quarantine: {short(rel)}", private=True); moved += 1
            ctx.setdefault("quarantined", set()).add(rel)
    safe = [(rel, why) for rel, why, action in items if action == "move"]
    if is_readonly(reader.root):
        say(f"  The e-reader's drive is read-only (it's locked, or this computer opened it read-only), so nothing can be")
        say(f"  moved off it. {len(items)} item(s) would have been looked at:")
        for rel, why, action in items[:40]: say(f"    {short(rel)}: {why}", private=True)
        say("  Your rescue copy has everything. Unplug it and plug it back in; a drive with file system errors is")
        say("  often opened read-only, and the drive check (step 2) repairs that.")
        return True
    if safe:
        say(f"  {len(safe)} item{'s' if len(safe) != 1 else ''} known to cause crashes, indexing loops or wasted space:")
        for rel, why in safe[:40]: say(f"    {short(rel)}: {why}", private=True)
        if len(safe) > 40: say(f"    ... and {len(safe) - 40} more of the same kinds", private=True)
        if ask(f"Move {'them' if len(safe) != 1 else 'it'} to quarantine? (all of it can be put back with one command)", auto_ok=True):
            for rel, why in safe: do_move(rel, why)
        else:
            asked_no += len(safe)
    for rel, why, action in items:
        if action != "ask": continue
        say(f"  {short(rel)}: {why}", private=True)
        if ask("Move it to quarantine? (can be undone)", auto_ok=False): do_move(rel, why)
        else: asked_no += 1
    if q.readonly: say("  The e-reader turned out to be read-only, so some items stayed where they are.")
    if q.mangled:
        say("  Some names show up with '?' because this computer opened the e-reader without UTF-8 names. Those files")
        say("  were left in place. Unplug it and plug it back in (desktops open it the right way), or on Linux open it")
        say("  with:  sudo mount -o utf8 <its partition> <folder>   and run this again.")
    ctx["moved"], ctx["left"] = moved, asked_no
    say(f"  {moved} troublemaker{'s' if moved != 1 else ''} moved to quarantine"
        + (f", {asked_no} left in place" if asked_no else "") + ".")
    if moved:
        say(f"  Everything moved is in {q.dir if not q.dir.startswith(STICK) else os.path.relpath(q.dir, STICK)}")
        say(f"  To put it all back:  {ME} undo {q.session}")
    fr = free_space(reader.root)
    if fr is not None and fr < 150 * MB:
        found(f"the e-reader is nearly full ({hsize(fr)} free). E-readers need room to index books; "
              "a full one can get stuck. Move some books off (your rescue copy has them all).")
    return True


# ---------------------------------------------------------------- step 4: add-ons from a jailbreak

# Folders and files that jailbreak add-ons put on the user storage. They are recognised so they're treated as
# part of the system (never "cleaned"), and compared with the known-good list. Unbrick installs none of them.
JB_DIRS = {
    "kindle": ("extensions", "mrpackages", "koreader", "libkh", "linkss", "linkfonts", "usbnet", "python", "python3",
               "launchpad", ".active_content_sandbox"),
    "kobo": (".adds", "koreader"),
    "pocketbook": ("applications", "koreader"),
    "ereader": ("koreader",),
}
JB_FILE_RE = re.compile(r"(?i)^update_.*(jailbreak|hotfix|kual|mrpi|koreader|usbnet|python|linkss|linkfonts|bridge|"
                        r"kindlebreak|winterbreak).*\.bin$")
DOC_JB_RE = re.compile(r"(?i)^kual.*\.azw2$")
VOLATILE = re.compile(r"(?i)(\.log|\.bak|\.old|\.tmp|\.pid|\.lock|history\.lua|settings\.reader\.lua.*|\.sqlite-wal|"
                      r"\.sqlite-shm|\.sqlite3-journal)$|(^|[\\/])(cache|history|screenshots|crash|logs?|tmp)([\\/]|$)")

def addon_units(reader):
    """Each add-on piece that could be to blame, as a path on the e-reader: e.g. extensions/<one>, koreader."""
    root, units = reader.root, []
    for d in JB_DIRS.get(reader.kind, ()):
        full = os.path.join(root, d)
        if not os.path.isdir(full): continue
        if d in ("extensions", "mrpackages", ".adds", "applications"):
            try: units += [os.path.join(d, x) for x in sorted(os.listdir(full))]
            except OSError: units.append(d)
        else:
            units.append(d)
    try:
        units += [f for f in os.listdir(root) if JB_FILE_RE.search(f) and os.path.isfile(os.path.join(root, f))]
        docs = os.path.join(root, "documents")
        if os.path.isdir(docs):
            units += [os.path.join("documents", f) for f in os.listdir(docs) if DOC_JB_RE.search(f)]
    except OSError:
        pass
    return units

def snapshot(reader, units):
    snap = {}
    for u in units:
        full = os.path.join(reader.root, u)
        ent = {}
        paths = []
        if os.path.isdir(full):
            for d, ds, fs in os.walk(full):
                for f in fs: paths.append(os.path.join(d, f))
        elif os.path.isfile(full):
            paths = [full]
        for p in paths:
            rel = os.path.relpath(p, reader.root)
            if VOLATILE.search(rel.replace("\\", "/")): continue
            try:
                size = os.path.getsize(p)
                ent[rel.replace("\\", "/")] = [size, sha256_file(p) if size <= 64 * MB else f"mtime:{int(os.path.getmtime(p))}"]
            except OSError:
                ent[rel.replace("\\", "/")] = [-1, "unreadable"]
        snap[u.replace("\\", "/")] = ent
    return snap

def fs_id(reader):
    """Something stable that tells this e-reader's drive apart, without exposing it (only a salted hash is kept)."""
    v = ""
    if reader.dev and OS == "linux":
        try:
            for n in os.listdir("/dev/disk/by-uuid"):
                if os.path.realpath(os.path.join("/dev/disk/by-uuid", n)) == os.path.realpath(reader.dev): v = n
        except OSError:
            pass
    elif reader.dev and OS == "mac":
        v = str(mac_info(reader.dev).get("VolumeUUID", ""))
    return v

def baseline_path(reader):
    d = writable_dir(os.path.join(STICK, "Reports", "e-reader-baselines"), home_fallback("e-reader-baselines"))
    sp = os.path.join(d, ".salt")
    salt = readf(sp).strip()
    if not salt:
        salt = secrets.token_hex(16)
        try:
            with open(sp, "w") as f: f.write(salt)
        except OSError:
            pass
    key = hashlib.sha256(f"{salt}|{reader.kind}|{reader.label}|{fs_id(reader)}".encode()).hexdigest()[:16]
    return os.path.join(d, f"{reader.kind}-{key}.json")

def save_baseline(reader):
    units = addon_units(reader)
    data = {"saved": datetime.datetime.now().isoformat(timespec="seconds"), "kind": reader.kind, "units": snapshot(reader, units)}
    jsave(baseline_path(reader), data)
    return len(units)

def addon_changes(reader):
    """(baseline or None, [(unit, what changed)], units)"""
    units = addon_units(reader)
    base = jload(baseline_path(reader), None)
    if not base: return None, [], units
    now, old = snapshot(reader, units), base.get("units", {})
    changes = []
    for u, files in now.items():
        if u not in old: changes.append((u, "added since the known-good list")); continue
        diff = [f for f in set(files) | set(old[u]) if files.get(f) != old[u].get(f)]
        if diff: changes.append((u, f"{len(diff)} file(s) changed since the known-good list"))
    for u in old:
        if u not in now: changes.append((u, "gone since the known-good list (nothing to move)"))
    return base, changes, units

def addons_step(reader, ctx):
    base, changes, units = addon_changes(reader)
    if not units:
        say("  No jailbreak add-ons on this e-reader."); return True
    say(f"  Found {len(units)} add-on piece{'s' if len(units) != 1 else ''} from a jailbreak (for example "
        f"{', '.join(sorted(set(u.split(os.sep)[0].split('/')[0] for u in units))[:4])}).")
    say("  They're treated as part of the e-reader's system: Unbrick doesn't clean or remove them.")
    if base is None:
        say("  There's no known-good list for this e-reader yet, so none of them are suspects.")
        say("  When it's working well, run:  kindle.py baseline   so next time only changes are looked at.")
        ctx["addon_suspects"] = []
        return True
    sus = [(u, why) for u, why in changes if "gone since" not in why]
    for u, why in changes: say(f"    {short(u)}: {why}", private=True)
    if not sus:
        say(f"  Nothing changed since the known-good list from {base.get('saved', '?')[:10]}. They're not the problem.")
        ctx["addon_suspects"] = []; return True
    warn(f"{len(sus)} add-on piece(s) changed since the e-reader was last known to work")
    ctx["addon_suspects"] = [u for u, _ in sus]
    say("  If the e-reader crashes or restarts by itself, find which one with (half at a time, each step undoable):")
    say(f"    {ME} bisect start")
    return True


# ---- finding the culprit: whatbroke.py when it's on the stick, otherwise the same idea built in

def load_whatbroke():
    import importlib.util
    for p in (os.path.join(SCANFIX, "whatbroke.py"), os.path.join(os.path.dirname(HERE), "whatbroke.py"),
              os.path.join(HERE, "whatbroke.py")):
        if os.path.isfile(p):
            try:
                spec = importlib.util.spec_from_file_location("whatbroke", p)
                m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
                return m, p
            except Exception:
                return None, p
    return None, None

def bisect_state_path(reader):
    return baseline_path(reader).replace(".json", ".bisect.json")

def bisect_cmd(reader, sub, all_addons=False):
    wb, wbp = load_whatbroke()
    if wb is not None and hasattr(wb, "bisect_suspects"):
        # whatbroke's contract: bisect_suspects(suspects, move, restore, say, ask) -> culprit or None.
        # move/restore each take a list of suspects and return True when done.
        if sub != "start":
            raise Stop("whatbroke.py runs the whole search in one go; start it with 'bisect start'.")
        sus = _bisect_suspects(reader, all_addons)
        q = Quarantine(reader)
        culprit = wb.bisect_suspects(sus, lambda xs: all(q.move(x, "testing whether this add-on is the problem") for x in xs),
                                     lambda xs: q.restore(set(xs))[1] == 0, say, ask)
        say(f"  The culprit: {short(culprit)}" if culprit else "  No single add-on was to blame.", private=True)
        return 0
    if wbp:
        say("  (whatbroke.py is on the stick but doesn't offer bisect_suspects yet; using the built-in search.)")
    # The built-in search finds every culprit, not just one. With the 'pending' add-ons in a fixed order, test k sets
    # aside the confirmed culprits plus the first k pending ones. lo = a k known to still go wrong, hi = a k known to
    # work. When hi = lo + 1, pending[hi-1] is a culprit; the ones after it are innocent. It's kept aside and the
    # search goes on among the ones before it, until the e-reader works with only the culprits set aside.
    sp = bisect_state_path(reader)
    st = jload(sp, None)
    me = f"{ME}"
    if st is not None and not all(k in st for k in ("session", "pending", "culprits", "lo", "hi", "test", "aside")):
        if sub != "stop": raise Stop(f"The search was started by an older version of this tool. Stop it with:  {me} bisect stop")

    def aside_for(st):
        if st["test"] == "verify": return list(st["culprits"])
        return list(st["culprits"]) + st["pending"][:st["test"]]

    def apply(st):
        """Make exactly aside_for(st) be in quarantine: put back what shouldn't be aside, then set aside the rest.
        The state is saved before anything moves, so an interrupted round can always be stopped and undone."""
        q = Quarantine(reader, st["session"])
        target = aside_for(st)
        back = [u for u in st["aside"] if u not in target]
        if back:
            done, bad = q.restore(set(back))
            out = {it["rel"] for it in q.moved()}
            st["aside"] = [u for u in st["aside"] if u in out]
            jsave(sp, st)
            if bad:
                raise Stop("Not everything could be put back on the e-reader (is it full, read-only or unplugged?). "
                           f"Nothing else was moved. Sort that out, then run:  {me} bisect stop")
        st["aside"] = sorted(set(st["aside"]) | set(target)); jsave(sp, st)
        failed = [u for u in target if u not in {it["rel"] for it in q.moved()} and not q.move(u, "testing whether this add-on is the problem")]
        out = {it["rel"] for it in q.moved()}
        st["aside"] = [u for u in st["aside"] if u in out]; jsave(sp, st)
        if failed:
            done, bad = q.restore()
            st["aside"] = [it["rel"] for it in q.moved()]
            if not st["aside"]:
                try: os.remove(sp)
                except OSError: pass
            else:
                jsave(sp, st)
            raise Stop(f"{len(failed)} add-on piece(s) couldn't be set aside (is the e-reader read-only, or the stick full?), "
                       "so the search can't go on. " + ("Everything was put back." if not bad else
                       f"Some things are still in quarantine; put them back with:  {me} bisect stop"))

    def instructions(st):
        st["round"] += 1; jsave(sp, st)
        target = aside_for(st)
        if st["test"] == "verify":
            say(f"  Round {st['round']}: only the culprit{'s' if len(target) != 1 else ''} found so far "
                f"{'are' if len(target) != 1 else 'is'} set aside; everything else is back, to check nothing else is to blame.")
        else:
            say(f"  Round {st['round']}: {len(target)} add-on piece(s) set aside for now.")
        for u in target: say(f"    set aside: {short(u)}", private=True)
        say("  Now eject the e-reader, restart it (hold the power button, choose Restart), and use it the way that")
        say("  used to crash. Then plug it back in and tell Unbrick what happened:")
        say(f"    {me} bisect good    the problem is gone")
        say(f"    {me} bisect bad     it still happens")

    def finish(st):
        cul = st["culprits"]
        if cul:
            st["test"] = "verify"; apply(st)          # exactly the culprits stay aside
        q = Quarantine(reader, st["session"])
        if cul:
            found(f"{'the add-on that causes' if len(cul) == 1 else str(len(cul)) + ' add-ons that cause'} the problem "
                  f"{'has' if len(cul) == 1 else 'have'} been found")
            for u in cul: say(f"    the culprit: {short(u)}", private=True)
            try: os.remove(sp)
            except OSError: pass
            if ask(f"Keep {'it' if len(cul) == 1 else 'them'} in quarantine so the e-reader works? (can be undone)", auto_ok=True):
                fixed(f"{'the culprit is' if len(cul) == 1 else 'the culprits are'} kept in quarantine; everything else is back")
                say(f"  To put {'it' if len(cul) == 1 else 'them'} back:  {me} undo {q.session}")
            else:
                done, bad = q.restore()
                say("  Put back. " + ("" if not bad else f"Some couldn't be: they're safe in {q.dir}"))
        else:
            done, bad = q.restore()
            try: os.remove(sp)
            except OSError: pass
            say("  No add-on was to blame (everything is back in place).")
        return 0

    if sub == "start":
        if st: raise Stop(f"A search is already running (round {st.get('round', 0)}). Use 'bisect good', 'bisect bad' or 'bisect stop'.")
        if is_readonly(reader.root): raise Stop("The e-reader's drive is read-only, so add-ons can't be set aside to test them.")
        sus = _bisect_suspects(reader, all_addons)
        q = Quarantine(reader)
        if not q._try_save(): raise Stop("The quarantine folder can't be written (is the stick full or read-only?).")
        st = {"session": q.session, "pending": sus, "culprits": [], "lo": 0, "hi": len(sus), "test": len(sus),
              "aside": [], "round": 0}
        jsave(sp, st)
        say(f"  Looking for the culprit(s) among {len(sus)} changed add-on piece(s). First, all of them are set aside.")
        apply(st); instructions(st); return 0
    if not st: raise Stop(f"No search is running. Start one with:  {me} bisect start")
    q = Quarantine(reader, st["session"])
    if sub == "status":
        say(f"  Round {st.get('round', 0)}; {len(st.get('culprits', []))} culprit(s) found so far; "
            f"{len(st.get('pending', []))} add-on piece(s) still being looked at; {len(st.get('aside', []))} set aside now."); return 0
    if sub == "stop":
        done, bad = q.restore()
        if bad: raise Stop(f"Search not stopped: {bad} item(s) couldn't be put back yet (is the e-reader plugged in and not full?). They're safe in {q.dir}")
        os.remove(sp); say(f"  Search stopped; {done} item(s) put back."); return 0
    if sub not in ("good", "bad"): raise Stop("Say 'bisect good' (problem gone) or 'bisect bad' (still happens).")
    good = sub == "good"
    if st["test"] == "verify":
        if good: return finish(st)
        st["lo"], st["hi"] = 0, len(st["pending"])
    elif st["round"] == 1 and not st["culprits"]:
        if not good:
            done, bad = q.restore()
            if not bad: os.remove(sp)
            say("  With every changed add-on set aside it still went wrong, so the add-ons aren't the cause."
                + (" All put back." if not bad else f" Some couldn't be put back yet; they're safe in {q.dir}"))
            say("  Next: the troublemakers step, the drive check, or a fresh official software update (step 5).")
            return 0 if not bad else 1
        st["hi"] = st["test"]
    elif good:
        st["hi"] = st["test"]
    else:
        st["lo"] = st["test"]
    if st["hi"] - st["lo"] <= 1:
        culprit = st["pending"][st["hi"] - 1]
        st["culprits"].append(culprit)
        st["pending"] = st["pending"][:st["hi"] - 1]
        say(f"  Found a culprit: {short(culprit)}", private=True)
        if not st["pending"]: return finish(st)
        st["test"] = "verify"
    else:
        st["test"] = (st["lo"] + st["hi"]) // 2
    jsave(sp, st)
    apply(st); instructions(st); return 0

def _bisect_suspects(reader, all_addons):
    base, changes, units = addon_changes(reader)
    if base is None and not all_addons:
        raise Stop("There's no known-good list for this e-reader, so Unbrick can't tell which add-ons changed. "
                   "Add --all-addons to test every add-on instead.")
    sus = units if base is None else [u for u, why in changes if "gone since" not in why]
    if not sus: raise Stop("No add-on changed since the known-good list, so the add-ons aren't the cause.")
    return sus


# ---------------------------------------------------------------- step 5: software (firmware)

AMAZON_UPDATES = "https://www.amazon.com/gp/help/customer/display.html?nodeId=GKMQC26VQQMM8XSW"
KOBO_UPDATES = "https://help.kobo.com/hc/en-us/articles/35059171032727-Manually-Updating-your-Kobo-eReader-device-Firmware"
POCKETBOOK_UPDATES = "https://pocketbook-int.com"
VER_RE = re.compile(r"\b(\d{1,2}\.\d{1,3}(?:\.\d{1,5}){1,4})\b")

def firmware_info(reader):
    """(model or '', version or '', where it came from)"""
    root = reader.root
    if reader.kind == "kindle":
        for p in (("system", "version.txt"), ("system", "prettyversion.txt"), ("version.txt",)):
            t = readf(os.path.join(root, *p), 4096)
            m = VER_RE.search(t or "")
            if m:
                model = ""
                mm = re.search(r"Kindle ?(Paperwhite|Oasis|Scribe|Voyage|Touch|Keyboard|DX|Colorsoft|Basic)[ A-Za-z0-9()]*", t)
                if mm: model = clean(mm.group(0).strip())
                return model, m.group(1), "/".join(p)
        return "", "", ""
    if reader.kind == "kobo":
        t = readf(os.path.join(root, ".kobo", "version"), 1024).strip()
        parts = t.split(",")
        if len(parts) >= 3 and VER_RE.search(parts[2]):     # parts[0] is the serial number: never shown or kept
            return "", VER_RE.search(parts[2]).group(1), ".kobo/version"
        return "", "", ""
    return "", "", ""

def update_files(reader):
    try: return [f for f in os.listdir(reader.root) if re.match(r"(?i)^update.*\.bin$", f) and not JB_FILE_RE.search(f)]
    except OSError: return []

def firmware_step(reader, ctx):
    model, ver, src = firmware_info(reader)
    if ver: say(f"  Software version on the {reader.name}: {ver}" + (f" ({model})" if model else ""))
    else: say(f"  The {reader.name} doesn't write its software version on its drive.")
    if reader.kind == "kindle":
        ups = update_files(reader)
        for u in ups:
            m = re.match(r"(?i)^update_kindle_(.*?)_?(\d+\.\d+[\d.]*)?\.bin$", u)
            hint = clean(m.group(1).replace("_", " ")) if m and m.group(1) else ""
            say(f"  An update file is already at the top level of the drive" + (f" (for: {hint})" if hint else "") + ".")
        if ctx.get("brief"):       # in the full run: the short version ('firmware' alone gives every step)
            say("  Newer official software: find your model on Amazon's page below, and copy the .bin file it gives you to the top")
            say("  of the Kindle's drive, next to the 'documents' folder. Then on the Kindle: Settings > Device Options > Advanced")
            say("  Options > 'Update Your Kindle'." + (" An update can switch off add-ons that didn't come from Amazon." if addon_units(reader) else ""))
            say(f"   {AMAZON_UPDATES}")
            return True
        say("  To see the exact model and version on the Kindle: Settings > Device Options > Device Info.")
        say("  To update it with Amazon's official software:")
        say(f"   1. Open Amazon's 'Kindle E-Reader Software Updates' page: {AMAZON_UPDATES}")
        say("      (or your country's Amazon site: Help > Kindle E-Reader Software Updates). Find your model, click")
        say("      'Download Software Update' and save the .bin file. Get it only from Amazon; Unbrick never downloads")
        say("      or hands out firmware.")
        say("   2. Copy the .bin to the top level of the Kindle drive, next to the 'documents' folder (not inside it).")
        say("      Wait until the copy has finished, then eject the Kindle.")
        say("   3. On the Kindle: Settings (or the three-dot menu > Settings) > Device Options > Advanced Options >")
        say("      'Update Your Kindle'. On older Kindles: Home > Menu > Settings > Menu > 'Update Your Kindle'.")
        say("   4. Keep it charging and don't press anything until it restarts by itself.")
        say("   If 'Update Your Kindle' is greyed out, the file is for a different model, isn't at the top level,")
        say("   or didn't finish copying.")
        if addon_units(reader):
            say("   An official update can switch off add-ons that were installed outside Amazon; their files stay on the drive.")
        say("   Kindle Scribe and the 2024 Kindles connect as a media device: on a Mac copy the file with Amazon's")
        say("   'Send to Kindle' app for Mac (or Android File Transfer / OpenMTP).")
    elif reader.kind == "kobo":
        say("  Kobo e-readers update themselves over Wi-Fi when you sync. To do it by hand, use Kobo's official guide:")
        say(f"   {KOBO_UPDATES}")
        say("   Download the update for your exact model from Kobo, unzip it, and copy what's inside into the hidden")
        say("   .kobo folder on the drive (turn on 'show hidden files'). Eject, and the Kobo installs it by itself.")
    else:
        say("  Get the software only from the maker's own website. For PocketBook: " + POCKETBOOK_UPDATES)
        say("   > choose your country > Support > your model > download the firmware. Copy SWUPDATE.BIN to the top level")
        say("   of the drive, eject, then follow the update steps in your model's manual (Settings > Software).")
    return True


# ---------------------------------------------------------------- step 6: put rescued books back

def putback(reader, ctx=None, rescue_dir=None):
    ctx = ctx or {}
    r = ctx.get("rescue")
    if rescue_dir:
        man = jload(os.path.join(rescue_dir, "rescue-manifest.json"))
        if not man: raise Stop(f"{clean(rescue_dir)} isn't an Unbrick rescue folder (no rescue-manifest.json).")
        r = {"dest": rescue_dir, "manifest": man}
    if not r:
        base = os.path.join(STICK, "Recovered")
        try:
            cands = sorted([os.path.join(base, d) for d in os.listdir(base) if d.startswith(reader.kind + "-")
                            and os.path.isfile(os.path.join(base, d, "rescue-manifest.json"))], key=os.path.getmtime)
        except OSError:
            cands = []
        if not cands: say("  There's no rescue copy to put back from."); return True
        r = {"dest": cands[-1], "manifest": jload(os.path.join(cands[-1], "rescue-manifest.json"))}
    man, dest = r["manifest"], r["dest"]
    still_there(reader)
    skip = ctx.get("quarantined", set())
    missing, differ = [], []
    for rel, m in man.get("files", {}).items():
        if rel in skip or any(rel.startswith(s + os.sep) for s in skip): continue      # we moved it on purpose
        t = inside(reader.root, rel)
        if not t: continue
        if not os.path.exists(t): missing.append(rel)
        elif m.get("bad_bytes", 0) == 0:
            try:
                if os.path.getsize(t) != m["size"] or sha256_file(t) != m["sha256"]: differ.append(rel)
            except OSError:
                differ.append(rel)
    if not missing and not differ:
        say("  Every rescued book is still on the e-reader, unchanged. Nothing to put back."); return True
    say(f"  {len(missing)} rescued file(s) are missing from the e-reader and {len(differ)} came back different "
        "(the drive repair can do that to damaged files).")
    for x in (missing + differ)[:10]: say(f"    {short(x)}", private=True)
    if not ask("Copy them back from the rescue copy? (anything replaced goes to quarantine first)", auto_ok=True):
        say(f"  Not copied. They're all in {dest}"); return True
    q = ctx.get("quarantine") or Quarantine(reader); ctx["quarantine"] = q
    ok = bad = 0
    todo = missing + differ
    for i, rel in enumerate(todo):
        if not present(reader):
            bad += len(todo) - i
            found("the e-reader was unplugged while books were going back; plug it in and run this step again.")
            break
        src, t = inside(dest, man["files"][rel].get("saved_as") or rel), inside(reader.root, rel)
        try:
            if not src or not t: raise OSError("outside")
            if lossy_name(rel): raise OSError("name can't be written on this computer")
            if rel in differ and not q.move(rel, "replaced by the rescued copy (this is the damaged version)"):
                bad += 1; continue
            os.makedirs(os.path.dirname(t), exist_ok=True)
            copy_checked(src, t, man["files"][rel]["sha256"])
            ok += 1
        except OSError:
            bad += 1
    if ok: fixed(f"{ok} rescued file(s) copied back to the e-reader and checked")
    if bad: found(f"{bad} file(s) couldn't be copied back (is the e-reader full?). They're safe in {dest}")
    return bad == 0


# ---------------------------------------------------------------- report, commands, main

def save_report():
    if not REPORT: return ""
    try:
        d = writable_dir(os.path.join(STICK, "Reports"), home_fallback("Reports"))
        name = os.path.join(d, f"e-reader-{time.strftime('%Y-%m-%d_%H%M%S')}.txt")
        with open(name, "w", encoding="utf-8", errors="replace") as f: f.write("\n".join(REPORT) + "\n")
        return os.path.relpath(name, STICK) if name.startswith(STICK) else name
    except (OSError, Stop):
        return ""

def need_reader(opts):
    reader, usb = pick_reader(opts.get("root"), opts.get("device"))
    if reader: return reader
    if usb:
        k = usb[0][1]
        say(f"  A {KIND_NAME.get(k, 'e-reader')} is plugged in, but its storage isn't open on this computer.")
        rc = unreadable(opts.get("device"), {})
        raise Stop("Fix that first, then run this again." if rc else "Run this again once the drive opens.")
    raise Stop("No e-reader found. Plug it in with a data cable (many cables only charge), unlock it and leave it on "
               "the home screen. If it's open as a folder Unbrick doesn't recognise, say where with --root <folder>.")

NEXT = ""        # the one line everything ends with
def next_step(reader, ctx):
    """What was found and the single best thing to do now."""
    me, name = ME, reader.name
    left, moved, safe = ctx.get("left", 0), ctx.get("moved", 0), (ctx.get("rescue") or {}).get("manifest", {}).get("verified")
    if ctx.get("fs_state") == "errors" and not ctx.get("repaired"):
        if MODE == "scan": return f"the {name}'s drive has errors. Press Fix: it copies your books off first."
        return (f"the {name}'s drive has errors" + (", and your books are safely copied" if safe else "") +
                f". To repair it, in a Terminal:  {'' if OS == 'windows' else 'sudo '}{me} checkdrive --yes-repair")
    if MODE == "scan" and left:
        return (f"{left} thing{'s' if left != 1 else ''} on the {name} can make it crash or freeze. Press Fix: it copies your books off, "
                "then moves them aside, and they can be put back.")
    restart = "hold its power button for 40 seconds to restart it" if reader.kind == "kindle" else "restart it"
    if moved: return f"eject the {name} and {restart}. If it behaves now, one of the things moved aside was the cause."
    if ctx.get("addon_suspects"): return f"an add-on changed since the {name} last worked. To find which one, in a Terminal:  {me} bisect start"
    unsure = " (its drive couldn't be checked for errors)" if ctx.get("fs_state") == "unknown" else ""
    return f"nothing found on the {name}'s drive that would make it crash{unsure}. If it still misbehaves, eject it and {restart}."

def cmd_detect(opts):
    global NEXT
    readers, usb = find_readers()
    for v, k, prod in usb:
        say(f"  On USB: {KIND_NAME.get(k)}" + (f" ({prod})" if prod and prod.lower() not in KIND_NAME.get(k, '').lower() else ""))
        if k == "kindle" and re.search(r"fire", prod or "", re.I):
            say("    That's a Fire tablet, not an e-reader. Use the phones and tablets tool for it.")
    for r in readers:
        say(f"  Storage: {r.describe()}  [{r.via}]")
        if r.kind != "kindle": say("    (not a Kindle: the general e-reader steps are used for it)")
    if usb and not readers:
        say("  The e-reader is on USB but its storage isn't open.")
        if OS == "mac" and any(k == "kindle" for _, k, _ in usb):
            say("  Kindle Scribe and the 2024 Kindles connect as a media device, which a Mac can't open by itself:")
            say("  use Amazon's 'Send to Kindle' app for Mac, or Android File Transfer / OpenMTP.")
        say("  If it's an older Kindle that used to open as a drive: run  kindle.py unreadable")
    if not usb and not readers: say("  No e-reader found.")
    if readers: NEXT = "press Fix. It copies your books off first, then checks the drive and moves aside what makes it crash."
    elif not usb: NEXT = "plug it in with a cable that carries data (many only charge), unlock it, leave it on the home screen and try again."
    return 0

def cmd_all(opts):
    global NEXT
    n = 7
    step(1, n, "Finding the e-reader")
    reader = need_reader(opts)
    say(f"  {reader.describe()}")
    if reader.kind not in ("kindle",): say(f"  It's not a Kindle, so the general e-reader steps are used.")
    ctx = {"brief": True}
    step(2, n, "Rescue first: copying books, notes and collections to the stick")
    if MODE == "scan":
        say("  (scan only: nothing is copied, and nothing on the e-reader is changed)")
    else:
        rescue(reader, ctx)
    still_there(reader)
    step(3, n, "Checking the e-reader's drive")
    checkdrive(reader, ctx)
    still_there(reader)
    step(4, n, "Clearing known troublemakers (moved to quarantine, never deleted)")
    clean_step(reader, ctx)
    still_there(reader)
    step(5, n, "Add-ons from a jailbreak")
    addons_step(reader, ctx)
    still_there(reader)
    step(6, n, "Software version and official updates")
    firmware_step(reader, ctx)
    still_there(reader)
    step(7, n, "Putting back anything that went missing")
    if ctx.get("rescue"): putback(reader, ctx)
    else: say("  (no rescue copy this time, so nothing to compare)")
    say("")
    q = ctx.get("quarantine")
    if q and q.moved():
        say(f"Everything moved can be put back with one command:  {ME} undo {q.session}")
    if addon_units(reader) and not jload(baseline_path(reader), None) and not ctx.get("addon_suspects") and MODE == "ask":
        if ask("Is the e-reader working normally right now? If so, Unbrick remembers its add-ons as known-good"):
            save_baseline(reader); fixed("known-good list of add-ons saved")
    NEXT = next_step(reader, ctx)
    return 0

def cmd_single(name, opts):
    reader = need_reader(opts)
    say(f"  {reader.describe()}")
    ctx = {}
    if name == "rescue":
        ok = rescue(reader, ctx); still_there(reader)
        return 0 if ok else 1
    if name == "checkdrive":
        if not opts.get("rescue_dir"):
            state, s = check_fs(reader)
            if state == "errors" and MODE != "scan":
                say("  A repair only runs straight after a checked rescue, so the rescue runs first:")
                rescue(reader, ctx)
        else:
            man = jload(os.path.join(opts["rescue_dir"], "rescue-manifest.json"))
            if man: ctx["rescue"] = {"dest": opts["rescue_dir"], "manifest": man}
        return 0 if checkdrive(reader, ctx) else 1
    if name == "clean": return 0 if clean_step(reader, ctx) else 1
    if name == "addons": return 0 if addons_step(reader, ctx) else 1
    if name == "firmware": return 0 if firmware_step(reader, ctx) else 1
    if name == "putback": return 0 if putback(reader, ctx, opts.get("rescue_dir")) else 1
    if name == "baseline":
        n = save_baseline(reader)
        fixed(f"known-good list saved ({n} add-on piece{'s' if n != 1 else ''})"); return 0
    return 2

def end_search_for(reader, session):
    """An add-on search that used this quarantine session can't go on once its items are back: stop it."""
    try: sp = bisect_state_path(reader)
    except Stop: return
    st = jload(sp, None)
    if isinstance(st, dict) and st.get("session") == session:
        try:
            os.replace(sp, sp[:-len(".bisect.json")] + ".bisect-ended.json")
            say("  (the add-on search that used it has been stopped)")
        except OSError:
            pass

def cmd_undo(opts, session=None):
    """undo            put back the newest session that still has things in quarantine
       undo <session>  that session;   undo all   every session that still has things in quarantine"""
    if session and session.lower() != "all" and (not SESSION_RE.match(session) or ".." in session):
        raise Stop(f"'{clean(session)[:40]}' isn't the name of a quarantine session. Run 'undo' alone for the latest one.")
    every = sessions()
    if session and session.lower() == "all":
        targets = [x for x in every if outstanding(x[3])]
        if not targets: raise Stop("There's nothing in quarantine to put back.")
    elif session:
        targets = [x for x in every if x[2] == session][-1:]
        if not targets: raise Stop(f"There's nothing in quarantine to put back for '{clean(session)}'.")
    else:
        left = [x for x in every if outstanding(x[3])]
        if not left: raise Stop("There's nothing in quarantine to put back.")
        targets = left[-1:]
    reader, _ = pick_reader(opts.get("root"), opts.get("device"))
    if not reader: raise Stop("Plug the e-reader in (or say where it is with --root) so things can go back onto it.")
    still_there(reader)
    rc = 0
    for made, base, name, log in reversed(targets):
        if log.get("label") and reader.label and log["label"] != reader.label and not opts.get("root"):
            say(f"  Skipped {name}: the e-reader plugged in now isn't the one those were taken from (say which with --root if you're sure).")
            rc = 1; continue
        q = Quarantine(reader, name, base=base)
        if not q.moved(): say(f"  Everything from {name} is already back."); continue
        done, bad = q.restore()
        end_search_for(reader, name)
        if done: fixed(f"{done} item(s) put back on the e-reader and checked")
        if bad:
            found(f"{bad} item(s) couldn't be put back; they're still safe in {q.dir if not q.dir.startswith(STICK) else os.path.relpath(q.dir, STICK)}")
            rc = 1
        if q.gone: break
    others = [x for x in sessions() if outstanding(x[3]) and x[2] not in {t[2] for t in targets}]
    if others:
        say(f"  {len(others)} other quarantine session(s) still hold items: {', '.join(x[2] for x in others[-5:])}")
        say(f"  Put those back too with:  {ME} undo all")
    return rc

def cmd_unreadable(opts):
    dev = opts.get("device")
    return unreadable(dev, {})

USAGE_CMDS = ("detect", "rescue", "checkdrive", "clean", "addons", "firmware", "putback", "baseline", "bisect",
              "undo", "unreadable", "onboard", "all")

def main(argv):
    if argv and argv[0] in ("-h", "--help", "help"):
        for line in __doc__.strip().splitlines()[2:]: say(line)
        return 0
    opts, pos, i = {}, [], 0
    while i < len(argv):
        a = argv[i]
        if a in ("--root", "--device", "--rescue-dir") and i + 1 < len(argv):
            opts[a[2:].replace("-", "_")] = argv[i + 1]; i += 2; continue
        if a.startswith("--"): FLAGS.add(a.lower())
        else: pos.append(a)
        i += 1
    for f in FLAGS - {"--yes-repair", "--all-addons"}: say(f"  (ignoring '{clean(f)[:30]}', which this tool doesn't use)")
    cmd = (pos[0].lower() if pos else "all")
    if cmd not in USAGE_CMDS:
        say(f"'{clean(cmd)[:30]}' isn't something this tool knows. It knows: {', '.join(USAGE_CMDS)}."); return 2
    say(f"Unbrick e-reader check, {time.strftime('%Y-%m-%d %H:%M')}" + (" (scan only: nothing will be changed)" if MODE == "scan" else ""))
    try:
        if cmd == "detect": return cmd_detect(opts)
        if cmd == "all": return cmd_all(opts)
        if cmd == "undo": return cmd_undo(opts, pos[1] if len(pos) > 1 else None)
        if cmd == "unreadable": return cmd_unreadable(opts)
        if cmd == "onboard":
            # put Unbrick ON the Kindle: a KUAL extension (only for Kindles that already run KUAL). Never jailbreaks anything.
            reader = need_reader(opts)
            if reader.kind != "kindle": raise Stop("Unbrick-on-the-reader is only for Kindles that already have KUAL.")
            if not os.path.isdir(os.path.join(reader.root, "extensions")):
                raise Stop("This Kindle has no KUAL extensions folder, so it can't run Unbrick itself. Everything else still works from the computer.")
            src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "devices-kindle", "extensions", "unbrick")
            if not os.path.isdir(src): raise Stop("The Kindle add-on isn't on this stick yet.")
            if MODE == "scan": say("  (scan only: would copy Unbrick into the Kindle's KUAL menu)"); return 0
            dst = os.path.join(reader.root, "extensions", "unbrick")
            old = Quarantine(reader)
            if os.path.isdir(dst) and not old.move(os.path.join("extensions", "unbrick"), "replaced by a newer Unbrick add-on"):
                raise Stop("The older Unbrick add-on on the Kindle couldn't be moved aside, so nothing was changed.")
            shutil.copytree(src, dst)
            if any(sha256_file(os.path.join(d, f)) != sha256_file(os.path.join(dst, os.path.relpath(os.path.join(d, f), src))) for d, _, fs in os.walk(src) for f in fs):
                raise Stop("The copy on the Kindle doesn't match (is it full or was it unplugged?). Run this again.")
            say(f"  {time.strftime('%H:%M:%S')} FIXED Unbrick is on the Kindle: eject it, open KUAL, and choose Unbrick.")
            say("  First thing to do there: 'Save a snapshot' while the Kindle works.")
            return 0
        if cmd == "bisect":
            reader = need_reader(opts)
            if MODE == "scan": say("  (scan only: the search moves add-ons, so it doesn't run)"); return 0
            return bisect_cmd(reader, (pos[1].lower() if len(pos) > 1 else "status"), "--all-addons" in FLAGS)
        if MODE == "scan" and cmd in ("rescue", "putback", "baseline"):
            say("  (scan only: this step changes things, so it doesn't run)"); return 0
        return cmd_single(cmd, opts)
    except Stop as e:
        say(str(e)); return 1
    finally:
        if NEXT: REPORT.append("Next step: " + NEXT)
        rep = save_report()
        if rep and cmd not in ("detect",): say(f"  Report saved: {rep}")
        if NEXT: say("Next step: " + NEXT)

def entry():
    try: sys.stdout.reconfigure(errors="replace")
    except Exception: pass
    try:
        rc = main(sys.argv[1:])
    except Stop as e:
        say(str(e)); rc = 1
    except KeyboardInterrupt:
        say(""); say("Stopped. Anything already moved is in quarantine and can be put back with 'undo'."); rc = 130
    except BrokenPipeError:
        rc = 0
    except MemoryError:
        say("This computer ran out of memory. Close other programs and try again."); rc = 1
    except OSError as e:
        if e.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)):
            why = "A drive is full (the stick, the e-reader or this computer)."
        elif e.errno in (errno.EROFS, errno.EACCES, errno.EPERM):
            why = "A drive is read-only or locked (the stick, the e-reader or this computer's folder)."
        else:
            why = "A drive stopped answering or disappeared (unplugged?)."
        say(f"{why} Unbrick stopped there; nothing more was changed. Anything already moved is in quarantine and "
            "can be put back with 'undo'."); rc = 1
    except Exception as e:
        say(f"Something unexpected went wrong ({type(e).__name__}). Nothing more was changed; anything already moved "
            "is in quarantine and can be put back with 'undo'. Check the e-reader is still plugged in and try again.")
        rc = 1
    try: sys.stdout.flush()
    except Exception: pass
    sys.exit(rc)

if __name__ == "__main__":
    entry()
