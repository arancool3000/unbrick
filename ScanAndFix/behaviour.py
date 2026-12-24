#!/usr/bin/env python3
"""Unbrick behaviour guard (Linux / Raspberry Pi, as root): catches brand-new malware by what it does.
  sudo python3 behaviour.py watch [home ...]   watch running programs (default: every home folder)
  sudo python3 behaviour.py status             what it has seen and done
  sudo python3 behaviour.py resume <pid>       let a frozen program run again
  sudo python3 behaviour.py allow <path>       never act on this program (or a folder of programs)
  sudo python3 behaviour.py network-on         switch the network back on after a lockdown

Antivirus fingerprints can't see malware nobody has seen before; behaviour gives it away the first time.
Every program gets points for what it does (points fade with a half-life of 60 s):
  files rewritten into scrambled data or renamed to a new ending, a ransom note in several folders;
  saved passwords / cookies read by something that isn't the browser; new start-up entries (crontab, systemd
  units, shell start files, /etc/ld.so.preload, authorized_keys) soon after the program first ran;
  programs started from /tmp, Downloads, /dev/shm or from a deleted file; a shell started by a browser or
  document viewer; an unknown program keeping the processor over 90% busy (miner); an internet connection
  from a program seen for the first time; clipboard rewriting loops.
Programs installed by the package manager (unchanged since install) are trusted for content signals.
Then, protect first:
  1 PROTECT   snapshot (btrfs / LVM) and copy every file the suspect opens BEFORE it can change it
              (fanotify permission events; fallback: inotify + copies of untouched files, newest first)
  2 FREEZE    SIGSTOP it and its children (plus a frozen cgroup), save its memory and look for keys
              (memcatch.py), block its network (nftables)
  3 LOCKDOWN  every network interface down except loopback, everyone logged in is warned
It never kills and never deletes. It never acts on init/systemd, the display server, sshd, your shell,
apt/dpkg mid-install, or anything allowed. An installer (or ansible) run from a terminal does what malware also does
(runs from /tmp, goes online, adds a service): that gets one warning, and is only frozen once it does real harm.
Decisions are kept in /var/lib/unbrick/behaviour.json.
Standard library only.
"""
import os, sys, re, json, time, stat, struct, signal, select, socket, shutil, threading, queue, subprocess
import ctypes, fcntl, math, pwd, collections, hashlib, shlex

HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
STATE_DIR = os.environ.get("UNBRICK_STATE_DIR") or "/var/lib/unbrick"; STATE = os.path.join(STATE_DIR, "behaviour.json")
PRECOPY = os.path.join(STATE_DIR, "precopies"); MEMDIR = os.path.join(STATE_DIR, "memory")
MYPID = os.getpid(); ME = "sudo python3 " + shlex.quote(os.path.abspath(__file__))      # commands we show must work when pasted
HALF_LIFE, PROTECT_AT, FREEZE_AT, NEW_WINDOW = 60.0, 40, 80, 600
NO_FAN = os.environ.get("UNBRICK_NO_FANOTIFY", "")            # "perm" or "all": lab switch to test the fallbacks
KEEP_IF = set(filter(None, os.environ.get("UNBRICK_LOCKDOWN_KEEP", "").split(",")))   # lab only: interfaces a lockdown leaves up
DEBUG = os.environ.get("UNBRICK_DEBUG") == "1"                  # also print every point given (lab / tuning)
ONLY_ENV = os.environ.get("UNBRICK_ONLY_ENV", "").encode()       # lab only: act only on processes carrying this variable
TABLE = "unbrick_behaviour"                                      # nftables table of this guard

SHELLS = {"bash", "sh", "dash", "zsh", "ksh", "mksh", "fish", "busybox"}
INTERP = re.compile(r"^(python[0-9.]*|perl[0-9.]*|ruby[0-9.]*|node|nodejs|bash|sh|dash|zsh|ksh|mksh|fish|php[0-9.]*|lua[0-9.]*|tclsh[0-9.]*|pwsh)$")
PROTECT_NAMES = {"init", "sshd", "sshd-session", "Xorg", "X", "Xwayland", "gnome-shell", "kwin_wayland", "kwin_x11", "sway",
                 "weston", "mutter", "labwc", "wayfire", "Hyprland", "gdm", "gdm3", "sddm", "lightdm", "gdm-session-wor",
                 "login", "sudo", "su", "runuser", "cron", "crond", "atd", "dbus-daemon", "dbus-broker", "polkitd", "agetty",
                 "wayvnc", "Xvnc", "Xtigervnc", "python3-unbrick"}
PKGMGR = {"apt", "apt-get", "aptitude", "dpkg", "unattended-upgr", "unattended-upgrade", "packagekitd", "snapd", "snap",
          "flatpak", "dnf", "yum", "rpm", "pacman", "zypper", "apk", "synaptic", "gdebi", "apt-check"}
BROWSERS = {"firefox", "firefox-bin", "firefox-esr", "chrome", "google-chrome", "chromium", "chromium-browser", "brave",
            "brave-browser", "msedge", "microsoft-edge", "opera", "vivaldi", "vivaldi-bin", "epiphany", "falkon",
            "qutebrowser", "librewolf", "waterfox", "thunderbird", "thunderbird-bin", "GeckoMain", "Web Content"}
VIEWERS = {"evince", "okular", "atril", "xreader", "zathura", "mupdf", "qpdfview", "soffice.bin", "oosplash", "xpdf",
           "acroread", "foxitreader", "libreoffice", "papers"}
BACKUP_TOOLS = {"rsync", "tar", "zip", "borg", "restic", "duplicity", "rclone", "rdiff-backup", "deja-dup", "kopia", "bup",
                "dar", "cpio", "7z", "7za", "gzip", "xz", "zstd", "unison", "rsnapshot", "timeshift", "find", "du", "baloo_file",
                "tracker-miner-fs-3", "updatedb.plocate", "updatedb", "clamscan", "clamdscan", "mlocate"}
CLIP_TOOLS = {"xclip", "xsel", "wl-copy", "wl-paste"}
CRED_FILES = {"logins.json", "key4.db", "key3.db", "cookies.sqlite", "signons.sqlite", "Login Data", "Login Data For Account",
              "Cookies", "Web Data", "Local State", "wallet.dat", "login.keyring", "kdewallet.kwl"}
COMMON_EXT = set("""txt md pdf doc docx xls xlsx ppt pptx odt ods odp odg rtf csv tsv json xml html htm css js ts py sh c h cpp hpp
java go rs rb php pl jpg jpeg png gif bmp svg webp heic heif tif tiff raw cr2 cr3 nef arw dng orf rw2 psd xcf kra mp3 wav flac ogg
opus m4a aac mp4 m4v mov avi mkv webm wmv zip tar gz tgz bz2 xz 7z rar zst iso img deb rpm appimage log conf cfg ini yaml yml
toml db sqlite sqlite3 bak old orig tmp part crdownload download swp gpg pgp asc age sig pem crt key epub mobi kdbx ttf otf woff
woff2 ics vcf eml mbox msg pages numbers key blend stl obj fbx dwg dxf svgz ai eps indd sla kml gpx srt sub vtt torrent""".split())
TEMP_EXT = {"part", "crdownload", "download", "tmp", "swp", "partial", "!ut"}
SKIP_DIRS = {".cache", ".git", ".unbrick-snapshots", "node_modules", "__pycache__", ".npm", ".ccache"}
NOTE = re.compile(r"(read_?me|decrypt|restore|recover|how_?to|ransom|_help|instructions).*\.(txt|html?|hta)$", re.I)
RC_FILES = {".bashrc", ".profile", ".bash_profile", ".bash_login", ".bash_logout", ".zshrc", ".zprofile", ".zshenv", ".xprofile",
            ".xsessionrc", ".xinitrc"}
PERSIST_PTS = {"preload": 60, "cron": 45, "systemd": 45, "sshkey": 45, "initd": 45, "autostart": 35, "shellrc": 25}
PERSIST_WORDS = {"preload": "/etc/ld.so.preload", "cron": "a scheduled job (crontab)", "systemd": "a systemd service",
                 "sshkey": "a login key (authorized_keys)", "initd": "a start-up script", "autostart": "desktop autostart",
                 "shellrc": "a shell start file"}

FAN_CLOEXEC, FAN_CLASS_CONTENT, FAN_UNLIMITED_QUEUE, FAN_UNLIMITED_MARKS = 0x1, 0x4, 0x10, 0x20
FAN_MARK_ADD, FAN_MARK_MOUNT = 0x1, 0x10
FAN_CLOSE_WRITE, FAN_OPEN, FAN_OPEN_PERM, FAN_ACCESS_PERM, FAN_EVENT_ON_CHILD = 0x8, 0x20, 0x10000, 0x20000, 0x08000000
FAN_ALLOW, FAN_DENY = 0x1, 0x2
IN_CLOSE_WRITE, IN_MOVED_FROM, IN_MOVED_TO, IN_CREATE, IN_DELETE = 0x8, 0x40, 0x80, 0x100, 0x200
IN_IGNORED, IN_ONLYDIR, IN_DONT_FOLLOW, IN_EXCL_UNLINK, IN_ISDIR = 0x8000, 0x01000000, 0x02000000, 0x04000000, 0x40000000
EVFLAGS = os.O_RDONLY | getattr(os, "O_LARGEFILE", 0) | os.O_CLOEXEC
MAX_COPY, MAX_INFLIGHT, FALLBACK_BUDGET = 64 << 20, 512 << 20, 4 << 30

libc = ctypes.CDLL(None, use_errno=True)
for fn, args in (("fanotify_init", [ctypes.c_uint, ctypes.c_uint]),
                 ("fanotify_mark", [ctypes.c_int, ctypes.c_uint, ctypes.c_uint64, ctypes.c_int, ctypes.c_char_p]),
                 ("inotify_init1", [ctypes.c_int]), ("inotify_add_watch", [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]),
                 ("statx", [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_uint, ctypes.c_void_p])):
    try: getattr(libc, fn).argtypes = args; getattr(libc, fn).restype = ctypes.c_int
    except AttributeError: pass

def say(t):
    t = re.sub(r"/home/[^/\s']+", "~", t)
    print(time.strftime("%H:%M:%S ") + t, flush=True)

def run(cmd, timeout=30, **k):
    try: return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **k)
    except (OSError, subprocess.SubprocessError): return subprocess.CompletedProcess(cmd, 127, "", "")

def errno_err():
    e = ctypes.get_errno(); return OSError(e, os.strerror(e))

def tidy(p):
    return re.sub(r"^/home/[^/]+", "~", p)

# ---------------------------------------------------------------- state file (shared with the CLI commands)
DEFAULT = {"version": 1, "allow": [], "seen": {}, "frozen": {}, "resumed": {}, "incidents": [], "lockdown": None,
           "protect": None, "running": None}

class State:
    """with State() as st: ...  -- locked read-modify-write of behaviour.json (root-only)."""
    def __init__(self, write=True): self.write = write
    def __enter__(self):
        os.makedirs(STATE_DIR, 0o700, exist_ok=True)
        try: os.chmod(STATE_DIR, 0o700)
        except OSError: pass
        self.lf = open(STATE + ".lock", "a"); fcntl.flock(self.lf, fcntl.LOCK_EX)
        try: self.d = json.load(open(STATE))
        except (OSError, ValueError): self.d = {}
        for k, v in DEFAULT.items(): self.d.setdefault(k, json.loads(json.dumps(v)))
        return self.d
    def __exit__(self, et, ev, tb):
        try:
            if et is None and self.write:
                tmp = STATE + ".tmp"; fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w") as f: json.dump(self.d, f, indent=1)
                os.replace(tmp, STATE)
        finally:
            fcntl.flock(self.lf, fcntl.LOCK_UN); self.lf.close()

# ---------------------------------------------------------------- what is installed (trusted) and who is who
PKG, SUMS, _pkg_cache = {}, {}, {}
PKG_DB = ("/var/lib/dpkg/status", "/var/lib/rpm/rpmdb.sqlite", "/usr/lib/sysimage/rpm/rpmdb.sqlite")
PKG_STAMP = [None, 0]      # what the package list looked like when it was read, and when that was
def pkg_stamp():
    out = []
    for f in PKG_DB:
        try: out.append(os.stat(f).st_mtime_ns)
        except OSError: out.append(0)
    return tuple(out)

def reload_packages():
    """After an update the old list is wrong: every updated program (sshd and the desktop too) would look tampered with."""
    now = pkg_stamp()
    t = time.time()
    if now == PKG_STAMP[0] or (t - max(now) / 1e9 < 5 and t - PKG_STAMP[1] < 30): return      # an installer is busy: not after every single package
    load_packages(); _pkg_cache.clear(); _info.clear()

def load_packages():
    """Installed files (dpkg lists) and their fingerprints (dpkg md5sums), as live.py uses them."""
    import glob
    first = not PKG; since = 0 if first or time.time() < PKG_STAMP[1] else PKG_STAMP[1] - 60      # later: only the packages that changed
    PKG_STAMP[:] = [pkg_stamp(), time.time()]
    lists = glob.glob("/var/lib/dpkg/info/*.list")
    for f in lists:
        try:
            st = os.stat(f); t = st.st_mtime
            if st.st_ctime < since: continue
            lines = open(f, errors="replace").read().split("\n")
        except OSError: continue
        for p in lines:
            if p.startswith(("/usr/", "/bin/", "/sbin/", "/lib", "/opt/")):
                PKG[p] = t
                if p.startswith(("/bin/", "/sbin/", "/lib")): PKG["/usr" + p] = t
    for f in glob.glob("/var/lib/dpkg/info/*.md5sums"):
        try:
            if os.stat(f).st_ctime < since: continue
            for line in open(f, errors="replace"):
                parts = line.rstrip("\n").split("  ", 1)
                if len(parts) == 2 and parts[1].startswith(("usr/", "bin/", "sbin/", "lib", "opt/")):
                    SUMS["/" + parts[1]] = parts[0]
                    if parts[1].startswith(("bin/", "sbin/", "lib")): SUMS["/usr/" + parts[1]] = parts[0]
        except OSError: continue
    if not lists and shutil.which("rpm"):      # as they are now counts as good; later only what an update has installed since
        now = time.time()
        for line in run(["rpm", "-qa", "--qf", "[%{=INSTALLTIME} %{FILENAMES}\n]"], timeout=120).stdout.split("\n"):
            t, _, p = line.partition(" ")
            if p.startswith("/") and t.isdigit() and (first or int(t) > PKG.get(p, 0)): PKG[p] = now

def packaged(p):
    """Installed by the package manager and unchanged: its content still matches the package's fingerprint
    (a replaced or patched system program is not trusted). Checked once per version of the file."""
    if not p or not p.startswith("/"): return False
    if not PKG:      # Arch, Alpine, NixOS...: no list we can read. What only the administrator can write counts as installed
        try: st = os.stat(p)
        except OSError: return False
        return st.st_uid == 0 and not st.st_mode & 0o022 and os.path.realpath(p).startswith(("/usr/", "/bin/", "/sbin/", "/lib", "/nix/store/", "/gnu/store/"))
    if p.startswith(("/snap/", "/var/lib/flatpak/", "/app/")): return True
    rp = p if p in PKG else os.path.realpath(p)
    if rp not in PKG: return False
    try: st = os.stat(rp)
    except OSError: return False
    key = (rp, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    if key in _pkg_cache: return _pkg_cache[key]
    ok = st.st_ctime <= PKG[rp] + 3600
    if rp in SUMS and st.st_size <= 512 << 20:
        try:
            h = hashlib.md5()
            with open(rp, "rb") as f:
                for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
            ok = h.hexdigest() == SUMS[rp]
        except OSError: ok = False
    if len(_pkg_cache) > 20000: _pkg_cache.clear()
    _pkg_cache[key] = ok
    return ok

BOOT = float(re.search(r"^btime (\d+)", open("/proc/stat").read(), re.M).group(1)) if os.path.exists("/proc/stat") else 0
HZ = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100

def stat_of(pid):
    """(comm, ppid, tty, cpu ticks, start ticks) or None."""
    try: s = open(f"/proc/{pid}/stat").read()
    except OSError: return None
    i = s.rfind(")"); f = s[i + 2:].split()
    try: return s[s.find("(") + 1:i], int(f[1]), int(f[4]), int(f[11]) + int(f[12]), int(f[19])
    except (IndexError, ValueError): return None

def identity(pid, path, base, cmd):
    """What a process really is: the script for interpreters, '<interpreter> -c' for inline code, else the program."""
    if not INTERP.match(base): return path, False, False
    args, i = cmd[1:], 0
    while i < len(args):
        a = args[i]
        if base.startswith("python") and a in ("-W", "-X"): i += 2; continue
        if base.startswith("python") and a == "-m": return f"{base} -m {args[i + 1] if i + 1 < len(args) else ''}", False, False
        inline = (a in ("-c", "-e", "--eval", "-r") if base not in SHELLS else (a.startswith("-") and not a.startswith("--") and "c" in a[1:]))
        if inline: return f"{base} -c", True, False
        if not a.startswith("-"):
            p = a if a.startswith("/") else os.path.join(os.path.realpath(f"/proc/{pid}/cwd"), a)
            if os.path.isfile(p): return os.path.realpath(p), False, True
            return path, False, False
        i += 1
    return path, False, False

_info = {}
def pinfo(pid):
    st = stat_of(pid)
    if not st: return None
    comm, ppid, tty, cpu, start = st
    try: exe = os.readlink(f"/proc/{pid}/exe")
    except OSError: exe = ""
    key = (pid, start, exe)
    i = _info.get(pid)
    if i and i["key"] == key: i["ppid"] = ppid; return i
    try: cmd = [c.decode(errors="replace") for c in open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0") if c]
    except OSError: cmd = []
    deleted = exe.endswith(" (deleted)"); path = exe[:-10] if deleted else exe
    base = os.path.basename(path)
    ident, inline, script = identity(pid, path, base, cmd) if path else ("", False, False)
    uid = -1
    try:
        for line in open(f"/proc/{pid}/status"):
            if line.startswith("Uid:"): uid = int(line.split()[1]); break
    except OSError: pass
    i = dict(key=key, pid=pid, ppid=ppid, comm=comm, tty=tty, startticks=start, start=BOOT + start / HZ, exe=path,
             deleted=deleted, base=base, cmd=cmd, ident=ident, inline=inline, script=script, uid=uid)
    # still running the old version of a program that an update has replaced since: not suspicious
    if deleted and packaged(path) and (not PKG or PKG.get(path, PKG.get(os.path.realpath(path), 0)) > i["start"]): i["deleted"] = deleted = False
    i["trusted"] = bool(path) and not deleted and not inline and packaged(path) and (not script or packaged(ident))
    i["name"] = f"{base} -c" if inline else (os.path.basename(ident) or comm)
    if len(_info) > 20000: _info.clear()
    _info[pid] = i
    return i

ALLOW, RESUMED, MY_ANC, APP = [], set(), set(), set()      # APP: the Unbrick app that started this guard; its own tools are not suspects

def allowed(i):
    for a in ALLOW:
        for p in (i["ident"], i["exe"]):
            if p and (p == a or p.startswith(a.rstrip("/") + "/")): return True
    return False

def is_pkgmgr(i):
    return i["trusted"] and (i["comm"] in PKGMGR or i["base"] in PKGMGR or os.path.basename(i["ident"]) in PKGMGR)

def protected(i):
    p = i["pid"]
    if p in (1, 2) or not i["exe"] or p in MY_ANC or p == MYPID or allowed(i): return True
    if i["trusted"]:
        if i["comm"] in PROTECT_NAMES or i["base"] in PROTECT_NAMES or i["comm"].startswith("systemd") or is_pkgmgr(i): return True
        if i["base"] in SHELLS and not i["inline"] and not i["script"] and i["tty"]: return True     # your own shell
    return False

def chain_of(pid):
    out, p = [], pid
    for _ in range(40):
        i = pinfo(p)
        if not i: break
        out.append(i)
        if i["ppid"] <= 1 or i["ppid"] == p: break
        p = i["ppid"]
    return out

def responsible(pid):
    """(the program to blame, the process that acted), or None when it must be left alone
    (it is us, a package manager mid-install, or a protected process acting directly)."""
    ch = chain_of(pid)
    if not ch or any(i["pid"] == MYPID or i["pid"] in APP or is_pkgmgr(i) for i in ch): return None
    walk = []
    for i in ch:
        if protected(i): break
        walk.append(i)
    if not walk: return None
    for i in walk:
        if not i["trusted"]: return i, ch[0]
    return walk[0], ch[0]

def has_env(pid):
    try: env = open(f"/proc/{pid}/environ", "rb").read()
    except OSError: return False
    return env.startswith(ONLY_ENV + b"=") or b"\0" + ONLY_ENV + b"=" in env

def typed(i):
    """Started in a terminal window or over ssh: someone typed it (or ansible did it for them)."""
    return 136 <= (i.get("tty", 0) >> 8) & 0xfff <= 143

def in_use(i):
    """Something with a window or a terminal (a game, a video editor, a compiler): being busy says nothing about it."""
    if i.get("tty"): return True
    try: return bool(re.search(r"/lib(wayland-client|X11|xcb)[.-]", open(f"/proc/{i['pid']}/maps").read()))
    except OSError: return False

def is_browser(i):
    return i["comm"] in BROWSERS or i["base"] in BROWSERS or any(x in i["exe"] for x in ("/firefox/", "/chromium", "/google/chrome/", "/brave", "/msedge", "/vivaldi", "/opera/", "/thunderbird/"))

def is_viewer(i):
    return is_browser(i) or i["comm"] in VIEWERS or i["base"] in VIEWERS

SEEN, SEEN_NEW = {}, {}
def ident_key(i): return hashlib.sha256(i["ident"].encode(errors="replace")).hexdigest()[:20]

def first_seen(i):
    k = ident_key(i); t = SEEN.get(k)
    if t is None:          # first sight: when this process started, or when its program file was made, if earlier
        t = min(time.time(), i["start"])
        try:
            if not i["inline"] and i["ident"].startswith("/"): t = min(t, os.stat(i["ident"]).st_ctime)
        except OSError: pass
        SEEN[k] = SEEN_NEW[k] = t
    return t

def is_new(i):
    if i["inline"]: return time.time() - i["start"] < NEW_WINDOW
    return time.time() - first_seen(i) < NEW_WINDOW

# ---------------------------------------------------------------- file content
def entropy(b):
    """Shannon entropy (bits per byte) of the first 64 KB, from every 8th byte: same verdict, ~8x faster."""
    if len(b) > 16384: b = b[:65536:8]
    n = len(b)
    if not n: return 0.0
    return -sum(c / n * math.log2(c / n) for c in collections.Counter(b).values())

MAGIC = [b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08", b"\x1f\x8b", b"BZh", b"\xfd7zXZ",
         b"7z\xbc\xaf\x27\x1c", b"(\xb5/\xfd", b"%PDF", b"Rar!", b"OggS", b"fLaC", b"ID3", b"\xff\xfb", b"\xff\xf3", b"RIFF",
         b"\x1aE\xdf\xa3", b"SQLite format 3", b"\x7fELF", b"\x03\xd9\xa2\x9a", b"age-encryption.org/", b"-----BEGIN",
         b"\x04\x22\x4d\x18", b"\x00\x00\x01\xba", b"wOFF", b"wOF2", b"OTTO", b"MSCF", b"\xd0\xcf\x11\xe0", b"8BPS", b"II*\x00",
         b"MM\x00*", b"\x00\x00\x00\x0cjP", b"BLENDER", b"\xca\xfe\xba\xbe", b"LUKS", b"bplist", b"\x00asm", b"FWS", b"CWS",
         b"!<arch>", b"\xed\xab\xee\xdb", b"PACK", b"DIRC", b"\xffOggS", b"ADIF", b"MThd", b"\x30\x26\xb2\x75", b"FORM"]

def known_format(head, name=""):
    """A real file format at the front (compressed photos, archives... are scrambled-looking but legitimate)."""
    if head.startswith(b"Salted__"): return False      # openssl enc output: that IS encryption
    if any(head.startswith(m) for m in MAGIC): return True
    if len(head) > 12 and head[4:8] == b"ftyp": return True                       # mp4 / mov / heic
    if len(head) > 2 and head[0] == 0x78 and head[1] in (1, 0x5e, 0x9c, 0xda) and (head[0] * 256 + head[1]) % 31 == 0: return True
    e = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if e in ("gpg", "pgp", "asc", "sig") and head and head[0] & 0x80: return True  # OpenPGP packet
    return False

class Statx(ctypes.Structure): _fields_ = [("b", ctypes.c_ubyte * 256)]
def born(fd):
    """Creation time of an open file (statx), or None."""
    try:
        buf = Statx()
        if libc.statx(fd, b"", 0x1000, 0x800, ctypes.byref(buf)) != 0: return None
        raw = bytes(buf.b)
        if not struct.unpack_from("I", raw, 0)[0] & 0x800: return None
        s, ns = struct.unpack_from("qI", raw, 80); return s + ns / 1e9
    except (AttributeError, OSError, ValueError): return None

def ext_of(name):
    if "." not in name.strip("."): return ""
    e = name.rsplit(".", 1)[1].lower()
    return e if 0 < len(e) <= 16 else ""

# ---------------------------------------------------------------- mounts and places
def mounts():
    out = []
    try:
        for line in open("/proc/self/mountinfo"):
            a, b = line.split(" - ", 1); f = a.split(); g = b.split()
            dec = lambda s: re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), s)
            out.append((dec(f[4]), g[0], dec(g[1])))
    except OSError: pass
    return out

def mount_of(path):
    path = os.path.realpath(path); best = ("/", "", "")
    for mp, fs, src in mounts():
        if (path == mp or path.startswith(mp.rstrip("/") + "/")) and len(mp) >= len(best[0]): best = (mp, fs, src)
    return best

HOMES, RC_DIRS = [], set()
def in_homes(p): return any(p == h or p.startswith(h + "/") for h in HOMES)

def skip_path(p):
    parts = p.split("/")
    if any(x in SKIP_DIRS for x in parts) or "/.local/share/Trash/" in p: return True
    b = parts[-1]
    return b.endswith(("-wal", "-shm", "-journal", ".lock", "~")) or ext_of(b) in TEMP_EXT

def risky_dir(p):
    if p.startswith("/tmp/.mount_"): return False                                # AppImage mounts
    if p.startswith(("/tmp/", "/var/tmp/", "/dev/shm/", "/memfd:", "/run/shm/")): return True
    return bool(re.match(r"^/(home/[^/]+|root)/Downloads/", p))

def persist_kind(p):
    b = os.path.basename(p)
    if p == "/etc/ld.so.preload": return "preload"
    if p == "/etc/crontab" or p.startswith(("/etc/cron.", "/var/spool/cron/", "/etc/anacrontab")): return "cron"
    if re.match(r"^/(etc|usr/lib|lib|usr/local/lib|run)/systemd/(system|user)/", p) or "/.config/systemd/user/" in p: return "systemd"
    if "/.config/autostart/" in p or p.startswith("/etc/xdg/autostart/"): return "autostart"
    if b in ("authorized_keys", "authorized_keys2") and "/.ssh/" in p: return "sshkey"
    if p.startswith(("/etc/init.d/", "/etc/rc.local")): return "initd"
    if (b in RC_FILES and os.path.dirname(p) in RC_DIRS) or p in ("/etc/profile", "/etc/bash.bashrc", "/etc/environment") \
            or p.startswith("/etc/profile.d/"): return "shellrc"
    return None

def cred_dirs():
    out = set()
    for h in HOMES:
        for root in (".mozilla/firefox", "snap/firefox/common/.mozilla/firefox", ".var/app/org.mozilla.firefox/.mozilla/firefox",
                     ".librewolf", ".thunderbird", ".waterfox"):
            r = os.path.join(h, root)
            if os.path.isdir(r):
                for d in os.listdir(r):
                    if os.path.isdir(os.path.join(r, d)): out.add(os.path.join(r, d))
        for root in (".config/google-chrome", ".config/google-chrome-beta", ".config/chromium", ".config/BraveSoftware/Brave-Browser",
                     ".config/microsoft-edge", ".config/vivaldi", ".config/opera", "snap/chromium/common/chromium"):
            r = os.path.join(h, root)
            if os.path.isdir(r):
                out.add(r)
                for d in os.listdir(r):
                    if d == "Default" or d.startswith("Profile "):
                        out.add(os.path.join(r, d))
                        if os.path.isdir(os.path.join(r, d, "Network")): out.add(os.path.join(r, d, "Network"))
        for d in (".local/share/keyrings", ".local/share/kwalletd", ".bitcoin", ".electrum/wallets"):
            if os.path.isdir(os.path.join(h, d)): out.add(os.path.join(h, d))
    return out

# ---------------------------------------------------------------- the engine: points, decay, escalation
class Suspect:
    def __init__(s, i):
        s.key = (i["pid"], i["startticks"]); s.pid = i["pid"]; s.start = i["startticks"]; s.ident = i["ident"]
        s.what = (i["ident"], tuple(i["cmd"]) if i["inline"] or INTERP.match(os.path.basename(i["ident"].split(" ")[0])) else ())   # "bash -c" alone says nothing: compare what it runs
        s.name = i["name"]; s.uid = i["uid"]; s.events = []; s.stage = 0; s.once = set(); s.frozen_t = None
        s.typed = typed(i); s.harm = s.noted = False
        s.after_freeze = 0.0; s.armed = False; s.kinds = collections.Counter(); s.reasons = collections.Counter(); s.first = time.time()
    def score(s, now=None):
        now = now or time.time()
        return sum(p * 0.5 ** ((now - t) / HALF_LIFE) for t, p in s.events)
    def why(s):
        return ", ".join(f"{r}" + (f" (x{n})" if n > 1 else "") for r, n in s.reasons.most_common(3))
    def kind(s):
        k = s.kinds.most_common(1)[0][0] if s.kinds else ""
        return {"encrypt": "ransomware", "cred": "a password stealer", "persist": "malware installing itself",
                "cpu": "a coin miner", "clip": "a clipboard hijacker"}.get(k, "malware")

# every installer does these too: run from Downloads or /tmp, go online, work hard, add a start-up entry. On their own they aren't harm
SETUP = {"launch", "net", "persist:cron", "persist:systemd", "persist:initd", "persist:autostart", "persist:shellrc"}

Q = queue.Queue()
def sig(i, pts, reason, kind, once=None):
    if i: Q.put((i, pts, reason, kind, once))

class Engine:
    def __init__(e):
        e.sus = {}; e.lock = threading.RLock(); e.protecting = False; e.session = None; e.pre_dirs = []
        e.perm = None; e.fallback = None; e.lockdown = False; e.snaps = []; e.protect_idle = None; e.snapped = False; e.perm_ok = None

    def handle(e, i, pts, reason, kind, once):
        key = (i["pid"], i["startticks"])
        if ONLY_ENV and not has_env(i["pid"]): return
        if key in RESUMED or allowed(i) or protected(i): return
        with e.lock:
            s = e.sus.get(key)
            if not s: s = e.sus[key] = Suspect(i)
            if once:
                if once in s.once: return
                s.once.add(once)
            now = time.time()
            s.events = [ev for ev in s.events if now - ev[0] < 10 * HALF_LIFE] + [(now, pts)]
            s.kinds[kind] += pts; s.reasons[reason] += 1; s.harm = s.harm or not (once in SETUP or kind == "cpu")
            if s.stage >= 2 and s.frozen_t and now > s.frozen_t + 2: s.after_freeze += pts
            if DEBUG: say(f"note '{s.name}' (process {s.pid}) +{pts}: {reason} (score {round(s.score())})")
            e.evaluate(s)

    def arm(e, s):
        """First sign of file damage: start copy-before-change for this program at once, silently. Costs nothing but
        copies, and closes the gap between the first scrambled file and the PROTECT alert."""
        if s.armed or s.stage >= 1: return
        if NO_FAN in ("perm", "all") or e.perm_ok is False: return     # bulk copying is too heavy for a first hint
        s.armed = True; PERM_SUSPECTS.add(s.pid); e.start_copies()

    def start_copies(e):
        if e.protecting: return
        e.protecting = True; e.session = time.strftime("%Y%m%d-%H%M%S")
        e.pre_dirs = [os.path.join(PRECOPY, e.session)]
        if stick_ok(): e.pre_dirs.append(os.path.join(STICK, "Vault", "behaviour-precopies", e.session))
        for d in e.pre_dirs:
            try: os.makedirs(d, 0o700, exist_ok=True)
            except OSError: pass
        WRITER.dirs = e.pre_dirs
        e.perm = None
        if NO_FAN not in ("perm", "all"):
            try: e.perm = PermGuard(); e.perm.start(); e.perm_ok = True          # copy-before-open first: it saves the most files
            except OSError as x:
                e.perm = None; e.perm_ok = False
                say(f"WARNING copy-before-change isn't available here ({x.strerror}); copying untouched files instead")
        if not e.perm: e.fallback = Fallback(time.time()); e.fallback.start()
        with State() as st:
            st["protect"] = {"since": time.time(), "mode": "fanotify" if e.perm else "inotify", "session": e.session,
                             "precopies": e.pre_dirs, "snapshots": []}

    def evaluate(e, s):
        sc = s.score()
        if s.stage < 1 and s.kinds.get("encrypt") and sc >= 10: e.arm(s)
        others = [o for o in e.sus.values() if o is not s and o.stage >= 2 and o.frozen_t and time.time() - o.frozen_t < NEW_WINDOW]
        if s.typed and not s.harm and not others and s.stage < 1:       # someone installing something, as far as anyone can tell
            if sc >= PROTECT_AT and not s.noted:
                s.noted = True; e.record(s, "NOTED")
                say(f"WARNING '{s.name}' {s.why()}. If you started it yourself, for example to install something, that's normal. If not, run Scan & Fix now")
            return
        if s.stage < 2 and any(o.what == s.what for o in others):
            e.protect(s, sc); e.freeze(s, sc)
            e.do_lockdown(f"a second copy of '{s.name}' started (process {s.pid}) after the first was frozen"); return
        if s.stage < 1 and sc >= PROTECT_AT:
            e.protect(s, sc)
            if others and not e.lockdown:
                e.freeze(s, sc); e.do_lockdown(f"a second program, '{s.name}' (process {s.pid}), joined the attack"); return
        if s.stage < 2 and sc >= FREEZE_AT: e.freeze(s, sc)
        if s.stage >= 2 and s.after_freeze >= 25 and not e.lockdown:
            e.do_lockdown(f"'{s.name}' kept going after it was frozen")

    def record(e, s, stage, extra=None):
        inc = {"time": round(time.time(), 3), "stage": stage, "process": s.name, "pid": s.pid, "score": round(s.score()),
               "why": s.why(), "kind": s.kind()}
        if extra: inc.update(extra)
        with State() as st:
            st["incidents"] = (st["incidents"] + [inc])[-200:]

    # ---- 1 PROTECT
    def protect(e, s, sc):
        if s.stage >= 1: return
        s.stage = 1; PERM_SUSPECTS.add(s.pid)
        first = not e.snapped
        e.start_copies()
        if first:
            e.snapped = True
            threading.Thread(target=guard(e.snapshot), name="snapshot", daemon=True).start()   # never delays FREEZE
        e.record(s, "PROTECT")
        mode = "every file it opens is copied before it can change it" if e.perm else "untouched files are being copied, newest first"
        say(f"ALERT '{s.name}' (process {s.pid}) is acting like {s.kind()}: {s.why()}. Protecting your files: {mode}"
            + ("; taking a snapshot" if first else "") + ("" if s.harm else f". If you just installed it yourself, this can be normal: {ME} allow {shlex.quote(s.ident)}" if s.ident.startswith("/") else ""))

    def snapshot(e):
        e.snaps = take_snapshots()
        with State() as st:
            if st["protect"]: st["protect"]["snapshots"] = e.snaps
        if e.snaps: say(f"FIXED snapshot taken of {len(e.snaps)} disk(s): files as they were a moment ago are kept ({ME} status)")
        else: say("WARNING no snapshot: these disks can't take one (ext4 without LVM); the copies still protect your files")

    # ---- 2 FREEZE
    def freeze(e, s, sc):
        if s.stage >= 2: return
        if s.stage < 1: e.protect(s, sc)
        s.stage = 2; s.frozen_t = time.time()
        st0 = stat_of(s.pid)
        if not st0 or st0[4] != s.start:
            say(f"WARNING '{s.name}' (process {s.pid}) already finished: nothing left to freeze. Check the files it touched ({ME} status)")
            e.record(s, "FREEZE", {"gone": True}); return
        pids = stop_tree(s.pid)
        net = net_block(s.pid, pids)
        entry = {"name": s.name, "ident": tidy(s.ident), "allow_path": s.ident, "since": time.time(), "start": s.start,
                 "pids": [[p, (stat_of(p) or [0] * 5)[4], ORIG_CG.get(p, "")] for p in pids], "cgroup": net.get("cgroup", ""),
                 "tag": f"unbrick {s.pid}", "why": s.why()}
        with State() as st: st["frozen"][str(s.pid)] = entry
        helpers = f" and {len(pids) - 1} helper process(es)" if len(pids) > 1 else ""
        say(f"FIXED froze '{s.name}' (process {s.pid}){helpers}; its network is {net['how']}. Nothing was deleted. "
            f"To let it run again: {ME} resume {s.pid}")
        e.record(s, "FREEZE", {"pids": len(pids)})
        threading.Thread(target=guard(catch_keys), args=(s,), name="memory", daemon=True).start()

    # ---- 3 LOCKDOWN
    def do_lockdown(e, why):
        if e.lockdown: return
        e.lockdown = True
        for o in list(e.sus.values()):
            if o.stage == 1: e.freeze(o, o.score())
        downed, old = [], routes()
        if shutil.which("nmcli") and not KEEP_IF and run(["nmcli", "networking", "off"]).returncode == 0: downed.append("NetworkManager")
        for n in sorted(os.listdir("/sys/class/net")):
            if n == "lo" or n in KEEP_IF: continue
            try: up = int(open(f"/sys/class/net/{n}/flags").read(), 16) & 1
            except (OSError, ValueError): up = 1
            if up and run(["ip", "link", "set", n, "down"]).returncode == 0: downed.append(n)
        with State() as st: st["lockdown"] = {"since": time.time(), "why": why, "down": downed, "routes": old}
        msg = ("Unbrick: a program on this computer is attacking it. It is frozen and the network is switched off. "
               f"Save your work and don't type any passwords. To check: {ME} status")
        warn_everyone(msg)
        say(f"ALERT LOCKDOWN: {why}. Network switched off ({', '.join(downed) or 'nothing was on'}); everyone logged in was warned. "
            f"To switch it back on: {ME} network-on")

    def tick(e):
        """Ends copy-before-change once nothing suspicious is still running."""
        if not e.protecting: return
        with e.lock:
            live = [s for s in e.sus.values() if (s.stage == 1 or (s.armed and s.stage == 0)) and stat_of(s.pid)
                    and stat_of(s.pid)[4] == s.start and s.score() >= 10]
        if live: e.protect_idle = None; return
        e.protect_idle = e.protect_idle or time.time()
        if time.time() - e.protect_idle > 120:
            if e.perm: e.perm.stop()
            if e.fallback: e.fallback.stop = True
            announced = e.snapped
            e.perm = e.fallback = None; e.protecting = False; e.protect_idle = None; e.snapped = False; PERM_SUSPECTS.clear()
            for s in e.sus.values(): s.armed = False
            saved = WRITER.saved
            if announced or DEBUG:
                say(f"FIXED protection mode off: nothing suspicious is running now. {saved} file(s) were copied before they could be changed")
            with State() as st:
                if st["protect"]: st["protect"]["ended"] = time.time(); st["protect"]["copied"] = saved

ENGINE = Engine()

# ---------------------------------------------------------------- protecting files
PERM_SUSPECTS = set()          # pids at PROTECT or later; their descendants count too
BEAT = [None]                  # pipe to the watchdog process

def beat(c):
    if BEAT[0] is not None:
        try: os.write(BEAT[0], c)
        except OSError: pass

def watchdog(rfd, parent):
    """Separate process. While copy-before-change is on, every file open on the watched disks waits for the guard.
    If the guard ever stops answering for 5 s, kill the guard: the kernel then lets every waiting open through, so
    the computer can never hang because of it. Frozen programs stay frozen (their cgroup stays frozen)."""
    active, last = False, time.time()
    while True:
        r = select.select([rfd], [], [], 1.0)[0]
        if r:
            b = os.read(rfd, 4096)
            if not b: os._exit(0)                       # the guard ended normally
            active, last = b[-1:] == b"A", time.time()
        try: os.kill(parent, 0)
        except OSError: os._exit(0)
        if active and time.time() - last > 5:
            try:
                with open("/run/unbrick-behaviour-watchdog.txt", "w") as f:   # tmpfs: never on a watched disk
                    for t in os.listdir(f"/proc/{parent}/task"):
                        try: f.write(f"--- thread {t} {open(f'/proc/{parent}/task/{t}/comm').read().strip()}\n" + open(f"/proc/{parent}/task/{t}/stack").read())
                        except OSError: pass
            except OSError: pass
            os.kill(parent, signal.SIGKILL)
            say("WARNING the behaviour guard stopped answering, so it was restarted safely: nothing on this computer is held up. "
                f"Frozen programs stay frozen. Start it again: {ME} watch")
            os._exit(1)
COPIED, BEFORE = set(), {}     # files already copied; entropy/format of a file before the suspect touched it

class Writer(threading.Thread):
    """Writes the copies (root-only folder, plus the stick). Runs outside the permission thread on purpose."""
    def __init__(w):
        super().__init__(name="copies", daemon=True); w.q = queue.Queue(); w.dirs = []; w.inflight = 0; w.saved = 0
        w.failed = 0; w.lock = threading.Lock(); w.warned = False
    def put(w, path, data, st, who):
        with w.lock: w.inflight += len(data)
        w.q.put((path, data, st, who))
    def run(w):
        while True:
            path, data, st, who = w.q.get()
            try: w.save(path, data, st, who)
            except Exception: w.failed += 1
            finally:
                with w.lock: w.inflight -= len(data)
    def save(w, path, data, st, who):
        ok = False
        for n, base in enumerate(list(w.dirs)):
            try:
                v = os.statvfs(base)
                if v.f_bavail * v.f_frsize < len(data) + max(200 << 20, min(v.f_blocks * v.f_frsize // 20, 1 << 30)):   # never fill the disk
                    if not w.warned: say("WARNING not enough free space to keep more copies"); w.warned = True
                    continue
                dst = os.path.join(base, path.lstrip("/")); k = 1
                while os.path.lexists(dst): k += 1; dst = os.path.join(base, path.lstrip("/")) + f".copy{k}"
                os.makedirs(os.path.dirname(dst), 0o700, exist_ok=True)
                fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as f: f.write(data)
                os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
                if n == 0:
                    with open(os.path.join(base, "index.jsonl"), "a") as f:
                        f.write(json.dumps({"original": path, "copy": os.path.relpath(dst, base), "size": len(data), "time": round(time.time(), 3),
                                            "sha256": hashlib.sha256(data).hexdigest(), "by": who}) + "\n")
                ok = True
            except OSError: continue
        if ok: w.saved += 1
        else: w.failed += 1

WRITER = Writer()

def is_suspect_pid(pid, cache={}):
    if pid in PERM_SUSPECTS: return True
    c = cache.get(pid)
    if c and c[0] > time.monotonic() - 0.5: return c[1]
    res, p = False, pid
    for _ in range(12):
        st = stat_of(p)
        if not st or st[1] <= 1: break
        p = st[1]
        if p in PERM_SUSPECTS: res = True; break
    if len(cache) > 50000: cache.clear()
    cache[pid] = (time.monotonic(), res)
    return res

class PermGuard(threading.Thread):
    """fanotify FAN_OPEN_PERM on the home mounts: when a suspect opens a file, its current content is taken (through the
    kernel's own descriptor, so nothing extra is opened) and handed to the writer BEFORE the open is allowed.
    This thread never opens a file itself: an open on a watched mount would wait for this very thread."""
    def __init__(g):
        super().__init__(name="copy-before-change", daemon=True); g.halt = False; g.denied = 0
        g.fd = libc.fanotify_init(FAN_CLASS_CONTENT | FAN_CLOEXEC | FAN_UNLIMITED_QUEUE | FAN_UNLIMITED_MARKS, EVFLAGS)
        if g.fd < 0: raise errno_err()
        n = 0
        for mp in sorted({mount_of(h)[0] for h in HOMES}):
            if libc.fanotify_mark(g.fd, FAN_MARK_ADD | FAN_MARK_MOUNT, FAN_OPEN_PERM, -100, mp.encode()) == 0: n += 1
        if not n: x = errno_err(); os.close(g.fd); raise x
        sys.setswitchinterval(0.001)
    def stop(g): g.halt = True
    def run(g):
        fd = g.fd
        try:
            last = 0
            while not g.halt:
                if time.monotonic() - last > 0.5: beat(b"A"); last = time.monotonic()
                if not select.select([fd], [], [], 0.5)[0]: continue
                buf = os.read(fd, 65536); off = 0
                while off + 24 <= len(buf):
                    ln, _, _, _, mask, efd, pid = struct.unpack_from("=IBBHQii", buf, off); off += ln or 24
                    if efd < 0: continue
                    resp = FAN_ALLOW
                    try:
                        if mask & (FAN_OPEN_PERM | FAN_ACCESS_PERM) and pid != MYPID and is_suspect_pid(pid): resp = g.copy(efd, pid)
                    except Exception: resp = FAN_ALLOW
                    finally:
                        try: os.write(fd, struct.pack("=iI", efd, resp))
                        except OSError: pass
                        os.close(efd)
        finally:
            os.close(fd)          # the kernel allows anything still waiting
            beat(b"I")
    def copy(g, efd, pid):
        st = os.fstat(efd)
        if not stat.S_ISREG(st.st_mode): return FAN_ALLOW
        path = os.readlink(f"/proc/self/fd/{efd}")
        if not in_homes(path) or "/.unbrick-snapshots/" in path: return FAN_ALLOW
        key = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)
        if key in COPIED: return FAN_ALLOW
        if st.st_size > MAX_COPY or WRITER.inflight + st.st_size > MAX_INFLIGHT:
            if not any(s.stage >= 1 and s.harm for s in list(ENGINE.sus.values())): return FAN_ALLOW   # no sign of damage so far: don't break an installer or a game over it
            g.denied += 1; return FAN_DENY                                       # too big to copy now: keep it closed to the suspect
        parts, off = [], 0
        while off < st.st_size:
            b = os.pread(efd, min(1 << 20, st.st_size - off), off)
            if not b: break
            parts.append(b); off += len(b)
        data = b"".join(parts); COPIED.add(key)
        BEFORE[path] = (entropy(data[:65536]), known_format(data[:64], path))
        WRITER.put(path, data, st, f"process {pid}")
        return FAN_ALLOW

class Fallback(threading.Thread):
    """No fanotify permission events: copy files nobody has touched since the alarm, most recently changed first."""
    def __init__(f, since):
        super().__init__(name="copy-untouched", daemon=True); f.since = since; f.stop = False
    def run(f):
        files = []
        for h in HOMES:
            for d, dirs, names in os.walk(h):
                dirs[:] = [x for x in dirs if x not in SKIP_DIRS and not os.path.islink(os.path.join(d, x))]
                for n in names:
                    p = os.path.join(d, n)
                    try: st = os.lstat(p)
                    except OSError: continue
                    if stat.S_ISREG(st.st_mode) and st.st_size <= MAX_COPY: files.append((st.st_mtime, p))
        files.sort(reverse=True); skipped = 0; budget = FALLBACK_BUDGET; before = WRITER.saved
        for _, p in files:
            if f.stop: break
            try:
                v = os.statvfs(PRECOPY) if os.path.isdir(PRECOPY) else None
                if budget <= 0 or (v and v.f_bavail < v.f_blocks * 0.10):
                    say("WARNING stopped copying untouched files: the copy budget or the free space ran out (newest files were copied first)"); break
                st = os.lstat(p)
                if st.st_mtime >= f.since: skipped += 1; continue               # already touched: possibly damaged
                key = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)
                if key in COPIED: continue
                while WRITER.inflight > MAX_INFLIGHT // 2: time.sleep(0.05)
                with open(p, "rb") as fh: data = fh.read()
                COPIED.add(key); BEFORE[p] = (entropy(data[:65536]), known_format(data[:64], p))
                WRITER.put(p, data, st, "untouched-copy"); budget -= len(data)
            except OSError: continue
        for _ in range(600):                                                    # let the writer finish
            if WRITER.q.empty() and WRITER.inflight <= 0: break
            time.sleep(0.1)
        say(f"FIXED copied {WRITER.saved - before} untouched file(s), newest first ({skipped} had already changed after the alarm)")

def take_snapshots():
    done, ts = [], time.strftime("%Y%m%d-%H%M%S")
    for mp, fs, src in sorted({mount_of(h) for h in HOMES}):
        try:
            if fs == "btrfs" and shutil.which("btrfs"):
                subs = [h for h in HOMES if mount_of(h)[0] == mp and h != mp and run(["btrfs", "subvolume", "show", h]).returncode == 0]
                d = os.path.join(mp, ".unbrick-snapshots"); os.makedirs(d, 0o700, exist_ok=True); os.chmod(d, 0o700)
                for t in subs or [mp]:
                    dst = os.path.join(d, (os.path.basename(t.rstrip("/")) or "root") + "-" + ts)
                    if run(["btrfs", "subvolume", "snapshot", "-r", t, dst]).returncode == 0: done.append(dst)
            elif src.startswith(("/dev/mapper/", "/dev/dm-")) and shutil.which("lvcreate"):
                r = run(["lvs", "--noheadings", "--units", "b", "--nosuffix", "-o", "vg_name,lv_name,lv_size,vg_free", src])
                vg, lv, size, free = r.stdout.split()[:4]
                mb = min(int(free), max(int(size) // 5, 64 << 20)) >> 20
                if mb < 32: say(f"WARNING no free room in volume group for a snapshot of {mp}"); continue
                name = f"unbrick-{ts}"
                if run(["lvcreate", "-q", "-s", "-n", name, "-L", f"{mb}m", f"{vg}/{lv}"], timeout=60).returncode == 0:
                    done.append(f"/dev/{vg}/{name}")
        except (OSError, ValueError): continue
    return done

def stick_ok():
    s = os.path.realpath(STICK)
    return os.path.isdir(os.path.join(s, "ScanAndFix")) and not in_homes(s) and os.access(s, os.W_OK)

# ---------------------------------------------------------------- freezing
ORIG_CG = {}

def descendants(root):
    kids = collections.defaultdict(list)
    for p in os.listdir("/proc"):
        if p.isdigit():
            st = stat_of(int(p))
            if st: kids[st[1]].append(int(p))
    out, i = [root], 0
    while i < len(out): out += kids.get(out[i], []); i += 1
    return out

def stop_tree(root):
    stopped = []
    for _ in range(3):                                   # again, in case it was mid-fork
        for p in descendants(root):
            if p in stopped: continue
            i = pinfo(p)
            if not i or (p != root and protected(i)) or (ONLY_ENV and not has_env(p)): continue
            try: os.kill(p, signal.SIGSTOP); stopped.append(p)
            except OSError: pass
        time.sleep(0.02)
    return stopped

def cg_path():
    for mp, fs, _ in mounts():
        if fs == "cgroup2": return mp
    return None

def net_block(root, pids):
    """Frozen cgroup (SIGCONT from a sibling can't wake it) + nftables drop for that cgroup and its open connections."""
    out = {"how": "not blocked (no nftables)"}; tag = f"unbrick {root}"
    base = cg_path()
    if base:
        cg = os.path.join(base, f"unbrick-q{root}")
        try:
            os.makedirs(cg, exist_ok=True); moved = 0
            for p in pids:
                try:
                    ORIG_CG[p] = next((l.split("::", 1)[1].strip() for l in open(f"/proc/{p}/cgroup") if l.startswith("0::")), "")
                    with open(os.path.join(cg, "cgroup.procs"), "w") as f: f.write(str(p))
                    moved += 1
                except OSError: pass
            with open(os.path.join(cg, "cgroup.freeze"), "w") as f: f.write("1")
            if moved: out["cgroup"] = cg
        except OSError: pass
    if not shutil.which("nft"): return out
    run(["nft", "add", "table", "inet", TABLE])
    run(["nft", "add", "chain", "inet", TABLE, "out", "{ type filter hook output priority 0 ; policy accept ; }"])
    run(["nft", "add", "chain", "inet", TABLE, "in", "{ type filter hook input priority 0 ; policy accept ; }"])
    ok = False
    if out.get("cgroup"):
        ok = run(["nft", "add", "rule", "inet", TABLE, "out", "socket", "cgroupv2", "level", "1", f'"unbrick-q{root}"',
                  "counter", "drop", "comment", f'"{tag}"']).returncode == 0
    inodes = set()
    for p in pids:
        try:
            for fd in os.listdir(f"/proc/{p}/fd"):
                t = os.readlink(f"/proc/{p}/fd/{fd}")
                if t.startswith("socket:["): inodes.add(int(t[8:-1]))
        except OSError: pass
    n = 0
    for ino, (rip, rport, v6) in tcp_table().items():
        if ino in inodes:
            fam = "ip6" if v6 else "ip"
            for chain, d in (("out", "daddr"), ("in", "saddr")):
                port = "dport" if d == "daddr" else "sport"
                if run(["nft", "add", "rule", "inet", TABLE, chain, fam, d, rip, "tcp", port, str(rport), "drop", "comment", f'"{tag}"']).returncode == 0: n += 1
    if not ok and not n:
        uid = (pinfo(root) or {}).get("uid", -1)
        human = {int(d) for d in os.listdir("/run/user") if d.isdigit()} if os.path.isdir("/run/user") else set()
        if uid > 0 and uid not in human:      # a service account nobody logs in as: block the whole account
            ok = run(["nft", "add", "rule", "inet", TABLE, "out", "meta", "skuid", str(uid), "drop", "comment", f'"{tag}"']).returncode == 0
    out["how"] = "blocked" if (ok or n) else "frozen with it (blocking rules failed)"
    return out

def routes():
    """Taking a link down forgets its routes; a server with a fixed address wouldn't get them back by itself."""
    return [[v] + l.split() for v in ("-4", "-6") for l in run(["ip", v, "route", "show"]).stdout.splitlines()
            if l.strip() and not re.search(r"proto (kernel|ra)| linkdown| dead", l)]

def nft_unblock(tag):
    if not shutil.which("nft"): return
    chain = None
    for line in run(["nft", "-a", "list", "table", "inet", TABLE]).stdout.splitlines():
        m = re.match(r"\s*chain (\S+)", line)
        if m: chain = m.group(1); continue
        h = re.search(r'comment "([^"]+)".*# handle (\d+)', line)
        if h and h.group(1) == tag and chain: run(["nft", "delete", "rule", "inet", TABLE, chain, "handle", h.group(2)])

def unfreeze(f):
    cg = f.get("cgroup"); n = 0
    for p, start, orig in f["pids"]:
        st = stat_of(p)
        if not st or st[4] != start: continue
        if cg and orig:
            parts = orig.strip("/").split("/")
            for k in range(len(parts), -1, -1):
                try:
                    with open(os.path.join(cg_path() or "/sys/fs/cgroup", *parts[:k], "cgroup.procs"), "w") as fh: fh.write(str(p))
                    break
                except OSError: continue
    if cg:
        try:
            with open(os.path.join(cg, "cgroup.freeze"), "w") as fh: fh.write("0")
        except OSError: pass
    for p, start, orig in f["pids"]:
        st = stat_of(p)
        if st and st[4] == start:
            try: os.kill(p, signal.SIGCONT); n += 1
            except OSError: pass
    nft_unblock(f.get("tag", ""))
    if cg:
        try: os.rmdir(cg)
        except OSError: pass
    return n

MEMCODE = r'''
import sys, os, json, importlib.util
here, out, pid, limit = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
tmp = os.path.join(out, ".mc"); sys.argv = [os.path.join(here, "memcatch.py"), tmp]
spec = importlib.util.spec_from_file_location("memcatch", sys.argv[0]); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
for d in (m.OUT, os.path.dirname(m.OUT), tmp):
    try: os.rmdir(d)
    except OSError: pass
m.OUT = out
path, n = m.dump(pid, limit=limit)
print(json.dumps({"bytes": n, "keys": m.find_keys(path)}))
'''

def catch_keys(s):
    if not os.path.exists(os.path.join(HERE, "memcatch.py")):
        say("WARNING memcatch.py isn't next to behaviour.py, so the frozen program's keys weren't saved"); return
    os.makedirs(MEMDIR, 0o700, exist_ok=True)
    v = os.statvfs(MEMDIR); limit = min(512 << 20, v.f_bavail * v.f_frsize - (256 << 20))
    if limit < 64 << 20: say("WARNING not enough free space to save the frozen program's memory (it stays frozen, so its keys are still there)"); return
    r = run([sys.executable, "-I", "-c", MEMCODE, HERE, MEMDIR, str(s.pid), str(limit)], timeout=1800)
    try: res = json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        say(f"WARNING could not read the memory of '{s.name}' (it stays frozen, so its keys are still there)"); return
    keys = res["keys"]; places = [os.path.join(MEMDIR, "keys.json")]
    if stick_ok(): places.append(os.path.join(STICK, "Quarantine", "behaviour-memory", "keys.json"))
    for kp in places:
        try:
            os.makedirs(os.path.dirname(kp), exist_ok=True)
            d = json.load(open(kp)) if os.path.exists(kp) else {}
            d[f"{s.name}-{s.pid}"] = keys
            with open(kp, "w") as f: json.dump(d, f, indent=1)
        except (OSError, ValueError): pass
    say(f"FIXED saved {res['bytes'] >> 20} MB of the memory of '{s.name}'; " +
        (f"found {len(keys)} encryption key(s): Repair's unlock step will try them" if keys else "no encryption keys in it"))

def warn_everyone(msg):
    run(["wall", msg], timeout=10)
    if not shutil.which("notify-send") or not os.path.isdir("/run/user"): return
    for d in os.listdir("/run/user"):
        if d.isdigit() and os.path.exists(f"/run/user/{d}/bus"):
            try: user = pwd.getpwuid(int(d)).pw_name
            except KeyError: continue
            run(["runuser", "-u", user, "--", "env", f"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{d}/bus",
                 "notify-send", "-u", "critical", "Unbrick: network switched off", msg], timeout=10)

# ---------------------------------------------------------------- signals from files
TRACK = threading.Lock()
LAST_WRITER, RECENT_DEL, NEWCOPY, RECENT_W = {}, {}, {}, collections.deque(maxlen=4000)
EXT_T, NOTE_DIRS = collections.defaultdict(list), collections.defaultdict(set)

def trim(d, age, now):
    if len(d) > 20000:
        for k in [k for k, v in d.items() if now - v[-1] > age]: d.pop(k, None)

def touches_homes(pid):
    """Working folder or an open file inside a watched home (like memcatch's culprit test)."""
    try:
        if in_homes(os.path.realpath(f"/proc/{pid}/cwd")): return True
        return any(in_homes(os.readlink(f"/proc/{pid}/fd/{fd}")) for fd in os.listdir(f"/proc/{pid}/fd"))
    except OSError: return False

def busiest_writer():
    now = time.time(); c = collections.Counter(p for t, p in RECENT_W if now - t < 10)
    return c.most_common(1)[0][0] if c else None

def ext_track(r, e):
    now = time.time(); k = (r["pid"], r["startticks"], e)
    with TRACK:
        EXT_T[k] = [t for t in EXT_T[k] if now - t < 60] + [now]; n = len(EXT_T[k])
    if n >= 3: sig(r, 25, f"gave many files the same new ending (.{e})", "encrypt", once=f"extbonus:{e}")

def file_written(path, pid, efd=None):
    """A file in a home folder was written and closed by pid."""
    now = time.time()
    with TRACK:
        LAST_WRITER[path] = (pid, now); RECENT_W.append((now, pid)); trim(LAST_WRITER, 60, now)
    if skip_path(path): return
    rr = responsible(pid)
    if not rr or rr[0]["trusted"]: return                                   # you or an installed program, run by you
    r = rr[0]; name = os.path.basename(path)
    own = efd is None
    try:
        if own: efd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
        st = os.fstat(efd)
        if not stat.S_ISREG(st.st_mode): return
        if NOTE.search(name) and st.st_size < 200_000:
            with TRACK: NOTE_DIRS[r["key"]].add(os.path.dirname(path)); n = len(NOTE_DIRS[r["key"]])
            if n >= 2: sig(r, 20, "left the same kind of note in several folders (like a ransom note)", "encrypt", once="note")
        if st.st_size < 1024: return
        head = os.pread(efd, 65536, 0); b = born(efd)
    except OSError: return
    finally:
        if own and isinstance(efd, int):
            try: os.close(efd)
            except OSError: pass
    H = entropy(head); fmt = known_format(head, name); scrambled = H >= 7.2 and not fmt
    before = BEFORE.pop(path, None); BEFORE[path] = (H, fmt)
    if len(BEFORE) > 50000: BEFORE.clear()
    new = b is not None and now - b < 120 and not before
    if not new:
        was_scrambled = before and before[0] >= 7.2 and not before[1]
        if (scrambled and not was_scrambled) or (before and before[0] < 6.0 and H >= 7.5):
            sig(r, 12, "rewrote files into scrambled data", "encrypt", once="enc:" + path)
        return
    e = ext_of(name)
    if e and e not in COMMON_EXT:
        orig = path[: -len(e) - 1]
        with TRACK: gone = now - RECENT_DEL.get(orig, (0,))[-1] < 60
        if os.path.exists(orig) or gone:
            with TRACK: NEWCOPY[orig] = (r, now)
            sig(r, 12 if scrambled else 4, f"made scrambled copies of files with a new ending (.{e})", "encrypt", once="copy:" + path)
            ext_track(r, e)

def on_rename(src, dst):
    if skip_path(dst): return
    sb, db = os.path.basename(src), os.path.basename(dst); se, de = ext_of(sb), ext_of(db)
    if sb.startswith(".") or se in TEMP_EXT: return
    now = time.time()
    with TRACK:
        w = LAST_WRITER.get(src) or LAST_WRITER.get(dst)
        pid = w[0] if w and now - w[1] < 30 else busiest_writer()
        if pid: LAST_WRITER[dst] = (pid, now)
    if not pid:
        live = [s for s in ENGINE.sus.values() if s.stage >= 1 and stat_of(s.pid)]
        pid = live[0].pid if len(live) == 1 else None
    if not pid: return
    rr = responsible(pid)
    if DEBUG and ext_of(db) not in COMMON_EXT: say(f"debug rename {tidy(dst)} -> process {pid} ({rr[0]['name'] if rr else 'left alone'})")
    if not rr or rr[0]["trusted"]: return
    stem = sb.rsplit(".", 1)[0] if se else sb
    if de and de != se and de not in COMMON_EXT and db.startswith(stem):
        sig(rr[0], 10, f"renamed files to a new ending (.{de})", "encrypt", once="ren:" + dst); ext_track(rr[0], de)

def on_delete(path):
    now = time.time()
    with TRACK:
        RECENT_DEL[path] = (now,); trim(RECENT_DEL, 60, now)
        nc = NEWCOPY.pop(path, None)
    if nc and now - nc[1] < 60: sig(nc[0], 8, "deleted originals after making scrambled copies", "encrypt", once="del:" + path)

def cred_read(path, pid):
    if os.path.basename(path) not in CRED_FILES: return
    leaf = pinfo(pid)
    if not leaf or is_browser(leaf): return
    if leaf["trusted"] and (leaf["base"] in BACKUP_TOOLS or leaf["comm"] in BACKUP_TOOLS): return
    rr = responsible(pid)
    if not rr or rr[0]["trusted"]: return
    sig(rr[0], 50, "read saved browser passwords or cookies without being a browser", "cred", once="cred:" + path)

def persistence(path, pid):
    k = persist_kind(path)
    if not k: return
    rr = responsible(pid)
    if not rr or rr[0]["trusted"]: return
    pts = PERSIST_PTS[k] if is_new(rr[0]) else PERSIST_PTS[k] // 3
    sig(rr[0], pts, f"added itself to start-up ({PERSIST_WORDS[k]})", "persist", once="persist:" + k)

# ---------------------------------------------------------------- watchers
class Notify(threading.Thread):
    """fanotify notification group: who wrote which file (CLOSE_WRITE on the mounts) and who opened password stores."""
    def __init__(n):
        super().__init__(name="file-events", daemon=True)
        n.fd = libc.fanotify_init(FAN_CLOEXEC | FAN_UNLIMITED_QUEUE | FAN_UNLIMITED_MARKS, EVFLAGS)
        if n.fd < 0: raise errno_err()
        roots = HOMES + ["/etc", "/var/spool/cron", "/usr/lib/systemd", "/root"]
        ok = 0
        for mp in sorted({mount_of(p)[0] for p in roots if os.path.exists(p)}):
            if libc.fanotify_mark(n.fd, FAN_MARK_ADD | FAN_MARK_MOUNT, FAN_CLOSE_WRITE, -100, mp.encode()) == 0: ok += 1
        if not ok: x = errno_err(); os.close(n.fd); raise x
        n.creds = set(); n.refresh()
    def refresh(n):
        for d in cred_dirs() - n.creds:
            if libc.fanotify_mark(n.fd, FAN_MARK_ADD, FAN_OPEN | FAN_EVENT_ON_CHILD, -100, d.encode()) == 0: n.creds.add(d)
    def run(n):
        last = time.time()
        while True:
            if time.time() - last > 60: n.refresh(); last = time.time()
            if not select.select([n.fd], [], [], 1.0)[0]: continue
            buf = os.read(n.fd, 262144); off = 0
            while off + 24 <= len(buf):
                ln, _, _, _, mask, efd, pid = struct.unpack_from("=IBBHQii", buf, off); off += ln or 24
                if efd < 0: continue
                try:
                    if pid == MYPID: continue
                    path = os.readlink(f"/proc/self/fd/{efd}")
                    if path.endswith(" (deleted)"): continue
                    if mask & FAN_OPEN and os.path.dirname(path) in n.creds: cred_read(path, pid)
                    if mask & FAN_CLOSE_WRITE:
                        if persist_kind(path): persistence(path, pid)
                        elif in_homes(path): file_written(path, pid, efd)
                except Exception: pass
                finally: os.close(efd)

class Ino(threading.Thread):
    """inotify on the home folders: renames and deletions (and, without fanotify, every write)."""
    def __init__(w, roots, extra_mask=0, persist=False):
        super().__init__(name="folder-events", daemon=True)
        w.fd = libc.inotify_init1(os.O_CLOEXEC)
        if w.fd < 0: raise errno_err()
        w.wd = {}; w.mask = IN_MOVED_FROM | IN_MOVED_TO | IN_CREATE | IN_DELETE | extra_mask; w.roots = roots; w.full = False
        w.moves = {}; w.persist = persist
    def add_tree(w, top):
        for d, dirs, _ in os.walk(top):
            dirs[:] = [x for x in dirs if x not in SKIP_DIRS and not os.path.islink(os.path.join(d, x))]
            if not w.add(d): return
    def add(w, d):
        r = libc.inotify_add_watch(w.fd, d.encode(), w.mask | IN_ONLYDIR | IN_DONT_FOLLOW | IN_EXCL_UNLINK)
        if r < 0:
            if ctypes.get_errno() == 28 and not w.full:
                w.full = True; say("WARNING too many folders to watch them all; raise fs.inotify.max_user_watches")
            return ctypes.get_errno() != 28
        w.wd[r] = d; return True
    def run(w):
        for r in w.roots: w.add_tree(r) if not w.persist else w.add(r)
        while True:
            buf = os.read(w.fd, 65536); off = 0
            while off + 16 <= len(buf):
                wd, mask, cookie, ln = struct.unpack_from("iIII", buf, off)
                name = buf[off + 16: off + 16 + ln].split(b"\0", 1)[0].decode(errors="surrogateescape"); off += 16 + ln
                if mask & IN_IGNORED: w.wd.pop(wd, None); continue
                d = w.wd.get(wd)
                if d is None: continue
                p = os.path.join(d, name) if name else d
                try: w.event(mask, cookie, p, name)
                except Exception: pass
    def event(w, mask, cookie, p, name):
        if w.persist:          # no fanotify: we can't tell who, but say what changed
            if mask & (IN_CLOSE_WRITE | IN_MOVED_TO | IN_CREATE) and persist_kind(p) and not mask & IN_ISDIR:
                pid = busiest_writer()
                if pid: persistence(p, pid)
                else: say(f"WARNING something added a start-up entry: {tidy(p)}")
            return
        if mask & IN_ISDIR:
            if mask & (IN_CREATE | IN_MOVED_TO) and name not in SKIP_DIRS and not w.persist: w.add_tree(p)
            return
        now = time.time()
        if mask & IN_MOVED_FROM:
            w.moves[cookie] = (p, now)
            if len(w.moves) > 5000: w.moves = {k: v for k, v in w.moves.items() if now - v[1] < 5}
        elif mask & IN_MOVED_TO:
            src = w.moves.pop(cookie, (None,))[0]
            if src: on_rename(src, p)
        elif mask & IN_DELETE: on_delete(p)
        elif mask & IN_CLOSE_WRITE:
            pid = busiest_writer()
            if pid: file_written(p, pid)

def io_sampler():
    """Without fanotify: who is writing most, from /proc/*/io (attribution by elimination)."""
    prev = {}
    while True:
        cur = {}
        for p in os.listdir("/proc"):
            if not p.isdigit(): continue
            try:
                for line in open(f"/proc/{p}/io"):
                    if line.startswith("wchar:"): cur[int(p)] = int(line.split()[1]); break
            except OSError: pass
        now = time.time()
        for p, w in cur.items():
            if p != MYPID and w - prev.get(p, w) > 4096:
                i = pinfo(p)
                if i and not i["trusted"] and not protected(i) and (touches_homes(p) or in_homes(i["ident"])): RECENT_W.append((now, p))
        prev = cur; time.sleep(1)

# ---------------------------------------------------------------- signals from processes
CHECKED, CLIP = {}, collections.defaultdict(list)

def check_process(pid):
    i = pinfo(pid)
    if not i or not i["exe"]: return
    if CHECKED.get(pid) == i["key"]: return
    if i["deleted"] and i["exe"].startswith(("/usr/", "/bin/", "/sbin/", "/lib")) and pkg_stamp() != PKG_STAMP[0]: return   # an update is replacing programs: judge it afterwards
    CHECKED[pid] = i["key"]
    if len(CHECKED) > 50000: CHECKED.clear()
    first_seen(i)
    if i["base"] in CLIP_TOOLS: clip_event(i)
    if i["trusted"] or protected(i): return
    ch = chain_of(pid)
    if any(is_pkgmgr(x) or x["pid"] == MYPID or x["pid"] in APP for x in ch): return
    where = i["ident"] if i["script"] else i["exe"]
    if risky_dir(where) or risky_dir(i["exe"]): sig(i, 20, "was started from a temporary or Downloads folder", "launch", once="launch")
    if i["deleted"] and not packaged(i["exe"]) and "runc" not in i["exe"]:
        sig(i, 35, "is running from a program file that was deleted", "launch", once="deleted")
    par = pinfo(i["ppid"])
    if par and is_viewer(par) and INTERP.match(i["base"]) and not is_viewer(i):
        sig(i, 35, f"is a command shell started by '{par['comm']}' (a browser or document viewer)", "spawn", once="spawn")

def clip_event(i):
    write = i["base"] == "wl-copy" or (i["base"] == "xclip" and "-o" not in i["cmd"] and "-out" not in i["cmd"]) or \
            (i["base"] == "xsel" and not any(a in i["cmd"] for a in ("-o", "--output")))
    rr = responsible(i["pid"])
    if not rr or rr[0]["pid"] == i["pid"]: return
    r = rr[0]; now = time.time(); k = r["key"]
    CLIP[k] = [x for x in CLIP[k] if now - x[0] < 60] + [(now, write)]
    if len(CLIP[k]) >= 6 and sum(w for _, w in CLIP[k]) >= 2 and not r["trusted"]:
        sig(r, 40, "keeps reading and rewriting the clipboard (like a crypto-address swapper)", "clip", once=f"clip{int(now // 30)}")

def proc_events():
    """Kernel process events (netlink proc connector): see every new program the moment it starts."""
    s = socket.socket(socket.AF_NETLINK, socket.SOCK_DGRAM, 11)
    s.bind((0, 1))
    s.send(struct.pack("=IHHII", 40, 3, 0, 0, 0) + struct.pack("=IIIIHH", 1, 1, 0, 0, 4, 0) + struct.pack("=I", 1))
    while True:
        data = s.recv(65536); off = 0
        while off + 52 <= len(data):
            ln = struct.unpack_from("=I", data, off)[0]
            what = struct.unpack_from("=I", data, off + 36)[0]
            if what == 2:                                   # PROC_EVENT_EXEC
                pid, tgid = struct.unpack_from("=ii", data, off + 52)
                if pid == tgid:
                    try: check_process(tgid)
                    except Exception: pass
            if not ln: break
            off += (ln + 3) & ~3

def scan_loop():
    """Every 2 s: anything missed, and programs whose file was deleted after they started."""
    while True:
        for p in os.listdir("/proc"):
            if p.isdigit():
                try: check_process(int(p))
                except Exception: pass
        time.sleep(2)

def demand(pid):
    """Nanoseconds a process ran plus waited for a CPU (all its threads): what it WANTS, even on a busy machine."""
    tot = 0
    try:
        for t in os.listdir(f"/proc/{pid}/task"):
            f = open(f"/proc/{pid}/task/{t}/schedstat").read().split(); tot += int(f[0]) + int(f[1])
    except (OSError, ValueError, IndexError): return None
    return tot

def cpu_loop():
    """Sustained >90% CPU from an unknown program (miner). Counted as demand (running or ready to run), so a miner
    is still caught when other work keeps it from getting the whole processor."""
    prev, prevd, hot = {}, {}, collections.Counter()
    while True:
        cur, curd = {}, {}
        for p in os.listdir("/proc"):
            if p.isdigit():
                st = stat_of(int(p))
                if st: cur[(int(p), st[4])] = st[3]
        for k, t in cur.items():
            used = (t - prev[k]) / (5 * HZ) if k in prev else 0
            busy = used > 0.9
            if used > 0.3:
                d = demand(k[0])
                if d is not None:
                    curd[k] = d
                    if k in prevd and (d - prevd[k]) / 5e9 > 0.9: busy = True
            if busy:
                hot[k] += 5
                if hot[k] >= 30 and hot[k] % 30 == 0:
                    i = pinfo(k[0])
                    if i and not i["trusted"] and not protected(i) and not (i["inline"] and i["base"] in SHELLS) and responsible(k[0]):
                        # games, compilers, video and AI work do this for hours: on its own it is one hint, never enough to act on
                        odd = i["deleted"] or risky_dir(i["exe"]) or risky_dir(i["ident"])
                        if odd or not in_use(i): sig(i, 30, "kept the processor over 90% busy for a long time (like a coin miner)", "cpu", once=None if odd else "cpu")
            else: hot.pop(k, None)
        prev, prevd = cur, curd; time.sleep(5)

def tcp_table():
    out = {}
    for fn, v6 in (("/proc/net/tcp", False), ("/proc/net/tcp6", True)):
        try: lines = open(fn).read().splitlines()[1:]
        except OSError: continue
        listen = set()
        rows = [l.split() for l in lines]
        for f in rows:
            if f[3] == "0A": listen.add(int(f[1].split(":")[1], 16))
        for f in rows:
            if f[3] not in ("01", "02") or int(f[1].split(":")[1], 16) in listen: continue
            a, port = f[2].split(":")
            if v6:
                b = b"".join(struct.pack("<I", int(a[i:i + 8], 16)) for i in range(0, 32, 8))
                ip = socket.inet_ntop(socket.AF_INET6, b)
                if ip.startswith("::ffff:"): ip, v = ip[7:], False
                else: v = True
            else: ip, v = socket.inet_ntoa(struct.pack("<I", int(a, 16))), False
            if ip.startswith("127.") or ip in ("::1", "0.0.0.0", "::"): continue
            out[int(f[9])] = (ip, int(port, 16), v)
    return out

def net_loop():
    known = set()
    while True:
        t = tcp_table(); new = set(t) - known; known = set(t)
        if new:
            owner = {}
            for p in os.listdir("/proc"):
                if not p.isdigit(): continue
                try:
                    for fd in os.listdir(f"/proc/{p}/fd"):
                        l = os.readlink(f"/proc/{p}/fd/{fd}")
                        if l.startswith("socket:[") and int(l[8:-1]) in new: owner[int(l[8:-1])] = int(p)
                except OSError: pass
            for ino, pid in owner.items():
                rr = responsible(pid)
                if not rr or rr[0]["trusted"] or (rr[0]["inline"] and rr[0]["base"] in SHELLS) or is_browser(rr[0]): continue
                if is_new(rr[0]): sig(rr[0], 20, "connected to the internet the first time it ran", "net", once="net")
        time.sleep(1)

def guard(fn):
    def g(*a):
        try: fn(*a)
        except Exception as x:
            say(f"WARNING part of the behaviour guard stopped ({fn.__name__}: {type(x).__name__}). Restart it: {ME} watch")
    g.__name__ = fn.__name__
    return g

def sync_state(final=False):
    """Pick up allow / resume / network-on from the CLI; save first-seen programs."""
    global ALLOW
    with State() as st:
        ALLOW = list(st["allow"])
        for p, start in st["resumed"].items(): RESUMED.add((int(p), start))
        if st["lockdown"] is None: ENGINE.lockdown = False
        if SEEN_NEW:
            st["seen"].update(SEEN_NEW); SEEN_NEW.clear()
            if len(st["seen"]) > 20000: st["seen"] = dict(sorted(st["seen"].items(), key=lambda kv: kv[1])[-15000:])
        st["running"] = None if final else {"pid": MYPID, "heartbeat": time.time(), "homes": len(HOMES)}
    for key in list(ENGINE.sus):
        if key in RESUMED: ENGINE.sus.pop(key, None); PERM_SUSPECTS.discard(key[0])

# ---------------------------------------------------------------- commands
def default_homes():
    return sorted({p.pw_dir for p in pwd.getpwall() if p.pw_dir.startswith("/home/") and os.path.isdir(p.pw_dir)})

def watcher_alive(st):
    r = st.get("running")
    if not r: return None
    try:
        if b"behaviour.py" in open(f"/proc/{r['pid']}/cmdline", "rb").read() and time.time() - r["heartbeat"] < 30: return r["pid"]
    except (OSError, KeyError): pass
    return None

def cmd_watch(homes):
    global HOMES, RC_DIRS, ALLOW
    HOMES = [os.path.realpath(h) for h in (homes or default_homes()) if os.path.isdir(h)]
    if not HOMES: say(f"WARNING no home folders to watch. Give one: {ME} watch /home/<name>"); return 1
    RC_DIRS = set(HOMES) | {"/root"} | {p.pw_dir for p in pwd.getpwall() if p.pw_dir.startswith("/home/")}
    with State() as st:
        other = watcher_alive(st)
        if other and other != MYPID: say(f"WARNING the behaviour guard is already watching (process {other})"); return 1
        SEEN.update(st["seen"]); ALLOW = list(st["allow"])
        for p, start in st["resumed"].items(): RESUMED.add((int(p), start))
        st["running"] = {"pid": MYPID, "heartbeat": time.time(), "homes": len(HOMES)}
        # after a restart the network is up again, unless NetworkManager was told to stay off
        if st["lockdown"] and st["lockdown"].get("since", 0) < BOOT and "NetworkManager" not in st["lockdown"].get("down", []): st["lockdown"] = None
        ENGINE.lockdown = st["lockdown"] is not None
    for c in chain_of(os.getppid()):
        MY_ANC.add(c["pid"])
        if c["ident"] == os.path.realpath(os.path.join(HERE, "gui.py")): APP.add(c["pid"])
    r, w = os.pipe()
    dog = os.fork()
    if dog == 0:
        os.close(w)
        try: watchdog(r, MYPID)
        finally: os._exit(0)
    os.close(r); BEAT[0] = w; MY_ANC.add(dog)
    sys.setswitchinterval(0.001)          # react within a millisecond, not five
    load_packages()
    if not PKG: say("WARNING couldn't read the list of installed programs, so programs in the system's own folders are trusted and all others are treated as unknown")
    WRITER.start()
    mode = []
    notify = None
    if NO_FAN != "all":
        try: notify = Notify(); notify.start(); mode.append("fanotify")
        except OSError as x: say(f"WARNING fanotify isn't available ({x.strerror}): using inotify, which can't tell which program wrote a file")
    Ino(HOMES, IN_CLOSE_WRITE if not notify else 0).start()
    if not notify:
        mode.append("inotify")
        pdirs = [d for d in ["/etc", "/etc/cron.d", "/var/spool/cron/crontabs", "/etc/systemd/system", "/etc/profile.d", "/root", "/root/.ssh"]
                 + [os.path.join(h, x) for h in HOMES for x in ("", ".ssh", ".config/systemd/user", ".config/autostart")] if os.path.isdir(d)]
        Ino(pdirs, IN_CLOSE_WRITE, persist=True).start()
        threading.Thread(target=guard(io_sampler), name="io", daemon=True).start()
    try:
        socket.socket(socket.AF_NETLINK, socket.SOCK_DGRAM, 11).close()
        threading.Thread(target=guard(proc_events), name="proc-events", daemon=True).start()
    except OSError: pass
    for fn in (scan_loop, cpu_loop, net_loop):
        threading.Thread(target=guard(fn), name=fn.__name__, daemon=True).start()
    say(f"watching {len(HOMES)} home folder(s) and every running program for malware behaviour ({' + '.join(mode)}); "
        f"{'copies also go to the stick' if stick_ok() else 'copies stay on this computer'}")
    last = 0
    while True:
        try: item = Q.get(timeout=0.5)
        except queue.Empty: item = None
        if item:
            try: ENGINE.handle(*item)
            except Exception as x: say(f"WARNING couldn't act on a suspicious program ({type(x).__name__}); still watching")
        if time.time() - last > 2:
            last = time.time()
            try: sync_state(); ENGINE.tick(); reload_packages()
            except Exception: pass

def cmd_status():
    with State(write=False) as st: pass
    w = watcher_alive(st)
    print(f"Behaviour guard: watching (process {w})" if w else f"Behaviour guard: not running (start: {ME} watch)")
    p = st["protect"]
    if p:
        n = 0
        try: n = sum(1 for _ in open(os.path.join(p["precopies"][0], "index.jsonl")))
        except (OSError, IndexError, KeyError): pass
        print(f"Protection: {'ended' if p.get('ended') else 'on'} since {time.strftime('%d %b %H:%M:%S', time.localtime(p['since']))} "
              f"({p['mode']}); {n} file(s) copied before they could be changed, kept in {p['precopies'][0]}")
        for s in p.get("snapshots", []): print(f"  snapshot: {s}  (remove it yourself once you're happy: it is never deleted automatically)")
    if st["lockdown"]:
        print(f"LOCKDOWN since {time.strftime('%H:%M:%S', time.localtime(st['lockdown']['since']))}: {st['lockdown']['why']}")
        print(f"  network is off. Switch it back on: {ME} network-on")
    if st["frozen"]:
        print("Frozen programs:")
        for pid, f in st["frozen"].items():
            alive = stat_of(int(pid)) and stat_of(int(pid))[4] == f["start"]
            print(f"  {f['name']} (process {pid}) {'frozen' if alive else 'no longer running'}: {f['why']}")
            print(f"    let it run again: {ME} resume {pid}    trust it: {ME} allow {f['ident']}")
    else: print("Frozen programs: none")
    if st["incidents"]:
        print("Recent:")
        for i in st["incidents"][-8:]:
            print(f"  {time.strftime('%d %b %H:%M:%S', time.localtime(i['time']))} {i['stage']:8} {i['process']} (process {i['pid']}, "
                  f"score {i['score']}, {i.get('kind', '')}): {i['why']}")
    if st["allow"]: print("Allowed: " + ", ".join(tidy(a) for a in st["allow"]))
    return 0

def cmd_resume(pid, quiet=False):
    with State() as st:
        f = st["frozen"].pop(str(pid), None)
        if not f:
            say(f"WARNING process {pid} isn't frozen by Unbrick (see: {ME} status)"); return 1
        n = unfreeze(f)
        st["resumed"][str(pid)] = f["start"]
        for p, start, _ in f["pids"]: st["resumed"][str(p)] = start      # its helpers too, or they'd be frozen again
        if len(st["resumed"]) > 500: st["resumed"] = dict(list(st["resumed"].items())[-300:])
    if not n: say(f"FIXED '{f['name']}' (process {pid}) had already ended; its record is cleared"); return 0
    if not quiet: say(f"FIXED '{f['name']}' (process {pid}) is running again and won't be stopped again while it runs. "
                      f"To trust it for good: {ME} allow {f['ident']}")
    return 0

def cmd_allow(path):
    if path.startswith("~/"):        # paths are shown with ~ for privacy; under sudo ~ would mean root's home
        rest = path[2:]; cands = []
        su = os.environ.get("SUDO_USER")
        try: cands.append(os.path.join(pwd.getpwnam(su).pw_dir, rest)) if su else None
        except KeyError: pass
        cands += [os.path.join(h, rest) for h in default_homes()]
        hits = [c for c in dict.fromkeys(cands) if os.path.exists(c)]
        path = hits[0] if len(hits) == 1 or (hits and su and hits[0] == cands[0]) else os.path.expanduser(path)
    p = os.path.realpath(os.path.expanduser(path))
    if not os.path.exists(p): say(f"WARNING {tidy(p)} doesn't exist. Give the program's full path (see: {ME} status)"); return 1
    with State() as st:
        if p not in st["allow"]: st["allow"].append(p)
        hits = [pid for pid, f in st["frozen"].items() if f.get("allow_path") and (f["allow_path"] == p or f["allow_path"].startswith(p.rstrip("/") + "/"))]
    for pid in hits: cmd_resume(int(pid), quiet=True)
    say(f"FIXED {tidy(p)} is allowed: Unbrick won't act on it" + (f"; {len(hits)} frozen copy(ies) running again" if hits else ""))
    return 0

def cmd_network_on():
    with State() as st:
        ld = st["lockdown"]; st["lockdown"] = None
    if not ld: say("FIXED the network wasn't locked down"); return 0
    for n in ld.get("down", []):
        if n == "NetworkManager": run(["nmcli", "networking", "on"])
        else: run(["ip", "link", "set", n, "up"])
    time.sleep(1)
    for r in sorted(ld.get("routes") or [], key=lambda r: "via" in r): run(["ip", r[0], "route", "replace"] + r[1:])
    say(f"FIXED network switched back on. Frozen programs stay frozen (see: {ME} status)")
    return 0

WATCHING = [False]

def main(argv):
    cmd = argv[1] if len(argv) > 1 else "status"
    if not sys.platform.startswith("linux"):
        say("WARNING behaviour.py is for Linux and Raspberry Pi. On a Mac or Windows use Live protection from the Unbrick app"); return 1
    if os.geteuid() != 0: say(f"WARNING this needs administrator rights: sudo python3 {os.path.abspath(argv[0])} {cmd}"); return 1
    if cmd == "watch":
        WATCHING[0] = True; return cmd_watch(argv[2:])
    if cmd == "status": return cmd_status()
    if cmd == "resume" and len(argv) > 2 and argv[2].isdigit(): return cmd_resume(int(argv[2]))
    if cmd == "allow" and len(argv) > 2: return cmd_allow(argv[2])
    if cmd in ("network-on", "network"): return cmd_network_on()
    print(__doc__.split("\n\n")[0]); return 1

if __name__ == "__main__":
    def _hook(a): say(f"WARNING part of the behaviour guard stopped ({a.thread.name if a.thread else '?'}: {a.exc_type.__name__}). Restart it: {ME} watch")
    threading.excepthook = _hook
    signal.signal(signal.SIGTERM, lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
    try: rc = main(sys.argv)
    except KeyboardInterrupt:
        try: sync_state(final=True)
        except Exception: pass
        say(f"stopped watching (frozen programs stay frozen: {ME} status)"); rc = 0
    except Exception as x:
        say(f"WARNING the behaviour guard stopped ({type(x).__name__}: {str(x)[:80]}). Run it again; if it keeps stopping, run Scan & Fix"); rc = 1
    if WATCHING[0]:       # skip interpreter shutdown: threads may hold fanotify answers; exiting closes them at once
        sys.stdout.flush(); os._exit(rc)
    sys.exit(rc)
