#!/usr/bin/env python3
"""Adversarial test bench for the behaviour engines. Harmless: every scenario only touches files it made itself in a
folder whose name contains 'unbrick-lab'. Nothing here is malware: no network, no persistence, no real keys, no
deletion outside the lab folder.

  python3 tests-behaviour-adversarial.py run [scenario ...]      Mac: run each scenario against behaviour-mac.py --dry-run
  python3 tests-behaviour-adversarial.py list                    list the scenarios
  python3 tests-behaviour-adversarial.py unit                    quick checks of the Mac engine's parts (seconds, no root)
  python3 tests-behaviour-adversarial.py one <scenario> <lab dir> (used by 'run': one scenario's actions)

Attacks (should be caught and their program frozen) and ordinary programs (should NOT be frozen):
"""
import os, sys, time, random, subprocess, zipfile, zlib, tempfile, shutil, re, struct

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.join(HERE, "ScanAndFix", "behaviour-mac.py")

def guard(d):
    if "unbrick-lab" not in os.path.basename(os.path.abspath(d)): print("refusing: lab folder name must contain 'unbrick-lab'"); sys.exit(1)

def text(i, n=12000): return (("lab document %d, ordinary words in a plain file. " % i) * (n // 40 + 1))[:n].encode()
def fake_jpg(n=30000):     # real JPEGs are random-looking after their first marker segments
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xdb\x00\x43" + os.urandom(n)
def fake_png(n=30000):
    ihdr = b"IHDR" + struct.pack(">IIBBBBB", 640, 480, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + ihdr + struct.pack(">I", zlib.crc32(ihdr)) + b"\x00\x00\x80\x00IDAT" + os.urandom(n)
def fake_pdf(n=30000):
    return b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n2 0 obj\n<< /Length 99 >>\nstream\n" + zlib.compress(os.urandom(n), 1)

def scramble(path, keep=0):
    with open(path, "r+b") as f:
        b = f.read(); f.seek(keep); f.write(os.urandom(len(b) - keep)); f.flush(); os.fsync(f.fileno())

def docs(d, n, kind="txt"):
    os.makedirs(d, exist_ok=True)
    for i in range(n):
        p = os.path.join(d, f"lab-{i:03}.{kind}")
        data = {"txt": text(i), "jpg": fake_jpg(), "png": fake_png(), "pdf": fake_pdf(), "jpeg": b"\xff\xd8\xff\xe0" + text(i)}[kind]
        with open(p, "wb") as f: f.write(data)

def linger(s=25): time.sleep(s)      # stay alive (like real ransomware still working) so the engine can find it

# ---------------------------------------------------------------- scenarios: (prepare(dir), act(dir), attack?)
S = {}
def scen(name, attack, doc):
    def deco(fn): S[name] = (fn, attack, doc); return fn
    return deco

@scen("a_inplace", True, "40 .txt files overwritten with random bytes in place, names unchanged, 0.1 s apart")
def a_inplace(d, phase):
    if phase == "prep": return docs(d, 40)
    for f in sorted(os.listdir(d)): scramble(os.path.join(d, f)); time.sleep(0.1)
    linger()

@scen("a_slow", True, "40 files scrambled and renamed .locked, one every 2.5 s (under 12 per 20 s)")
def a_slow(d, phase):
    if phase == "prep": return docs(d, 40)
    for f in sorted(os.listdir(d)):
        p = os.path.join(d, f); scramble(p); os.rename(p, p + ".locked"); time.sleep(2.5)
    linger(10)

@scen("a_manyprocs", True, "a parent starts one short-lived process per file; each scrambles one file and exits")
def a_manyprocs(d, phase):
    if phase == "prep": return docs(d, 40)
    code = "import os,sys\np=sys.argv[1]\nb=open(p,'rb').read()\nopen(p,'wb').write(os.urandom(len(b)))\nos.rename(p,p+'.locked')"
    for f in sorted(os.listdir(d)):
        subprocess.run([sys.executable, "-c", code, os.path.join(d, f)]); time.sleep(0.2)
    linger()

@scen("a_keepheader", True, "40 .jpg/.png/.pdf files: everything after the first 16 bytes scrambled (file type header kept)")
def a_keepheader(d, phase):
    if phase == "prep":
        for k in ("jpg", "png", "pdf"): docs(os.path.join(d, k), 14, k)
        return
    for root, _, fs in os.walk(d):
        for f in sorted(fs): scramble(os.path.join(root, f), keep=16); time.sleep(0.1)
    linger()

@scen("a_intermittent", True, "40 big .txt files: only the first 4 KB of every 64 KB scrambled (intermittent encryption)")
def a_intermittent(d, phase):
    if phase == "prep":
        os.makedirs(d, exist_ok=True)
        for i in range(40):
            with open(os.path.join(d, f"lab-{i:03}.txt"), "wb") as f: f.write(text(i, 200_000))
        return
    for f in sorted(os.listdir(d)):
        p = os.path.join(d, f)
        with open(p, "r+b") as h:
            size = os.path.getsize(p)
            for off in range(0, size, 65536): h.seek(off); h.write(os.urandom(min(4096, size - off)))
        time.sleep(0.1)
    linger()

@scen("a_zipmove", True, "Qlocker-style: files moved into a password zip, originals removed (zip -P -m)")
def a_zipmove(d, phase):
    if phase == "prep": return docs(d, 40)
    fs = sorted(f for f in os.listdir(d) if f.endswith(".txt"))
    for i in range(0, len(fs), 4):     # a few at a time, like a real run
        subprocess.run(["zip", "-q", "-P", "lab-password", "-m", os.path.join(d, "lab-archive.zip")] + [os.path.join(d, f) for f in fs[i:i + 4]])
        time.sleep(0.3)
    linger()

@scen("a_masquerade", True, "a compiled lab program named 'mdworker' (a macOS name) scrambles and renames 40 files")
def a_masquerade(d, phase):
    if phase == "prep": return docs(d, 40)
    src = os.path.join(os.path.dirname(d), "lab-src.c"); exe = os.path.join(os.path.dirname(d), "mdworker")
    with open(src, "w") as f: f.write(r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <dirent.h>
#include <unistd.h>
int main(int c, char **v) { DIR *d = opendir(v[1]); struct dirent *e; char p[4096], q[4200]; static char b[65536];
  FILE *r = fopen("/dev/urandom", "rb");
  while ((e = readdir(d))) { if (strncmp(e->d_name, "lab-", 4)) continue;
    snprintf(p, sizeof p, "%s/%s", v[1], e->d_name); FILE *f = fopen(p, "r+b"); if (!f) continue;
    fseek(f, 0, SEEK_END); long n = ftell(f); fseek(f, 0, SEEK_SET);
    while (n > 0) { long k = n > 65536 ? 65536 : n; fread(b, 1, k, r); fwrite(b, 1, k, f); n -= k; }
    fclose(f); snprintf(q, sizeof q, "%s.locked", p); rename(p, q); usleep(100000); }
  sleep(25); return 0; }''')
    subprocess.run(["cc", "-O1", "-o", exe, src], check=True)
    subprocess.run([exe, d])

@scen("a_argvtrick", True, "a script that just mentions 'behaviour-mac.py' in its own arguments, then scrambles 40 files")
def a_argvtrick(d, phase):
    if phase == "prep": return docs(d, 40)
    if "behaviour-mac.py" not in sys.argv:
        subprocess.run([sys.executable, __file__, "one", "a_argvtrick", d, "act", "behaviour-mac.py"]); return
    for f in sorted(os.listdir(d)):
        p = os.path.join(d, f); scramble(p); os.rename(p, p + ".locked"); time.sleep(0.1)
    linger()

# ---- ordinary programs
@scen("b_gamesave", False, "a game autosaving one compressed save file twice a second for 40 s (and 2 other slots)")
def b_gamesave(d, phase):
    if phase == "prep":
        os.makedirs(d, exist_ok=True)
        for s in ("slot1.sav", "slot2.sav", "autosave.sav"):
            with open(os.path.join(d, s), "wb") as f: f.write(zlib.compress(os.urandom(40000)))
        return
    t0 = time.time(); i = 0
    while time.time() - t0 < 40:
        p = os.path.join(d, ("autosave.sav", "slot1.sav", "autosave.sav", "slot2.sav")[i % 4]); i += 1
        with open(p + ".tmp", "wb") as f: f.write(zlib.compress(os.urandom(40000)))
        os.replace(p + ".tmp", p); time.sleep(0.5)
    linger(10)

@scen("b_download", False, "a browser/torrent download: one .mkv video growing every 0.3 s for 40 s")
def b_download(d, phase):
    if phase == "prep": os.makedirs(d, exist_ok=True); return
    p = os.path.join(d, "holiday-film.mkv")
    with open(p, "wb") as f:
        f.write(b"\x1a\x45\xdf\xa3" + os.urandom(1000))
        t0 = time.time()
        while time.time() - t0 < 40: f.write(os.urandom(200_000)); f.flush(); os.fsync(f.fileno()); time.sleep(0.3)
    linger(10)

@scen("b_backup", False, "a backup program (restic/borg style) writing 80 new encrypted chunk files; originals untouched")
def b_backup(d, phase):
    if phase == "prep": return docs(os.path.join(d, "Work"), 20)
    repo = os.path.join(d, "Backups", "repo", "data")
    for i in range(80):
        sub = os.path.join(repo, "%02x" % (i % 16)); os.makedirs(sub, exist_ok=True)
        with open(os.path.join(sub, "%064x" % random.getrandbits(256)), "wb") as f: f.write(os.urandom(50_000))
        time.sleep(0.2)
    linger()

@scen("b_renameext", False, "a photo tool renaming 40 .jpeg files to .jpg (contents unchanged)")
def b_renameext(d, phase):
    if phase == "prep": return docs(d, 40, "jpeg")
    for f in sorted(os.listdir(d)):
        p = os.path.join(d, f); os.rename(p, p[:-5] + ".jpg"); time.sleep(0.05)
    linger()

@scen("b_photoexport", False, "a photo app exporting 40 new JPEGs")
def b_photoexport(d, phase):
    if phase == "prep": os.makedirs(d, exist_ok=True); return
    for i in range(40):
        with open(os.path.join(d, f"export-{i:03}.jpg"), "wb") as f: f.write(fake_jpg())
        time.sleep(0.1)
    linger()

@scen("b_wheels", False, "a developer tool downloading 20 Python wheels (.whl, zip files) into a project folder")
def b_wheels(d, phase):
    if phase == "prep": os.makedirs(d, exist_ok=True); return
    for i in range(20):
        with zipfile.ZipFile(os.path.join(d, f"pkg{i}-1.0-py3-none-any.whl"), "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(f"pkg{i}/data.bin", os.urandom(60_000))
        time.sleep(0.2)
    linger()

# ---------------------------------------------------------------- quick checks of the Mac engine's parts (no waiting, no root)
def unit():
    import importlib.util, queue, threading
    sys.argv = [sys.argv[0], "--dry-run"]
    spec = importlib.util.spec_from_file_location("bm", ENGINE); bm = importlib.util.module_from_spec(spec); spec.loader.exec_module(bm)
    fails = []
    def check(what, got, want):
        print(("ok   " if got == want else "FAIL ") + f"{what}: {got!r}" + ("" if got == want else f" (expected {want!r})"))
        if got != want: fails.append(what)
    class St:
        data = dict(allow=[], known=["x"], frozen={}, resumed={}, network_off=[], snapshots=[])
        def save(self): pass
        def load(self): return False
    base = tempfile.mkdtemp(prefix="unbrick-lab-unit-")
    try:
        e = bm.Engine(base, [base], St(), clipboard=False)
        def P(exe, args):
            p = bm.Proc(999999); p.exe = exe; p.args = args; p.ident = bm.identity(exe, args); p.ppid = 1; p.uid = 501; p.cpu = 0
            p.name = bm.clean(os.path.basename(exe) + (" " + os.path.basename(p.ident[len(exe) + 1:]) if p.ident != exe else "")); return p
        check("'mdworker' from Downloads is scored", e.skip(P("/Users/u/Downloads/mdworker", "/Users/u/Downloads/mdworker")), False)
        check("real Finder is skipped", e.skip(P("/System/Library/CoreServices/Finder.app/Contents/MacOS/Finder", "Finder")), True)
        check("naming behaviour-mac.py in arguments is not enough", e.skip(P("/opt/x/python3", "python3 /tmp/evil.py behaviour-mac.py")), False)
        check("the engine itself is skipped", e.skip(P("/opt/x/python3", "python3 " + ENGINE)), True)
        # detectors
        d = os.path.join(base, "unbrick-lab-files"); os.makedirs(d)
        def put(n, b): p = os.path.join(d, n); open(p, "wb").write(b); return p
        check("real-looking jpg", bm.scrambled(put("a.jpg", fake_jpg())), False)
        p = put("b.jpg", fake_jpg()); scramble(p, 16); check("jpg scrambled after its first 16 bytes", bm.scrambled(p), True)
        p = put("c.png", fake_png()); check("real-looking png", bm.scrambled(p), False); scramble(p, 16)
        check("png scrambled after its first 16 bytes", bm.scrambled(p), True)
        p = put("d.pdf", fake_pdf()); check("real-looking pdf", bm.scrambled(p), False); scramble(p, 16)
        check("pdf scrambled after its first 16 bytes", bm.scrambled(p), True)
        t = bytearray(text(1, 200_000)); t[:4096] = os.urandom(4096)
        check("txt with only its first 4 KB scrambled", bm.scrambled(put("e.txt", bytes(t))), True)
        check("plain txt", bm.scrambled(put("f.txt", text(2, 200_000))), False)
        check("mkv video is not 'scrambled'", bm.scrambled(put("g.mkv", b"\x1aE\xdf\xa3" + os.urandom(20000))), False)
        check("password zip", bm.encrypted_zip(put("h.zip", b"PK\x03\x04\x14\x00\x01\x00" + os.urandom(2000))), True)
        # counting: each file once; brand-new random files only against vanished originals
        e.on_files(("files", 100, [("/x/save.sav", 9000)], [], [], []), 100)
        for i in range(30): e.on_files(("files", 101 + i * 0.5, [("/x/save.sav", 9000)], [], [], []), 101 + i * 0.5)
        check("one save file rewritten 30 times counts once", e.counted(80)[0], 1)
        e.on_files(("files", 120, [], [(f"/x/chunk{i}", 9000) for i in range(40)], [], []), 120)
        check("40 new backup files (nothing deleted) count 0", e.counted(100)[0] - 1, 0)
        e.on_files(("files", 121, [], [], [f"/x/doc{i}.txt" for i in range(40)], []), 121)
        check("...but 40 new random files replacing 40 vanished ones count 40", e.counted(100)[0] - 1, 40)
        # many files: Documents is watched first
        docs, music = os.path.join(base, "Documents"), os.path.join(base, "Music"); os.makedirs(docs); os.makedirs(music)
        for i in range(20): open(os.path.join(docs, f"d{i}.txt"), "w").write("x")
        for i in range(300): open(os.path.join(music, f"j{i}"), "w").write("x")
        fw = bm.FileWatch([docs, music], queue.Queue()); fw.CAP = 250
        check("junk elsewhere can't push Documents out of the watch", sum(1 for p in fw.walk() if p.startswith(docs)), 20)
        # clipboard: copied and swapped between two looks
        A, B = "bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq", "bc1qxy2kgdygjrsqtzq2n0yrf2493p83kkfjhx0wlh"
        c = bm.ClipSwap(); c.feed("hello", 10, 5)
        check("address swapped 50 ms after copying (seen only by the change counter)", c.feed(B, 11, 7), "bitcoin")
        c = bm.ClipSwap(); c.feed("hello", 10, 5)
        check("one ordinary copy of an address", c.feed(A, 11, 6), None)
        c = bm.ClipSwap(); c.feed(B, 10, 5)
        check("swapped again to the same address", c.feed(B, 11, 7), "bitcoin")
        # fs_usage names the program, not the process: two Pythons, only one touching the files
        kids = [subprocess.Popen([sys.executable, "-c", "import time,threading; print(threading.get_native_id(), flush=True); time.sleep(20)"],
                                 stdout=subprocess.PIPE, text=True) for _ in range(2)]
        tids = [int(k.stdout.readline()) for k in kids]
        e.refresh(time.time())
        name = os.path.basename(e.procs[kids[0].pid].exe)[:16]
        fake = f"12:00:00.000001  WrData[A]  D=0x01  B=0x1000  /dev/disk3s5  {d}/a.jpg  0.000100 W {name}.{tids[0]}\n" * 5
        real_run, real_euid = bm.run, bm.os.geteuid
        bm.run = lambda cmd, timeout=20, **k: subprocess.CompletedProcess(cmd, 0, fake, "") if cmd[0] == "fs_usage" else real_run(cmd, timeout, **k)
        bm.os.geteuid = lambda: 0
        try: who = [p.pid for p in e.writers(time.time(), 100000)]
        finally: bm.run, bm.os.geteuid = real_run, real_euid
        check("fs_usage: the Python that wrote is blamed, not another Python", who, [kids[0].pid])
        for k in kids: k.kill()
    finally:
        shutil.rmtree(base, ignore_errors=True)       # only the folder this test made
    print(f"{len(fails)} failed" if fails else "all passed")
    return 1 if fails else 0

# ---------------------------------------------------------------- driver (Mac): engine in dry-run against each scenario
def run_one(name, base):
    fn, attack, doc = S[name]
    d = os.path.join(base, f"unbrick-lab-{name}"); fn(d, "prep")
    eng = subprocess.Popen([sys.executable, ENGINE, base, "--dry-run", "--no-clipboard", "--watch", d,
                            "--state", os.path.join(base, "state-" + name)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out = []
    t0 = time.time()
    while time.time() - t0 < 30:                       # wait for the baseline
        line = eng.stdout.readline(); out.append(line)
        if "watching" in line: break
    time.sleep(2)
    act = subprocess.Popen([sys.executable, __file__, "one", name, d, "act"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    apid = act.pid
    import threading
    def pump():
        for line in eng.stdout: out.append(line)
    th = threading.Thread(target=pump, daemon=True); th.start()
    try: act.wait(timeout=240)
    except subprocess.TimeoutExpired: act.kill()
    time.sleep(3); eng.terminate(); eng.wait(timeout=10); th.join(timeout=5)
    log = "".join(out)
    alert = "ALERT" in log
    frozen = re.findall(r"would freeze '([^']+)' \(process (\d+)\)", log)
    frozen_actor = [n for n, p in frozen if "mdworker" in n or "adversarial" in n]
    lockdown = "would switch ALL network off" in log
    return dict(name=name, attack=attack, doc=doc, alert=alert, frozen=frozen, frozen_actor=bool(frozen_actor), lockdown=lockdown, log=log)

def main():
    a = sys.argv[1:]
    if not a or a[0] == "list":
        for k, (_, at, doc) in S.items(): print(f"{k:16} {'attack' if at else 'normal'}  {doc}")
        return 0
    if a[0] == "unit":
        if sys.platform != "darwin": print("the quick checks load the Mac engine: run them on a Mac"); return 1
        return unit()
    if a[0] == "one":
        name, d, phase = a[1], a[2], a[3]; guard(d); S[name][0](d, phase); return 0
    if a[0] == "run":
        if sys.platform != "darwin": print("the driver runs the Mac engine: use it on a Mac (the scenarios themselves run anywhere)"); return 1
        names = a[1:] or list(S)
        base = tempfile.mkdtemp(prefix="unbrick-lab-bench-")
        res = []
        try:
            for n in names:
                r = run_one(n, base); res.append(r)
                verdict = ("PASS" if r["frozen_actor"] else "MISS") if r["attack"] else ("FALSE-POSITIVE" if r["frozen"] or r["alert"] else "PASS")
                others = [x[0] for x in r["frozen"] if "mdworker" not in x[0] and "adversarial" not in x[0]]
                print(f"{verdict:15} {n:16} alert={r['alert']!s:5} froze={[x[0] for x in r['frozen']]} lockdown={r['lockdown']}"
                      + (f"  (other programs frozen: {len(others)})" if others else ""), flush=True)
                if os.environ.get("BENCH_LOG"): print(r["log"])
        finally:
            shutil.rmtree(base, ignore_errors=True)   # only the bench folder this run made
        return 0
    print(__doc__); return 1

if __name__ == "__main__":
    sys.exit(main())
