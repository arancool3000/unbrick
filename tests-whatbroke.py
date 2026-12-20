#!/usr/bin/env python3
"""Tests for ScanAndFix/whatbroke.py ("Find what broke it"). Developer file: not copied to the stick.

  python3 tests-whatbroke.py              fixtures in a temporary folder
  WHATBROKE_FIXTURES=/mnt/kindle python3 tests-whatbroke.py
                                          Kindle fixtures on a real FAT file system (see tests-whatbroke-vm.sh)
  REPLUG_CMD='...'                        shell command run between bisect steps (unmount/mount = unplug/replug)

Fixtures: a Kindle's USB storage (books + sidecars, the Kindle's own system/ files, an existing jailbreak's
MRInstaller and KUAL booklet, KOReader) and a Raspberry Pi / Linux system tree. After a baseline, 200 files are
added or changed; exactly one of them "breaks" the device. The fake device is broken while that file is in its
original place, so each bisect answer is what a person would see after restarting it.
"""
import os, sys, io, json, math, random, shutil, hashlib, tempfile, unittest, subprocess, contextlib, importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "ScanAndFix", "whatbroke.py")
spec = importlib.util.spec_from_file_location("whatbroke", SCRIPT)
wb = importlib.util.module_from_spec(spec); spec.loader.exec_module(wb)

FUTURE = 2209075200   # 2040-01-01: a device whose clock ran far ahead
PAST = 1577836800     # 2020-01-01: when the fixture's original files were written
QD = wb.QDIR


def blob(seed, n=None):
    r = random.Random(repr(seed))
    return bytes(r.getrandbits(8) for _ in range(n or r.randint(300, 4000)))


def put(root, rel, data, mtime=None):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f: f.write(data)
    if mtime is not None: os.utime(p, (mtime, mtime))


def make_kindle(root, n_books=300, mtime=PAST):
    """Laid out like a Kindle's USB storage (what /mnt/us holds and a computer sees)."""
    t = lambda i: mtime + i * 60
    for i in range(n_books):
        ext = (".azw3", ".mobi", ".epub", ".pdf", ".kfx")[i % 5]
        put(root, f"documents/Library Book {i:03d}{ext}", blob(("book", i)), t(i))
        if i % 3 == 0:   # the Kindle's own sidecar with reading position / notes
            put(root, f"documents/Library Book {i:03d}.sdr/Library Book {i:03d}.mbp1", blob(("sdr", i), 200), t(i))
    put(root, "documents/My Clippings.txt", b"==========\n", t(1))
    put(root, "documents/KUAL-KDK-2.0.azw2", blob("kual"), t(2))                   # existing jailbreak's launcher
    for f in ("config.xml", "menu.json", "bin/mrinstaller.sh", "bin/libotautils5"):  # existing jailbreak's installer
        put(root, f"extensions/MRInstaller/{f}", blob(("mri", f)), t(3))
    os.makedirs(os.path.join(root, "mrpackages"), exist_ok=True)
    for f in ("thumbnails/thumbnail_B00A_EBOK_portrait.jpg", "thumbnails/thumbnail_B00B_EBOK_portrait.jpg",
              ".assets/a.db", "version.txt", "fonts/README.txt"):
        put(root, f"system/{f}", blob(("sys", f)), t(4))
    put(root, ".active_content_sandbox/store/www/state.json", b"{}", t(5))
    for f in ("koreader/settings.reader.lua", "koreader/defaults.persistent.lua", "koreader/history.lua",
              "koreader/plugins/statistics.koplugin/main.lua", "koreader/reader.lua"):
        put(root, f, blob(("ko", f)), t(6))
    put(root, "extensions/koreader/config.xml", blob("kocfg"), t(7))
    put(root, "audible/README.txt", b"audiobooks", t(8))
    for i in range(6): put(root, f"fonts/Family{i}-Regular.ttf", blob(("font", i)), t(9))


def break_kindle(root, culprit_index, mtime=None, seed=0):
    """200 changes (added + changed), plus noise that must NOT count. Returns (changed paths, culprit path)."""
    now = mtime
    paths = []
    for i in range(150): paths.append((f"documents/New Book {i:03d}.azw3", "add"))
    for i in range(30): paths.append((f"documents/Library Book {i * 7:03d}" + (".azw3", ".mobi", ".epub", ".pdf", ".kfx")[(i * 7) % 5], "chg"))
    for f in ("config.xml", "menu.json", "bin/start.sh", "bin/stop.sh", "bin/clock", "lib/libclock.so",
              "etc/settings.conf", "res/font.ttf", "res/bg.png", "README.txt"):
        paths.append((f"extensions/clockhack/{f}", "add"))
    for i in range(5): paths.append((f"fonts/Extra{i}-Regular.otf", "add"))
    for f in ("koreader/settings.reader.lua", "koreader/defaults.persistent.lua", "koreader/history.lua",
              "koreader/plugins/statistics.koplugin/main.lua"):
        paths.append((f, "chg"))
    paths.append(("update_kindle_test_5.16.bin", "add"))
    assert len(paths) == 200
    for n, (rel, how) in enumerate(paths):
        data = blob(("new", rel, seed))
        if how == "chg":
            with open(os.path.join(root, rel), "rb") as f: data = f.read() + b"-edited"
        put(root, rel, data, (now + n) if now else None)
    # noise: the Kindle's own files, an existing jailbreak writing its log, files only "touched"
    put(root, "system/thumbnails/thumbnail_NEW_EBOK_portrait.jpg", blob("thumb2"), now)
    put(root, "documents/Library Book 003.sdr/Library Book 003.mbp1", blob("sdr-new"), now)
    put(root, "extensions/MRInstaller/log/mrinstaller.log", b"ok\n", now)
    for i in range(5):
        p = os.path.join(root, f"documents/Library Book {100 + i:03d}" + (".azw3", ".mobi", ".epub", ".pdf", ".kfx")[(100 + i) % 5])
        os.utime(p, (now or PAST + 999999, now or PAST + 999999))
    rels = [p for p, _ in paths]
    return rels, rels[culprit_index]


def jload(p):
    with open(p) as f: return json.load(f)


def snapshot(root):
    out = {}
    for d, subs, files in os.walk(root):
        subs[:] = [s for s in subs if s != QD]
        for f in files:
            p = os.path.join(d, f); rel = os.path.relpath(p, root).replace(os.sep, "/")
            if rel == wb.MARKER: continue
            with open(p, "rb") as fh: out[rel] = hashlib.sha256(fh.read()).hexdigest()
    return out


def quarantined(root):
    out = []
    q = os.path.join(root, QD)
    for d, subs, files in os.walk(q):
        for f in files:
            if f not in ("READ ME.txt", "restore-log.jsonl"): out.append(os.path.join(d, f))
    return out


def run(*argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        code = wb.main([str(a) for a in argv])
    return code, buf.getvalue()


def cli(*argv, env=None):
    p = subprocess.run([sys.executable, SCRIPT] + [str(a) for a in argv], capture_output=True, text=True,
                       env=dict(os.environ, **(env or {})))
    return p.returncode, p.stdout + p.stderr


class Base(unittest.TestCase):
    fat = os.environ.get("WHATBROKE_FIXTURES")

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="whatbroke-")
        self.stick = os.path.join(self.tmp, "stick"); os.makedirs(self.stick)
        if self.fat:   # Kindle fixtures on the FAT image
            self.root = os.path.join(self.fat, self.id().split(".")[-1][:40]); os.makedirs(self.root)
        else:
            self.root = os.path.join(self.tmp, "Kindle"); os.makedirs(self.root)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        if self.fat: shutil.rmtree(self.root, ignore_errors=True)

    def w(self, *argv):
        code, out = run(*argv, "--stick", self.stick)
        self.assertNotIn("Traceback", out)
        return code, out

    def state(self):
        p = [os.path.join(d, "bisect.json") for d, _, f in os.walk(os.path.join(self.stick, "Prepared")) if "bisect.json" in f]
        if not p: return None
        with open(p[0]) as f: return json.load(f)

    def replug(self):
        c = os.environ.get("REPLUG_CMD")
        if c: subprocess.run(c, shell=True, check=True)

    def bisect_to_end(self, culprit, expect_found=True, via_cli_every=0, always_bad=False):
        code, out = self.w("bisect", self.root, "start")
        self.assertEqual(code, 0, out)
        answers = 0
        while self.state()["phase"] != "done":
            self.replug()
            broken = always_bad or os.path.lexists(os.path.join(self.root, culprit))
            a = "bad" if broken else "good"
            if via_cli_every and answers % via_cli_every == 0:
                code, out = cli("bisect", self.root, a, "--stick", self.stick)   # a fresh process each time
                self.assertNotIn("Traceback", out)
            else:
                code, out = self.w("bisect", self.root, a)
            self.assertEqual(code, 0, out)
            answers += 1
            self.assertLess(answers, 20)
        st = self.state()
        if expect_found: self.assertEqual(st["culprit"], culprit, out)
        return answers, st, out


class KindleBisect(Base):
    def test_finds_one_bad_among_200_in_log2_steps(self):
        make_kindle(self.root)
        self.w("baseline", self.root)
        positions = [0, 1, 57, 99, 100, 150, 198, 199]
        for k, pos in enumerate(positions):
            with self.subTest(pos=pos):
                if k:   # fresh device for each position
                    shutil.rmtree(self.root); os.makedirs(self.root); shutil.rmtree(self.stick); os.makedirs(self.stick)
                    make_kindle(self.root); self.w("baseline", self.root)
                rels, culprit = break_kindle(self.root, pos, seed=pos)
                code, out = self.w("suspects", self.root, "--json")
                sus = json.loads(out)["suspects"]
                self.assertEqual(len(sus), 200, [s["path"] for s in sus if s["path"] not in rels])
                before = snapshot(self.root)
                steps, st, out = self.bisect_to_end(culprit, via_cli_every=3)
                self.assertLessEqual(steps, math.ceil(math.log2(200)), f"{steps} steps")
                self.assertIn("Found it", out)
                after = snapshot(self.root)
                self.assertEqual(set(before) - set(after), {culprit})          # only the culprit is out
                for rel, h in after.items(): self.assertEqual(before[rel], h)  # everything else back, unchanged
                q = quarantined(self.root)
                self.assertEqual(len(q), 1); self.assertTrue(q[0].replace(os.sep, "/").endswith(culprit))
                code, out = self.w("undo", self.root)                          # one command puts it back
                self.assertEqual(snapshot(self.root), before)
                self.assertEqual(quarantined(self.root), [])

    def test_problem_not_in_any_suspect(self):
        make_kindle(self.root); self.w("baseline", self.root)
        rels, culprit = break_kindle(self.root, 0)
        before = snapshot(self.root)
        steps, st, out = self.bisect_to_end(culprit, expect_found=False, always_bad=True)
        self.assertIsNone(st["culprit"])
        # +1: before saying "none of them" it tests once with every suspect out (two culprits look like this)
        self.assertLessEqual(steps, math.ceil(math.log2(201)) + 1)
        self.assertEqual(st["history"][-1].get("check"), "all")
        self.assertIn("not caused by any of them", out)
        self.assertEqual(snapshot(self.root), before)

    def test_ranking_and_jailbreak_recognised(self):
        make_kindle(self.root); self.w("baseline", self.root)
        break_kindle(self.root, 5)
        r = json.loads(self.w("suspects", self.root, "--json")[1])
        sus, system = r["suspects"], r["system"]
        tiers = [s["tier"] for s in sus]
        self.assertEqual(tiers, sorted(tiers))
        first = {s["path"] for s in sus if s["tier"] == 1}
        self.assertEqual(first, {f"extensions/clockhack/{f}" for f in ("config.xml", "menu.json", "bin/start.sh",
            "bin/stop.sh", "bin/clock", "lib/libclock.so", "etc/settings.conf", "res/font.ttf", "res/bg.png",
            "README.txt")} | {"update_kindle_test_5.16.bin"})
        self.assertTrue({"koreader/settings.reader.lua", "koreader/defaults.persistent.lua"} <=
                        {s["path"] for s in sus if s["tier"] == 2})
        sysp = {s["path"]: s["why"] for s in system}
        self.assertIn("jailbreak", sysp["extensions/MRInstaller/log/mrinstaller.log"])
        self.assertIn("system/thumbnails/thumbnail_NEW_EBOK_portrait.jpg", sysp)
        self.assertNotIn("extensions/MRInstaller/log/mrinstaller.log", {s["path"] for s in sus})
        text = self.w("suspects", self.root)[1]
        self.assertIn("Runs at start-up", text); self.assertIn("Left alone", text)

    def test_interrupted_steps_and_repeated_answers(self):
        make_kindle(self.root); self.w("baseline", self.root)
        rels, culprit = break_kindle(self.root, 123)
        before = snapshot(self.root)
        real = wb.Mover._rename
        calls = {"n": 0, "at": None}

        def flaky(self_, a, b):
            calls["n"] += 1
            if calls["at"] and calls["n"] == calls["at"]: raise KeyboardInterrupt   # power cut / Ctrl-C mid-step
            return real(self_, a, b)
        wb.Mover._rename = flaky
        try:
            calls.update(n=0, at=37)
            code, out = self.w("bisect", self.root, "start")
            self.assertEqual(code, 130); self.assertIn("Nothing is lost", out)
            self.assertEqual(self.state()["phase"], "moving")
            calls.update(n=0, at=None)
            code, out = self.w("bisect", self.root, "status")             # any command finishes the step
            self.assertIn("interrupted", out); self.assertEqual(self.state()["phase"], "testing")
            answers = 0
            while self.state()["phase"] != "done":
                broken = os.path.lexists(os.path.join(self.root, culprit))
                a = "bad" if broken else "good"
                calls.update(n=0, at=3 if answers % 2 == 0 else None)
                code, out = self.w("bisect", self.root, a)
                answers += 1
                if code == 130:   # interrupted: the person runs the same answer again
                    calls.update(n=0, at=None)
                    code, out = self.w("bisect", self.root, a)
                    self.assertIn("already counted", out)
                self.assertEqual(code, 0, out)
        finally:
            wb.Mover._rename = real
        st = self.state()
        self.assertEqual(st["culprit"], culprit)
        self.assertLessEqual(len(st["history"]), 8)
        after = snapshot(self.root)
        self.assertEqual(set(before) - set(after), {culprit})
        self.w("undo", self.root)
        self.assertEqual(snapshot(self.root), before)

    def test_undo_in_the_middle(self):
        make_kindle(self.root); self.w("baseline", self.root)
        rels, culprit = break_kindle(self.root, 42)
        before = snapshot(self.root)
        self.w("bisect", self.root, "start")
        self.w("bisect", self.root, "bad"); self.w("bisect", self.root, "good")
        self.assertGreater(len(quarantined(self.root)), 0)
        self.assertNotEqual(snapshot(self.root), before)
        code, out = cli("bisect", self.root, "undo", "--stick", self.stick)   # fresh process, like a new session
        self.assertEqual(code, 0, out); self.assertIn("Put back", out)
        self.assertEqual(snapshot(self.root), before)
        self.assertIsNone(self.state())
        code, out = self.w("bisect", self.root, "good")
        self.assertIn("No search is running", out)
        code, out = self.w("undo", self.root)
        self.assertIn("Nothing to put back", out)
        # the restore logs on the device and the stick record every move and every restore
        logs = [os.path.join(d, f) for d, _, fs in os.walk(self.root) for f in fs if f == "restore-log.jsonl"]
        self.assertTrue(logs)
        with open(logs[0]) as f: lines = [json.loads(l) for l in f]
        self.assertTrue(any(l["op"] == "move" for l in lines) and any(l["op"] == "restore" for l in lines))


class WrongClock(Base):
    def test_future_dates_with_baseline(self):
        make_kindle(self.root); self.w("baseline", self.root)
        rels, culprit = break_kindle(self.root, 77, mtime=FUTURE)      # device clock ran ahead to 2040
        r = json.loads(self.w("suspects", self.root, "--json")[1])
        self.assertEqual(len(r["suspects"]), 200)
        self.assertTrue(any("future" in n for n in r["notes"]))
        self.assertIn("dated in the future", self.w("suspects", self.root)[1])
        steps, st, out = self.bisect_to_end(culprit)
        self.assertLessEqual(steps, 8)

    def test_future_dates_without_baseline(self):
        make_kindle(self.root)                                          # old files, no fingerprint
        rels, culprit = break_kindle(self.root, 160, mtime=FUTURE)
        r = json.loads(self.w("suspects", self.root, "--json")[1])
        self.assertEqual(r["mode"], "dates")
        found = {s["path"] for s in r["suspects"]}
        touched = {s for s in found if s[:26] in [f"documents/Library Book {i}" for i in range(100, 105)]}
        self.assertEqual(found - touched, set(rels))                    # nothing old, every future one
        self.assertEqual(len(touched), 5)
        self.assertTrue(all(s["future"] for s in r["suspects"]))
        steps, st, out = self.bisect_to_end(culprit)
        self.assertLessEqual(steps, 8)

    def test_baseline_made_while_clock_was_ahead(self):
        make_kindle(self.root, mtime=FUTURE)                             # fingerprint taken with the clock in 2040
        self.w("baseline", self.root)
        rels, culprit = break_kindle(self.root, 3, mtime=PAST + 5 * 86400)   # clock fixed: changes look OLDER
        r = json.loads(self.w("suspects", self.root, "--json")[1])
        self.assertEqual({s["path"] for s in r["suspects"]}, set(rels))
        steps, st, out = self.bisect_to_end(culprit)
        self.assertLessEqual(steps, 8)


class LinuxTree(unittest.TestCase):
    """A Raspberry Pi system disk (needs symlinks, so always on the native file system)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="whatbroke-pi-")
        self.root = os.path.join(self.tmp, "rootfs"); self.stick = os.path.join(self.tmp, "stick")
        r = self.root
        put(r, "etc/os-release", b'ID=debian\n', PAST); put(r, "boot/firmware/config.txt", b"arm_64bit=1\n", PAST)
        put(r, "boot/firmware/start4.elf", blob("elf"), PAST)
        put(r, "etc/passwd", b"root:x:0:0::/root:/bin/bash\n", PAST)
        put(r, "usr/bin/tool", blob("tool"), PAST); put(r, "lib/systemd/system/tool.service", b"[Service]\n", PAST)
        put(r, "etc/tool.conf", b"a=1\n", PAST)
        put(r, "var/lib/dpkg/info/tool.list", b"/usr/bin/tool\n/lib/systemd/system/tool.service\n/etc/tool.conf\n", PAST)
        put(r, "var/lib/dpkg/info/tool.conffiles", b"/etc/tool.conf\n", PAST)
        put(r, "home/pi/.bashrc", b"# bashrc\n", PAST); put(r, "home/pi/notes.txt", b"notes\n", PAST)
        put(r, "etc/app.json", b"{}", PAST); put(r, "var/log/syslog", b"log\n", PAST)
        os.makedirs(os.path.join(r, "etc/systemd/system/multi-user.target.wants"))
        os.makedirs(os.path.join(r, "proc")); put(r, "proc/cpuinfo", b"x", PAST)

    def tearDown(self): shutil.rmtree(self.tmp, ignore_errors=True)

    def test_ranking_and_system_files(self):
        self.assertEqual(wb.detect_kind(self.root), "pi")
        run("baseline", self.root, "--stick", self.stick)
        r = self.root
        put(r, "etc/systemd/system/evil.service", b"[Service]\nExecStart=/bin/false\n")
        os.symlink("/etc/systemd/system/evil.service", os.path.join(r, "etc/systemd/system/multi-user.target.wants/evil.service"))
        put(r, "home/pi/.bashrc", b"# bashrc\nexport PATH=/bad\n")
        put(r, "etc/cron.d/job", b"* * * * * root true\n"); put(r, "boot/firmware/config.txt", b"arm_64bit=1\nover_voltage=8\n")
        put(r, "etc/tool.conf", b"a=2\n"); put(r, "etc/app.json", b'{"x":1}')
        put(r, "home/pi/notes.txt", b"more notes\n"); put(r, "home/pi/photo.jpg", blob("photo"))
        put(r, "usr/bin/tool", blob("tool2")); put(r, "lib/systemd/system/tool.service", b"[Service]\nX=1\n")
        put(r, "etc/passwd", b"root:x:0:0::/root:/bin/sh\n"); put(r, "boot/firmware/start4.elf", blob("elf2"))
        put(r, "var/log/syslog", b"more log\n"); put(r, "proc/cpuinfo", b"y")
        code, out = run("suspects", r, "--json", "--stick", self.stick)
        res = json.loads(out)
        order = [s["path"] for s in res["suspects"]]
        tier = {s["path"]: s["tier"] for s in res["suspects"]}
        for p in ("etc/systemd/system/evil.service", "etc/systemd/system/multi-user.target.wants/evil.service",
                  "home/pi/.bashrc", "etc/cron.d/job", "boot/firmware/config.txt"):
            self.assertEqual(tier[p], 1, p)
        self.assertEqual(tier["etc/tool.conf"], 2)    # a package's settings file the owner may edit: a suspect
        self.assertEqual(tier["etc/app.json"], 2)
        self.assertEqual(tier["home/pi/notes.txt"], 3); self.assertEqual(tier["home/pi/photo.jpg"], 3)
        self.assertEqual(order, sorted(order, key=lambda p: tier[p]))
        system = {s["path"] for s in res["system"]}
        self.assertEqual(system, {"usr/bin/tool", "lib/systemd/system/tool.service", "etc/passwd",
                                  "boot/firmware/start4.elf"})
        self.assertNotIn("var/log/syslog", order + list(system)); self.assertNotIn("proc/cpuinfo", order)
        # bisect moves the symlink itself (not its target), and finds the service that breaks start-up
        culprit = "etc/systemd/system/multi-user.target.wants/evil.service"
        run("bisect", r, "start", "--stick", self.stick)
        st_path = [os.path.join(d, "bisect.json") for d, _, f in os.walk(self.stick) if "bisect.json" in f][0]
        for _ in range(10):
            st = jload(st_path)
            if st["phase"] == "done": break
            run("bisect", r, "bad" if os.path.lexists(os.path.join(r, culprit)) else "good", "--stick", self.stick)
        self.assertEqual(jload(st_path)["culprit"], culprit)
        self.assertTrue(os.path.exists(os.path.join(r, "etc/systemd/system/evil.service")))
        self.assertTrue(os.path.exists(os.path.join(r, "usr/bin/tool")))   # system files never moved
        run("undo", r, "--stick", self.stick)
        self.assertTrue(os.path.islink(os.path.join(r, culprit)))

    def test_big_files_and_timezone_shift(self):
        big = os.path.join(self.root, "home/pi/video.mkv")
        with open(big, "wb") as f: f.truncate(60 * 1024 * 1024)       # sparse: 60 MB, not hashed
        os.utime(big, (PAST, PAST))
        run("baseline", self.root, "--stick", self.stick)
        os.utime(big, (PAST + 3600, PAST + 3600))                       # FAT/DST hour shift: not a change
        res = json.loads(run("suspects", self.root, "--json", "--stick", self.stick)[1])
        self.assertNotIn("home/pi/video.mkv", [s["path"] for s in res["suspects"]])
        with open(big, "r+b") as f: f.truncate(61 * 1024 * 1024)
        res = json.loads(run("suspects", self.root, "--json", "--stick", self.stick)[1])
        self.assertIn("home/pi/video.mkv", [s["path"] for s in res["suspects"]])
        b = jload([os.path.join(d, "baseline.json") for d, _, f in os.walk(self.stick) if "baseline.json" in f][0])
        self.assertEqual(b["files"]["home/pi/video.mkv"][2], "")         # no hash for files of 50 MB or more
        self.assertEqual(len(b["files"]["etc/passwd"][2]), 64)
        self.assertNotIn(self.tmp, json.dumps(b))                       # no absolute paths (user names) stored


class PlainErrors(unittest.TestCase):
    """Every failure is one plain sentence, never a traceback."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="whatbroke-err-"); self.stick = os.path.join(self.tmp, "stick")
        self.root = os.path.join(self.tmp, "Kindle"); make_kindle(self.root, n_books=20)

    def tearDown(self):
        for d, subs, files in os.walk(self.tmp):
            os.chmod(d, 0o755)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def check(self, *argv, want=None):
        code, out = cli(*argv, "--stick", self.stick)
        self.assertNotIn("Traceback", out); self.assertNotIn('File "', out)
        if want: self.assertIn(want, out)
        return code, out

    def test_messages(self):
        self.check("suspects", os.path.join(self.tmp, "nope"), want="Can't find")
        self.check("frobnicate", self.root, want="didn't understand")
        self.check("bisect", self.root, want="Say what to do")
        self.check("bisect", self.root, "good", want="No search is running")
        self.check("suspects", self.root, "--days", "0", want="--days")
        self.check("baseline", self.root)
        bl = [os.path.join(d, "baseline.json") for d, _, f in os.walk(self.stick) if "baseline.json" in f][0]
        with open(bl, "w") as f: f.write("{broken")
        self.check("suspects", self.root, want="may be damaged")

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root ignores permissions")
    def test_unreadable_and_read_only(self):
        self.check("baseline", self.root)
        put(self.root, "documents/new.azw3", b"x"); put(self.root, "documents/locked.azw3", b"y")
        os.chmod(os.path.join(self.root, "documents/locked.azw3"), 0)
        code, out = self.check("suspects", self.root, want="could not be read")
        os.chmod(self.root, 0o555); os.chmod(os.path.join(self.root, "documents"), 0o555)   # write-protected
        code, out = self.check("bisect", self.root, "start")   # refused before anything moves or is recorded
        self.assertIn("Can't write to the device", out); self.assertIn("Nothing was changed", out)
        self.assertEqual(code, 1)
        self.assertFalse([f for d, _, fs in os.walk(self.stick) for f in fs if f == "bisect.json"])
        self.check("undo", self.root)


if __name__ == "__main__":
    unittest.main(verbosity=2)
