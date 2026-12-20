#!/usr/bin/env python3
"""Unbrick Live (Linux / Raspberry Pi): watch the computer and fix damage the moment it happens.
  sudo python3 live.py <stick>
Watches (inotify, no polling of the disk):
  - system programs and libraries  -> a changed/deleted file is put back from its package (stick copy first, then internet)
  - users' folders                 -> a new file is virus-scanned; a virus is quarantined; locked files are unlocked
  - background services            -> a crash loop is stopped
  - the kernel log                 -> a disk error triggers a check of that disk
Every action is printed as one plain line so the app can show it live. Ctrl+C or the app's Stop ends it.
"""
import os, sys, subprocess, threading, time, re, hashlib, queue, shutil, pwd

STICK = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.join(STICK, "ScanAndFix"); HOST = os.uname().nodename
WATCH_SYS = ["/usr/bin", "/usr/sbin", "/usr/lib", "/bin", "/sbin", "/lib"]
HOMES = sorted({p.pw_dir for p in pwd.getpwall() if p.pw_dir.startswith("/home/") and os.path.isdir(p.pw_dir)})
events = queue.Queue(); busy = set(); lock = threading.Lock()

def say(t): print(time.strftime("%H:%M:%S ") + t, flush=True)
def sh(c, **k): return subprocess.run(c, shell=True, capture_output=True, text=True, **k)

# --- what each package's files should look like (dpkg keeps the fingerprints) ---
OWNER, SUMS = {}, {}
def load_sums():
    import glob
    for f in glob.glob("/var/lib/dpkg/info/*.md5sums"):
        pkg = os.path.basename(f)[:-8].split(":")[0]
        for line in open(f, errors="replace"):
            parts = line.rstrip("\n").split("  ", 1)
            if len(parts) == 2: SUMS["/" + parts[1]] = parts[0]; OWNER["/" + parts[1]] = pkg
    for d in open("/var/lib/dpkg/diversions", errors="replace").read().splitlines() if os.path.exists("/var/lib/dpkg/diversions") else []:
        SUMS.pop(d, None)

def real(path):  # /bin is /usr/bin on modern systems
    for a, b in (("/bin/", "/usr/bin/"), ("/sbin/", "/usr/sbin/"), ("/lib/", "/usr/lib/")):
        if path.startswith(a) and path not in SUMS and path.replace(a, b, 1) in SUMS: return path.replace(a, b, 1)
    return path

def reinstall(pkg, why):
    with lock:
        if pkg in busy: return
        busy.add(pkg)
    try:
        deb = sorted(__import__("glob").glob(os.path.join(STICK, "Prepared", HOST, "debs", f"{pkg}_*.deb")))
        if deb and sh(f"dpkg -i '{deb[-1]}'").returncode == 0: say(f"FIXED {why}: put {pkg} back from the stick's copy")
        elif sh(f"DEBIAN_FRONTEND=noninteractive apt-get install --reinstall -y -qq {pkg}", timeout=600).returncode == 0: say(f"FIXED {why}: reinstalled {pkg}")
        else: say(f"WARNING could not restore {pkg} (no stick copy and no internet)")
    finally:
        time.sleep(3); busy.discard(pkg)

def check_sysfile(path):
    path = real(path)
    if path not in SUMS: return
    pkg = OWNER[path]
    if not os.path.lexists(path): reinstall(pkg, f"{path} was deleted"); return
    try:
        if os.path.isfile(path) and hashlib.md5(open(path, "rb").read()).hexdigest() != SUMS[path]:
            reinstall(pkg, f"{path} was changed")
    except OSError: pass

def clam():
    c = shutil.which("clamscan"); env = dict(os.environ)
    pc = os.path.join(STICK, "Tools", "Linux", f"clamav-{os.uname().machine}")
    if not c and os.path.exists(os.path.join(pc, "bin", "clamscan")):
        c = os.path.join(pc, "bin", "clamscan"); env["LD_LIBRARY_PATH"] = os.path.join(pc, "lib"); env["CVD_CERTS_DIR"] = os.path.join(pc, "etc", "certs")
    return c, env

def check_userfile(path):
    if "/Quarantine/" in path or not os.path.isfile(path): return
    tripped = re.search(r"\.(locked|encrypted|enc|crypt)$", path, re.I) or (
        "Unbrick reference - do not delete" in os.path.basename(path) and not os.path.exists(path + ".locked"))
    if tripped:
        if not lock.acquire(blocking=False): return          # one response at a time
        try:
            say(f"ALERT files are being locked ({os.path.basename(path)}): freezing it and catching its keys")
            r = sh(f"python3 '{HERE}/memcatch.py' '{STICK}' {' '.join(HOMES)}")
            for l in r.stdout.splitlines(): print(l, flush=True)
        finally: lock.release()
    if re.search(r"\.(locked|encrypted|enc|crypt)$", path, re.I):
        say(f"ALERT cutting the network and unlocking")
        sh("for i in $(ls /sys/class/net | grep -v lo); do ip link set $i down; done"); time.sleep(2)
        r = sh(f"python3 '{HERE}/unlock.py' '{STICK}' {' '.join(HOMES)}")
        for l in r.stdout.splitlines(): say(l.strip())
        sh("for i in $(ls /sys/class/net | grep -v lo); do ip link set $i up; done"); say("network back on"); return
    c, env = clam()
    if not c: return
    db = os.path.join(STICK, "Tools", "clamav-db")
    r = subprocess.run([c, f"--database={db}", "--no-summary", path], capture_output=True, text=True, env=env)
    if r.returncode == 1:
        sig = r.stdout.strip().split(": ")[-1].replace(" FOUND", "")
        qd = os.path.join(STICK, "Quarantine", f"{HOST}-live"); os.makedirs(qd, exist_ok=True)
        subprocess.run(["bash", os.path.join(HERE, "quarantine.sh"), path, sig, qd, os.path.join(STICK, "Reports", f"{HOST}-live.txt")],
                       env=dict(os.environ, MODE="auto"), capture_output=True)
        say(f"FIXED virus {sig} in {path}: locked in quarantine and removed")

def watch(paths, handler):
    p = subprocess.Popen(["inotifywait", "-m", "-r", "-q", "-e", "close_write,delete,moved_to,attrib,create", "--format", "%w%f|%e"] + paths,
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    for line in p.stdout:
        f = line.rstrip("\n").split("|")[0]
        threading.Thread(target=handler, args=(f,), daemon=True).start()

def services():
    seen = {}
    while True:
        for u in sh("systemctl --failed --no-legend --plain").stdout.split():
            if not u.endswith(".service") or seen.get(u, 0) > time.time() - 60: continue
            seen[u] = time.time()
            sh(f"systemctl reset-failed {u}; systemctl restart {u}"); time.sleep(3)
            if sh(f"systemctl is-active {u}").stdout.strip() == "active": say(f"FIXED {u} had crashed: running again")
            else: sh(f"systemctl disable --now {u}"); say(f"FIXED {u} kept crashing: switched off")
        time.sleep(5)

def kernel():
    p = subprocess.Popen(["dmesg", "-w", "--level=err,crit,alert,emerg"], stdout=subprocess.PIPE, text=True, stderr=subprocess.DEVNULL)
    for line in p.stdout:
        m = re.search(r"EXT[234]-fs error \(device ([a-z0-9]+)\)", line)
        if m:
            dev = "/dev/" + m.group(1)
            if sh(f"findmnt -n -S {dev} -o TARGET").stdout.strip() == "/":
                sh("touch /forcefsck"); say(f"WARNING disk errors on the running system disk {dev}: a full check is booked for the next restart")
            else:
                mp = sh(f"findmnt -n -S {dev} -o TARGET").stdout.strip()
                if mp: sh(f"umount {dev}")
                r = sh(f"e2fsck -f -y {dev}")
                if mp: sh(f"mount {dev} {mp}")
                say(f"FIXED disk errors on {dev}: repaired" if r.returncode <= 2 else f"WARNING {dev} could not be fully repaired")

if __name__ == "__main__":
    if not shutil.which("inotifywait"):
        sh("DEBIAN_FRONTEND=noninteractive apt-get install -y -qq inotify-tools")
    if not shutil.which("inotifywait"): say("WARNING live watching needs inotify-tools"); sys.exit(1)
    load_sums()
    say(f"watching {len(SUMS)} system files, {len(HOMES)} home folder(s), services and the disk log")
    for t in (lambda: watch(WATCH_SYS, check_sysfile), lambda: watch(HOMES, check_userfile), services, kernel):
        threading.Thread(target=t, daemon=True).start()
    while True: time.sleep(3600)
