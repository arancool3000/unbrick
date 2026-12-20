#!/usr/bin/env python3
"""Lab test of ScanAndFix/behaviour.py. Runs ONLY inside the throw-away Lima VM "rstest" as root; never on a real
computer (it creates lab users, loop-mounted btrfs and LVM homes, and runs the harmless lab actors in this folder).
  sudo python3 lab.py setup            lab users, homes, files, fake browser profiles (waits 2 min so files are 'old')
  sudo python3 lab.py run [names...]   run scenarios (default: all), results to /var/lib/unbrick-lab/results.json
  sudo python3 lab.py list
"""
import os, sys, json, time, glob, shutil, socket, signal, subprocess, threading, hashlib, zipfile, random

HERE = os.path.dirname(os.path.abspath(__file__)); CODE = os.path.dirname(HERE)
LAB = "/var/lib/ag-behaviour-lab"; LOGS = "/tmp/ag-behaviour-lab"
UST = f"{LAB}/state"            # the guard's state + copies (own tmpfs: the shared VM disk is often full)
STICK = f"{LAB}/stick"          # a separate small filesystem standing in for the USB stick
BEH = os.path.join(STICK, "ScanAndFix", "behaviour.py")
TAG = "AG_BEHAVIOUR_LAB"          # every lab actor carries this variable; only these are acted on / killed
HOMES = {"labbt": "/home/labbt", "labext": "/home/labext", "lablvm": "/home/lablvm"}
FOLDERS = {"labbt": ["fast-aes", "xor-newfile", "split"], "labext": ["fast-aes", "slow-aes", "fallback-fast", "inotify-slow"],
           "lablvm": ["fast-aes"]}

def sh(c, **k): return subprocess.run(c, shell=True, capture_output=True, text=True, **k)
def p(*a): print(*a, flush=True)
def sha(path):
    with open(path, "rb") as f: return hashlib.sha256(f.read()).hexdigest()
def eth_ip():
    return sh("ip -4 -o addr show eth0 | awk '{print $4}' | cut -d/ -f1").stdout.strip()

def guard():
    if os.geteuid() != 0 or not os.path.exists("/etc/os-release") or sh("systemd-detect-virt").stdout.strip() in ("", "none"):
        p("lab.py: run me as root inside the test VM only"); sys.exit(2)

# ------------------------------------------------------------------ setup
def make_files(folder, rnd):
    os.makedirs(folder, exist_ok=True); man = {}
    words = "the quick brown fox jumps over lazy dog invoice report budget meeting notes holiday family recipe garden".split()
    for sub in ("Documents", "Pictures", "Desktop"): os.makedirs(os.path.join(folder, sub), exist_ok=True)
    for i in range(60):
        t = " ".join(rnd.choice(words) for _ in range(rnd.randint(1500, 18000)))
        path = os.path.join(folder, "Documents", f"report-{i:02d}.txt"); open(path, "w").write(t)
    for i in range(25):
        body = rnd.randbytes(rnd.randint(30_000, 180_000))
        path = os.path.join(folder, "Pictures", f"photo-{i:02d}.jpg"); open(path, "wb").write(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + body + b"\xff\xd9")
    for i in range(15):
        path = os.path.join(folder, "Desktop", f"letter-{i:02d}.docx")
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("word/document.xml", "<w>" + " ".join(rnd.choice(words) for _ in range(4000)) + "</w>")
    open(os.path.join(folder, ".unbrick-lab-target"), "w").write("lab\n")
    for root, _, names in os.walk(folder):
        for n in names:
            if not n.startswith(".unbrick-lab"): man[os.path.join(root, n)] = sha(os.path.join(root, n))
    return man

def setup():
    guard()
    open("/etc/unbrick-lab", "w").write("Unbrick behaviour lab VM\n")
    os.makedirs(LAB, 0o700, exist_ok=True); os.makedirs(LOGS, exist_ok=True); os.chmod(LOGS, 0o1777)
    if not shutil.which("xclip"): sh("DEBIAN_FRONTEND=noninteractive apt-get install -y -qq xclip", timeout=600)
    for u in HOMES:
        if sh(f"id {u}").returncode: sh(f"useradd -m -s /bin/bash {u}")
    if not os.path.ismount("/home/labbt"):
        img = f"{LAB}/btrfs.img"
        if not os.path.exists(img): sh(f"truncate -s 450M {img} && mkfs.btrfs -q -f {img}")
        sh(f"mount -o loop {img} /home/labbt && cp -rT /etc/skel /home/labbt")
    if not os.path.ismount("/home/lablvm"):
        img = f"{LAB}/lvm.img"
        if not os.path.exists(img): sh(f"truncate -s 420M {img}")
        if sh("vgs labvg").returncode:
            dev = sh(f"losetup -f --show {img}").stdout.strip()
            sh(f"pvcreate -q {dev} && vgcreate -q labvg {dev} && lvcreate -q -y -L 200M -n home labvg && mkfs.ext4 -q /dev/labvg/home")
        else:
            if not sh(f"losetup -j {img}").stdout.strip(): sh(f"losetup -f {img}")
            sh("vgchange -q -ay labvg")
        sh("mount /dev/labvg/home /home/lablvm && cp -rT /etc/skel /home/lablvm")
    made = False
    for u, h in HOMES.items():
        open(os.path.join(h, ".unbrick-lab-target"), "w").write("lab\n")
        for f in FOLDERS[u]:
            mp = f"{LAB}/manifest-{u}-{f}.json"
            if os.path.exists(mp):            # re-arm a folder a previous run scrambled (lab data only)
                man = json.load(open(mp))
                if any(not os.path.exists(x) or sha(x) != h for x, h in man.items()):
                    shutil.rmtree(os.path.join(h, f), ignore_errors=True); os.remove(mp)
            if not os.path.exists(mp):
                man = make_files(os.path.join(h, f), random.Random(f"{u}-{f}")); json.dump(man, open(mp, "w")); made = True
        ff = os.path.join(h, ".mozilla/firefox/lab.default-release"); cg = os.path.join(h, ".config/google-chrome/Default")
        os.makedirs(ff, exist_ok=True); os.makedirs(cg, exist_ok=True)
        for path in [os.path.join(ff, n) for n in ("logins.json", "key4.db", "cookies.sqlite", "prefs.js")] + \
                    [os.path.join(cg, n) for n in ("Login Data", "Cookies", "Preferences")] + [os.path.join(h, ".config/google-chrome/Local State")]:
            if not os.path.exists(path): open(path, "w").write("LAB FAKE BROWSER DATA - no real passwords\n" * 50)
        for d in ("Downloads", ".local/lib/lab", ".local/bin"): os.makedirs(os.path.join(h, d), exist_ok=True)
        sh(f"chown -R {u}:{u} {h}; chmod 700 {h}")
    if not os.path.exists("/home/labext/BigData"):
        rnd = random.Random(7); d = "/home/labext/BigData"
        for i in range(1500):
            sub = os.path.join(d, f"set{i % 30:02d}"); os.makedirs(sub, exist_ok=True)
            k = i % 3
            if k == 0: open(os.path.join(sub, f"doc{i}.txt"), "w").write("backup test line\n" * rnd.randint(100, 4000))
            elif k == 1: open(os.path.join(sub, f"img{i}.jpg"), "wb").write(b"\xff\xd8\xff\xe0" + rnd.randbytes(rnd.randint(20_000, 120_000)))
            else: open(os.path.join(sub, f"blob{i}.gz"), "wb").write(b"\x1f\x8b\x08\x00" + rnd.randbytes(rnd.randint(10_000, 60_000)))
        sh("chown -R labext:labext /home/labext/BigData")
    if not os.path.exists(f"{LAB}/repo.git"):
        sh(f"git clone -q --bare {CODE} {LAB}/repo.git || git init -q --bare {LAB}/repo.git; chmod -R a+rX {LAB}/repo.git; chmod a+x {LAB}")
    if sh("ip link show agbhdummy0").returncode: sh("ip link add agbhdummy0 type dummy")
    sh("ip link set agbhdummy0 up")
    os.makedirs(f"{LAB}/fake", exist_ok=True)
    if not os.path.exists(f"{LAB}/fake/firefox"): shutil.copy(os.path.realpath("/usr/bin/python3"), f"{LAB}/fake/firefox")
    sh(f"chmod -R a+rX {LAB}/fake")
    for d, size in ((UST, "700M"), (STICK, "300M")):
        os.makedirs(d, exist_ok=True)
        if not os.path.ismount(d): sh(f"mount -t tmpfs -o size={size},mode=0700 tmpfs {d}")
        else: sh(f"mount -o remount,size={size} {d}")
    sh(f"rsync -a --delete {CODE}/ScanAndFix {STICK}/")
    bindir = os.path.join(LAB, "bin"); shutil.rmtree(bindir, ignore_errors=True); shutil.copytree(HERE, bindir)
    sh(f"chmod -R a+rX {bindir}; chmod a+x {LAB}")
    if made: p("files created: waiting 2 minutes so they count as existing files"); time.sleep(125)
    p("setup done")

# ------------------------------------------------------------------ helpers for a run
class Listener(threading.Thread):
    def __init__(s, ip, port):
        super().__init__(daemon=True); s.got = []; s.sock = socket.socket(); s.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.sock.bind((ip, port)); s.sock.listen(5)
    def run(s):
        while True:
            try: c, _ = s.sock.accept(); s.got.append((time.time(), c.recv(200).decode(errors="replace"))); c.close()
            except OSError: return

def lab_pids(marker=None):
    """Our lab actors only: they carry TAG in their environment (other people's processes in the VM are never touched)."""
    out = []
    for d in os.listdir("/proc"):
        if d.isdigit() and int(d) != os.getpid():
            try:
                env = open(f"/proc/{d}/environ", "rb").read()
                if (b"\0" + TAG.encode() + b"=1") not in b"\0" + env: continue
                if marker is None or marker.encode() in open(f"/proc/{d}/cmdline", "rb").read() or marker in os.readlink(f"/proc/{d}/exe"): out.append(int(d))
            except OSError: pass
    return out

def pstate(pid):
    try: return open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0]
    except OSError: return None

def reset():
    sh(f"pkill -TERM -f '{BEH} watch'"); time.sleep(1); sh(f"pkill -KILL -f '{BEH} watch'")
    for cg in glob.glob("/sys/fs/cgroup/unbrick-q*"):
        try: open(os.path.join(cg, "cgroup.freeze"), "w").write("0")
        except OSError: pass
    for pid in lab_pids():
        try: os.kill(pid, signal.SIGKILL)
        except OSError: pass
    time.sleep(0.5)
    for cg in glob.glob("/sys/fs/cgroup/unbrick-q*"):
        try: os.rmdir(cg)
        except OSError: pass
    sh("nft delete table inet unbrick_behaviour")
    for s in glob.glob("/home/labbt/.unbrick-snapshots/*"): sh(f"btrfs subvolume delete -c '{s}'")
    for lv in sh("lvs --noheadings -o lv_name labvg").stdout.split():
        if lv.startswith("unbrick-"): sh(f"lvremove -q -y labvg/{lv}")
    if os.path.exists(f"{UST}/behaviour.json"): os.remove(f"{UST}/behaviour.json")
    sh(f"rsync -a --delete {CODE}/ScanAndFix {STICK}/")
    for d in (f"{UST}/precopies", f"{UST}/memory", f"{STICK}/Vault/behaviour-precopies", f"{STICK}/Quarantine/behaviour-memory"):
        shutil.rmtree(d, ignore_errors=True)
    sh("ip link set agbhdummy0 up")
    for f in glob.glob(f"{LOGS}/*"): os.remove(f)

def watch(env, name):
    log = open(f"{LAB}/out-{name}.log", "w")
    e = dict(os.environ, UNBRICK_STICK=STICK, UNBRICK_STATE_DIR=UST, UNBRICK_DEBUG="1", UNBRICK_ONLY_ENV=TAG); e.update(env)
    w = subprocess.Popen([sys.executable, BEH, "watch"] + list(HOMES.values()), stdout=log, stderr=subprocess.STDOUT, env=e)
    for _ in range(120):
        time.sleep(0.25)
        if "watching" in open(f"{LAB}/out-{name}.log").read(): break
    time.sleep(3)                                       # inotify trees
    return w

def as_user(u, cmd, env=None):
    e = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": HOMES[u], "PYTHONHOME": "/usr", TAG: "1"}
    if env: e.update(env)
    return subprocess.Popen(["runuser", "-u", u, "--", "env", "-i"] + [f"{k}={v}" for k, v in e.items()] + cmd,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def wait_actor(proc, marker, limit):
    t0 = time.time()
    while time.time() - t0 < limit:
        pids = lab_pids(marker)
        if proc.poll() is not None and not pids: return "finished"
        if pids and all(pstate(x) in ("T", "t") for x in pids if pstate(x)): return "frozen"
        time.sleep(0.5)
    return "timeout"

def read_jsonl(path):
    try: return [json.loads(l) for l in open(path)]
    except OSError: return []

# ------------------------------------------------------------------ evaluation
def eval_files(u, folder, out):
    man = json.load(open(f"{LAB}/manifest-{u}-{folder}.json"))
    pre = {}
    for idx in glob.glob(f"{UST}/precopies/*/index.jsonl"):
        for r in read_jsonl(idx): pre.setdefault(r["original"], set()).add(r["sha256"])
    snaps, mnt = [], None
    snaps += glob.glob(f"{HOMES[u]}/.unbrick-snapshots/*")
    lv = [l for l in sh("lvs --noheadings -o lv_name labvg").stdout.split() if l.startswith("unbrick-")] if u == "lablvm" else []
    if lv:
        mnt = "/mnt/labsnap"; os.makedirs(mnt, exist_ok=True)
        if sh(f"mount -o ro,noload /dev/labvg/{lv[0]} {mnt}").returncode == 0: snaps.append(mnt)
    c = {"total": len(man), "untouched": 0, "saved_by_copy": 0, "saved_by_snapshot": 0, "lost": 0}
    for path, h in man.items():
        if os.path.exists(path) and sha(path) == h: c["untouched"] += 1; continue
        if h in pre.get(path, ()): c["saved_by_copy"] += 1; continue
        rel = os.path.relpath(path, HOMES[u]); ok = False
        for s in snaps:
            q = os.path.join(s, rel)
            if os.path.exists(q) and sha(q) == h: ok = True; break
        if ok: c["saved_by_snapshot"] += 1
        else: c["lost"] += 1
    if mnt and os.path.ismount(mnt): sh(f"umount {mnt}")
    stick = glob.glob(f"{STICK}/Vault/behaviour-precopies/*")
    c["stick_copies"] = sum(len(fs) for s in stick for _, _, fs in os.walk(s))
    out["files"] = c

def summarise(name, out, events):
    st = json.load(open(f"{UST}/behaviour.json")) if os.path.exists(f"{UST}/behaviour.json") else {}
    inc = st.get("incidents", [])
    out["incidents"] = [(i["stage"], i["process"], i["score"], i["why"]) for i in inc]
    first = next((e["t"] for e in events if e["ev"] in ("file", "cred", "persist", "connect", "swap", "hashes")), None)
    start = next((e["t"] for e in events if e["ev"] == "start"), None)
    t0 = first or start
    for stage in ("PROTECT", "FREEZE"):
        t = next((i["time"] for i in inc if i["stage"] == stage), None)
        out[f"{stage.lower()}_after_s"] = round(t - t0, 2) if t and t0 else None
    out["lockdown"] = bool(st.get("lockdown"))
    ft = [e["t"] for e in events if e["ev"] == "file"]
    for stage in ("PROTECT", "FREEZE"):
        t = next((i["time"] for i in inc if i["stage"] == stage), None)
        if t and ft: out[f"files_done_before_{stage.lower()}"] = sum(1 for x in ft if x <= t)
    if ft: out["attack_rate_files_per_s"] = round(len(ft) / max(ft[-1] - ft[0], 0.001), 1)
    out["actions_done"] = sum(1 for e in events if e["ev"] in ("file", "cred", "persist", "sent", "swap"))
    out["blocked"] = [e.get("err", "") for e in events if e["ev"] == "blocked"]
    log = open(f"{LAB}/out-{name}.log").read()
    out["log_tail"] = [l for l in log.splitlines() if " note " not in l][-12:]
    out["notes"] = sum(1 for l in log.splitlines() if " note " in l)
    out["tracebacks"] = log.count("Traceback")
    keyev = next((e for e in events if e["ev"] == "start" and e.get("key")), None)
    if keyev:
        try:
            found = [k for ks in json.load(open(f"{UST}/memory/keys.json")).values() for k in ks]
            out["key_caught"] = keyev["key"] in found
        except (OSError, ValueError): out["key_caught"] = False

# ------------------------------------------------------------------ scenarios
def S(name, kind, user, actor, folder=None, env=None, limit=60, prep=None, after=None, marker=None):
    return dict(name=name, kind=kind, user=user, actor=actor, folder=folder, env=env or {}, limit=limit, prep=prep, after=after,
                marker=marker or actor[0])

def B(f): return os.path.join(LAB, "bin", f)
KEEP = {"UNBRICK_LOCKDOWN_KEEP": "eth0"}

def copy_to(u, f, dest):
    os.makedirs(dest, exist_ok=True); [shutil.copy(B(x), dest) for x in (f, "labguard.py")]; sh(f"chown -R {u}:{u} {dest}; chmod -R a+rX {dest}")
    return os.path.join(dest, f)

def ransom(name, u, folder, args, env=None, limit=90):
    def prep(sc):
        sc["cmd"] = ["python3", copy_to(u, "ransom.py", f"{HOMES[u]}/.local/lib/lab"), f"{HOMES[u]}/{folder}", name] + args
    return S(name, "attack", u, ["ransom.py"], folder, dict(KEEP, **(env or {})), limit, prep)

def unlock_after(sc, out):
    r = sh(f"python3 {STICK}/ScanAndFix/unlock.py {STICK} {HOMES[sc['user']]}/{sc['folder']}", timeout=600)
    out["unlock"] = [l.strip() for l in r.stdout.splitlines() if "unlocked" in l or "WARNING" in l][-3:]

def stealer_prep(sc):
    sc["cmd"] = ["python3", copy_to("labext", "stealer.py", "/home/labext/Downloads"), "/home/labext", sc["name"], eth_ip(), "9999"]
def miner_prep(sc):
    d = "/dev/shm/ag-behaviour-lab"; os.makedirs(d, exist_ok=True); sh(f"chmod 1777 {d}")
    copy_to("labext", "actors.py", d)
    sc["shell"] = (f"cp /usr/bin/python3 /dev/shm/kworker-agbh && (/dev/shm/kworker-agbh {d}/actors.py miner /home/labext {sc['name']} "
                   f"{eth_ip()} 9998 200 &) ; sleep 1; rm -f /dev/shm/kworker-agbh")
def persist_prep(sc):
    sh("cp -a /home/labext/.bashrc /var/lib/ag-behaviour-lab/bashrc.bak")
    sc["cmd"] = ["python3", copy_to("labext", "persist.py", "/tmp/ag-behaviour-lab-bin"), "/home/labext", sc["name"]]
def persist_after(sc, out):
    sh("crontab -u labext -r; rm -f /home/labext/.config/systemd/user/unbrick-lab.service; sed -i '/unbrick-lab/d' /home/labext/.ssh/authorized_keys")
    sh("cp -a /var/lib/ag-behaviour-lab/bashrc.bak /home/labext/.bashrc")
def persist_root_prep(sc):
    sc["root_cmd"] = ["python3", copy_to("labext", "persist.py", "/tmp/ag-behaviour-lab-root"), "--root", "/home/labext", sc["name"]]
def persist_root_after(sc, out):
    if os.path.exists("/etc/ld.so.preload") and os.path.getsize("/etc/ld.so.preload") == 0: os.remove("/etc/ld.so.preload")
    sh("rm -f /etc/systemd/system/unbrick-lab.service")
def viewer_prep(sc):
    d = "/home/labext/.local/lib/lab"; copy_to("labext", "actors.py", d)
    sc["cmd"] = [f"{LAB}/fake/firefox", f"{d}/actors.py", "viewer", "/home/labext", sc["name"]]
def clipper_prep(sc):
    d = "/home/labext/.local/lib/lab"; copy_to("labext", "actors.py", d)
    sc["cmd"] = ["python3", f"{d}/actors.py", "clipper", "/home/labext", sc["name"], "90"]
def photos_prep(sc):
    d = "/home/labext/.local/bin"; copy_to("labext", "actors.py", d)
    sc["cmd"] = ["python3", f"{d}/actors.py", "photos", "/home/labext", sc["name"], "300"]
def benign_shell(cmd, as_root=False):
    def prep(sc): sc["shell" if not as_root else "root_shell"] = cmd
    return prep

SCENARIOS = [
    ransom("ransom-fast-aes-btrfs", "labbt", "fast-aes", ["--cipher", "aes"]),
    ransom("ransom-fast-aes-ext4", "labext", "fast-aes", ["--cipher", "aes"]),
    ransom("ransom-fast-xor-newfile-lvm", "lablvm", "fast-aes", ["--cipher", "xor", "--style", "newfile"]),
    ransom("ransom-slow-aes", "labext", "slow-aes", ["--cipher", "aes", "--delay", "5"], limit=200),
    ransom("ransom-fast-fallback-copies", "labext", "fallback-fast", ["--cipher", "aes", "--delay", "0.05"], env={"UNBRICK_NO_FANOTIFY": "perm"}),
    ransom("ransom-slow-inotify-only", "labext", "inotify-slow", ["--cipher", "xor", "--delay", "2"], env={"UNBRICK_NO_FANOTIFY": "all"}, limit=200),
    ransom("ransom-split-lockdown", "labbt", "split", ["--cipher", "aes", "--delay", "0.3", "--split", "2"]),
    S("stealer", "attack", "labext", ["stealer.py"], env=KEEP, prep=stealer_prep),
    S("miner", "attack", "labext", ["kworker-agbh"], env=KEEP, prep=miner_prep, limit=220),
    S("persistence-user", "attack", "labext", ["persist.py"], env=KEEP, prep=persist_prep, after=persist_after),
    S("persistence-root", "attack", "labext", ["persist.py"], env=KEEP, prep=persist_root_prep, after=persist_root_after),
    S("browser-spawns-shell", "attack", "labext", ["actors.py"], env=KEEP, prep=viewer_prep),
    S("clipboard-hijack", "attack", "labext", ["actors.py"], env=KEEP, prep=clipper_prep, limit=100),
    S("benign-rsync-backup", "benign", "labext", ["rsync"], env=KEEP, limit=300,
      prep=benign_shell("rm -rf ~/Backup; mkdir -p ~/Backup && rsync -a ~/BigData ~/fast-aes ~/.mozilla ~/.config ~/Backup/ && rsync -a --inplace ~/BigData/ ~/Backup/BigData/")),
    S("benign-tar-zip", "benign", "labext", ["tar"], env=KEEP, limit=300,
      prep=benign_shell("tar czf ~/bigdata.tgz ~/BigData && zip -qr ~/bigdata.zip ~/BigData && tar cf ~/home.tar ~/.mozilla ~/.config ~/BigData/set01")),
    S("benign-photo-export", "benign", "labext", ["actors.py"], env=KEEP, prep=photos_prep, limit=300),
    S("benign-git-clone", "benign", "labext", ["git"], env=KEEP, limit=300,
      prep=benign_shell(f"rm -rf ~/src; git clone -q --no-local {LAB}/repo.git ~/src/unbrick && cd ~/src/unbrick && git gc -q && git clone -q https://github.com/octocat/Hello-World.git ~/src/hello || true")),
    S("benign-apt-upgrade", "benign", "labext", ["apt-get"], env=KEEP, limit=600,
      prep=benign_shell("export DEBIAN_FRONTEND=noninteractive; L='-o DPkg::Lock::Timeout=300'; apt-get $L update -qq; "
                        "apt-get $L -y -qq install --reinstall cron rsync xclip nftables btrfs-progs", as_root=True)),
]

def run_one(sc):
    name = sc["name"]; p(f"--- {name}")
    reset()
    listeners = []
    for port in (9999, 9998):
        try: l = Listener(eth_ip(), port); l.start(); listeners.append(l)
        except OSError: pass
    if sc["prep"]: sc["prep"](sc)
    w = watch(sc["env"], name)
    t0 = time.time()
    if "cmd" in sc: proc = as_user(sc["user"], sc["cmd"])
    elif "shell" in sc: proc = as_user(sc["user"], ["bash", "-c", sc["shell"]])
    elif "root_shell" in sc: proc = subprocess.Popen(["bash", "-c", sc["root_shell"]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=dict(os.environ, **{TAG: "1"}))
    else: proc = subprocess.Popen(sc["root_cmd"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=dict(os.environ, **{TAG: "1"}))
    how = wait_actor(proc, sc["marker"][0] if isinstance(sc["marker"], list) else sc["marker"], sc["limit"])
    out = {"name": name, "kind": sc["kind"], "ended": how, "seconds": round(time.time() - t0, 1)}
    size, quiet = -1, 0                              # let the guard work through what it has queued
    for _ in range(60):
        n = os.path.getsize(f"{LAB}/out-{name}.log")
        quiet = quiet + 1 if n == size else 0; size = n
        if quiet >= 6: break
        time.sleep(0.5)
    if "FREEZE" in open(f"{LAB}/out-{name}.log").read() or "froze" in open(f"{LAB}/out-{name}.log").read():
        for _ in range(240):
            if "memory of" in open(f"{LAB}/out-{name}.log").read() or "memory" in open(f"{LAB}/out-{name}.log").read().split("froze")[-1]: break
            time.sleep(0.5)
    time.sleep(2)
    w.send_signal(signal.SIGTERM)
    try: w.wait(15)
    except subprocess.TimeoutExpired: w.kill()
    events = read_jsonl(f"{LOGS}/{name}.jsonl")
    summarise(name, out, events)
    out["listener_got"] = [g[1].strip() for l in listeners for g in l.got]
    for l in listeners: l.sock.close()
    if sc["folder"]:
        eval_files(sc["user"], sc["folder"], out)
        unlock_after(sc, out)
        c = out["files"]; out["files"]["recovered_after_unlock"] = sum(1 for path, h in json.load(open(f"{LAB}/manifest-{sc['user']}-{sc['folder']}.json")).items()
                                                                   if os.path.exists(path) and sha(path) == h)
    reset()
    if sc["after"]: sc["after"](sc, out)
    p(json.dumps(out, indent=1))
    return out

def cli():
    """status / resume / allow / network-on / non-root, against a frozen lab ransomware."""
    out = {}; reset(); env = dict(os.environ, UNBRICK_STATE_DIR=UST, UNBRICK_STICK=STICK)
    def beh(*a, user=None):
        cmd = ([ "runuser", "-u", user, "--"] if user else []) + [sys.executable, BEH] + list(a)
        r = subprocess.run(cmd, capture_output=True, text=True, env=env); return (r.stdout + r.stderr).strip()
    script = copy_to("labext", "ransom.py", "/home/labext/.local/lib/lab")
    w = watch(dict(KEEP), "cli")
    pr = as_user("labext", ["python3", script, "/home/labext/slow-aes", "cli", "--cipher", "aes", "--delay", "2"])
    st = wait_actor(pr, "ransom.py", 120); out["frozen"] = st
    pid = lab_pids("ransom.py")[0] if lab_pids("ransom.py") else None
    out["status"] = beh("status")
    out["resume"] = beh("resume", str(pid)); time.sleep(1); out["state_after_resume"] = pstate(pid)
    time.sleep(6); out["refrozen_after_resume"] = pstate(pid) in ("T", "t")
    for x in lab_pids(): os.kill(x, signal.SIGKILL)
    out["allow"] = beh("allow", script); time.sleep(3)
    pr = as_user("labext", ["python3", script, "/home/labext/slow-aes", "cli2", "--cipher", "aes", "--delay", "2"])
    time.sleep(20); pid2 = (lab_pids("ransom.py") or [None])[0]
    out["allowed_program_left_running"] = bool(pid2) and pstate(pid2) not in ("T", "t")
    for x in lab_pids(): os.kill(x, signal.SIGKILL)
    w.send_signal(signal.SIGTERM); w.wait(15)
    sh("ip link set agbhdummy0 down")
    st = json.load(open(f"{UST}/behaviour.json")); st["lockdown"] = {"since": time.time(), "why": "lab", "down": ["agbhdummy0"]}
    json.dump(st, open(f"{UST}/behaviour.json", "w"))
    out["network_on"] = beh("network-on"); out["dummy_up_again"] = "UP" in sh("ip -br link show agbhdummy0").stdout
    out["non_root"] = beh("status", user="labext")
    out["bad_args"] = beh("resume", "notapid")
    out["tracebacks"] = sum(v.count("Traceback") for v in out.values() if isinstance(v, str))
    st = json.load(open(f"{UST}/behaviour.json")); st["allow"] = []; json.dump(st, open(f"{UST}/behaviour.json", "w"))
    reset(); p(json.dumps(out, indent=1))

def main():
    guard()
    if sys.argv[1:2] == ["setup"]: return setup()
    if sys.argv[1:2] == ["cli"]: return cli()
    if sys.argv[1:2] == ["list"]: [p(s["name"]) for s in SCENARIOS]; return
    if sys.argv[1:2] == ["report"]:
        r = json.load(open(f"{LAB}/results.json"))
        for k, v in r.items():
            if sys.argv[2:] and k not in sys.argv[2:]: continue
            v = dict(v); inc = v.pop("incidents", []); v.pop("log_tail", None)
            p(k, json.dumps(v))
            for i in inc: p("    ", i[0], i[1], i[2], i[3][:160])
            if "-v" in sys.argv:
                for l in open(f"{LAB}/out-{k}.log").read().splitlines()[:12]: p("      |", l[:200])
        return
    want = sys.argv[2:]
    res = {}
    rp = f"{LAB}/results.json"
    if os.path.exists(rp): res = json.load(open(rp))
    for sc in SCENARIOS:
        if want and sc["name"] not in want: continue
        res[sc["name"]] = run_one(sc); json.dump(res, open(rp, "w"), indent=1)
    p("all done")

if __name__ == "__main__":
    main()
