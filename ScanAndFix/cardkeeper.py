#!/usr/bin/env python3
"""Unbrick Card keeper: keep a worn SD card (or any flash drive a Linux system runs from) from losing data.

Flash memory slowly forgets: each cell leaks charge, and worn cells leak faster. Card keeper fights that like adding
sand to a sea wall:
  1 fingerprint   a SHA-256 for every important file, so any silent change ("bit rot") is noticed
  2 repair data   PAR2 recovery data (default 10%) for each protected folder: any file can be rebuilt from it if up to
                  that much of it is damaged
  3 scrub         read everything back, compare with the fingerprints; damaged files are rebuilt from the repair data,
                  damaged system files are reinstalled from their package (checkfiles.py)
  4 refresh       rewrite a little of the OLDEST data every day (copy + atomic rename), so the card stores it again with
                  fresh charge before it fades. Capped per day so it doesn't wear the card faster than it saves it
                  (a file bigger than one day's share waits until enough days are saved up).
Only files on the card itself: folders where another drive or a network share is mounted are left alone.
Honest limit: repair data rebuilds partial damage. If the whole card dies at once, only a copy elsewhere helps
(see Kevin spare / backups).

  sudo python3 cardkeeper.py setup      install a daily timer and make the first fingerprints + repair data
  sudo python3 cardkeeper.py run        what the timer runs: fingerprint changes, refresh, (weekly) scrub + repair
  sudo python3 cardkeeper.py scrub      check everything now and repair what's damaged
  python3 cardkeeper.py status          plain-English health summary
  sudo python3 cardkeeper.py remove     uninstall the timer (repair data is kept)
Needs par2 (apt install par2) for repair data; without it, it still fingerprints, scrubs and refreshes.
"""
import glob, hashlib, json, os, re, shutil, signal, subprocess, sys, time
try: import fcntl
except ImportError: fcntl = None      # not Linux: only the status is of any use there

STATE = "/var/lib/unbrick-cardkeeper"
DB = os.path.join(STATE, "fingerprints.json")
PAR = os.path.join(STATE, "par2")
LOG = os.path.join(STATE, "cardkeeper.log")
PROTECT = [p for p in ("/etc", "/home", "/opt", "/srv", "/var/lib/greeter", "/usr/local", "/boot/firmware") if os.path.isdir(p)]
SKIP_DIRS = {".cache", "node_modules", "__pycache__", ".git", "venv", ".venv", "site-packages", "Trash", ".local/share/Trash"}
MAX_FILE = 200 << 20          # bigger files are fingerprinted but not given repair data (it would be huge)
REFRESH_MB_PER_DAY = int(os.environ.get("CARDKEEPER_REFRESH_MB", "256"))
REDUNDANCY = int(os.environ.get("CARDKEEPER_REDUNDANCY", "10"))

def say(s=""): print(s, flush=True)
def log(s):
    try:
        os.makedirs(STATE, exist_ok=True)
        with open(LOG, "a") as f: f.write(time.strftime("%F %T ") + s + "\n")
    except OSError: pass
def many(n): return f"{n:,} file" + ("" if n == 1 else "s")
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}"); log("FIXED " + s)

NETWORK = re.compile(r"nfs4?|cifs|smb3|9p|sshfs|fuse\..*|autofs|davfs|ceph|glusterfs|tmpfs|overlay")
def mounts():
    """{mount point: (what is mounted, file system)}"""
    try:
        with open("/proc/self/mounts") as f: return {p[1].replace("\\040", " "): (p[0], p[2]) for p in map(str.split, f)}
    except (OSError, IndexError): return {}
def disk_of(path):
    """The physical disk a folder is on (mmcblk0, sda...), or None (network, memory, can't tell)."""
    try: st = os.stat(path).st_dev
    except OSError: return None
    real = os.path.realpath(f"/sys/dev/block/{os.major(st)}:{os.minor(st)}")
    if not os.path.exists(real):                             # btrfs hides the disk's number: ask the mount table
        m = mounts(); p = os.path.realpath(path)
        while p not in m and p != "/": p = os.path.dirname(p)
        src = m.get(p, ("", ""))[0]; real = os.path.realpath("/sys/class/block/" + os.path.basename(os.path.realpath(src)))
        if not src.startswith("/dev/") or not os.path.exists(real): return None
    for _ in range(5):                                       # through encryption and volume layers
        below = glob.glob(real + "/slaves/*")
        if not below: break
        real = os.path.realpath(below[0])
    return os.path.basename(os.path.dirname(real) if os.path.exists(real + "/partition") else real)
def on_card():
    """Does this system run from a memory card or USB drive? True, False, or None when that can't be told."""
    d = disk_of("/")
    if not d: return None
    return d.startswith("mmcblk") or "/usb" in os.path.realpath("/sys/class/block/" + d)

def files():
    m = mounts(); card = disk_of("/")
    def elsewhere(d): return d in m and d != "/" and bool(NETWORK.fullmatch(m[d][1]) or card and disk_of(d) != card)
    for root in PROTECT:
        if elsewhere(root): continue
        for d, dirs, fs in os.walk(root):
            dirs[:] = [x for x in dirs if x not in SKIP_DIRS and not os.path.islink(os.path.join(d, x)) and not elsewhere(os.path.join(d, x))]
            for f in fs:
                p = os.path.join(d, f)
                try:
                    if os.path.isfile(p) and not os.path.islink(p): yield p
                except OSError: pass

def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()

def load():
    try: return json.load(open(DB))
    except Exception: return {}
def save(db):
    os.makedirs(STATE, exist_ok=True); tmp = DB + ".tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f: json.dump(db, f); f.flush(); os.fsync(f.fileno())      # it names everyone's files
    os.replace(tmp, DB)
def same(e, st): return e["size"] == st.st_size and e["mtime"] == int(st.st_mtime) and e.get("ctime") == st.st_ctime_ns   # ctime moves with every real write
def swap_in(tmp, p, e):
    """Put the fresh copy in place, but only if no program has the file open: what it writes next would be lost.
    Without tmp it only asks whether that would work (OSError if not)."""
    signal.signal(signal.SIGIO, signal.SIG_IGN); fd = os.open(p, os.O_RDONLY)
    try:
        fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_WRLCK)      # Linux grants this only when nobody else has it open
        if not same(e, os.stat(p)): raise OSError("changed")
        if tmp: os.replace(tmp, p)
    finally: os.close(fd)

def dress(fd, st, src=None):
    """Owner, permissions and date of the original. Through the open file: a name in someone's folder could be swapped for a link meanwhile."""
    os.fchown(fd, st.st_uid, st.st_gid); os.fchmod(fd, st.st_mode & 0o7777)
    for x in os.listxattr(src) if src else ():
        try: os.setxattr(fd, x, os.getxattr(src, x))
        except OSError: pass
    os.utime(fd, ns=(st.st_atime_ns, st.st_mtime_ns))

def par_for(p): return os.path.join(PAR, hashlib.sha1(p.encode()).hexdigest()[:2], hashlib.sha1(p.encode()).hexdigest() + ".par2")

ONE = dict(os.environ, OMP_NUM_THREADS="1")      # par2's threads fight each other on a busy computer: minutes instead of a moment
def make_par(p):
    size = os.path.getsize(p)
    if not shutil.which("par2") or size > MAX_FILE or size == 0: return False
    out = par_for(p); os.makedirs(os.path.dirname(out), exist_ok=True); os.chmod(PAR, 0o700)      # it holds pieces of private files
    u = shutil.disk_usage(PAR)
    if u.free - size * REDUNDANCY // 50 < max(500 << 20, u.total // 10): return False      # never fill the card
    for old in [x for x in os.listdir(os.path.dirname(out)) if x.startswith(os.path.basename(out)[:-5])]:
        try: os.remove(os.path.join(os.path.dirname(out), old))
        except OSError: pass
    # by itself par2 cuts every file into 2000 pieces: the repair data for a small file is then many times bigger than the file
    r = subprocess.run(["par2", "create", "-q", "-q", f"-s{max(4096, -(-size // 8000) * 4)}", f"-r{REDUNDANCY}", "-n1", "-B", os.path.dirname(p), out, p],
                       capture_output=True, text=True, env=ONE)
    return r.returncode == 0

def repair(p):
    out = par_for(p)
    if shutil.which("par2") and os.path.isfile(out):
        old = p + ".1"; there = os.path.lexists(old)
        r = subprocess.run(["par2", "repair", "-q", "-q", "-B", os.path.dirname(p), out, p], capture_output=True, text=True, env=ONE)
        if r.returncode == 0:
            if not there and os.path.isfile(old): os.remove(old)      # the damaged copy par2 leaves next to it
            return "rebuilt from its repair data"
    owner = subprocess.run(["dpkg", "-S", p], capture_output=True, text=True).stdout.split(":")[0] if shutil.which("dpkg") else ""
    if owner and not owner.startswith("diversion"):
        r = subprocess.run(["apt-get", "install", "--reinstall", "-y", "-q", owner], capture_output=True, text=True)
        if r.returncode == 0: return f"reinstalled from its package ({owner})"
    return None

def fingerprint(db, quiet=False):
    seen, changed, new = set(), 0, 0; beat = time.time() + 60
    for p in files():
        seen.add(p)
        if time.time() > beat:                               # a sign of life, and a power cut won't mean starting again
            beat = time.time() + 60; save(db)
            if not quiet: say(f"  still working, {len(seen):,} files so far...")
        try: st = os.stat(p)
        except OSError: continue
        e = db.get(p)
        if e and same(e, st): continue   # unchanged on purpose
        try: h = sha(p)
        except OSError: continue
        db[p] = {"sha": h, "size": st.st_size, "mtime": int(st.st_mtime), "ctime": st.st_ctime_ns, "written": int(time.time())}
        new += 0 if e else 1; changed += 1 if e else 0
        try: make_par(p)
        except OSError: pass
    gone = [p for p in db if p not in seen]
    for p in gone: db.pop(p, None)
    if not quiet: say(f"  Watching {many(len(db))} ({new:,} new, {changed:,} changed by you or your programs, {len(gone):,} gone)")
    return db

def scrub(db):
    bad, ok, rebuilt = [], 0, 0
    for p, e in list(db.items()):
        st = None
        try:
            st = os.stat(p)
            if not same(e, st): continue   # changed on purpose since: not rot
            if sha(p) == e["sha"]: ok += 1; continue
            if not same(e, os.stat(p)): continue   # someone saved it while it was being read
        except (FileNotFoundError, NotADirectoryError): continue   # deleted on purpose: don't bring it back
        except OSError:
            pass
        how = repair(p)
        good = False
        try:
            if how and st and os.path.isfile(p):      # par2 writes a new file: give it back its owner, permissions and date
                fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
                try: dress(fd, st)
                finally: os.close(fd)
                good = sha(p) == e["sha"]; e["ctime"] = os.stat(p).st_ctime_ns
        except OSError: good = False
        if good:
            rebuilt += 1; fixed(f"{p} had silently changed on the card: {how}")
            e["written"] = int(time.time())
        else:
            bad.append(p)
            if len(bad) <= 10: say(f"  WARNING: {p} is damaged and couldn't be rebuilt. Restore it from a backup.")
            log("DAMAGED " + p)
    if len(bad) > 10: say(f"  ... and {len(bad) - 10} more damaged files (all listed in {LOG})")
    say(f"  Full check: {many(ok)} read back perfectly, {rebuilt:,} rebuilt, {len(bad):,} still damaged")
    return db, bad

def refresh(db):
    """Rewrite the files that have gone longest without being written: fresh charge in the flash cells."""
    daily, done, n = REFRESH_MB_PER_DAY << 20, 0, 0; saved = os.path.join(STATE, "credit")
    try:
        with open(saved) as f: left = int(f.read()) + daily
    except (OSError, ValueError): left = daily
    for p, e in sorted(db.items(), key=lambda kv: kv[1].get("written", 0)):
        if done >= daily: break
        try:
            st = os.stat(p)
            if p.startswith("/boot/") or st.st_nlink > 1: continue   # start-up files (a power cut here could stop it starting) and hard links
            if not same(e, st): continue                     # scrub's job
            swap_in(None, p, e)                              # in use: don't write a copy only to throw it away
            if st.st_size > left: break                      # a big file: save up for it
            u = shutil.disk_usage(os.path.dirname(p))
            if u.free < st.st_size + max(200 << 20, u.total // 20) or sha(p) != e["sha"]: continue
            tmp = p + ".unbrick-refresh"
            left -= st.st_size
            with open(p, "rb") as i, open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as o:      # private from the first byte
                shutil.copyfileobj(i, o, 1 << 20); o.flush(); dress(o.fileno(), st, p); os.fsync(o.fileno())
            if sha(tmp) != e["sha"]: os.remove(tmp); continue
            swap_in(tmp, p, e)                                          # same content, freshly written, same dates
            e["ctime"] = os.stat(p).st_ctime_ns; e["written"] = int(time.time()); done += st.st_size; n += 1
        except OSError:
            try: os.remove(p + ".unbrick-refresh")
            except OSError: pass
    else: left = 0                                           # everything is fresh: nothing to save up for
    try:
        os.makedirs(STATE, exist_ok=True)
        with open(saved, "w") as f: f.write(str(min(left, 64 << 30)))
    except OSError: pass
    if n: say(f"  Refresh: rewrote {n:,} of the oldest files ({done >> 20} MB), so the card holds them with fresh charge")
    return db

def card_errors(log, dev):
    """Lines in the system log where the card or USB drive itself failed. Not the words "errors=remount-ro" every start-up prints."""
    bad = re.compile(rf"I/O error,? (?:on )?dev(?:ice)? {dev}|EXT4-fs error \(device {dev}|\[{dev}\].*(?:medium|hardware) error|{dev}(?:p?\d+)?: .*\b(?:error|timed out|timeout|failed)"
                     + (r"|mmc\d+: .*\b(?:error|timed out|timeout)" if dev.startswith("mmcblk") else ""), re.I)
    return sum(1 for l in log.splitlines() if bad.search(l) and "SDIO" not in l)

def card_health():
    dev = disk_of("/")
    if on_card() is False or not dev: say("  Card errors weren't checked: this computer doesn't run from a memory card or USB drive."); return
    msgs = subprocess.run(["journalctl", "-k", "-b", "--no-pager", "-q"], capture_output=True, text=True, errors="replace").stdout if shutil.which("journalctl") else ""
    if not msgs.strip(): say("  The system log couldn't be read, so card errors weren't checked."); return
    errs = card_errors(msgs, dev)
    if errs: say(f"  WARNING: the card failed to read or write {errs} time{'s' if errs > 1 else ''} since the computer started. It is wearing out: back up now and plan a new card.")
    else: say("  The card reported no errors since the computer started")

UNITS = "/etc/systemd/system/unbrick-cardkeeper"; ME = "/usr/local/sbin/unbrick-cardkeeper"
def timer_on(): return bool(shutil.which("systemctl")) and subprocess.run(["systemctl", "is-enabled", "-q", "unbrick-cardkeeper.timer"], capture_output=True).returncode == 0

def alone():
    """One Card keeper at a time: the timer and a person pressing Fix would undo each other's notes."""
    os.makedirs(STATE, exist_ok=True); f = open(os.path.join(STATE, "lock"), "w")
    try: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB); return f
    except OSError: say("Card keeper is already working on this computer. Try again in a while."); return None

def setup():
    if on_card() is False:
        say("This computer runs from an SSD or hard disk, which looks after its own data. Card keeper is only for memory cards and USB sticks, so nothing was changed."); return 0
    if not shutil.which("systemctl") or not os.path.isdir("/run/systemd/system"):
        say("Card keeper needs a system with systemd for its daily run, and this one doesn't have it. Nothing was changed."); return 1
    say("[1/3] Getting ready")
    if shutil.which("apt-get") and not shutil.which("par2"):
        subprocess.run(["apt-get", "install", "-y", "-q", "par2"], capture_output=True)
    say("[2/3] Switching on the daily run")
    shutil.copy2(os.path.abspath(__file__), ME); os.chown(ME, 0, 0); os.chmod(ME, 0o755)
    with open(UNITS + ".service", "w") as f:
        f.write(f"[Unit]\nDescription=Unbrick Card keeper\n[Service]\nType=oneshot\nNice=19\nIOSchedulingClass=idle\nExecStart=/usr/bin/python3 {ME} run\n")
    with open(UNITS + ".timer", "w") as f:
        f.write("[Unit]\nDescription=Unbrick Card keeper daily\n[Timer]\nOnCalendar=*-*-* 04:10\nRandomizedDelaySec=30m\nPersistent=true\n[Install]\nWantedBy=timers.target\n")
    subprocess.run(["systemctl", "daemon-reload"]); on = subprocess.run(["systemctl", "enable", "--now", "unbrick-cardkeeper.timer"], capture_output=True).returncode == 0
    say("[3/3] Making the first fingerprints and repair data (this can take an hour or more on a full card)")
    save(fingerprint(load())); par = bool(shutil.which("par2"))
    if not par: say(f"  {time.strftime('%H:%M:%S')} WARNING par2 couldn't be installed, so there is no repair data: damaged files can be noticed but not rebuilt. Go online and press Fix again.")
    if on: fixed("Card keeper is on. Every night it " + ("adds repair data and " if par else "") + "rewrites the oldest files, and once a week it checks everything. Nothing more to do")
    else: say(f"  {time.strftime('%H:%M:%S')} WARNING the daily timer couldn't be switched on, so Card keeper won't run by itself."); return 1

def run():
    db = fingerprint(load()); card_health(); last = os.path.join(STATE, "last-scrub")
    try: due = time.time() - os.path.getmtime(last) > 6.5 * 86400      # not "on Sundays": it may be switched off then
    except OSError: due = True
    due = due or bool(os.environ.get("CARDKEEPER_SCRUB"))
    if due: db, _ = scrub(db)
    db = refresh(db); save(db)
    if due: open(last, "w").close()

def status():
    on = timer_on()
    if os.path.exists(DB) and not os.access(DB, os.R_OK): say("Card keeper is " + ("on" if on else "switched off") + ". Run this with sudo to see how the card is doing."); return 0
    db = load()
    if not db:
        if on_card() is False: say("This computer runs from an SSD or hard disk, so it doesn't need Card keeper."); return 0
        say("Card keeper isn't set up on this computer yet. Press Fix to set it up."); return 1
    oldest = min((e.get("written", 0) for e in db.values()), default=0); days = int((time.time() - oldest) // 86400)
    pars = sum(f.endswith(".par2") and ".vol" not in f for _, _, fs in os.walk(PAR) for f in fs)
    card_health()
    say(f"  Watching {many(len(db))}, with repair data for {pars:,} of them. The oldest was last rewritten {days} day{'' if days == 1 else 's'} ago.")
    say("Card keeper is on and looks after this card by itself." if on else "Card keeper is switched off. Press Fix to switch it on again."); return 0

def main(a):
    cmd = a[0] if a else "status"
    if cmd != "status" and os.geteuid() != 0: say("Card keeper needs administrator rights for that (run with sudo)."); return 1
    lock = alone() if cmd in ("setup", "run", "scrub") else True
    if not lock: return 1
    if cmd == "setup": return setup() or 0
    elif cmd == "run": run()
    elif cmd == "scrub":
        if not load(): say("Card keeper isn't set up on this computer yet, so there is nothing to check against. Press Fix to set it up."); return 1
        db, bad = scrub(load()); save(db); return 1 if bad else 0
    elif cmd == "remove":
        if not os.path.exists(UNITS + ".timer"): say("Card keeper isn't set up on this computer, so there is nothing to switch off."); return 0
        if subprocess.run(["systemctl", "disable", "--now", "unbrick-cardkeeper.timer"], capture_output=True).returncode: say(f"  {time.strftime('%H:%M:%S')} WARNING the daily run couldn't be switched off."); return 1
        for x in (UNITS + ".timer", UNITS + ".service", ME):
            try: os.remove(x)
            except OSError: pass
        subprocess.run(["systemctl", "daemon-reload"], capture_output=True)
        fixed("Card keeper is switched off (its fingerprints and repair data are kept, in case you switch it on again)")
    else: return status()
    return 0

if __name__ == "__main__":
    try: sys.exit(main(sys.argv[1:]))
    except Exception as e: log(f"ERROR {e!r}"); say("Card keeper hit something unexpected and stopped. Your files were not changed by the part that failed."); sys.exit(2)
