#!/usr/bin/env python3
"""Unbrick behaviour engine (Mac): catch brand-new malware by what it DOES, not by a known fingerprint.
  sudo python3 behaviour-mac.py <stick>                 watch (Live protection)
  python3 behaviour-mac.py <stick> --dry-run            watch and report, but never snapshot, freeze or touch the network
       options: --seconds N (stop after N s)  --watch DIR (watch DIR instead of the users' folders, repeatable)
                --no-clipboard  --state DIR
  sudo python3 behaviour-mac.py <stick> status          what is frozen, what network was switched off
  sudo python3 behaviour-mac.py <stick> resume <pid>    un-freeze a program
  sudo python3 behaviour-mac.py <stick> allow <pid|path>  trust a program: un-freeze it and never score it again
  sudo python3 behaviour-mac.py <stick> network-on      switch back on the network that LOCKDOWN switched off
  sudo python3 behaviour-mac.py <stick> end <pid>       end a frozen program for good (asks: type END)

Every program gets a score from what it does (points expire after 10 minutes):
  files in the users' folders rewritten into random-looking data or renamed en masse   60 (+30 each further burst)
  Time Machine snapshots / backups deleted                                             70
  new start-up entry (LaunchAgent/LaunchDaemon) pointing at it                         30
  unsigned program running from Downloads or a temp folder                             20
  script engine (shell, Python, AppleScript...) started by a browser, Mail or Office   40
  clipboard crypto address swapped for another one                                     25 to every new program + PROTECT
  new program using more than 80% CPU for over a minute                                20
  new program connecting out to the internet                                           15
"New" = first seen by Unbrick (not running when it was first started, and not part of macOS).

Escalation, protect first (the same steps as the Linux engine):
  30+  1 PROTECT  : Time Machine local snapshot right now (tmutil localsnapshot), its date recorded
  60+  2 FREEZE   : the program is suspended (SIGSTOP, never killed), its details and memory map saved to the stick
  90+  3 LOCKDOWN : all network off (Wi-Fi off with networksetup, other adapters down) and a notification
A Mac cannot stop a write BEFORE it happens: that needs Apple's Endpoint Security permission, which only signed,
Apple-approved apps get. Unbrick reacts within seconds instead, so the snapshot is what makes files safe.
macOS's firewall (pf) cannot block one program, so a frozen program's network is cut at step 3 (all network off).
Nothing is ever deleted and nothing is ever killed automatically. Standard library only.
"""
import os, sys, time, json, math, re, signal, subprocess, hashlib, ctypes, plistlib, threading, queue, pwd, collections, zlib

DRY = "--dry-run" in sys.argv
ME = os.getpid()
COMMANDS = ("watch", "status", "resume", "allow", "network-on", "end")
POINTS = dict(mass=60, mass_more=30, backup=70, persist=30, unsigned=20, script=40, clip=25, cpu=20, net=15)
LEVEL = dict(protect=30, freeze=60, lockdown=90)
WINDOW = 600          # points expire after 10 minutes
MASS_N, MASS_S = 12, 20   # 12 scrambled/renamed files within 20 s = mass rewrite
MASS_SLOW = 30            # ...or 30 within 10 minutes (ransomware that goes slowly to stay under the 20 s count)

def say(t): print(time.strftime("%H:%M:%S ") + t, flush=True)
def run(cmd, timeout=20, **k):
    try: return subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout, **k)
    except (OSError, subprocess.SubprocessError): return subprocess.CompletedProcess(cmd, 1, "", "")

HOMES = sorted(os.path.join("/Users", d) for d in (os.listdir("/Users") if os.path.isdir("/Users") else [])
               if not d.startswith(".") and d != "Shared" and os.path.isdir(os.path.join("/Users", d)))
if os.geteuid() != 0: HOMES = [os.path.expanduser("~")]
def tidy(p):  # never print user names: /Users/<name>/x -> ~/x
    return re.sub(r"^/Users/[^/]+", "~", p or "")

# ---------------------------------------------------------------- state (allow list, frozen, network, snapshots)
def state_dir(argv):
    if "--state" in argv: return argv[argv.index("--state") + 1]
    if os.geteuid() == 0: return "/Library/Application Support/Unbrick/behaviour"
    return os.path.expanduser("~/Library/Application Support/Unbrick/behaviour")

class State:
    def __init__(self, d):
        self.path = os.path.join(d, "state.json"); self.d = d; self.mtime = 0
        self.data = dict(allow=[], known=[], frozen={}, resumed={}, network_off=[], snapshots=[])
        self.load()
    def load(self):
        try:
            m = os.stat(self.path).st_mtime
            if m == self.mtime: return False
            self.data.update(json.load(open(self.path))); self.mtime = m; return True
        except (OSError, ValueError): return False
    def save(self):
        if DRY: return
        try:
            os.makedirs(self.d, mode=0o700, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f: json.dump(self.data, f, indent=1)
            os.chmod(tmp, 0o600); os.replace(tmp, self.path); self.mtime = os.stat(self.path).st_mtime
        except OSError: say("WARNING could not save Unbrick's notes on this Mac (disk full or read-only?): free some space and restart Live protection")

# ---------------------------------------------------------------- processes (libproc through ctypes, plus ps)
try:
    LIBPROC = ctypes.CDLL("/usr/lib/libproc.dylib")
except OSError:
    LIBPROC = None

def pidpath(pid):
    if not LIBPROC: return ""
    buf = ctypes.create_string_buffer(4096)
    return buf.value.decode(errors="replace") if LIBPROC.proc_pidpath(pid, buf, 4096) > 0 else ""

def rusage(pid):
    """(bytes written to disk so far, start time, CPU time of its ended child processes) or None.
    rusage_info_v2: 16-byte uuid then 64-bit counters."""
    if not LIBPROC: return None
    buf = (ctypes.c_uint64 * 40)()
    if LIBPROC.proc_pid_rusage(pid, 2, ctypes.byref(buf)) != 0: return None
    return buf[2 + 17], buf[2 + 8], buf[2 + 10] + buf[2 + 11]   # ri_diskio_byteswritten, ri_proc_start_abstime, ri_child_user+system_time

INTERP = re.compile(r"^(python[0-9.]*|bash|sh|zsh|dash|ksh|tcsh|csh|fish|perl[0-9.]*|ruby|node|osascript|php|tclsh|pwsh|lua|deno|bun)$", re.I)
PARENT_APPS = re.compile(r"/(Safari|Google Chrome|Firefox|Microsoft Edge|Brave Browser|Arc|Opera|Vivaldi|Chromium|Mail|"
                         r"Microsoft Word|Microsoft Excel|Microsoft PowerPoint|Microsoft Outlook|Microsoft OneNote)\.app/")
TERMINALS = re.compile(r"/(Terminal|iTerm|iTerm2|Warp|Alacritty|kitty|WezTerm|Ghostty|Visual Studio Code|Code)\.app/|/sshd$")
SAFE_NAMES = {"kernel_task", "launchd", "WindowServer", "loginwindow", "Finder", "Dock", "SystemUIServer", "mds", "mds_stores",
              "mdworker", "mdworker_shared", "backupd", "backupd-helper", "fseventsd", "cloudd", "bird", "photoanalysisd",
              "photolibraryd", "tmutil", "syspolicyd", "XProtect", "MRT", "softwareupdated", "installd", "trustd"}
PROTECTED_DIRS = ("/System/", "/usr/libexec/", "/usr/sbin/", "/sbin/", "/Library/Apple/")
SYSTEM_DIRS = PROTECTED_DIRS + ("/usr/bin/", "/bin/")      # all read-only (System Integrity Protection)
SELF = os.path.realpath(__file__)
BACKUP_DELETE = re.compile(r"\btmutil\s+(delete\w*|disable|thinlocalsnapshots|removedestination)\b|\bdiskutil\s+apfs\s+deleteSnapshot\b", re.I)
def clean(t, n=60): return re.sub(r"[^\w .+@-]", "_", t or "?")[:n]   # nothing a program names itself can fake a log line
TEMPISH = re.compile(r"^(/Users/[^/]+/Downloads/|/private/tmp/|/tmp/|/private/var/folders/|/var/folders/|/Users/Shared/)")

class Proc:
    __slots__ = ("pid", "ppid", "uid", "cpu", "args", "exe", "name", "ident", "seen", "start", "hot_since", "events", "level", "floor", "writes", "kids")
    def __init__(s, pid):
        s.pid = pid; s.seen = time.time(); s.events = []; s.level = 0; s.floor = 0; s.hot_since = None; s.start = None
        s.writes = collections.deque(maxlen=120); s.kids = collections.deque(maxlen=120)
    def score(s, now):
        s.events = [e for e in s.events if now - e[0] < WINDOW]
        return sum(e[1] for e in s.events)
    def has(s, kind): return any(e[2] == kind for e in s.events)

def identity(exe, args):
    """Who this is: the program, or for script engines the script it runs (so allowing python doesn't allow every script)."""
    name = os.path.basename(exe)
    if INTERP.match(name):
        rest = args.split()[1:]
        for i, a in enumerate(rest):
            if a in ("-c", "-e"): return exe + " " + a
            if not a.startswith("-"): return exe + " " + a
    return exe

def thread_ids(pid):
    """The thread numbers of a process (the number fs_usage prints after the program name)."""
    if not LIBPROC: return set()
    buf = (ctypes.c_uint64 * 1024)()
    n = LIBPROC.proc_pidinfo(pid, 28, ctypes.c_uint64(0), ctypes.byref(buf), ctypes.sizeof(buf))   # PROC_PIDLISTTHREADIDS
    return {buf[i] for i in range(max(0, n) // 8)}

def ps_table():
    out = {}
    r = run(["ps", "-axww", "-o", "pid=,ppid=,uid=,pcpu=,args="])
    for line in r.stdout.splitlines():
        f = line.split(None, 4)
        if len(f) < 5 or not f[0].isdigit(): continue
        out[int(f[0])] = (int(f[1]), int(f[2]), float(f[3].replace(",", ".")), f[4])
    return out

SIGN_CACHE = {}
def sign_class(path):
    """apple / developer / adhoc / unsigned / invalid / other (cached per file version)."""
    try: st = os.stat(path); key = (path, st.st_mtime_ns, st.st_size)
    except OSError: return "other"
    if key in SIGN_CACHE and (SIGN_CACHE[key][0] in ("apple", "developer") or time.time() - SIGN_CACHE[key][1] < 120):
        return SIGN_CACHE[key][0]
    e = run(["codesign", "-dvv", path], timeout=10).stderr
    if not e.strip(): return "other"          # codesign didn't answer in time: unknown, not "unsigned" (and asked again later)
    if "not signed at all" in e: c = "unsigned"
    elif "Signature=adhoc" in e: c = "adhoc"
    elif "Authority=Software Signing" in e or "Authority=Apple Mac OS Application Signing" in e: c = "apple"
    elif "Authority=Developer ID Application" in e: c = "developer"
    else: c = "other"
    if c in ("developer", "other", "adhoc"):
        v = run(["codesign", "--verify", path], timeout=15)
        if v.returncode != 0 and not v.stderr.strip(): return c if c != "developer" else "other"   # timed out: unknown
        if v.returncode != 0: c = "invalid"
    SIGN_CACHE[key] = (c, time.time()); return c   # a bad result is checked again after 2 minutes (an app mid-update)

def pearson(a, b):
    n = len(a)
    if n < 3: return 0.0
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a); vb = sum((y - mb) ** 2 for y in b)
    if not va or not vb: return 0.0
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb)

def sha256(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
        return h.hexdigest()
    except OSError: return ""

# ---------------------------------------------------------------- user folders: mass rewrites into random data
MAGIC = {".pdf": [(0, b"%PDF")], ".png": [(0, b"\x89PNG")], ".jpg": [(0, b"\xff\xd8\xff")], ".jpeg": [(0, b"\xff\xd8\xff")],
         ".gif": [(0, b"GIF8")], ".zip": [(0, b"PK")], ".docx": [(0, b"PK")], ".xlsx": [(0, b"PK")], ".pptx": [(0, b"PK")],
         ".pages": [(0, b"PK")], ".numbers": [(0, b"PK")], ".key": [(0, b"PK")], ".odt": [(0, b"PK")], ".epub": [(0, b"PK")],
         ".mp4": [(4, b"ftyp")], ".mov": [(4, b"ftyp"), (4, b"moov"), (4, b"wide"), (4, b"mdat")], ".m4a": [(4, b"ftyp")],
         ".heic": [(4, b"ftyp")], ".gz": [(0, b"\x1f\x8b")], ".tgz": [(0, b"\x1f\x8b")], ".7z": [(0, b"7z\xbc\xaf")],
         ".rar": [(0, b"Rar!")], ".dmg": [], ".xz": [(0, b"\xfd7zXZ")], ".bz2": [(0, b"BZh")], ".webp": [(0, b"RIFF")],
         ".mp3": [(0, b"ID3"), (0, b"\xff\xfb"), (0, b"\xff\xf3"), (0, b"\xff\xf2")], ".flac": [(0, b"fLaC")], ".ogg": [(0, b"OggS")],
         ".tif": [(0, b"II*"), (0, b"MM\x00*")], ".tiff": [(0, b"II*"), (0, b"MM\x00*")], ".psd": [(0, b"8BPS")],
         ".sqlite": [(0, b"SQLite format 3")], ".db": [(0, b"SQLite format 3")], ".jar": [(0, b"PK")], ".ipa": [(0, b"PK")],
         ".whl": [(0, b"PK")], ".apk": [(0, b"PK")], ".xpi": [(0, b"PK")], ".nupkg": [(0, b"PK")], ".vsix": [(0, b"PK")],
         ".ods": [(0, b"PK")], ".odp": [(0, b"PK")], ".sketch": [(0, b"PK")], ".kmz": [(0, b"PK")],
         ".mkv": [(0, b"\x1aE\xdf\xa3")], ".webm": [(0, b"\x1aE\xdf\xa3")], ".avi": [(0, b"RIFF")], ".wav": [(0, b"RIFF")],
         ".m4v": [(4, b"ftyp")], ".3gp": [(4, b"ftyp")], ".avif": [(4, b"ftyp")], ".cr3": [(4, b"ftyp")], ".m4b": [(4, b"ftyp")],
         ".wmv": [(0, b"0&\xb2u")], ".wma": [(0, b"0&\xb2u")], ".flv": [(0, b"FLV")], ".aiff": [(0, b"FORM")], ".aif": [(0, b"FORM")],
         ".doc": [(0, b"\xd0\xcf\x11\xe0")], ".xls": [(0, b"\xd0\xcf\x11\xe0")], ".ppt": [(0, b"\xd0\xcf\x11\xe0")],
         ".msg": [(0, b"\xd0\xcf\x11\xe0")], ".rtf": [(0, b"{\\rtf")], ".zst": [(0, b"\x28\xb5\x2f\xfd")],
         ".cr2": [(0, b"II*")], ".nef": [(0, b"MM\x00*"), (0, b"II*")], ".arw": [(0, b"II*")], ".dng": [(0, b"II*"), (0, b"MM\x00*")],
         ".raf": [(0, b"FUJIFILM")], ".orf": [(0, b"IIRO"), (0, b"IIRS"), (0, b"II*")], ".rw2": [(0, b"IIU")]}
TEXTISH = {".txt", ".csv", ".tsv", ".md", ".json", ".xml", ".html", ".htm", ".log", ".py", ".js", ".ts", ".c", ".h", ".cpp",
           ".java", ".swift", ".svg", ".tex", ".ini", ".yaml", ".yml", ".sql", ".eml", ".vcf", ".ics", ".sh", ".css", ".srt"}
KNOWN_EXT = set(MAGIC) | TEXTISH | {".bak", ".old", ".orig", ".tmp", ".heif", ".mpg", ".mpeg", ".ts", ".m2ts", ".nef", ".rtfd"}
NATURALLY_RANDOM = {".gpg", ".pgp", ".age", ".asc", ".bin", ".dat", ".dmg", ".sparseimage", ".iso", ".img", ".vmdk", ".qcow2",
                    ".aac", ".opus", ".woff2", ".pack", ".idx", ".keychain-db", ".cache", ".tmp", ".part", ".crdownload", ".download"}
SKIP_DIRS = {"Library", "node_modules", ".git", ".Trash", "__pycache__", "Quarantine", "Vault"}
SKIP_SUFFIX = (".photoslibrary", ".musiclibrary", ".tvlibrary", ".app", ".fcpbundle", ".logicx", ".imovielibrary", ".sparsebundle", ".git")

def entropy(b):
    if not b: return 0.0
    c = collections.Counter(b); n = len(b)
    return -sum(v / n * math.log2(v / n) for v in c.values())

DATALESS = 0x40000000   # SF_DATALESS: the file or folder lives in the cloud; touching its contents downloads it

def broken_inside(ext, b):
    """The file type header is right but what follows it isn't (ransomware that keeps the first bytes so the type
    check passes). Only for types whose second structure is easy and certain to check."""
    if ext == ".png":      # the first chunk's checksum (IHDR, or Apple's CgBI) must be right
        n = int.from_bytes(b[8:12], "big")
        return n > len(b) - 20 or b[16 + n:20 + n] != zlib.crc32(b[12:16 + n]).to_bytes(4, "big")
    if ext in (".jpg", ".jpeg"):
        if len(b) < 6 or b[3] < 0xe0 and b[3] not in (0xdb, 0xc0, 0xc2, 0xc4, 0xdd, 0xfe): return True
        n = 4 + int.from_bytes(b[4:6], "big")
        return n + 1 < len(b) and b[n] != 0xff
    if ext == ".pdf": return not re.search(rb"\d+\s+\d+\s+obj\s*(<<|\[)", b[:2048])     # the first object follows the header
    if MAGIC.get(ext) == [(0, b"PK")] and b[2:4] == b"\x03\x04":
        n = int.from_bytes(b[26:28], "little"); name = b[30:30 + n]
        return not (0 < n < 512 and all(32 <= c < 127 for c in name))
    return False

def scrambled(path):
    """Random-looking contents that its name says shouldn't be random (what encryption leaves behind)."""
    try:
        if os.lstat(path).st_flags & DATALESS: return False
        with open(path, "rb") as f: b = f.read(65536)
    except OSError: return False
    if len(b) < 512: return False
    ext = os.path.splitext(path)[1].lower()
    if ext in TEXTISH:   # a text file is never random anywhere: also catches encrypting only every few KB
        return any(entropy(b[i:i + 4096]) > (7.5 if len(b) - i >= 4096 else 7.0) for i in range(0, max(1, len(b) - 1023), 4096))
    if entropy(b) < (7.5 if len(b) >= 4096 else 7.0): return False
    if ext in NATURALLY_RANDOM: return False
    if ext in MAGIC:
        if not MAGIC[ext]: return False
        return not any(b[o:o + len(m)] == m for o, m in MAGIC[ext]) or broken_inside(ext, b)
    return True        # random data under an unknown name (x.docx.locked, x.encrypted, ...)

def encrypted_zip(path):
    """A zip whose entries are password-protected (Qlocker-style: files moved into a password zip)."""
    try:
        with open(path, "rb") as f: b = f.read(8)
    except OSError: return False
    return len(b) == 8 and b[:4] == b"PK\x03\x04" and b[6] & 1 == 1

class FileWatch(threading.Thread):
    """Polls modification times in the users' folders (FSEvents isn't reachable from the standard library)."""
    CAP = 250_000
    def __init__(self, roots, out):
        super().__init__(daemon=True); self.roots = roots; self.out = out; self.prev = None; self.blocked = set(); self.capped = False
    def walk(self):
        # Documents first (the roots are in order of importance): if there are too many files to watch them all, a
        # flood of junk files elsewhere can't push the important folders out
        cur = {}; stack = [r for r in reversed(self.roots) if os.path.isdir(r)]
        while stack and len(cur) < self.CAP:
            d = stack.pop()
            try: it = os.scandir(d)
            except PermissionError:
                if d in self.roots and d not in self.blocked:
                    self.blocked.add(d); self.out.put(("blocked", d))
                continue
            except OSError: continue
            with it:
                for e in it:
                    n = e.name
                    if n.startswith("."): continue
                    try:
                        if e.is_dir(follow_symlinks=False):
                            # a cloud placeholder (iCloud, Google Drive, OneDrive...) would be downloaded just by looking inside
                            if n not in SKIP_DIRS and not n.endswith(SKIP_SUFFIX) and not e.stat(follow_symlinks=False).st_flags & DATALESS:
                                stack.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            st = e.stat(follow_symlinks=False)
                            if not st.st_flags & DATALESS: cur[e.path] = (st.st_mtime_ns, st.st_size)
                    except OSError: pass
        return cur
    def run(self):
        try: self.watch()
        except Exception: self.out.put(("died", "the folder watch"))
    def watch(self):
        while True:
            t0 = time.time(); cur = self.walk()
            if self.prev is None:
                self.out.put(("baseline", len(cur)))
            else:
                new = [p for p in cur if p not in self.prev]
                changed = [p for p, v in cur.items() if p in self.prev and self.prev[p][0] != v[0]]
                gone = [p for p in self.prev if p not in cur]
                gone_set = set(gone); gone_stem = {os.path.splitext(p)[0] for p in gone}
                # an odd new ending in place of the old one counts by itself only for photos, documents and the like:
                # source files swap endings all day (a compiler, or app.js becoming app.tsx)
                gone_media = {s for s, x in map(os.path.splitext, gone) if x.lower() in MAGIC}
                renamed = {p for p in new if os.path.splitext(p)[0] in gone_set or os.path.splitext(p)[0] in gone_stem}
                hits, fresh, archives = [], [], []
                for p in list(dict.fromkeys(list(renamed) + changed + new))[:300]:
                    bad = cur.get(p, (0, 0))[1] >= 512 and scrambled(p)
                    ext = os.path.splitext(p)[1].lower()
                    if ext == ".zip" and encrypted_zip(p): archives.append(p)
                    # a changed file turned random; a renamed one counts if it turned random or got an odd new ending
                    # (photo.jpeg -> photo.jpg is a tidy-up, report.docx -> report.docx.locked is not)
                    odd = ext not in KNOWN_EXT and (os.path.splitext(p)[0] in gone_set or os.path.splitext(p)[0] in gone_media)
                    if (p in renamed and (bad or odd)) or (p not in renamed and p in self.prev and bad): hits.append(p)
                    elif bad: fresh.append(p)       # a brand-new random file: only suspicious if originals vanish
                if hits or fresh or gone or archives:
                    self.out.put(("files", time.time(), [(p, cur[p][1]) for p in hits], [(p, cur[p][1]) for p in fresh],
                                  gone, archives))
            if len(cur) >= self.CAP and not self.capped:
                self.capped = True; self.out.put(("capped", len(cur)))
            self.prev = cur
            time.sleep(max(5.0, (time.time() - t0) * 9))      # at most a tenth of the time: a big photo library takes seconds to list

# ---------------------------------------------------------------- clipboard: a crypto address swapped for another
ADDR = [("bitcoin", re.compile(r"^(bc1[a-z0-9]{25,62}|[13][a-km-zA-HJ-NP-Z1-9]{25,34})$")), ("ethereum", re.compile(r"^0x[a-fA-F0-9]{40}$")),
        ("monero", re.compile(r"^[48][0-9AB][1-9A-HJ-NP-Za-km-z]{93}$")), ("solana", re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")),
        ("litecoin", re.compile(r"^(ltc1[a-z0-9]{25,62}|[LM3][a-km-zA-HJ-NP-Z1-9]{26,33})$")), ("tron", re.compile(r"^T[1-9A-HJ-NP-Za-km-z]{33}$"))]
def addr_kind(t):
    t = t.strip()
    for k, r in ADDR:
        if r.match(t): return k
    return None

class ClipSwap:
    """Feed it clipboard text; returns the address type when an address was replaced by a different one within 3 s,
    or when the clipboard changed twice between two looks and now holds an address (a clipper swaps the address a
    split second after it is copied, far quicker than a once-a-second look can see: the change counter still shows it).
    Only a hash of the text is kept, never the text."""
    def __init__(s): s.last = None; s.looked = None
    def feed(s, text, now, count=None):
        """Call it at every look (count: the clipboard's change counter, if known)."""
        h = hashlib.sha256(text.encode(errors="replace")).hexdigest(); k = addr_kind(text)
        looked, s.looked = s.looked, (now, count)
        jumped = count is not None and looked and looked[1] is not None and count - looked[1] >= 2 and now - looked[0] <= 2.5
        if s.last and s.last[0] == h: return k if jumped else None   # same text, but copied and swapped again in between
        prev, s.last = s.last, (h, k, now)
        if not prev or not k: return None
        if prev[1] == k and now - prev[2] <= 3: return k
        return k if jumped else None

# the clipboard's text and its change counter in one look (osascript is part of macOS); pbpaste if that fails
CLIP_JS = ("ObjC.import('AppKit'); var pb = %s; pb.changeCount + '\\n' + (ObjC.unwrap(pb.stringForType($.NSPasteboardTypeString)) || '')")
def clipboard_reader():
    uid = os.stat("/dev/console").st_uid if os.path.exists("/dev/console") else os.getuid()
    lab = re.sub(r"[^\w-]", "", os.environ.get("UNBRICK_LAB_PASTEBOARD", ""))     # tests only: a private pasteboard, never the person's
    board = f"$.NSPasteboard.pasteboardWithName('{lab}')" if lab else "$.NSPasteboard.generalPasteboard"
    pre = ["launchctl", "asuser", str(uid), "sudo", "-u", pwd.getpwuid(uid).pw_name] if os.geteuid() == 0 and uid != 0 else []
    return pre + ["osascript", "-l", "JavaScript", "-e", CLIP_JS % board], pre + ["pbpaste"]

class ClipWatch(threading.Thread):
    def __init__(s, out):
        super().__init__(daemon=True); s.out = out; s.cmd, s.fallback = clipboard_reader(); s.sw = ClipSwap(); s.js_fails = 0
    def run(s):
        try: s.watch()
        except Exception: s.out.put(("died", "the clipboard watch"))
    def look(s):
        if s.js_fails < 3:      # after three failures in a row, plain pbpaste only (the 3 s rule still works)
            r = run(s.cmd, timeout=3)
            if r.returncode == 0 and r.stdout[:1].isdigit():
                s.js_fails = 0; n, _, t = r.stdout.partition("\n"); return int(n), t[:-1] if t.endswith("\n") else t
            s.js_fails += 1
        return None, run(s.fallback, timeout=3).stdout
    def watch(s):
        while True:
            n, t = s.look()
            k = s.sw.feed(t, time.time(), n)
            if k: s.out.put(("clip", k))
            time.sleep(1.0)

# ---------------------------------------------------------------- the engine
class Engine:
    def __init__(self, stick, roots, state, clipboard=True):
        self.stick = stick; self.roots = roots; self.st = state; self.q = queue.Queue()
        self.procs = {}; self.fbins = collections.deque(maxlen=200); self.global_events = []; self.global_level = 0
        self.last_snapshot = 0; self.snap_proc = None; self.locked_down = False; self.network_warned = False
        self.allow = set(state.data["allow"]); self.known = set(state.data["known"]); self.first_run = not self.known
        self.noted = set(); self.persist_seen = None; self.snaps = None; self.mass_armed = 0; self.slow_armed = 0; self.clipboard = clipboard
        self.hits = {}; self.fresh = {}; self.gone = {}; self.arch = {}; self.pending = None     # path -> (time, size): each file counts once
        self.parents = self.my_ancestors()
        self.qdir = os.path.join(stick, "Quarantine", "behaviour-mac")

    def my_ancestors(self):
        out = {ME}; p = os.getppid()
        t = ps_table()
        while p > 1 and p not in out: out.add(p); p = t.get(p, (1,))[0]
        return out

    # -- process table
    def refresh(self, now):
        t = ps_table()
        for pid in list(self.procs):
            if pid not in t: del self.procs[pid]
        for pid, (ppid, uid, cpu, args) in t.items():
            p = self.procs.get(pid); ru = rusage(pid)
            if p is not None and ru and p.start is not None and ru[1] != p.start: p = None      # the number was reused
            old = None
            if p is not None and args != p.args:
                exe = pidpath(pid) or args.split()[0]
                if exe != p.exe or identity(exe, args) != p.ident: old, p = p, None   # it turned into another program (exec)
                else: p.args = args
            if p is None:
                p = self.procs[pid] = Proc(pid); p.exe = pidpath(pid) or args.split()[0]; p.args = args
                p.ident = identity(p.exe, args)
                p.name = clean(os.path.basename(p.exe) + (" " + os.path.basename(p.ident[len(p.exe) + 1:]) if p.ident != p.exe else "")); p.ppid = ppid; p.uid = uid
                p.cpu = cpu
                if old:     # same process, new program: it keeps its points and its history, and is judged afresh
                    p.events, p.level, p.floor, p.writes, p.kids, p.start = old.events, old.level, old.floor, old.writes, old.kids, old.start
                self.on_new(p, t, now)
            p.ppid, p.cpu = ppid, cpu
            if ru: p.writes.append((now, ru[0])); p.start = ru[1]; p.kids.append((now, ru[2]))
            self.check_cpu(p, now)
        if self.first_run:
            self.known |= {p.ident for p in self.procs.values()}; self.first_run = False
            self.st.data["known"] = sorted(self.known); self.st.save()

    def is_new(self, p):
        return p.ident not in self.known and not p.exe.startswith(PROTECTED_DIRS + ("/usr/bin/", "/bin/"))

    def skip(self, p):
        # a macOS name only counts from macOS's own (read-only) folders: malware calling itself 'mdworker' is still scored;
        # and only this very script is skipped, not any program that merely mentions its name in its arguments
        return p.pid in self.parents or p.pid <= 1 or p.ident in self.allow or p.exe in self.allow \
            or (p.name in SAFE_NAMES and (p.exe.startswith(SYSTEM_DIRS) or not p.exe.startswith("/"))) \
            or (p.ident != p.exe and os.path.realpath(p.ident[len(p.exe) + 1:]) == SELF)

    def ancestors(self, p, table, n=4):
        out = []; pid = p.ppid
        while pid > 1 and len(out) < n:
            q = self.procs.get(pid)
            exe = q.exe if q else pidpath(pid)
            out.append((pid, exe)); pid = q.ppid if q else table.get(pid, (1,))[0]
        return out

    def add(self, p, kind, pts, why, now):
        if self.skip(p) or (kind != "mass" and p.has(kind)): return
        p.events.append((now, pts, kind, why)); score = p.score(now)
        if score < LEVEL["protect"]:       # a new app going online is everyday life: a quiet note, once per program, not a warning
            if (p.ident, kind) not in self.noted: self.noted.add((p.ident, kind)); say(f"noted: '{p.name}' (process {p.pid}) {why} (score {score}; nothing happens below {LEVEL['protect']})")
        else: say(f"WARNING '{p.name}' (process {p.pid}) {why} (+{pts}, score {score})")

    def on_new(self, p, table, now):
        if self.first_run: return
        self.check_backup_delete(p, table, now)
        if self.skip(p): return
        if TEMPISH.match(p.exe) and sign_class(p.exe) in ("unsigned", "adhoc", "invalid"):
            self.add(p, "unsigned", POINTS["unsigned"], "is an unsigned program running from Downloads or a temp folder", now)
        if INTERP.match(p.name):
            for _, exe in self.ancestors(p, table):
                m = PARENT_APPS.search(exe or "")
                if m: self.add(p, "script", POINTS["script"], f"is a script engine started by {m.group(1)}", now); break

    def check_backup_delete(self, p, table, now):
        if p.ppid in self.parents: return
        tool = os.path.basename(p.exe)       # only a program that can do it: searching for or editing the words is harmless
        if not BACKUP_DELETE.search(p.args) or not (tool in ("tmutil", "diskutil", "sudo") or INTERP.match(tool)): return
        chain = self.ancestors(p, table, 6)
        if any(TERMINALS.search(e or "") for _, e in chain):
            say("WARNING Time Machine backups are being deleted from a Terminal window: if that wasn't you, start Repair from the stick")
            return
        for pid, _ in chain[:2]:   # the program that ran the delete command, and the one that started that
            q = self.procs.get(pid)
            if q: self.add(q, "backup", POINTS["backup"], "deleted Time Machine backups", now)

    def check_cpu(self, p, now):
        if self.skip(p) or not self.is_new(p): return
        if p.cpu >= 80:
            p.hot_since = p.hot_since or now
            if now - p.hot_since >= 60: self.add(p, "cpu", POINTS["cpu"], "is a new program using the processor flat out for over a minute", now)
        else: p.hot_since = None

    # -- outbound connections from new programs
    def check_network(self, now):
        r = run(["lsof", "-nP", "-iTCP", "-sTCP:ESTABLISHED", "-Fpn"], timeout=15); pid = None
        for line in r.stdout.splitlines():
            if line.startswith("p"): pid = int(line[1:])
            elif line.startswith("n") and pid in self.procs and "->" in line:
                remote = line.split("->", 1)[1]
                if remote.startswith(("127.", "[::1]", "localhost")): continue
                p = self.procs[pid]
                if self.is_new(p): self.add(p, "net", POINTS["net"], "is a new program connecting out to the internet", now)

    # -- new start-up entries
    def persistence_dirs(self):
        return [os.path.join(h, "Library", "LaunchAgents") for h in HOMES] + ["/Library/LaunchAgents", "/Library/LaunchDaemons"]
    def check_persistence(self, now):
        cur = {}
        for d in self.persistence_dirs():
            try:
                for n in os.listdir(d):
                    if n.endswith(".plist"): cur[os.path.join(d, n)] = os.stat(os.path.join(d, n)).st_mtime_ns
            except OSError: pass
        if self.persist_seen is not None:
            for path in [p for p in cur if p not in self.persist_seen or cur[p] != self.persist_seen[p]]:
                prog = ""; rest = ""
                try:
                    with open(path, "rb") as f: pl = plistlib.load(f)
                    argv = [str(a) for a in pl.get("ProgramArguments") or [""]]
                    prog = str(pl.get("Program") or argv[0]); rest = " ".join(argv[1:])
                except Exception: pass
                say(f"WARNING new start-up entry {os.path.basename(path)} (runs {os.path.basename(prog) or 'an unknown program'})")
                hit = False
                for p in self.procs.values():
                    # an entry run by bash or Python is about its script, not about every bash and Python running now
                    if prog and (bool(rest) and p.args.endswith(" " + rest) if INTERP.match(os.path.basename(prog)) else p.exe == prog or prog in p.args.split()[:2]):
                        self.add(p, "persist", POINTS["persist"], "was set to start by itself at every log-in", now); hit = True
                if not hit and prog and TEMPISH.match(prog):
                    self.global_add(POINTS["persist"], "a start-up entry points into Downloads or a temp folder", now)
        self.persist_seen = cur

    # -- local snapshots disappearing (backups deleted)
    def check_snapshots(self, now):
        r = run(["tmutil", "listlocalsnapshotdates", "/"], timeout=15)
        if r.returncode != 0: return          # no answer (busy, timed out) is not the same as no snapshots
        cur = {l.strip()[:17] for l in r.stdout.splitlines() if re.match(r"\d{4}-\d{2}-\d{2}-\d{6}", l.strip())}
        # macOS itself removes snapshots once they are a day old (many at once after a night's sleep) or the disk fills up
        young = time.strftime("%Y-%m-%d-%H%M%S", time.localtime(now - 20 * 3600))
        lost = [s for s in (self.snaps or ()) if s not in cur and s > young]
        try: v = os.statvfs("/"); full = v.f_bavail < v.f_blocks * 0.1
        except OSError: full = False
        if len(lost) >= 2 and not full:
            self.global_add(POINTS["backup"], f"{len(lost)} recent Time Machine snapshots disappeared at once", now)
        self.snaps = cur

    def global_add(self, pts, why, now):
        self.global_events.append((now, pts)); say(f"WARNING {why} (+{pts})")

    # -- mass rewrites
    def counted(self, since):
        """Distinct files scrambled since a time: changed or renamed ones, plus brand-new random files only as far as
        originals vanished alongside them (a backup or a download writes new files but deletes nothing), plus every
        vanished file if a password zip appeared (files moved into an encrypted archive)."""
        hits = [v for v in self.hits.values() if v[0] >= since]
        fresh = sum(1 for v in self.fresh.values() if v[0] >= since)
        gone = sum(1 for v in self.gone.values() if v[0] >= since)
        arch = any(v[0] >= since for v in self.arch.values())
        explained = gone if arch else min(fresh, gone)
        return len(hits) + explained, sum(v[1] for v in hits) + sum(v[1] for v in self.fresh.values() if v[0] >= since)

    def on_files(self, ev, now):
        _, t, hits, fresh, gone, archives = ev
        before = self.counted(now - MASS_S)[0]
        for p, size in hits: self.hits.setdefault(p, (t, size)); self.fresh.pop(p, None)
        for p, size in fresh: self.fresh.setdefault(p, (t, size))
        for p in gone: self.gone.setdefault(p, (t, 0))
        for p in archives: self.arch[p] = (t, 0)
        for d in (self.hits, self.fresh, self.gone, self.arch):
            for p in [p for p, v in d.items() if now - v[0] > WINDOW]: del d[p]
        total, size = self.counted(now - MASS_S)
        if total > before: self.fbins.append((t, total - before))
        slow, slow_size = self.counted(now - WINDOW)
        if total < MASS_N: self.mass_armed = 0
        if slow < MASS_SLOW: self.slow_armed = 0
        if total >= MASS_N and total >= self.mass_armed:
            self.mass_armed = total + MASS_N; self.slow_armed = slow + MASS_SLOW      # one alert, not two, for the same files
            what = f"{total} files in your folders were rewritten into scrambled data or renamed in {MASS_S} s"
        elif slow >= MASS_SLOW and slow >= self.slow_armed:
            self.slow_armed = slow + MASS_SLOW; size = slow_size
            what = f"{slow} files in your folders were rewritten into scrambled data or renamed in the last {WINDOW // 60} minutes"
        else: return
        names = sorted({os.path.splitext(p)[1].lower()[:12] or "no extension" for p in list(self.hits)[-50:]})[:3]
        say(f"ALERT {what}" + (f" ({', '.join(names)})" if names else ""))
        self.protect("files are being scrambled", now)          # protect first: the snapshot starts before anything else
        who = self.writers(now, size)
        if who: self.blame(who, now)
        elif not self.pending: self.pending = (now, size)    # a program only seconds old has too little history: keep looking

    def blame(self, who, now):
        for p in who:
            first = not p.has("mass")
            self.add(p, "mass", POINTS["mass"] if first else POINTS["mass_more"],
                     "is rewriting files in your folders" if first else "is still rewriting files", now)

    def follow_up(self, now):
        """Keep trying to find who scrambled the files for 30 s; only then count it against nobody in particular."""
        if not self.pending: return
        t, size = self.pending
        who = self.writers(now, size)
        if who: self.pending = None; self.blame(who, now)
        elif now - t > 30:
            self.pending = None; self.global_add(POINTS["mass"], "no program could be pinned down for it", now)

    def inside(self, path): return any(path == r or path.startswith(r + "/") for r in self.roots)

    def writers(self, now, size):
        """Who did it. Best evidence first:
          1. (administrator only) fs_usage: which programs are touching files in the watched folders right now
          2. lsof: which programs have one of the scrambled files, or a file next to them, open for writing
             (not merely a document open to read, or a Terminal sitting in that folder)
          3. a program whose disk writing rises and falls with the scrambling, second by second, and adds up to
             about the size of the scrambled files (Chrome or a cloud drive writing a lot at the same time don't match)
          4. a program whose short-lived child processes come and go with the scrambling (one process per file)
        Parts of macOS are never blamed (a VM or Spotlight writes a lot, but can't be frozen safely anyway)."""
        cand = lambda p: p and not self.skip(p) and not p.exe.startswith(PROTECTED_DIRS)
        hits = collections.Counter(); why = collections.defaultdict(list)
        recent = {p for p, v in self.hits.items() if now - v[0] <= MASS_S} | {p for p, v in self.fresh.items() if now - v[0] <= MASS_S}
        dirs = {os.path.dirname(p) for p in recent}
        if os.geteuid() == 0:
            r = run(["fs_usage", "-w", "-f", "filesys", "-t", "2"], timeout=10)
            threads = {}
            for line in r.stdout.splitlines():
                m = re.search(r".*\s(/\S.*?)\s+[\d.]+\s*W?\s+(.+)\.(\d+)$", line)   # the last path (WrData lines start with /dev/diskN)
                if not m or not self.inside(m.group(1).strip()): continue
                cmd, tid = m.group(2).strip()[:16], int(m.group(3))
                same = [p for p in self.procs.values() if os.path.basename(p.exe)[:16] == cmd or p.name[:16] == clean(cmd)]
                # fs_usage names the program ("Python", "node", "bash"), not the process: many can share a name, so the
                # thread number says which one it was
                mine = [p for p in same if tid in threads.setdefault(p.pid, thread_ids(p.pid))] if len(same) > 1 else same
                for p in mine or same: hits[p.pid] += 3 / len(mine or same)
                for p in mine or same: why[p.pid].append("fs_usage")
        pid = fd = mode = None
        for line in run(["lsof", "-nP", "-w", "-Fpfan"], timeout=20).stdout.splitlines():
            k, v = line[:1], line[1:]
            if k == "p": pid = int(v); fd = mode = None
            elif k == "f": fd = v
            elif k == "a": mode = v
            elif k == "n" and fd and fd[:1].isdigit():
                if v in recent: hits[pid] += 3; why[pid].append("open")
                elif mode in ("w", "u") and os.path.dirname(v) in dirs: hits[pid] += 1.5; why[pid].append("open nearby")
        secs = range(int(now) - 30, int(now) + 1)
        fb = collections.Counter()
        for t, n in self.fbins: fb[int(t)] += n
        files = [fb[x] for x in secs]
        def series(samples):
            b = collections.Counter()
            for (t0, c0), (t1, c1) in zip(samples, list(samples)[1:]): b[int(t1)] += max(0, c1 - c0)
            return [b[x] for x in secs]
        # rising and falling together means something only over several seconds: with one burst of files, any program
        # that happened to write once at that moment would "match" perfectly
        enough = sum(1 for x in files if x) >= 3
        for p in self.procs.values():
            if len(p.writes) < 5 or not cand(p) or not enough: continue
            w = series(p.writes)
            # enough writing to matter, and not wildly more than the scrambled files (a VM or a big download writing GBs);
            # no lower limit from their size: ransomware that encrypts only the first KBs of each file writes little
            if sum(w) >= 50_000 and sum(w) <= max(size, 1) * 20 and sum(1 for x in w if x) >= 2:
                r = max(pearson(w[:len(w) - lag], files[lag:]) for lag in range(4))
                if r >= 0.6: hits[p.pid] += 2 * r; why[p.pid].append(f"writes r={r:.2f} x{sum(w) / max(size, 1):.1f}")
            k = series(p.kids)
            if sum(1 for x in k if x) >= 3:
                r = max(pearson(k[:len(k) - lag], files[lag:]) for lag in range(4))
                if r >= 0.75: hits[p.pid] += 2 * r; why[p.pid].append(f"child processes r={r:.2f}")
        for pid in list(hits):   # tie-breaks between programs with real evidence: a new or unsigned program is the likelier culprit
            p = self.procs.get(pid)
            if not p or hits[pid] < 1.2: continue
            if self.is_new(p): hits[pid] += 0.5
            if sign_class(p.exe) in ("unsigned", "adhoc", "invalid"): hits[pid] += 0.5
        if os.environ.get("UNBRICK_DEBUG"):
            for pid, h in hits.most_common(6): say(f"debug candidate {self.procs[pid].name if pid in self.procs else pid}: {h:.2f} {why[pid]}")
        ranked = [(self.procs.get(pid), h) for pid, h in hits.most_common() if h >= 1.5]
        ranked = [(p, h) for p, h in ranked if cand(p)]
        if len(ranked) > 1 and ranked[0][1] >= 1.5 * ranked[1][1]: ranked = ranked[:1]
        return [p for p, _ in ranked[:2]]

    # -- escalation
    def escalate(self, now):
        gscore = sum(pts for t, pts in self.global_events if now - t < WINDOW)
        if gscore >= LEVEL["protect"]: self.protect("something on this Mac is behaving like malware", now)
        if gscore >= LEVEL["lockdown"] and not self.locked_down: self.lockdown("several malware-like actions with no single program to blame")
        for p in list(self.procs.values()):
            s = p.score(now)
            if s < LEVEL["protect"] or self.skip(p): continue
            if p.level < 1: p.level = 1; self.protect(f"'{p.name}' (process {p.pid}) is behaving like malware", now)
            if s >= max(LEVEL["freeze"], p.floor) and p.level < 2:
                p.level = 2; self.protect(f"'{p.name}' is about to be frozen", now); self.freeze(p, now)
            if s >= max(LEVEL["lockdown"], p.floor + 30) and p.level < 3:
                p.level = 3; self.lockdown(f"'{p.name}' (process {p.pid}) scored {s}")

    def protect(self, why, now):
        """Step 1: a Time Machine local snapshot. Started without waiting, so the freeze isn't delayed."""
        if now - self.last_snapshot < 600: return
        self.last_snapshot = now
        if DRY: say(f"DRY-RUN would take a Time Machine snapshot now ({why})"); return
        say(f"ALERT {why}: taking a snapshot of the whole disk")
        try: self.snap_proc = subprocess.Popen(["tmutil", "localsnapshot"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        except OSError: say("WARNING could not take a snapshot (tmutil missing): copy important files to the stick now")

    def snapshot_done(self):
        if not self.snap_proc or self.snap_proc.poll() is None: return
        out = self.snap_proc.stdout.read() or ""; self.snap_proc = None
        m = re.search(r"(\d{4}-\d{2}-\d{2}-\d{6})", out)
        if m:
            self.st.data["snapshots"].append(m.group(1)); self.st.save()
            say(f"FIXED snapshot {m.group(1)} taken: files can be put back from it (Time Machine > Browse, or 'Repair' on the stick)")
        else:
            say("WARNING the snapshot didn't work (needs Live protection to run as administrator): copy important files to the stick now")

    def freeze(self, p, now):
        """Step 2: suspend (never kill) and save what can be saved."""
        if p.exe.startswith(PROTECTED_DIRS):
            say(f"WARNING '{p.name}' is part of macOS and can't be frozen safely: cutting the network instead")
            self.lockdown(f"'{p.name}' could not be frozen"); return
        if DRY:
            say(f"DRY-RUN would freeze '{p.name}' (process {p.pid}), save its details and memory map, and cut the network at step 3"); return
        try: os.kill(p.pid, signal.SIGSTOP)
        except ProcessLookupError: say(f"'{p.name}' already ended"); return
        except PermissionError:
            say(f"WARNING not allowed to freeze '{p.name}' (Live protection needs administrator rights): cutting the network instead")
            self.lockdown(f"'{p.name}' could not be frozen"); return
        stat = run(["ps", "-o", "stat=", "-p", str(p.pid)]).stdout.strip()
        if "T" not in stat: say(f"WARNING '{p.name}' did not stop: cutting the network"); self.lockdown("freeze failed"); return
        self.st.data["frozen"][str(p.pid)] = dict(name=p.name, ident=tidy(p.ident), exe=p.exe, start=p.start, since=now)
        self.st.save()
        say(f"FIXED froze '{p.name}' (process {p.pid}): it can't do anything more. Nothing was deleted. "
            f"Allow it: behaviour-mac.py allow {p.pid}")
        self.save_evidence(p)
        if not self.network_warned:
            self.network_warned = True
            say("macOS can't block the network for one program: if it scores higher, all network goes off (step 3)")
        notify(f"Unbrick froze '{p.name}': it was behaving like malware. Nothing was deleted.")

    def save_evidence(self, p):
        d = os.path.join(self.qdir, time.strftime("%Y%m%d-%H%M%S") + f"-{re.sub(r'[^A-Za-z0-9._-]', '_', p.name)}-{p.pid}")
        try: os.makedirs(d, exist_ok=True)
        except OSError: say("WARNING the stick is full or read-only: the frozen program's details were not saved"); return
        script = p.ident[len(p.exe) + 1:] if p.ident != p.exe else ""
        info = dict(name=p.name, pid=p.pid, program=tidy(p.exe), runs=tidy(script), program_sha256=sha256(p.exe),
                    script_sha256=sha256(script) if script and os.path.isfile(script) else "", signature=sign_class(p.exe),
                    reasons=[e[3] for e in p.events], parents=[os.path.basename(e or "?") for _, e in self.ancestors(p, {}, 6)])
        try:
            with open(os.path.join(d, "details.json"), "w") as f: json.dump(info, f, indent=1)
        except OSError: pass
        # memory: macOS only gives a map and stack samples (no raw memory) and refuses even that for Apple's own programs
        ok = 0
        for cmd, fn in ((["vmmap", "-summary", str(p.pid)], "memory-map.txt"), (["sample", str(p.pid), "1", "-mayDie"], "sample.txt")):
            r = run(cmd, timeout=30)
            if r.returncode == 0 and r.stdout.strip():
                with open(os.path.join(d, fn), "w") as f: f.write(r.stdout)
                ok += 1
        say("saved its details" + (" and memory map" if ok else " (macOS refused to show its memory: Apple protects its own programs)")
            + " to the stick's Quarantine folder")

    def lockdown(self, why):
        """Step 3: all network off, and tell the person."""
        if self.locked_down: return
        self.locked_down = True
        if DRY: say(f"DRY-RUN would switch ALL network off and show a warning ({why})"); return
        say(f"ALERT {why}: switching all network off so nothing can spread or be sent out")
        off = network_off()
        # keep what an earlier lockdown switched off, or 'network-on' could never bring it back
        self.st.data["network_off"] = [x for x in self.st.data["network_off"] if x not in off] + off; self.st.save()
        say(f"FIXED network off ({len(off)} connection(s)). Turn it back on: behaviour-mac.py network-on" if off
            else "WARNING could not switch the network off: unplug the cable / turn Wi-Fi off by hand now")
        notify("Unbrick cut the network: something is behaving like ransomware or spyware. Don't restart until you've run Repair.")

    def reload(self, now):
        if not self.st.load(): return
        self.allow = set(self.st.data["allow"])
        for pid, t in list(self.st.data.get("resumed", {}).items()):
            p = self.procs.get(int(pid))
            if p and p.level >= 2: p.floor = p.score(now) + 30; p.level = 1   # needs fresh evidence to be frozen again
        if not self.st.data["network_off"]: self.locked_down = False

    def loop(self, seconds):
        fw = FileWatch(self.roots, self.q); fw.start()
        if self.clipboard: ClipWatch(self.q).start()
        say(f"behaviour watch on: {len(self.roots)} folder(s), every program, start-up entries, backups"
            + (", clipboard" if self.clipboard else "") + (" (DRY-RUN: nothing will be changed)" if DRY else ""))
        say("note: a Mac can't block a write before it happens without Apple's Endpoint Security permission: Unbrick reacts within seconds and snapshots first")
        t0 = time.time(); tick = 0
        while not seconds or time.time() - t0 < seconds:
            now = time.time(); tick += 1
            self.refresh(now)
            while True:
                try: ev = self.q.get_nowait()
                except queue.Empty: break
                if ev[0] == "files": self.on_files(ev, now)
                elif ev[0] == "capped": say(f"WARNING there are too many files to watch them all ({ev[1]}): Documents, Desktop and Pictures are watched first")
                elif ev[0] == "baseline": say(f"watching {ev[1]} files in your folders")
                elif ev[0] == "blocked": say(f"WARNING macOS won't let Unbrick see {tidy(ev[1])}: give it Full Disk Access (System Settings > Privacy & Security)")
                elif ev[0] == "died": say(f"WARNING {ev[1]} stopped: start Live protection again")
                elif ev[0] == "clip":
                    say(f"ALERT a copied {ev[1]} address was swapped for a different one: check the address before you pay anything")
                    self.global_add(LEVEL["protect"], "clipboard rewriting", now)
                    for p in self.procs.values():
                        if self.is_new(p) and not self.skip(p): self.add(p, "clip", POINTS["clip"], "was running when the clipboard was rewritten", now)
            if tick % 15 == 1: self.check_network(now)
            if tick % 5 == 1: self.check_persistence(now); self.reload(now)
            if tick % 60 == 1: self.check_snapshots(now)
            if tick % 600 == 0:   # programs that behaved for an hour become known
                self.known |= {p.ident for p in self.procs.values() if now - p.seen > 3600 and not p.events}
                self.st.data["known"] = sorted(self.known); self.st.save()
            if tick % 2 == 0: self.follow_up(now)
            self.escalate(now); self.snapshot_done()
            took = time.time() - now; time.sleep(max(1.0 - took, took * 4))      # never more than a fifth of one core, however slow the Mac
        say("behaviour watch stopped")

# ---------------------------------------------------------------- network and notifications
def hardware_ports():
    out = []; port = None
    for line in run(["networksetup", "-listallhardwareports"]).stdout.splitlines():
        if line.startswith("Hardware Port:"): port = line.split(":", 1)[1].strip()
        elif line.startswith("Device:") and port: out.append((port, line.split(":", 1)[1].strip())); port = None
    return out

def network_off():
    off = []
    for port, dev in hardware_ports():
        if port in ("Wi-Fi", "AirPort"):
            if "On" in run(["networksetup", "-getairportpower", dev]).stdout and run(["networksetup", "-setairportpower", dev, "off"]).returncode == 0:
                off.append(dict(kind="wifi", dev=dev))
        elif "status: active" in run(["ifconfig", dev]).stdout and run(["ifconfig", dev, "down"]).returncode == 0:
            off.append(dict(kind="if", dev=dev))
    return off

def notify(msg):
    if DRY: return
    msg = re.sub(r'["\\]', "", msg)
    script = f'display notification "{msg}" with title "Unbrick" sound name "Basso"'
    uid = os.stat("/dev/console").st_uid if os.path.exists("/dev/console") else os.getuid()
    if os.geteuid() == 0 and uid != 0:
        run(["launchctl", "asuser", str(uid), "sudo", "-u", pwd.getpwuid(uid).pw_name, "osascript", "-e", script])
    else: run(["osascript", "-e", script])

# ---------------------------------------------------------------- commands
def frozen_ok(st, pid):
    """Is this pid still the program we froze (not a new program that reused the number)?"""
    f = st.data["frozen"].get(str(pid))
    if not f: return None
    ru = rusage(pid)
    if not ru or (f.get("start") and ru[1] != f["start"]): st.data["frozen"].pop(str(pid), None); st.save(); return None
    return f

def cmd(argv, st):
    c = argv[0]; arg = argv[1] if len(argv) > 1 else ""
    if c == "status":
        for pid, f in st.data["frozen"].items():
            print(f"frozen: '{f['name']}' (process {pid}) since {time.strftime('%H:%M', time.localtime(f['since']))}")
        if st.data["network_off"]: print(f"network switched off by Unbrick: {', '.join(x['dev'] for x in st.data['network_off'])}")
        if st.data["snapshots"]: print(f"snapshots taken: {', '.join(st.data['snapshots'][-5:])}")
        if not (st.data["frozen"] or st.data["network_off"]): print("nothing frozen, network untouched")
        return 0
    if c == "network-on":
        was = st.data["network_off"]
        left = [x for x in was if run(["networksetup", "-setairportpower", x["dev"], "on"] if x["kind"] == "wifi" else ["ifconfig", x["dev"], "up"]).returncode != 0]
        n = len(was) - len(left); st.data["network_off"] = left; st.save()
        if left: say(f"WARNING {len(left)} connection(s) could not be switched back on ({', '.join(x['dev'] for x in left)}): run this as administrator, or switch Wi-Fi on from the menu bar and restart the Mac"); return 1
        say(f"FIXED network back on ({n} connection(s))" if n else "network was not switched off by Unbrick"); return 0
    if c in ("resume", "end", "allow") and not arg:
        say(f"WARNING say which program: behaviour-mac.py {c} <process number>"); return 1
    if c == "allow" and not arg.isdigit():
        st.data["allow"] = sorted(set(st.data["allow"]) | {arg}); st.save()
        say(f"FIXED {os.path.basename(arg)} allowed: Live protection won't score it again"); return 0
    pid = int(arg) if arg.isdigit() else -1
    f = frozen_ok(st, pid)
    if c == "allow":
        exe = pidpath(pid)
        if not exe and not f: say(f"WARNING no program with number {pid} is running: check the number with 'status'"); return 1
        args = run(["ps", "-ww", "-o", "args=", "-p", str(pid)]).stdout.strip()
        ident = identity(exe, args) if exe else f["exe"]
        st.data["allow"] = sorted(set(st.data["allow"]) | {ident}); st.save()
        say(f"FIXED '{os.path.basename(exe or f['exe'])}' allowed: Live protection won't score it again")
        c = "resume"
        if not f: return 0
    if c == "resume":
        if not f: say(f"WARNING process {pid} isn't frozen by Unbrick: check the number with 'status'"); return 1
        try: os.kill(pid, signal.SIGCONT)
        except OSError: say("WARNING could not resume it (it has ended, or this needs administrator rights)"); return 1
        st.data["frozen"].pop(str(pid), None); st.data.setdefault("resumed", {})[str(pid)] = time.time(); st.save()
        say(f"FIXED '{f['name']}' (process {pid}) is running again"); return 0
    if c == "end":
        if not f: say(f"WARNING process {pid} isn't frozen by Unbrick: nothing was ended"); return 1
        print(f"End '{f['name']}' (process {pid}) for good? Its files stay where they are. Type END to confirm: ", end="", flush=True)
        if sys.stdin.readline().strip() != "END": say("nothing was ended"); return 0
        try: os.kill(pid, signal.SIGKILL)
        except OSError: say("WARNING could not end it (it may already have ended)"); return 1
        st.data["frozen"].pop(str(pid), None); st.save(); say(f"FIXED ended '{f['name']}' (process {pid})"); return 0
    return 1

def main():
    argv = sys.argv[1:]; opts = {"--seconds": 0, "--state": None}; watch = []; clipboard = False; pos = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--seconds", "--state") and i + 1 < len(argv): opts[a] = argv[i + 1]; i += 2; continue
        if a == "--watch" and i + 1 < len(argv): watch.append(os.path.realpath(argv[i + 1])); i += 2; continue
        if a == "--clipboard": clipboard = True        # off unless asked for: it starts a program every second, too much for an old Mac
        elif a == "--no-clipboard": clipboard = False
        elif a != "--dry-run": pos.append(a)
        i += 1
    stick = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if pos and pos[0] not in COMMANDS: stick = pos.pop(0)
    st = State(state_dir(argv))
    if pos and pos[0] != "watch": return cmd(pos, st)
    if os.geteuid() != 0 and not DRY:
        say("WARNING Live protection needs administrator rights to snapshot, freeze and cut the network: start it from the Unbrick app")
        return 1
    roots = watch or [os.path.join(h, f) for h in HOMES for f in ("Documents", "Desktop", "Pictures", "Downloads", "Movies", "Music")]
    try: seconds = float(opts["--seconds"])
    except ValueError: seconds = 0
    if not DRY: os.nice(10)       # the person's own programs come first
    Engine(stick, roots, st, clipboard).loop(seconds)
    return 0

if __name__ == "__main__":
    try: sys.exit(main())
    except KeyboardInterrupt: say("behaviour watch stopped"); sys.exit(0)
    except Exception:
        if os.environ.get("UNBRICK_DEBUG"): raise          # developers only; users never see a traceback
        say("WARNING behaviour watch stopped unexpectedly: start Live protection again, and if it keeps stopping restart the Mac")
        sys.exit(1)
