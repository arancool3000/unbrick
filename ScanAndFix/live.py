#!/usr/bin/env python3
"""Unbrick Live (Linux / Raspberry Pi): watch the computer and fix damage the moment it happens.
  sudo python3 live.py <stick>
Watches (inotify, no polling of the disk):
  - system programs and libraries  -> a changed/deleted file is put back from its package (stick copy first, then internet)
  - users' folders                 -> a new file is virus-scanned; a virus is quarantined; locked files are unlocked
  - background services            -> a crashed service is started again (up to 3 times)
  - the kernel log                 -> a disk error triggers a check of that disk
Every action is printed as one plain line so the app can show it live. Ctrl+C or the app's Stop ends it.
Nothing here ever shows a raw error: a watcher that fails says so in one line and the others carry on.
"""
import os, sys, subprocess, threading, time, re, hashlib, queue, shutil, pwd, glob, fcntl, struct, tempfile

STICK = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.join(STICK, "ScanAndFix"); HOST = os.uname().nodename
WATCH_SYS = [d for d in ["/usr/bin", "/usr/sbin", "/usr/lib", "/bin", "/sbin", "/lib"] if os.path.isdir(d) and not os.path.islink(d)]
try:
    HOMES = sorted({p.pw_dir for p in pwd.getpwall() if p.pw_dir.startswith("/home/") and os.path.isdir(p.pw_dir)})
except Exception:
    HOMES = []
events = queue.Queue(); busy = set(); lock = threading.Lock()


def say(t):
    try: print(time.strftime("%H:%M:%S ") + t, flush=True)
    except (BrokenPipeError, OSError): pass


def run(cmd, timeout=600, **k):
    """Run a command (a list) and never raise: a failure comes back as returncode 1 with empty output."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout, **k)
    except (OSError, subprocess.SubprocessError, ValueError):
        return subprocess.CompletedProcess(cmd, 1, "", "")


# --- what each package's files should look like (dpkg keeps the fingerprints) ---
OWNER, SUMS = {}, {}
def load_sums(only=None):
    names = [f"/var/lib/dpkg/info/{glob.escape(only)}.md5sums", f"/var/lib/dpkg/info/{glob.escape(only)}:*.md5sums"] if only else ["/var/lib/dpkg/info/*.md5sums"]
    for f in [f for n in names for f in glob.glob(n)]:
        pkg = os.path.basename(f)[:-8].split(":")[0]
        try:
            with open(f, errors="replace") as fh:
                for line in fh:
                    parts = line.rstrip("\n").split("  ", 1)
                    if len(parts) == 2: SUMS["/" + parts[1]] = parts[0]; OWNER["/" + parts[1]] = pkg
        except OSError:
            continue
    try:
        with open("/var/lib/dpkg/diversions", errors="replace") as fh:
            for d in fh.read().splitlines(): SUMS.pop(d, None)
    except OSError:
        pass


def pkg_busy():
    """Is apt or dpkg working right now? Then files are changing on purpose."""
    for f in ("/var/lib/dpkg/lock-frontend", "/var/lib/dpkg/lock"):
        try:
            with open(f, "r+") as fh:       # only asks who holds the lock: taking it could make an update fail
                r = fcntl.fcntl(fh, fcntl.F_GETLK, struct.pack("hhqqi0q", fcntl.F_WRLCK, 0, 0, 0, 0))
            if struct.unpack("hhqqi0q", r)[0] != fcntl.F_UNLCK: return True
        except (OSError, struct.error): pass
    return False


def refresh(pkg):
    """Read one package's fingerprints again: an update or removal since the start is not damage."""
    for p in [p for p, o in list(OWNER.items()) if o == pkg]: SUMS.pop(p, None); OWNER.pop(p, None)
    load_sums(pkg)


def real(path):  # /bin is /usr/bin on modern systems
    for a, b in (("/bin/", "/usr/bin/"), ("/sbin/", "/usr/sbin/"), ("/lib/", "/usr/lib/")):
        if path.startswith(a) and path not in SUMS and path.replace(a, b, 1) in SUMS: return path.replace(a, b, 1)
    return path


def reinstall(pkg, why):
    with lock:
        if pkg in busy: return
        busy.add(pkg)
    try:
        # only the stick's copy of the installed version: an older one would undo an update
        ver = run(["dpkg-query", "-W", "-f=${Version}\\n", pkg], timeout=30).stdout.split("\n")[0].replace(":", "%3a")
        deb = sorted(glob.glob(os.path.join(glob.escape(os.path.join(STICK, "Prepared", HOST, "debs")), f"{pkg}_{glob.escape(ver)}_*.deb"))) if ver else []
        env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
        if deb and run(["dpkg", "-i", deb[-1]], env=env).returncode == 0: say(f"FIXED {why}: put {pkg} back from the stick's copy")
        elif run(["apt-get", "install", "--reinstall", "-y", "-qq", "--no-remove", "-o", "Dpkg::Options::=--force-confold", pkg], env=env).returncode == 0:
            say(f"FIXED {why}: reinstalled {pkg}")
        else: say(f"WARNING could not restore {pkg} (no stick copy and no internet)")
    finally:
        time.sleep(3); busy.discard(pkg)


def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""): h.update(chunk)
    return h.hexdigest()


def wrong(path):
    """'deleted', 'changed' or None (as its package left it, or no package owns it)."""
    if path not in SUMS: return None
    if not os.path.lexists(path): return "deleted"
    try: return "changed" if os.path.isfile(path) and not os.path.islink(path) and md5(path) != SUMS[path] else None
    except OSError: return None


def check_sysfile(path):
    path = real(path)
    if not wrong(path): return
    while pkg_busy(): time.sleep(5)      # an update, install or removal is running: judge the result, not the middle
    refresh(OWNER.get(path, ""))
    how = wrong(path)
    if how: reinstall(OWNER[path], f"{path} was {how}")


def clam():
    c = shutil.which("clamscan"); env = dict(os.environ)
    pc = os.path.join(STICK, "Tools", "Linux", f"clamav-{os.uname().machine}")
    if not c and os.path.exists(os.path.join(pc, "bin", "clamscan")):
        c = os.path.join(pc, "bin", "clamscan"); env["LD_LIBRARY_PATH"] = os.path.join(pc, "lib"); env["CVD_CERTS_DIR"] = os.path.join(pc, "etc", "certs")
    return c, env


def links():
    try: return [i for i in os.listdir("/sys/class/net") if i != "lo"]
    except OSError: return []


def up_links():   # only the ones in use: one that was switched off stays off
    out = []
    for i in links():
        try:
            with open(f"/sys/class/net/{i}/flags") as f:
                if int(f.read(), 16) & 1: out.append(i)
        except (OSError, ValueError): out.append(i)
    return out


def routes():   # taking a link down forgets its routes, and a server with a fixed address wouldn't get them back
    return [(v, l.split()) for v in ("-4", "-6") for l in run(["ip", v, "route", "show"], timeout=20).stdout.splitlines()
            if l.strip() and "proto kernel" not in l and "proto ra" not in l and " linkdown" not in l]


def restore_routes(old):
    for v, r in sorted(old, key=lambda x: "via" in x[1]):      # direct routes first, the ones through a router need them
        run(["ip", v, "route", "replace"] + [x for x in r if x not in ("dead", "onlink")] + (["onlink"] if "onlink" in r else []), timeout=20)


LOCKED, LOCK_N, LOCK_SECS = {}, 5, 60
def many_locked(path):
    """People and programs make single .enc or .locked files all the time. Ransomware makes many, and the originals go."""
    if "/.git/" in path or "/node_modules/" in path : return False
    now = time.time(); LOCKED[path] = now
    for p in [p for p, t in list(LOCKED.items()) if now - t > LOCK_SECS]: LOCKED.pop(p, None)
    if sum(not os.path.exists(re.sub(r"\.[^.]+$", "", p)) for p in list(LOCKED)) < LOCK_N: return False
    LOCKED.clear(); return True


def ref_changed(path):
    """Is this reference file different from its original on the stick? (Unbrick itself making it is no alarm.)"""
    orig = os.path.join(STICK, "Vault", HOST.split(".")[0] or "computer", os.path.basename(path))
    for wait in (0, 3):                     # it may still be being written
        time.sleep(wait)
        try:
            if md5(path) == md5(orig): return False
        except OSError: return False        # gone, or no original to compare with
    return True


# Files wait here for one scanner that takes them in batches. The scanner loads its whole virus list each time
# (over a gigabyte of memory): one per file would freeze the computer as soon as a program writes a few files.
TO_SCAN, SCAN_LOCK, WARNED = {}, threading.Lock(), set()
def warn_once(t):
    if t not in WARNED: WARNED.add(t); say("WARNING " + t)


def queue_scan(path):
    if "/.cache/" in path or "/.git/" in path: return
    with SCAN_LOCK:
        if len(TO_SCAN) < 5000: TO_SCAN[path] = 1
        else: warn_once("many files are changing at once, so not all of them are virus-checked as they arrive. Run Scan & Fix to check everything")


def enough_memory(db):
    need = 0
    for d, _, fs in os.walk(db):
        for f in fs:
            try: need += os.path.getsize(os.path.join(d, f)) * 6
            except OSError: pass
    try:
        with open("/proc/meminfo") as f: free = sum(int(l.split()[1]) * 1024 for l in f if l.startswith(("MemAvailable:", "SwapFree:")))
    except (OSError, ValueError, IndexError): return True
    return need < free


def scan_batch(paths):
    c, env = clam()
    if not c: warn_once("no virus scanner here, so new files are not virus-checked"); return
    paths = [p for p in paths if os.path.isfile(p) and "\n" not in p]
    if not paths: return
    db = os.path.join(STICK, "Tools", "clamav-db"); use = os.path.isdir(db) and bool(os.listdir(db))
    if not enough_memory(db if use else "/var/lib/clamav"): warn_once("not enough free memory for virus scanning, so new files are not virus-checked for now"); return
    with tempfile.NamedTemporaryFile("w", suffix=".txt", errors="surrogateescape") as lst:
        lst.write("\n".join(paths) + "\n"); lst.flush()
        r = run((["nice", "-n", "19"] if shutil.which("nice") else []) + [c] + ([f"--database={db}"] if use else []) + ["--no-summary", "-i", f"--file-list={lst.name}"], timeout=3600, env=env)
    hits = [l[:-6].rsplit(": ", 1) for l in r.stdout.splitlines() if l.endswith(" FOUND") and ": " in l]
    if r.returncode not in (0, 1) and not hits and re.search(r"database|cvd|initiali[sz]e", r.stderr, re.I):
        warn_once("the virus scanner can't start (its virus list is missing or damaged), so new files are not virus-checked. Run Prepare with the internet on")
    elif r.returncode < 0 or (r.returncode == 1 and not hits):
        warn_once("the virus scanner stopped before it was done (often too little memory), so some new files were not virus-checked. Run Scan & Fix to check everything")
    for path, sig in hits:
        if path in paths: quarantine(path, sig)


def scanner():
    while True:
        time.sleep(3)
        with SCAN_LOCK: batch = list(TO_SCAN)[:1000]; [TO_SCAN.pop(p) for p in batch]
        if batch:
            try: scan_batch(batch)
            except Exception as e: say(f"WARNING a virus check failed ({type(e).__name__}); still watching")


MAILBOX = re.compile(r"\.(pst|ost|mbox|mbx|vdi|vmdk|vhdx?|qcow2|ova|iso|img)$|/\.thunderbird/|/mail/|/maildir/|/evolution/", re.I)
def quarantine(path, sig):
    if MAILBOX.search(path): say(f"WARNING virus {sig} inside {path}: it's a mailbox or disk image, so it was left in place. Delete the bad message or file inside it yourself"); return
    if not shutil.which("zip"): say(f"WARNING virus {sig} in {path}: the zip program is missing, so no safe copy could be kept and it was left in place"); return
    qd = os.path.join(STICK, "Quarantine", f"{HOST}-live")
    try: os.makedirs(qd, exist_ok=True)
    except OSError: say(f"WARNING virus {sig} in {path}, but the stick can't be written to, so it was left in place"); return
    run(["bash", os.path.join(HERE, "quarantine.sh"), path, sig, qd, os.path.join(STICK, "Reports", f"{HOST}-live.txt")],
        env=dict(os.environ, MODE="auto"), timeout=300)
    if os.path.exists(path): say(f"WARNING virus {sig} in {path}: left in place (the report on the stick says why)")
    else: say(f"FIXED virus {sig} in {path}: locked in quarantine and removed")


def check_userfile(path):
    if "/Quarantine/" in path or not os.path.isfile(path): return
    ending = bool(re.search(r"\.(locked|encrypted|enc|crypt)$", path, re.I)); ref = "Unbrick reference - do not delete" in os.path.basename(path)
    # nobody but malware locks or changes a reference file; any other file with such an ending needs company to count
    locked = ending and (ref or many_locked(path))
    tripped = locked or (ref and not ending and ref_changed(path))
    if tripped:
        if not lock.acquire(blocking=False): return          # one response at a time
        try:
            say(f"ALERT files are being locked ({os.path.basename(path)}): freezing it and catching its keys")
            r = run([sys.executable or "python3", os.path.join(HERE, "memcatch.py"), STICK] + HOMES, timeout=1800)
            for l in r.stdout.splitlines(): print(l, flush=True)
            caught = r.returncode == 0           # memcatch saw a program writing files with these endings and stopped it
        finally: lock.release()
    if locked and not ref and not caught:
        say("WARNING several files were given a 'locked' ending, but no program was caught doing it, so the network was left on. If that wasn't you, run Scan & Fix now"); return
    if locked:
        say("ALERT cutting the network and unlocking")
        nets = up_links(); old = routes()
        for i in nets: run(["ip", "link", "set", i, "down"], timeout=20)
        try:
            time.sleep(2)
            r = run([sys.executable or "python3", os.path.join(HERE, "unlock.py"), STICK] + HOMES, timeout=3600)
            for l in r.stdout.splitlines(): say(l.strip())
        finally:   # the network always comes back, even if unlocking failed
            for i in nets: run(["ip", "link", "set", i, "up"], timeout=20)
            time.sleep(1); restore_routes(old)
            say("network back on")
        return
    queue_scan(path)


def watch(paths, handler, what):
    if not paths: return
    try:
        p = subprocess.Popen(["inotifywait", "-m", "-r", "-q", "-e", "close_write,delete,moved_to,attrib,create", "--format", "%w%f|%e"] + paths,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace")
    except OSError:
        say(f"WARNING could not start watching {what}"); return
    err = []
    threading.Thread(target=lambda: err.extend(p.stderr.readlines()), daemon=True).start()
    # one worker, each file once: an update or a big copy touches thousands of files
    todo, more = {}, threading.Condition()
    def work():
        while True:
            with more:
                while not todo: more.wait()
                f = next(iter(todo)); todo.pop(f)
            try: handler(f)
            except Exception as e: say(f"WARNING a check of {what} failed ({type(e).__name__}); still watching")
    threading.Thread(target=work, daemon=True).start()
    for line in p.stdout:
        f = line.rstrip("\n").rsplit("|", 1)[0]
        with more: todo[f] = 1; more.notify()
    p.wait(); time.sleep(0.5)
    if any("upper limit" in e for e in err):
        say(f"WARNING stopped watching {what}: this computer's limit on watched folders was reached")
    else:
        say(f"WARNING stopped watching {what}")


def services():
    """Start a crashed service again, up to 3 times in 10 minutes. After that it is left alone, still switched on:
    a web server with a typing mistake in its settings must come back by itself once the mistake is mended."""
    seen, tries, quiet = {}, {}, {}      # quiet: leave it alone until this time
    while True:
        for u in run(["systemctl", "--failed", "--no-legend", "--plain"], timeout=30).stdout.split():
            if not u.endswith(".service") or seen.get(u, 0) > time.time() - 60: continue
            now = seen[u] = time.time()
            if quiet.get(u, 0) > now: continue
            if ".timer" in run(["systemctl", "show", "-p", "TriggeredBy", "--value", u], timeout=30).stdout:   # a scheduled job, not a service that stays up
                quiet[u] = now + 86400; say(f"WARNING the scheduled job {u} failed. It runs again at its next time"); continue
            tries[u] = [t for t in tries.get(u, []) if now - t < 600] + [now]
            if len(tries[u]) > 3:
                quiet[u] = now + 86400; tries[u] = []; say(f"WARNING {u} keeps crashing, so Unbrick stopped restarting it. To see why: journalctl -u {u}"); continue
            run(["systemctl", "reset-failed", u], timeout=30); run(["systemctl", "restart", u], timeout=90); time.sleep(3)
            if run(["systemctl", "is-active", u], timeout=30).stdout.strip() == "active": say(f"FIXED {u} had crashed: running again")
        time.sleep(5)


def kernel():
    # only errors that happen from now on: old ones are history (Scan & Fix deals with those)
    cmd = ["dmesg", "-W", "--level=err,crit,alert,emerg"]
    if run(["dmesg", "--level=err"], timeout=20).returncode != 0:      # dmesg restricted: the journal has the same lines
        cmd = ["journalctl", "-k", "-f", "-n", "0", "-p", "err", "-o", "cat"]
    elif run(["dmesg", "--help"], timeout=20).stdout.find("--follow-new") < 0:
        cmd = ["journalctl", "-k", "-f", "-n", "0", "-p", "err", "-o", "cat"]
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, errors="replace", stderr=subprocess.DEVNULL)
    except OSError:
        say("WARNING could not read the kernel log, so disk errors won't be caught live"); return
    last = {}
    for line in p.stdout:
        m = re.search(r"EXT[234]-fs error \(device ([a-z0-9]+)\)", line)
        if not m: continue
        name = m.group(1); dev = "/dev/" + name
        if name.startswith(("loop", "ram", "zram")): continue            # a disk image someone is working on: leave it
        if last.get(dev, 0) > time.time() - 600: continue                 # one repair per disk per 10 minutes
        last[dev] = time.time()
        mp = run(["findmnt", "-n", "-S", dev, "-o", "TARGET"], timeout=20).stdout.strip().splitlines()
        mp = mp[0] if mp else ""
        if mp == "/":
            try: open("/forcefsck", "a").close()
            except OSError: say(f"WARNING disk errors on the running system disk {dev}, and a check could not be booked: start the computer from the Unbrick stick to check it"); continue
            say(f"WARNING disk errors on the running system disk {dev}: a full check is booked for the next restart"); continue
        if re.search(r"result: *FAILED|FAILING_NOW", run(["smartctl", "-H", dev], timeout=30).stdout, re.I):
            say(f"WARNING {dev} is failing, so it was not repaired (repairing can finish it off): copy your files off it now"); continue
        if mp and run(["umount", dev], timeout=60).returncode != 0:
            say(f"WARNING disk errors on {dev}, but it's in use: close what's using it and run Scan & Fix"); continue
        r = run(["e2fsck", "-f", "-p", dev], timeout=3600)      # only repairs that can't lose anything: nobody is watching, and the disk goes straight back into use
        if mp and run(["mount", mp], timeout=60).returncode != 0 and run(["mount", dev, mp], timeout=60).returncode != 0:   # by folder first: keeps its fstab options
            say(f"WARNING {dev} could not be opened again at {mp}: restart the computer")
        say(f"FIXED disk errors on {dev}: repaired" if r.returncode in (0, 1, 2) and r.stdout + r.stderr else
            f"WARNING {dev} needs a bigger repair that can lose files, so it was left as it is. Copy your files off it, then start the computer from the Unbrick stick to repair it")


def guarded(fn, what):
    def go():
        try: fn()
        except Exception as e:
            say(f"WARNING stopped watching {what} ({type(e).__name__})")
    return go


def main():
    if os.geteuid() != 0:
        say("WARNING live watching needs administrator rights: start it from the Unbrick app, or with sudo"); return 1
    if not os.path.isdir(HERE):
        say("WARNING could not find the Unbrick stick's folders: start live watching from the stick"); return 1
    if not shutil.which("inotifywait"):
        say("installing the file-watching tool (inotify-tools)")
        run(["apt-get", "install", "-y", "-qq", "inotify-tools"], env=dict(os.environ, DEBIAN_FRONTEND="noninteractive"))
    if not shutil.which("inotifywait"): say("WARNING live watching needs the program inotify-tools, and it couldn't be installed. Connect to the internet and start again" if shutil.which("apt-get") else
                                            "WARNING live watching needs the program inotify-tools. Install it with this computer's software app, then start again"); return 1
    try:   # big systems have more folders than the default limit allows; raise it until the next restart only
        lim = int(open("/proc/sys/fs/inotify/max_user_watches").read())
        if lim < 524288:
            with open("/proc/sys/fs/inotify/max_user_watches", "w") as f: f.write("524288")
    except (OSError, ValueError): pass
    load_sums()
    if not SUMS: say("WARNING no package fingerprints on this system: system files are not watched")
    say(f"watching {len(SUMS)} system files, {len(HOMES)} home folder(s), services and the disk log")
    for fn, what in ((lambda: watch(WATCH_SYS if SUMS else [], check_sysfile, "system files"), "system files"),
                     (lambda: watch(HOMES, check_userfile, "home folders"), "home folders"),
                     (scanner, "new files for viruses"), (services, "services"), (kernel, "the disk log")):
        threading.Thread(target=guarded(fn, what), daemon=True).start()
    while True: time.sleep(3600)


if __name__ == "__main__":
    threading.excepthook = lambda a: say(f"WARNING a background check stopped ({a.exc_type.__name__}); the others carry on")
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        say("live watching stopped"); sys.exit(0)
    except Exception as e:
        say(f"WARNING live watching stopped unexpectedly ({type(e).__name__}). Start it again from the app."); sys.exit(1)
