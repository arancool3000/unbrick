#!/usr/bin/env python3
"""Unbrick Live (Linux / Raspberry Pi): watch the computer and fix damage the moment it happens.
  sudo python3 live.py <stick>
Watches (inotify, no polling of the disk):
  - system programs and libraries  -> a changed/deleted file is put back from its package (stick copy first, then internet)
  - users' folders                 -> a new file is virus-scanned; a virus is quarantined; locked files are unlocked
  - background services            -> a crash loop is stopped
  - the kernel log                 -> a disk error triggers a check of that disk
Every action is printed as one plain line so the app can show it live. Ctrl+C or the app's Stop ends it.
Nothing here ever shows a raw error: a watcher that fails says so in one line and the others carry on.
"""
import os, sys, subprocess, threading, time, re, hashlib, queue, shutil, pwd, glob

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
def load_sums():
    for f in glob.glob("/var/lib/dpkg/info/*.md5sums"):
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


def real(path):  # /bin is /usr/bin on modern systems
    for a, b in (("/bin/", "/usr/bin/"), ("/sbin/", "/usr/sbin/"), ("/lib/", "/usr/lib/")):
        if path.startswith(a) and path not in SUMS and path.replace(a, b, 1) in SUMS: return path.replace(a, b, 1)
    return path


def reinstall(pkg, why):
    with lock:
        if pkg in busy: return
        busy.add(pkg)
    try:
        deb = sorted(glob.glob(os.path.join(STICK, "Prepared", HOST, "debs", f"{pkg}_*.deb")))
        env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
        if deb and run(["dpkg", "-i", deb[-1]], env=env).returncode == 0: say(f"FIXED {why}: put {pkg} back from the stick's copy")
        elif run(["apt-get", "install", "--reinstall", "-y", "-qq", "-o", "Dpkg::Options::=--force-confold", pkg], env=env).returncode == 0:
            say(f"FIXED {why}: reinstalled {pkg}")
        else: say(f"WARNING could not restore {pkg} (no stick copy and no internet)")
    finally:
        time.sleep(3); busy.discard(pkg)


def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""): h.update(chunk)
    return h.hexdigest()


def check_sysfile(path):
    path = real(path)
    if path not in SUMS: return
    pkg = OWNER[path]
    if not os.path.lexists(path): reinstall(pkg, f"{path} was deleted"); return
    try:
        if os.path.isfile(path) and not os.path.islink(path) and md5(path) != SUMS[path]:
            reinstall(pkg, f"{path} was changed")
    except OSError: pass


def clam():
    c = shutil.which("clamscan"); env = dict(os.environ)
    pc = os.path.join(STICK, "Tools", "Linux", f"clamav-{os.uname().machine}")
    if not c and os.path.exists(os.path.join(pc, "bin", "clamscan")):
        c = os.path.join(pc, "bin", "clamscan"); env["LD_LIBRARY_PATH"] = os.path.join(pc, "lib"); env["CVD_CERTS_DIR"] = os.path.join(pc, "etc", "certs")
    return c, env


def links():
    try: return [i for i in os.listdir("/sys/class/net") if i != "lo"]
    except OSError: return []


def check_userfile(path):
    if "/Quarantine/" in path or not os.path.isfile(path): return
    tripped = re.search(r"\.(locked|encrypted|enc|crypt)$", path, re.I) or (
        "Unbrick reference - do not delete" in os.path.basename(path) and not os.path.exists(path + ".locked"))
    if tripped:
        if not lock.acquire(blocking=False): return          # one response at a time
        try:
            say(f"ALERT files are being locked ({os.path.basename(path)}): freezing it and catching its keys")
            r = run([sys.executable or "python3", os.path.join(HERE, "memcatch.py"), STICK] + HOMES, timeout=1800)
            for l in r.stdout.splitlines(): print(l, flush=True)
        finally: lock.release()
    if re.search(r"\.(locked|encrypted|enc|crypt)$", path, re.I):
        say("ALERT cutting the network and unlocking")
        nets = links()
        for i in nets: run(["ip", "link", "set", i, "down"], timeout=20)
        try:
            time.sleep(2)
            r = run([sys.executable or "python3", os.path.join(HERE, "unlock.py"), STICK] + HOMES, timeout=3600)
            for l in r.stdout.splitlines(): say(l.strip())
        finally:   # the network always comes back, even if unlocking failed
            for i in nets: run(["ip", "link", "set", i, "up"], timeout=20)
            say("network back on")
        return
    c, env = clam()
    if not c: return
    db = os.path.join(STICK, "Tools", "clamav-db")
    r = run([c] + ([f"--database={db}"] if os.path.isdir(db) else []) + ["--no-summary", path], timeout=600, env=env)
    if r.returncode == 1 and r.stdout.strip():
        sig = r.stdout.strip().split(": ")[-1].replace(" FOUND", "")
        qd = os.path.join(STICK, "Quarantine", f"{HOST}-live")
        try: os.makedirs(qd, exist_ok=True)
        except OSError: say(f"WARNING virus {sig} in {path}, but the stick can't be written to, so it was left in place"); return
        q = run(["bash", os.path.join(HERE, "quarantine.sh"), path, sig, qd, os.path.join(STICK, "Reports", f"{HOST}-live.txt")],
                env=dict(os.environ, MODE="auto"), timeout=300)
        if os.path.exists(path): say(f"WARNING virus {sig} in {path}: could not quarantine it")
        else: say(f"FIXED virus {sig} in {path}: locked in quarantine and removed")


def watch(paths, handler, what):
    if not paths: return
    try:
        p = subprocess.Popen(["inotifywait", "-m", "-r", "-q", "-e", "close_write,delete,moved_to,attrib,create", "--format", "%w%f|%e"] + paths,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace")
    except OSError:
        say(f"WARNING could not start watching {what}"); return
    err = []
    threading.Thread(target=lambda: err.extend(p.stderr.readlines()), daemon=True).start()
    for line in p.stdout:
        f = line.rstrip("\n").split("|")[0]
        threading.Thread(target=handler, args=(f,), daemon=True).start()
    p.wait(); time.sleep(0.5)
    if any("upper limit" in e for e in err):
        say(f"WARNING stopped watching {what}: this computer's limit on watched folders was reached")
    else:
        say(f"WARNING stopped watching {what}")


def services():
    seen = {}
    while True:
        for u in run(["systemctl", "--failed", "--no-legend", "--plain"], timeout=30).stdout.split():
            if not u.endswith(".service") or seen.get(u, 0) > time.time() - 60: continue
            seen[u] = time.time()
            run(["systemctl", "reset-failed", u], timeout=30); run(["systemctl", "restart", u], timeout=90); time.sleep(3)
            if run(["systemctl", "is-active", u], timeout=30).stdout.strip() == "active": say(f"FIXED {u} had crashed: running again")
            else: run(["systemctl", "disable", "--now", u], timeout=90); say(f"FIXED {u} kept crashing: switched off")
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
            except OSError: pass
            say(f"WARNING disk errors on the running system disk {dev}: a full check is booked for the next restart"); continue
        if mp and run(["umount", dev], timeout=60).returncode != 0:
            say(f"WARNING disk errors on {dev}, but it's in use: close what's using it and run Scan & Fix"); continue
        r = run(["e2fsck", "-f", "-y", dev], timeout=3600)
        if mp: run(["mount", dev, mp], timeout=60)
        say(f"FIXED disk errors on {dev}: repaired" if r.returncode <= 2 else f"WARNING {dev} could not be fully repaired")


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
    if not shutil.which("inotifywait"): say("WARNING live watching needs inotify-tools (no internet to install it)"); return 1
    try:   # big systems have more folders than the default limit allows; raise it until the next restart only
        lim = int(open("/proc/sys/fs/inotify/max_user_watches").read())
        if lim < 524288:
            with open("/proc/sys/fs/inotify/max_user_watches", "w") as f: f.write("524288")
    except (OSError, ValueError): pass
    load_sums()
    if not SUMS: say("WARNING no package fingerprints on this system: system files are not watched")
    say(f"watching {len(SUMS)} system files, {len(HOMES)} home folder(s), services and the disk log")
    for fn, what in ((lambda: watch(WATCH_SYS, check_sysfile, "system files"), "system files"),
                     (lambda: watch(HOMES, check_userfile, "home folders"), "home folders"),
                     (services, "services"), (kernel, "the disk log")):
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
