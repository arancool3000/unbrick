#!/usr/bin/env python3
"""Adversarial tests for devices/kindle.py: odd names, interrupted runs, read-only media, full disks, an e-reader
unplugged mid-step, and two culprits instead of one. Developer file: build.sh leaves tests-* off the stick.

  python3 tests-kindle-adversarial.py [path/to/kindle.py]                    folder tests (Mac or Linux)
  limactl shell rstest -- sudo python3 <repo>/ScanAndFix/devices/tests-kindle-adversarial.py   + disk images

Every test checks that nothing is deleted and that 'undo' puts everything back byte for byte (empty folders too).
Fixtures are made-up books; nothing personal. Scratch space is a temporary folder that is removed at the end.
"""
import contextlib, hashlib, importlib.util, io, json, os, re, shutil, stat, struct, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(HERE, "kindle.py")
WORK = tempfile.mkdtemp(prefix="kindle-adv-", dir=os.environ.get("KINDLE_ADV_DIR"))   # images need ~200 MB
LINUX = sys.platform.startswith("linux")
ROOT = hasattr(os, "geteuid") and os.geteuid() == 0
IMAGES = LINUX and ROOT and shutil.which("mkfs.vfat") is not None
RESULTS, OUTPUTS = [], []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    d = detail if isinstance(detail, str) else repr(detail)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond or not d else "  -- " + d[-700:].replace("\n", " | ")), flush=True)

def sh(*cmd):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
    if p.returncode: raise RuntimeError(f"{cmd}: {p.stdout}")
    return p.stdout

def no_leaks(out, name):
    check(f"{name}: plain English, no traceback", "Traceback" not in out and not re.search(r'File ".*", line \d+', out)
          and "Something unexpected went wrong" not in out, out[-500:])


# ---------------------------------------------------------------- a stick per test

class Stick:
    def __init__(self, name):
        self.base = os.path.join(WORK, name)
        self.path = os.path.join(self.base, "stick")
        self.home = os.path.join(self.base, "home")
        self.mod = os.path.join(self.path, "ScanAndFix", "devices", "kindle.py")
        os.makedirs(os.path.dirname(self.mod)); os.makedirs(self.home)
        shutil.copy2(SRC, self.mod)
        for d in ("Recovered", "Quarantine", "Reports"): os.makedirs(os.path.join(self.path, d))

    def env(self, mode):
        return dict(os.environ, MODE=mode, UNBRICK_STICK=self.path, HOME=self.home, USERPROFILE=self.home)

    def run(self, *args, mode="auto"):
        p = subprocess.run([sys.executable, self.mod] + list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           stdin=subprocess.DEVNULL, universal_newlines=True, errors="replace", env=self.env(mode))
        OUTPUTS.append(p.stdout)
        return p.returncode, p.stdout

    def load(self, mode="auto"):
        """kindle.py imported fresh, for tests that break things half way through a step."""
        os.environ.update(self.env(mode))
        spec = importlib.util.spec_from_file_location(f"kindle_{len(OUTPUTS)}_{id(self)}", self.mod)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        return m

    def call(self, m, *args):
        old = sys.argv; sys.argv = ["kindle.py"] + list(args)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                try: m.entry(); rc = 0
                except SystemExit as e: rc = e.code
        finally:
            sys.argv = old
        OUTPUTS.append(buf.getvalue())
        return rc, buf.getvalue()

    def quarantined_files(self):
        out = []
        for base in (os.path.join(self.path, "Quarantine"), os.path.join(self.home, "Unbrick", "Quarantine")):
            for d, ds, fs in os.walk(base):
                out += [os.path.join(d, f) for f in fs if f not in ("restore-log.json", "HOW-TO-UNDO.txt", "latest.txt")]
        return out


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()

def tree(root):
    """Every file (by hash) and every folder (empty ones too) under root. Byte names, so any name works."""
    out, broot = {}, os.fsencode(root)
    for d, ds, fs in os.walk(broot):
        for x in ds: out[os.path.relpath(os.path.join(d, x), broot)] = "dir"
        for f in fs:
            p = os.path.join(d, f); out[os.path.relpath(p, broot)] = sha(p)
    return out

def tree_diff(a, b):
    return [k for k in set(a) | set(b) if a.get(k) != b.get(k)]

def content_hashes(t):
    return sorted(v for v in t.values() if v != "dir")


# ---------------------------------------------------------------- fixture content

def mobi(nrec=6, recsize=4000, title=b"Fixture Book"):
    hdr = bytearray(78 + 8 * nrec + 2)
    hdr[0:len(title)] = title[:31]
    hdr[60:68] = b"BOOKMOBI"
    struct.pack_into(">H", hdr, 76, nrec)
    off, body = len(hdr), b""
    for i in range(nrec):
        struct.pack_into(">II", hdr, 78 + 8 * i, off + len(body), i * 2)
        body += bytes([65 + i % 26]) * recsize
    return bytes(hdr) + body

def pdf(text="fixture", pad=3000):
    return (f"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n% {text}\n" + "x" * pad + "\ntrailer << >>\n%%EOF\n").encode()

def write(root, rel, data):
    if isinstance(rel, str): rel = rel.encode()
    p = os.path.join(os.fsencode(root), rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f: f.write(data)

def base_kindle(root):
    for rel, data in [("documents/Plain Book.mobi", mobi()),
                      ("documents/My Clippings.txt", b"Plain Book\r\n- Your Highlight\r\n\r\nmade up\r\n==========\r\n"),
                      ("documents/Plain Book.sdr/Plain Book.mbp", b"BPARMOBI" + b"\0" * 64),
                      ("system/version.txt", b"Kindle 5.16.2.1.1 (fixture)\n"),
                      ("system/collections.json", b"{}")]:
        write(root, rel, data)

GOOD_ODD = {
    "documents/ Leading space.mobi": mobi(title=b"Lead"),
    "documents/Café – Ünïcödé 📚.mobi": mobi(title=b"Cafe"),
    "documents/日本語の本.azw3": mobi(5, 3000, b"JP"),
    "documents/Long name " + "x" * 200 + ".pdf": pdf("long"),
    "documents/semi;colon & percent%20 #hash (1).pdf": pdf("odd"),
    "documents/Series/Book 1 [deluxe].mobi": mobi(title=b"Nested"),
}
BAD_ODD = {
    "documents/Café – Ünïcödé 📚.mobi.part": b"p" * 5000,
    "documents/日本語の本 (copy).azw3": b"",
    "documents/" + "é" * 110 + ".tmp": b"t" * 3000,
    "documents/Café – Ünïcödé 📚.sdr/Café – Ünïcödé 📚.mbp": b"",
    ".Trashes/501/Ünï deleted book.mobi": mobi(3, 1000, b"Del"),
}

def odd_kindle(root):
    base_kindle(root)
    for rel, data in list(GOOD_ODD.items()) + list(BAD_ODD.items()): write(root, rel, data)
    os.makedirs(os.path.join(root, ".Trashes", "501", "empty folder", "deeper"))   # empty folders must come back too

def addon_kindle(root, n_new=5):
    base_kindle(root)
    write(root, "extensions/stable/config.xml", b"<extension><name>stable</name></extension>")
    write(root, "koreader/plugins/base.koplugin/main.lua", b"return {}\n")

def add_suspects(root, names):
    for n in names:
        write(root, f"extensions/{n}/config.xml", f"<extension><name>{n}</name></extension>".encode())
        write(root, f"extensions/{n}/bin/run.sh", f"#!/bin/sh\necho {n}\n".encode())
        os.makedirs(os.path.join(root, "extensions", n, "empty-cache"), exist_ok=True)


# ---------------------------------------------------------------- folder tests

def t_odd_names():
    s = Stick("odd"); root = os.path.join(s.base, "Kindle"); odd_kindle(root)
    before = tree(root)
    rc, out = s.run("--root", root)
    no_leaks(out, "odd names: full run")
    man = [os.path.join(s.path, "Recovered", d, "rescue-manifest.json") for d in os.listdir(os.path.join(s.path, "Recovered"))]
    m = json.load(open(man[0], encoding="utf-8")) if man else {}
    check("odd names: rescue copy verified, every odd-named book in it", m.get("verified") is True and
          all(r.replace("/", os.sep) in m.get("files", {}) for r in GOOD_ODD), [r for r in GOOD_ODD if r.replace("/", os.sep) not in m.get("files", {})])
    gone = [r for r in BAD_ODD if os.path.exists(os.path.join(root, r))]
    check("odd names: every odd-named troublemaker moved", not gone, gone)
    kept = [r for r in GOOD_ODD if not os.path.isfile(os.path.join(root, r))]
    check("odd names: every odd-named good book kept", not kept, kept)
    rc, out = s.run("undo", "--root", root)
    no_leaks(out, "odd names: undo")
    after = tree(root)
    check("odd names: undo restores every file byte for byte and every empty folder", not tree_diff(before, after),
          tree_diff(before, after)[:6])

def t_bad_utf8_names():
    """Linux mounts FAT with iso8859-1 by default, so an accented name arrives as bytes that aren't UTF-8."""
    s = Stick("utf8"); root = os.path.join(s.base, "Kindle"); base_kindle(root)
    write(root, b"documents/R\xe9sum\xe9 du livre.mobi", mobi(title=b"Resume"))
    write(root, b"documents/Caf\xe9.mobi.part", b"q" * 4000)
    write(root, b"documents/Caf\xe9 vide.azw3", b"")
    before = tree(root)
    rc, out = s.run("--root", root)
    no_leaks(out, "non-UTF-8 names: full run")
    check("non-UTF-8 names: troublemakers moved", not os.path.exists(os.path.join(os.fsencode(root), b"documents/Caf\xe9.mobi.part")), out[-400:])
    rc, out = s.run("undo", "--root", root)
    no_leaks(out, "non-UTF-8 names: undo")
    check("non-UTF-8 names: undo restores byte for byte", not tree_diff(before, tree(root)), tree_diff(before, tree(root))[:5])

def interrupt_remove_after(n):
    """os.remove that works n times, then acts as if the person pressed Ctrl-C (or the computer slept) mid-move."""
    real = os.remove
    count = [0]
    def fake(p, *a, **k):
        count[0] += 1
        if count[0] > n: raise KeyboardInterrupt
        return real(p, *a, **k)
    return real, fake

def t_interrupted_clean():
    s = Stick("intclean"); root = os.path.join(s.base, "Kindle"); odd_kindle(root)
    before = tree(root)
    m = s.load()
    real, fake = interrupt_remove_after(1)       # first troublemaker moved, the next one cut off half way
    os.remove = fake
    try: rc, out = s.call(m, "clean", "--root", root)
    finally: os.remove = real
    check("interrupted clean: stops with a plain message", rc == 130 and "Stopped" in out, out[-300:])
    no_leaks(out, "interrupted clean")
    rc, out = s.run("undo", "--root", root)
    no_leaks(out, "interrupted clean: undo")
    d = tree_diff(before, tree(root))
    check("interrupted clean: undo restores everything byte for byte", not d, d[:5])

def t_interrupted_bisect():
    s = Stick("intbisect"); root = os.path.join(s.base, "Kindle"); addon_kindle(root)
    s.run("baseline", "--root", root)
    add_suspects(root, ["s1", "s2", "s3"])
    before = tree(root)
    m = s.load()
    real, fake = interrupt_remove_after(3)       # s1 (2 files) moved, s2 cut off after one of its files
    os.remove = fake
    try: rc, out = s.call(m, "bisect", "start", "--root", root)
    finally: os.remove = real
    no_leaks(out, "interrupted bisect start")
    rc, out = s.run("bisect", "stop", "--root", root)
    no_leaks(out, "interrupted bisect: stop")
    rc, out2 = s.run("undo", "--root", root)
    no_leaks(out2, "interrupted bisect: undo")
    d = tree_diff(before, tree(root))
    check("interrupted bisect: 'bisect stop' + 'undo' restore everything byte for byte", not d, d[:5])

def unplug_after(m, fn_name, n, root, gone):
    real = getattr(m, fn_name); count = [0]
    def fake(*a, **k):
        count[0] += 1
        if count[0] == n + 1 and os.path.exists(root): os.rename(root, gone)
        return real(*a, **k)
    setattr(m, fn_name, fake)

def t_unplug_mid_rescue():
    s = Stick("unplug"); root = os.path.join(s.base, "Kindle"); odd_kindle(root)
    gone = root + "-unplugged"
    before = tree(root)
    m = s.load()
    unplug_after(m, "copy_tolerant", 3, root, gone)
    rc, out = s.call(m, "--root", root)
    no_leaks(out, "unplugged mid-rescue")
    check("unplugged mid-rescue: the e-reader's folder is NOT recreated on the computer", not os.path.exists(root),
          sorted(os.listdir(root))[:5] if os.path.isdir(root) else "")
    check("unplugged mid-rescue: says it was unplugged, in plain words", re.search(r"unplugged|disconnected|no longer", out, re.I), out[-400:])
    m2 = json.load(open(os.path.join(s.path, "Recovered", os.listdir(os.path.join(s.path, "Recovered"))[0], "rescue-manifest.json"), encoding="utf-8"))
    check("unplugged mid-rescue: the half-finished rescue is not marked verified (no repair on it)", m2.get("verified") is False)
    if os.path.exists(root): shutil.move(root, root + "-recreated")
    os.rename(gone, root)
    if s.quarantined_files(): s.run("undo", "--root", root)
    d = tree_diff(before, tree(root))
    check("unplugged mid-rescue: nothing on the e-reader lost or changed", not d, d[:5])

def t_unplug_mid_undo():
    s = Stick("unplugundo"); root = os.path.join(s.base, "Kindle"); odd_kindle(root)
    gone = root + "-unplugged"
    before = tree(root)
    s.run("clean", "--root", root)
    m = s.load()
    real = shutil.copy2; count = [0]
    def fake(a, b, *x, **k):
        count[0] += 1
        if count[0] == 2 and os.path.exists(root): os.rename(root, gone)
        return real(a, b, *x, **k)
    m.shutil.copy2 = fake
    try: rc, out = s.call(m, "undo", "--root", root)
    finally: m.shutil.copy2 = real
    no_leaks(out, "unplugged mid-undo")
    check("unplugged mid-undo: the e-reader's folder is NOT recreated on the computer", not os.path.exists(root))
    check("unplugged mid-undo: reports it couldn't finish", rc != 0, out[-300:])
    if os.path.exists(root): shutil.move(root, root + "-recreated")
    os.rename(gone, root)
    rc, out = s.run("undo", "--root", root)
    no_leaks(out, "unplugged mid-undo: second undo")
    d = tree_diff(before, tree(root))
    check("unplugged mid-undo: plugging back in and running undo again restores everything", not d, d[:5])

def t_readonly_folder():
    if ROOT: return    # root ignores folder permissions; the read-only FAT mount test covers it in the VM
    s = Stick("ro"); root = os.path.join(s.base, "Kindle"); odd_kindle(root)
    before = tree(root)
    for d, ds, fs in os.walk(root): os.chmod(d, 0o555)
    try:
        rc, out = s.run("--root", root)
    finally:
        for d, ds, fs in os.walk(root): os.chmod(d, 0o755)
    no_leaks(out, "read-only e-reader")
    check("read-only e-reader: nothing changed on it", not tree_diff(before, tree(root)))
    check("read-only e-reader: never claims it moved something that is still there", "FIXED moved to quarantine" not in out, out[-500:])
    check("read-only e-reader: says it's read-only", re.search(r"read-only|write-protected|locked", out, re.I), out[-400:])
    rc, out = s.run("undo", "--root", root)
    no_leaks(out, "read-only e-reader: undo")
    check("read-only e-reader: undo afterwards changes nothing", not tree_diff(before, tree(root)))

def t_readonly_stick_undo():
    if ROOT: return
    s = Stick("rostick"); root = os.path.join(s.base, "Kindle"); odd_kindle(root)
    before = tree(root)
    s.run("clean", "--root", root)
    q = os.path.join(s.path, "Quarantine")
    for d, ds, fs in os.walk(q): os.chmod(d, 0o555)
    try:
        rc, out = s.run("undo", "--root", root)
    finally:
        for d, ds, fs in os.walk(q): os.chmod(d, 0o755)
    no_leaks(out, "read-only stick: undo")
    d = tree_diff(before, tree(root))
    check("read-only stick: undo still finds the quarantine and restores everything", not d, d[:5])

def bisect_until_done(s, root, culprits, max_rounds=20):
    rc, out = s.run("bisect", "start", "--root", root)
    log = [out]
    for _ in range(max_rounds):
        if not os.path.isfile(state_file(s)): break
        present = [c for c in culprits if os.path.isdir(os.path.join(root, "extensions", c))]
        bad = present or not culprits          # no culprit among the add-ons: the problem never goes away
        rc, out = s.run("bisect", "bad" if bad else "good", "--root", root)
        log.append(out)
    return "\n".join(log)

def state_file(s):
    d = os.path.join(s.path, "Reports", "e-reader-baselines")
    fs = [f for f in os.listdir(d) if f.endswith(".bisect.json")] if os.path.isdir(d) else []
    return os.path.join(d, fs[0]) if fs else os.path.join(d, "none")

def t_bisect(culprits, names=("s1", "s2", "s3", "s4", "s5")):
    s = Stick("bisect-" + ("-".join(culprits) or "none")); root = os.path.join(s.base, "Kindle"); addon_kindle(root)
    s.run("baseline", "--root", root)
    add_suspects(root, names)
    before = tree(root)
    out = bisect_until_done(s, root, culprits)
    label = f"{len(culprits)} culprit(s) {'+'.join(culprits) or ''}".strip()
    no_leaks(out, f"bisect, {label}")
    check(f"bisect, {label}: the search finishes", not os.path.isfile(state_file(s)), out[-300:])
    on = {n: os.path.isdir(os.path.join(root, "extensions", n)) for n in names}
    if culprits:
        check(f"bisect, {label}: every culprit ends up in quarantine", all(not on[c] for c in culprits), on)
        check(f"bisect, {label}: no innocent add-on is left in quarantine", all(on[n] for n in names if n not in culprits), on)
        check(f"bisect, {label}: the culprits are named", all(re.search(rf"culprit.*extensions.{c}\b", out) for c in culprits), out[-600:])
    else:
        check("bisect, no culprit: everything back in place", all(on.values()), on)
    check(f"bisect, {label}: nothing else on the e-reader touched",
          all(before[k] == tree(root).get(k) for k in before if not k.startswith(b"extensions")))
    rc, o = s.run("undo", "--root", root)
    no_leaks(o, f"bisect, {label}: undo")
    d = tree_diff(before, tree(root))
    check(f"bisect, {label}: undo restores everything byte for byte", not d, d[:5])

def t_new_fixtures():
    # a Kindle with store (KFX) books, Downloads/Items01, audiobooks and a nested folder: nothing here is a troublemaker
    s = Stick("kfx"); root = os.path.join(s.base, "Kindle"); base_kindle(root)
    good = {
        "documents/Fixture Store Book_B0FIXTURE1.azw": b"\xeaDRMION\xee" + b"\x01" * 6000,
        "documents/Fixture Store Book_B0FIXTURE1.sdr/assets/metadata.kfx": b"CONT" + b"\x02" * 900,
        "documents/Fixture Store Book_B0FIXTURE1.sdr/assets/voucher": b"\x03" * 300,
        "documents/Fixture Store Book_B0FIXTURE1.sdr/Fixture Store Book_B0FIXTURE1.yjr": b"\x04" * 200,
        "documents/Fixture Store Book_B0FIXTURE1.azw.res": b"\x05" * 400,
        "documents/Fixture Store Book_B0FIXTURE1.azw.md": b"\x06" * 120,
        "documents/Downloads/Items01/Fixture Item_B0FIXTURE2.kfx": b"CONT" + b"\x07" * 800,
        "documents/Calibre/Fixture Author/Fixture Title.azw3": mobi(7, 2500, b"Calibre"),
        "documents/Fixture Comic.cbz": b"PK\x03\x04" + b"c" * 4000 + b"PK\x05\x06" + b"\0" * 18,
        "documents/Fixture Doc.txt": b"plain text\n" * 50,
        "documents/Fixture Picture Book.pdf": pdf("pic", 9000),
        "audible/Fixture Listen.aax": b"\0\0\0\x20ftypaax " + b"\x08" * 3000,
        "documents/dictionaries/Fixture Dict.mobi": mobi(4, 1500, b"Dict"),
        "system/vocabulary/vocab.db": b"SQLite format 3\0" + b"\0" * 1000,
    }
    for rel, data in good.items(): write(root, rel, data)
    before = tree(root)
    rc, out = s.run("--root", root)
    no_leaks(out, "store-book (KFX) Kindle")
    d = tree_diff(before, tree(root))
    check("store-book Kindle: no good file treated as a troublemaker", not d, d[:6])
    m = json.load(open(os.path.join(s.path, "Recovered", os.listdir(os.path.join(s.path, "Recovered"))[0], "rescue-manifest.json"), encoding="utf-8"))
    missing = [r for r in good if r.replace("/", os.sep) not in m["files"]]
    check("store-book Kindle: rescue includes store books, their .sdr notes and audiobooks", not missing, missing)

    # PocketBook (not in the builder's tests)
    s = Stick("pb"); root = os.path.join(s.base, "PB632");
    for rel, data in [("system/config/settings/fixture.cfg", b"fixture=1\n"), ("system/profiles/default/x.cfg", b"x\n"),
                      ("Books/Fixture Novel.epub", b"PK\x03\x04" + b"n" * 3000 + b"PK\x05\x06" + b"\0" * 18),
                      ("Books/Fixture Manual.pdf", pdf()), ("applications/fixture-app.app", b"\x7fELF" + b"\0" * 500),
                      ("Books/half.epub", b"PK\x03\x04" + b"n" * 3000), ("Books/._Fixture Novel.epub", b"\0\5\26\7" + b"\0" * 80)]:
        write(root, rel, data)
    before = tree(root)
    rc, out = s.run("--root", root)
    no_leaks(out, "PocketBook")
    check("PocketBook: recognised, general steps used", "PocketBook" in out and "general e-reader steps" in out, out[:600])
    check("PocketBook: add-on app kept", os.path.isfile(os.path.join(root, "applications", "fixture-app.app")))
    check("PocketBook: half-copied book and Mac leftover moved", not os.path.exists(os.path.join(root, "Books", "half.epub"))
          and not os.path.exists(os.path.join(root, "Books", "._Fixture Novel.epub")))
    check("PocketBook: good books kept", os.path.isfile(os.path.join(root, "Books", "Fixture Novel.epub")))
    s.run("undo", "--root", root)
    check("PocketBook: undo restores byte for byte", not tree_diff(before, tree(root)))

def t_bad_session_names():
    s = Stick("sess"); root = os.path.join(s.base, "Kindle"); base_kindle(root)
    for bad in ("../../..", "../Reports", "/etc", "x" * 400):
        rc, out = s.run("undo", bad, "--root", root)
        no_leaks(out, f"undo with a strange session name ({bad[:12]})")
        check(f"undo with a strange session name ({bad[:12]}): refused, nothing restored", rc != 0, out[-200:])


# ---------------------------------------------------------------- disk images (Linux + root)

class Image:
    def __init__(self, name, mb, label="Kindle"):
        self.img = os.path.join(WORK, name + ".img")
        with open(self.img, "wb") as f: f.truncate(mb * 1024 * 1024)
        sh("mkfs.vfat", "-F", "32", "-n", label, self.img)
        self.loop = sh("losetup", "--find", "--show", self.img).strip()
        self.mnt = os.path.join("/mnt", name, label)
        os.makedirs(self.mnt, exist_ok=True)

    def mount(self, opts="rw"): sh("mount", "-o", opts, self.loop, self.mnt)
    def umount(self): subprocess.run(["umount", self.mnt], stderr=subprocess.DEVNULL)
    def close(self):
        self.umount(); subprocess.run(["losetup", "-d", self.loop])
        try: os.remove(self.img)
        except OSError: pass
        for d in (self.mnt, os.path.dirname(self.mnt)):     # our own empty mount-point folders
            try: os.rmdir(d)
            except OSError: pass

def tmpfs(path, size):
    os.makedirs(path, exist_ok=True); sh("mount", "-t", "tmpfs", "-o", f"size={size}", "tmpfs", path)

def i_iso8859_names():
    im = Image("iso", 64)
    try:
        im.mount("rw,utf8"); odd_kindle(im.mnt); before = tree(im.mnt); im.umount()
        im.mount("rw")                     # the kernel default here: iso8859-1, names arrive as non-UTF-8 bytes
        s = Stick("iso")
        stick_img = os.path.join(WORK, "iso-stick.img")       # the stick is FAT too, opened the way desktops do (utf8)
        with open(stick_img, "wb") as f: f.truncate(48 * 1024 * 1024)
        sh("mkfs.vfat", "-F", "32", "-n", "UNBRICK", stick_img)
        sh("mount", "-o", "loop,utf8", stick_img, os.path.join(s.path, "Recovered"))
        rc, out = s.run("--root", im.mnt)
        no_leaks(out, "FAT image, default (iso8859-1) mount: full run")
        rec = os.path.join(s.path, "Recovered", os.listdir(os.path.join(s.path, "Recovered"))[0])
        man = json.load(open(os.path.join(rec, "rescue-manifest.json"), encoding="utf-8"))
        check("FAT image, default mount: rescue verified; names the stick can't hold saved under safe names",
              man.get("verified") is True and man.get("renamed") and all(os.path.isfile(os.path.join(rec, m.get("saved_as") or r)) for r, m in man["files"].items()),
              (man.get("verified"), man.get("not_saved"), man.get("renamed")))
        check("FAT image, default mount: files whose names show as '?' are left in place, and it says why",
              "without UTF-8 names" in out and any(b"?" in k for k in tree(im.mnt)), out[-500:])
        rc, out = s.run("undo", "--root", im.mnt)
        no_leaks(out, "FAT image, default mount: undo")
        im.umount(); im.mount("rw,utf8")
        d = tree_diff(before, tree(im.mnt))
        check("FAT image, default mount: undo restores every odd name byte for byte", not d, d[:5])
    finally:
        subprocess.run(["umount", os.path.join(WORK, "iso", "stick", "Recovered")], stderr=subprocess.DEVNULL)
        im.close()

def i_readonly_mount():
    im = Image("romnt", 64)
    try:
        im.mount("rw,utf8"); odd_kindle(im.mnt); before = tree(im.mnt); im.umount()
        im.mount("ro,utf8")
        s = Stick("romnt")
        rc, out = s.run("--root", im.mnt)
        no_leaks(out, "read-only FAT mount")
        check("read-only FAT mount: never claims it moved something", "FIXED moved to quarantine" not in out, out[-600:])
        check("read-only FAT mount: says the e-reader is read-only", re.search(r"read-only|write-protected|locked", out, re.I), out[-400:])
        check("read-only FAT mount: rescue still made", "rescue copy made and checked" in out)
        rc, out = s.run("undo", "--root", im.mnt)
        no_leaks(out, "read-only FAT mount: undo")
        im.umount(); im.mount("rw,utf8")
        check("read-only FAT mount: nothing changed", not tree_diff(before, tree(im.mnt)))
    finally:
        im.close()

def i_device_full_on_undo():
    im = Image("full", 40)
    try:
        im.mount("rw,utf8"); odd_kindle(im.mnt)
        write(im.mnt, "documents/big leftover.tmp", os.urandom(6 * 1024 * 1024))
        before = tree(im.mnt)
        s = Stick("full")
        rc, out = s.run("clean", "--root", im.mnt)
        check("full e-reader: troublemakers moved off", not os.path.exists(os.path.join(im.mnt, "documents", "big leftover.tmp")), out[-300:])
        filler = os.path.join(im.mnt, "filler.bin")              # the test's own file: fills the drive up
        with open(filler, "wb") as f:
            try:
                while True: f.write(b"\0" * (1 << 20)); f.flush()
            except OSError: pass
        try: os.fsync(f.fileno())
        except (OSError, ValueError): pass
        rc, out = s.run("undo", "--root", im.mnt)
        no_leaks(out, "full e-reader: undo")
        check("full e-reader: undo says it couldn't finish", rc != 0 and re.search(r"full|room|space", out, re.I), out[-300:])
        half = os.path.join(im.mnt, "documents", "big leftover.tmp")
        check("full e-reader: no half-written file left where the original was",
              not os.path.exists(half) or sha(half) == before[b"documents/big leftover.tmp"])
        stray = [k for k in tree(im.mnt) if k not in before and k != b"filler.bin"]
        check("full e-reader: no stray '(from quarantine)' or partial copies", not stray, stray[:5])
        check("full e-reader: quarantine copy still whole", any(sha(p) == before[b"documents/big leftover.tmp"] for p in s.quarantined_files()))
        os.remove(filler)
        rc, out = s.run("undo", "--root", im.mnt)
        no_leaks(out, "full e-reader: undo after making room")
        d = tree_diff(before, tree(im.mnt))
        check("full e-reader: after making room, undo restores everything byte for byte", not d, d[:5])
    finally:
        im.close()

def i_stick_full_rescue():
    im = Image("stickfull", 64)
    s = Stick("stickfull")
    q = os.path.join(s.path, "Recovered")
    try:
        im.mount("rw,utf8"); base_kindle(im.mnt)
        write(im.mnt, "documents/Big Fixture Atlas.pdf", pdf("atlas", 9 * 1024 * 1024))
        write(im.mnt, "documents/Second Fixture.pdf", pdf("second", 3 * 1024 * 1024))
        tmpfs(q, "6m"); tmpfs(os.path.join(s.home), "4m")      # stick and computer both too small
        m = s.load()
        called = []
        m.check_fs = lambda r: ("errors", ["fixture error"])
        m.repair_fs = lambda r: called.append(1) or True
        rc, out = s.call(m, "--yes-repair", "--root", im.mnt, "--device", im.loop)
        no_leaks(out, "stick full during rescue")
        mans = []
        for base in (q, os.path.join(s.home, "Unbrick", "Recovered")):
            for d, ds, fs in os.walk(base):
                if "rescue-manifest.json" in fs: mans.append(json.load(open(os.path.join(d, "rescue-manifest.json"), encoding="utf-8")))
        check("stick full: a rescue that couldn't save every book is not marked verified", mans and all(not x.get("verified") for x in mans),
              [(x.get("verified"), len(x.get("files", {}))) for x in mans])
        check("stick full: the repair does NOT run", not called, out[-500:])
        check("stick full: blames the full stick, not the e-reader", re.search(r"(stick|computer).{0,80}(full|room|space)|(full|room|space).{0,80}(stick|computer)", out, re.I)
              and "couldn't be read at all" not in out, out[-600:])
    finally:
        for p in (q, s.home): subprocess.run(["umount", p], stderr=subprocess.DEVNULL)
        im.close()

def i_lazy_unmount():
    """Unplugging on Linux leaves an empty mount-point folder behind (/mnt/...). Nothing may be written into it."""
    im = Image("lazy", 64)
    try:
        im.mount("rw,utf8"); odd_kindle(im.mnt); before = tree(im.mnt)
        s = Stick("lazy")
        m = s.load()
        real = m.copy_tolerant; count = [0]
        def fake(*a, **k):
            count[0] += 1
            if count[0] == 4: subprocess.run(["umount", "-l", im.mnt])
            return real(*a, **k)
        m.copy_tolerant = fake
        rc, out = s.call(m, "--root", im.mnt)
        no_leaks(out, "unplugged (lazy unmount) mid-run")
        left = os.listdir(im.mnt) if os.path.isdir(im.mnt) else []
        check("unplugged (lazy unmount): nothing written into the empty mount point on the computer", not left, left[:5])
        check("unplugged (lazy unmount): says it was unplugged", re.search(r"unplugged|disconnected|no longer", out, re.I), out[-400:])
        for x in left: shutil.rmtree(os.path.join(im.mnt, x), ignore_errors=True) if os.path.isdir(os.path.join(im.mnt, x)) else os.remove(os.path.join(im.mnt, x))
        im.mount("rw,utf8")
        if s.quarantined_files(): s.run("undo", "--root", im.mnt)
        d = tree_diff(before, tree(im.mnt))
        check("unplugged (lazy unmount): the e-reader is unchanged after plugging back in", not d, d[:5])
    finally:
        im.close()


def main():
    print(f"kindle.py: {SRC}\nscratch: {WORK}   disk images: {'yes' if IMAGES else 'no (needs Linux + root)'}", flush=True)
    tests = [t_odd_names, t_interrupted_clean, t_interrupted_bisect, t_unplug_mid_rescue, t_unplug_mid_undo,
             t_readonly_folder, t_readonly_stick_undo, lambda: t_bisect(["s2", "s4"]), lambda: t_bisect(["s3"]),
             lambda: t_bisect(["s1", "s5"]), lambda: t_bisect([]), t_new_fixtures, t_bad_session_names]
    if LINUX: tests.insert(1, t_bad_utf8_names)
    if IMAGES: tests += [i_iso8859_names, i_readonly_mount, i_device_full_on_undo, i_stick_full_rescue, i_lazy_unmount]
    only = os.environ.get("ONLY")
    for t in tests:
        if only and only not in getattr(t, "__name__", ""): continue
        print(f"--- {getattr(t, '__name__', 'bisect')}", flush=True)
        try: t()
        except Exception as e:
            import traceback; traceback.print_exc()
            check(f"{getattr(t, '__name__', 'test')}: test ran to the end", False, f"{type(e).__name__}: {e}")
    allout = "\n".join(OUTPUTS)
    check("no serial-like ids or volume UUIDs printed", not re.search(r"\b[0-9A-F]{4}-[0-9A-F]{4}\b", allout))
    n = sum(1 for _, ok in RESULTS if ok)
    print(f"\n{n}/{len(RESULTS)} passed")
    for d in os.listdir(WORK):
        p = os.path.join(WORK, d)
        if os.path.isdir(p):
            for x, ds, fs in os.walk(p):
                try: os.chmod(x, 0o755)
                except OSError: pass
    shutil.rmtree(WORK, ignore_errors=True)
    return 0 if n == len(RESULTS) else 1

if __name__ == "__main__":
    sys.exit(main())
