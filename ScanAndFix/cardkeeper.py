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
                  fresh charge before it fades. Capped per day so it doesn't wear the card faster than it saves it.
Honest limit: repair data rebuilds partial damage. If the whole card dies at once, only a copy elsewhere helps
(see Kevin spare / backups).

  sudo python3 cardkeeper.py setup      install a daily timer and make the first fingerprints + repair data
  sudo python3 cardkeeper.py run        what the timer runs: fingerprint changes, refresh, (weekly) scrub + repair
  sudo python3 cardkeeper.py scrub      check everything now and repair what's damaged
  python3 cardkeeper.py status          plain-English health summary
  sudo python3 cardkeeper.py remove     uninstall the timer (repair data is kept)
Needs par2 (apt install par2) for repair data; without it, it still fingerprints, scrubs and refreshes.
"""
import hashlib, json, os, shutil, signal, subprocess, sys, time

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
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}"); log("FIXED " + s)

def files():
    for root in PROTECT:
        for d, dirs, fs in os.walk(root):
            dirs[:] = [x for x in dirs if x not in SKIP_DIRS and not os.path.islink(os.path.join(d, x))]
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
    with open(tmp, "w") as f: json.dump(db, f); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, DB)
def same(e, st): return e["size"] == st.st_size and e["mtime"] == int(st.st_mtime) and e.get("ctime") == st.st_ctime_ns   # ctime moves with every real write
def swap_in(tmp, p, e):
    """Put the fresh copy in place, but only if no program has the file open: what it writes next would be lost."""
    import fcntl
    signal.signal(signal.SIGIO, signal.SIG_IGN); fd = os.open(p, os.O_RDONLY)
    try:
        fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_WRLCK)      # Linux grants this only when nobody else has it open
        if not same(e, os.stat(p)): raise OSError("changed")
        os.replace(tmp, p)
    finally: os.close(fd)

def par_for(p): return os.path.join(PAR, hashlib.sha1(p.encode()).hexdigest()[:2], hashlib.sha1(p.encode()).hexdigest() + ".par2")

def make_par(p):
    if not shutil.which("par2") or os.path.getsize(p) > MAX_FILE or os.path.getsize(p) == 0: return False
    out = par_for(p); os.makedirs(os.path.dirname(out), exist_ok=True); os.chmod(PAR, 0o700)      # it holds pieces of private files
    u = shutil.disk_usage(PAR)
    if u.free - os.path.getsize(p) * REDUNDANCY // 50 < max(500 << 20, u.total // 10): return False      # never fill the card
    for old in [x for x in os.listdir(os.path.dirname(out)) if x.startswith(os.path.basename(out)[:-5])]:
        try: os.remove(os.path.join(os.path.dirname(out), old))
        except OSError: pass
    r = subprocess.run(["par2", "create", "-q", "-q", f"-r{REDUNDANCY}", "-n1", "-B", os.path.dirname(p), out, p],
                       capture_output=True, text=True)
    return r.returncode == 0

def repair(p):
    out = par_for(p)
    if shutil.which("par2") and os.path.isfile(out):
        r = subprocess.run(["par2", "repair", "-q", "-q", "-B", os.path.dirname(p), out, p], capture_output=True, text=True)
        if r.returncode == 0: return "rebuilt from its repair data"
    owner = subprocess.run(["dpkg", "-S", p], capture_output=True, text=True).stdout.split(":")[0] if shutil.which("dpkg") else ""
    if owner and not owner.startswith("diversion"):
        r = subprocess.run(["apt-get", "install", "--reinstall", "-y", "-q", owner], capture_output=True, text=True)
        if r.returncode == 0: return f"reinstalled from its package ({owner})"
    return None

def fingerprint(db, quiet=False):
    seen, changed, new = set(), 0, 0
    for p in files():
        seen.add(p)
        try: st = os.stat(p)
        except OSError: continue
        e = db.get(p)
        if e and same(e, st): continue   # unchanged on purpose
        try: h = sha(p)
        except OSError: continue
        db[p] = {"sha": h, "size": st.st_size, "mtime": int(st.st_mtime), "ctime": st.st_ctime_ns, "written": int(time.time())}
        new += 0 if e else 1; changed += 1 if e else 0
        make_par(p)
    gone = [p for p in db if p not in seen]
    for p in gone: db.pop(p, None)
    if not quiet: say(f"  fingerprints: {len(db)} files ({new} new, {changed} changed on purpose, {len(gone)} removed)")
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
                os.chown(p, st.st_uid, st.st_gid); os.chmod(p, st.st_mode & 0o7777); os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
                good = sha(p) == e["sha"]; e["ctime"] = os.stat(p).st_ctime_ns
        except OSError: good = False
        if good:
            rebuilt += 1; fixed(f"{p} had silently changed on the card: {how}")
            e["written"] = int(time.time())
        else:
            bad.append(p)
            if len(bad) <= 10: say(f"  WARNING: {p} is damaged and couldn't be rebuilt (no repair data and no package). Restore it from a backup.")
            log("DAMAGED " + p)
    if len(bad) > 10: say(f"  ... and {len(bad) - 10} more damaged files (all listed in {LOG})")
    say(f"  scrub: {ok} files read back perfectly, {rebuilt} rebuilt, {len(bad)} still damaged")
    return db, bad

def refresh(db):
    """Rewrite the files that have gone longest without being written: fresh charge in the flash cells."""
    budget, done, n = REFRESH_MB_PER_DAY << 20, 0, 0
    for p, e in sorted(db.items(), key=lambda kv: kv[1].get("written", 0)):
        if done >= budget: break
        try:
            st = os.stat(p)
            if p.startswith("/boot/") or st.st_nlink > 1: continue   # start-up files (a power cut here could stop it starting) and hard links
            if not same(e, st) or sha(p) != e["sha"]: continue   # scrub's job
            tmp = p + ".unbrick-refresh"
            os.close(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))      # private from the first byte
            shutil.copyfile(p, tmp); os.chown(tmp, st.st_uid, st.st_gid); shutil.copystat(p, tmp)
            fd = os.open(tmp, os.O_RDONLY); os.fsync(fd); os.close(fd)
            if sha(tmp) != e["sha"]: os.remove(tmp); continue
            swap_in(tmp, p, e)                                          # same content, freshly written, same dates
            e["ctime"] = os.stat(p).st_ctime_ns; e["written"] = int(time.time()); done += st.st_size; n += 1
        except OSError:
            try: os.remove(p + ".unbrick-refresh")
            except OSError: pass
    if n: say(f"  refresh: rewrote {n} of the oldest files ({done >> 20} MB) so the card holds them with fresh charge")
    return db

def card_health():
    msgs = subprocess.run(["journalctl", "-k", "-b", "--no-pager", "-q"], capture_output=True, text=True).stdout if shutil.which("journalctl") else ""
    if not msgs.strip(): say("  card: the system log couldn't be read, so card errors weren't checked (try again with sudo)"); return
    errs = sum(1 for l in msgs.splitlines() if "mmc" in l and ("error" in l.lower() or "timeout" in l.lower()))
    if errs: say(f"  WARNING: the card reported {errs} read/write errors since start-up. It's wearing out: keep Card keeper on, and plan a new card (Live Migrate can move this system to USB).")
    else: say("  card: no read/write errors reported since start-up")

def setup():
    if shutil.which("apt-get") and not shutil.which("par2"):
        subprocess.run(["apt-get", "install", "-y", "-q", "par2"], capture_output=True)
    me = "/usr/local/sbin/unbrick-cardkeeper"; shutil.copy2(os.path.abspath(__file__), me); os.chmod(me, 0o755)
    open("/etc/systemd/system/unbrick-cardkeeper.service", "w").write(
        f"[Unit]\nDescription=Unbrick Card keeper\n[Service]\nType=oneshot\nNice=19\nIOSchedulingClass=idle\nExecStart=/usr/bin/python3 {me} run\n")
    open("/etc/systemd/system/unbrick-cardkeeper.timer", "w").write(
        "[Unit]\nDescription=Unbrick Card keeper daily\n[Timer]\nOnCalendar=*-*-* 04:10\nRandomizedDelaySec=30m\nPersistent=true\n[Install]\nWantedBy=timers.target\n")
    subprocess.run(["systemctl", "daemon-reload"]); on = subprocess.run(["systemctl", "enable", "--now", "unbrick-cardkeeper.timer"]).returncode == 0
    say("Card keeper: making the first fingerprints and repair data (this first run can take a while)...")
    save(fingerprint(load())); par = bool(shutil.which("par2"))
    if not par: say(f"  {time.strftime('%H:%M:%S')} WARNING par2 couldn't be installed, so there is no repair data: damaged files can be noticed but not rebuilt. Go online and press Fix again.")
    if on: fixed("Card keeper is on: daily at 04:10 it " + ("adds repair data, " if par else "") + "rewrites the oldest data, and checks everything weekly")
    else: say(f"  {time.strftime('%H:%M:%S')} WARNING the daily timer couldn't be switched on, so Card keeper won't run by itself."); return 1

def run():
    db = fingerprint(load()); card_health()
    if time.localtime().tm_wday == 6 or os.environ.get("CARDKEEPER_SCRUB"): db, _ = scrub(db)
    db = refresh(db); save(db)

def status():
    db = load()
    if not db: say("Card keeper isn't set up on this computer yet."); return 1
    oldest = min((e.get("written", 0) for e in db.values()), default=0)
    pars = sum(len(fs) for _, _, fs in os.walk(PAR)) if os.path.isdir(PAR) else 0
    seen = not os.path.isdir(PAR) or os.access(PAR, os.R_OK)
    say(f"Card keeper: {len(db)} files fingerprinted, " + (f"repair data for {pars // 2} of them, " if seen else "") +
        f"oldest data last rewritten {int((time.time() - oldest) // 86400)} days ago.")
    card_health(); return 0

def main(a):
    cmd = a[0] if a else "status"
    if cmd != "status" and os.geteuid() != 0: say("Card keeper needs administrator rights for that (run with sudo)."); return 1
    if cmd == "setup": return setup() or 0
    elif cmd == "run": run()
    elif cmd == "scrub":
        if not load(): say("Card keeper isn't set up on this computer yet, so there is nothing to check against. Run setup first."); return 1
        db, bad = scrub(load()); save(db); return 1 if bad else 0
    elif cmd == "remove":
        if not os.path.exists("/etc/systemd/system/unbrick-cardkeeper.timer"): say("Card keeper isn't set up on this computer, so there is nothing to switch off."); return 0
        if subprocess.run(["systemctl", "disable", "--now", "unbrick-cardkeeper.timer"]).returncode: say(f"  {time.strftime('%H:%M:%S')} WARNING the timer couldn't be switched off."); return 1
        fixed("Card keeper's timer is off (fingerprints and repair data are kept)")
    else: return status()
    return 0

if __name__ == "__main__":
    try: sys.exit(main(sys.argv[1:]))
    except Exception as e: log(f"ERROR {e!r}"); say("Card keeper hit something unexpected and stopped. Your files were not changed by the part that failed."); sys.exit(2)
