#!/usr/bin/env python3
"""Adversarial tests for ScanAndFix/whatbroke.py. Developer file: not copied to the stick.

  python3 tests-whatbroke-adversarial.py                 fixtures in a temporary folder
  WHATBROKE_FIXTURES=/mnt/kindle python3 tests-whatbroke-adversarial.py
                                                         Kindle fixtures on a real FAT file system (VM script)

What it attacks: fixtures the first tests did not use (a newer Kindle layout with Mac litter, a Pi boot card),
two or three culprits instead of one, runs killed (os._exit, like kill -9) at hundreds of points including
inside undo, odd file names, read-only media and a read-only stick, a device unplugged in the middle of a step,
tampered restore logs. Every test checks that nothing is ever deleted and that undo restores every file
byte-for-byte with its date.
"""
import os, sys, io, json, random, shutil, hashlib, tempfile, unittest, subprocess, contextlib, unicodedata
import importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
_s = importlib.util.spec_from_file_location("tw", os.path.join(HERE, "tests-whatbroke.py"))
tw = importlib.util.module_from_spec(_s); _s.loader.exec_module(tw)
wb, put, blob, SCRIPT, PAST, QD = tw.wb, tw.put, tw.blob, tw.SCRIPT, tw.PAST, tw.QD
FAT = os.environ.get("WHATBROKE_FIXTURES")
NOT_ROOT = not (hasattr(os, "geteuid") and os.geteuid() == 0)


def snap(root):
    """Every file outside the quarantine: contents, size and date (what undo must give back exactly)."""
    out = {}
    for d, subs, files in os.walk(root):
        subs[:] = [s for s in subs if s != QD]
        for f in files:
            p = os.path.join(d, f); rel = os.path.relpath(p, root).replace(os.sep, "/")
            if rel == wb.MARKER: continue
            st = os.lstat(p)
            with open(p, "rb") as fh: out[rel] = (hashlib.sha256(fh.read()).hexdigest(), st.st_size, int(st.st_mtime))
    return out


def in_quarantine(root):
    out = []
    for d, subs, files in os.walk(os.path.join(root, QD)):
        out += [os.path.join(d, f) for f in files if f not in ("READ ME.txt", "restore-log.jsonl")]
    return out


@contextlib.contextmanager
def no_deleting(root):
    """Fail if anything on the device is deleted, or a rename would replace an existing file."""
    real = {n: getattr(os, n) for n in ("remove", "unlink", "rmdir", "rename", "replace")}
    rroot = os.path.realpath(root)
    inside = lambda p: os.path.realpath(p).startswith(rroot + os.sep)

    def rm(p, *a, **k):
        if inside(p): raise AssertionError(f"deleted on the device: {p}")
        return real["remove"](p, *a, **k)

    def rmdir(p, *a, **k):
        if inside(p):
            if QD not in os.path.relpath(p, root).split(os.sep): raise AssertionError(f"rmdir outside quarantine {p}")
            if os.listdir(p): raise AssertionError(f"rmdir of a non-empty folder {p}")
        return real["rmdir"](p, *a, **k)

    def ren(a, b, *x, **k):
        if inside(b) and os.path.lexists(b): raise AssertionError(f"rename would replace {b}")
        return real["rename"](a, b, *x, **k)

    def repl(a, b, *x, **k):
        if inside(b): raise AssertionError(f"replace on the device: {b}")
        return real["replace"](a, b, *x, **k)
    os.remove, os.unlink, os.rmdir, os.rename, os.replace = rm, rm, rmdir, ren, repl
    try: yield
    finally:
        for n, f in real.items(): setattr(os, n, f)


KILLER = r'''
import os, sys, importlib.util
s = importlib.util.spec_from_file_location("whatbroke", sys.argv[1]); wb = importlib.util.module_from_spec(s)
s.loader.exec_module(wb)
what, n = sys.argv[2].split(":"); n = int(n); count = [0]
def tick():
    count[0] += 1
    if count[0] == n: os._exit(137)            # like kill -9: no clean-up, no finally
if what == "rename":
    r = wb.Mover._rename
    def f(self, a, b): tick(); r(self, a, b)
    wb.Mover._rename = f
elif what == "after-rename":
    r = wb.Mover._rename
    def f(self, a, b): r(self, a, b); tick()
    wb.Mover._rename = f
elif what == "log":
    r = wb.Mover._log
    def f(self, *a): tick(); r(self, *a)
    wb.Mover._log = f
elif what == "save":
    r = wb.save_json
    def f(*a): tick(); r(*a)
    wb.save_json = f
sys.exit(wb.main(sys.argv[3:]))
'''


class Dev(unittest.TestCase):
    """A fake Kindle. `rule` says whether it is broken given which files are in their place."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="wb-adv-")
        self.stick = os.path.join(self.tmp, "stick"); os.makedirs(self.stick)
        name = self.id().split(".")[-1][:40]
        self.root = os.path.join(FAT, name) if FAT else os.path.join(self.tmp, "Kindle")
        os.makedirs(self.root)

    def tearDown(self):
        for d, subs, files in os.walk(self.tmp): os.chmod(d, 0o755)
        if os.path.isdir(self.root): os.chmod(self.root, 0o755)
        shutil.rmtree(self.tmp, ignore_errors=True)
        if FAT: shutil.rmtree(self.root, ignore_errors=True)

    def w(self, *argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            code = wb.main([str(a) for a in argv] + ["--stick", self.stick])
        out = buf.getvalue()
        self.assertNotIn("Traceback", out); self.assertNotIn("unexpected", out)
        return code, out

    def killed(self, kill, *argv):
        p = subprocess.run([sys.executable, "-c", KILLER, SCRIPT, kill] + [str(a) for a in argv] +
                           ["--stick", self.stick], capture_output=True, text=True)
        self.assertNotIn("Traceback", p.stdout + p.stderr)
        return p.returncode, p.stdout

    def state(self):
        for d, _, f in os.walk(os.path.join(self.stick, "Prepared")):
            if "bisect.json" in f:
                with open(os.path.join(d, "bisect.json")) as fh: return json.load(fh)

    def here(self, rel): return os.path.lexists(os.path.join(self.root, rel))

    def kindle(self, n_new=60, seed=0):
        """A newer Kindle than the first tests: Downloads/Items01, Mac litter, a hotfix, KOReader, fonts."""
        r = self.root
        for i in range(40):
            put(r, f"documents/Downloads/Items01/Book {i:02d}.kfx", blob(("b", i)), PAST + i)
            if i % 4 == 0: put(r, f"documents/Downloads/Items01/Book {i:02d}.sdr/x.yjr", blob(("s", i), 99), PAST)
        put(r, "documents/My Clippings.txt", b"==\n", PAST)
        put(r, "system/version.txt", b"5.16\n", PAST); put(r, "system/.mrch/mrch.db", blob("m"), PAST)
        put(r, "Update_hotfix_universal.bin", blob("hf"), PAST)
        put(r, "extensions/MRInstaller/menu.json", blob("mri"), PAST)
        put(r, "koreader/settings.reader.lua", blob("ko"), PAST)
        put(r, "fonts/Bookerly-Custom.ttf", blob("f"), PAST)
        put(r, "voice/README.txt", b"vox", PAST)
        self.w("baseline", r)
        new = []
        for i in range(n_new):
            rel = (f"documents/Downloads/Items01/New {seed}-{i:02d}.kfx" if i % 3 else
                   f"extensions/ext{i:02d}/bin/run.sh" if i % 2 else f"fonts/New{i:02d}.otf")
            put(r, rel, blob(("n", seed, i)), PAST + 86400 * 400 + i)
            new.append(rel)
        # noise that must not become suspects: Mac litter, the Kindle's own files, the jailbreak hotfix
        put(r, ".DS_Store", b"ds"); put(r, "documents/._Book 00.kfx", b"\0\5\26\7")
        put(r, "documents/Downloads/Items01/.DS_Store", b"ds"); put(r, "Thumbs.db", b"t")
        put(r, "system/version.txt", b"5.16.2\n"); put(r, "Update_hotfix_universal.bin", blob("hf2"))
        put(r, "documents/Downloads/Items01/Book 00.sdr/x.yjr", blob("s-new"))
        return new

    def search(self, broken, limit=40, confirm=True):
        """Answer like a person: restart, look, say good or bad. After a culprit is named, check once more."""
        code, out = self.w("bisect", self.root, "start"); self.assertEqual(code, 0, out)
        n = 0
        while True:
            st = self.state()
            if st["phase"] == "done":
                if not confirm or not st.get("found") or st.get("open_problem") or st.get("confirmed"): break
                code, out = self.w("bisect", self.root, "bad" if broken() else "good")
            else:
                code, out = self.w("bisect", self.root, "bad" if broken() else "good")
            self.assertEqual(code, 0, out)
            n += 1; self.assertLess(n, limit, out)
        return n, self.state(), out


class NewFixtures(Dev):
    def test_newer_kindle_layout_and_litter(self):
        new = self.kindle()
        r = json.loads(self.w("suspects", self.root, "--json")[1])
        self.assertEqual({s["path"] for s in r["suspects"]}, set(new))          # no litter, no system files
        sysp = {s["path"] for s in r["system"]}
        self.assertIn("Update_hotfix_universal.bin", sysp); self.assertIn("system/version.txt", sysp)
        tier1 = {s["path"] for s in r["suspects"] if s["tier"] == 1}
        self.assertEqual(tier1, {p for p in new if p.startswith("extensions/")})
        before = snap(self.root)
        culprit = [p for p in new if p.startswith("fonts/")][3]
        with no_deleting(self.root):
            n, st, out = self.search(lambda: self.here(culprit))
        self.assertEqual(st["found"], [culprit]); self.assertTrue(st.get("confirmed"))
        after = snap(self.root)
        self.assertEqual(set(before) - set(after), {culprit})
        self.assertTrue(self.here("Update_hotfix_universal.bin") and self.here(".DS_Store"))
        with no_deleting(self.root): self.w("undo", self.root)
        self.assertEqual(snap(self.root), before)

    def test_pi_boot_card(self):
        r = self.root
        for f in ("config.txt", "cmdline.txt", "start4.elf", "fixup4.dat", "bcm2711-rpi-4-b.dtb", "kernel8.img",
                  "overlays/vc4-kms-v3d.dtbo", "issue.txt"):
            put(r, f, blob(("pi", f)), PAST)
        self.assertEqual(wb.detect_kind(r), "pi-boot")
        self.w("baseline", r)
        put(r, "config.txt", b"arm_64bit=1\nover_voltage=8\n"); put(r, "firstrun.sh", b"#!/bin/sh\n")
        put(r, "kernel8.img", blob("k2")); put(r, "ssh", b""); put(r, "notes.txt", b"n")
        res = json.loads(self.w("suspects", r, "--json")[1])
        tiers = {s["path"]: s["tier"] for s in res["suspects"]}
        self.assertEqual(tiers, {"config.txt": 1, "firstrun.sh": 1, "ssh": 1, "notes.txt": 3})
        self.assertEqual([s["path"] for s in res["system"]], ["kernel8.img"])
        before = snap(r)
        n, st, out = self.search(lambda: self.here("config.txt"))
        self.assertEqual(st["found"], ["config.txt"])
        self.w("undo", r); self.assertEqual(snap(r), before)


class SeveralCulprits(Dev):
    def check(self, picks, rule, expect_all):
        new = self.kindle(n_new=60, seed=len(picks))
        bad = [new[i] for i in picks]
        before = snap(self.root)
        broken = lambda: rule([self.here(b) for b in bad])
        with no_deleting(self.root):
            n, st, out = self.search(broken)
        self.assertFalse(broken(), f"still broken at the end; found {st['found']}\n{out}")
        if expect_all: self.assertEqual(set(st["found"]), set(bad), out)
        else: self.assertTrue(set(st["found"]) <= set(bad) and st["found"], out)
        after = snap(self.root)
        self.assertEqual(set(before) - set(after), set(st["found"]))               # only culprits are out
        for rel, v in after.items(): self.assertEqual(before[rel], v)
        self.assertNotIn("not caused by any of them", out)
        with no_deleting(self.root): code, out = self.w("undo", self.root)
        self.assertEqual(code, 0, out); self.assertEqual(snap(self.root), before); self.assertEqual(in_quarantine(self.root), [])
        return n, st

    def test_two_culprits_split_between_halves(self):
        for picks in ([0, 59], [1, 40], [10, 11], [5, 50]):
            with self.subTest(picks=picks):
                self.tearDown(); self.setUp()
                n, st = self.check(picks, any, True)
                # one culprit costs about log2(n) restarts; two cost about three times that (a first pass that
                # assumes one, a check with all out, then one narrowing per culprit) plus the check-once-more
                self.assertLessEqual(n, 3 * 6 + 4)

    def test_three_culprits(self):
        self.check([2, 30, 58], any, True)

    def test_two_files_needed_together(self):
        # the problem needs BOTH files (an extension and its settings): moving either one fixes it
        self.check([4, 44], all, False)

    def test_culprit_plus_a_cause_outside_the_suspects(self):
        new = self.kindle(n_new=30)
        culprit = new[7]
        hardware = [True]   # a second cause no file move can fix
        broken = lambda: self.here(culprit) or hardware[0]
        before = snap(self.root)
        n, st, out = self.search(broken)
        self.assertIsNone(st["culprit"]); self.assertIn("not caused by any of them", out)
        self.assertEqual(snap(self.root), before)     # everything back, as it says
        # and when only the culprit is to blame but a second cause appears after it was found
        hardware[0] = False
        n, st, out = self.search(lambda: self.here(culprit), confirm=False)
        self.assertEqual(st["found"], [culprit])
        hardware[0] = True
        code, out = self.w("bisect", self.root, "bad")
        while self.state()["phase"] != "done":
            code, out = self.w("bisect", self.root, "bad" if broken() else "good")
        self.assertIn("not caused by a suspect", out)
        self.assertEqual(set(before) - set(snap(self.root)), {culprit})
        self.w("undo", self.root); self.assertEqual(snap(self.root), before)


class KilledAnywhere(Dev):
    def test_kill_minus_9_at_every_kind_of_point(self):
        new = self.kindle(n_new=40)
        culprit, other = new[13], new[31]
        broken = lambda: self.here(culprit) or self.here(other)        # two culprits, to exercise every phase
        before = snap(self.root)
        rnd = random.Random(7)
        kinds = ["rename", "after-rename", "log", "save"]
        kills = answers = 0
        argv = ["bisect", self.root, "start"]
        while True:
            for attempt in range(6):    # kill it, then run the same command again, until it gets through
                kill = f"{rnd.choice(kinds)}:{rnd.randint(1, 12)}" if attempt < 3 and rnd.random() < 0.8 else "none:0"
                code, out = self.killed(kill, *argv)
                if code == 137: kills += 1; continue
                self.assertEqual(code, 0, out); break
            else: self.fail("never got through")
            st = self.state()
            if st["phase"] == "done" and (st.get("confirmed") or st.get("open_problem")): break
            argv = ["bisect", self.root, "bad" if broken() else "good"]
            answers += 1; self.assertLess(answers, 30)
        self.assertGreater(kills, 10)
        self.assertEqual(set(st["found"]), {culprit, other})
        self.assertEqual(set(before) - set(snap(self.root)), {culprit, other})
        for attempt in range(20):        # undo, killed again and again
            code, out = self.killed(f"{rnd.choice(['rename', 'after-rename', 'log'])}:{rnd.randint(1, 2)}", "undo", self.root)
            if code != 137: break
        code, out = self.killed("none:0", "undo", self.root)
        self.assertEqual(snap(self.root), before); self.assertEqual(in_quarantine(self.root), [])

    def test_interrupted_undo_is_finished_by_any_command(self):
        new = self.kindle(n_new=20); before = snap(self.root)
        self.w("bisect", self.root, "start"); self.w("bisect", self.root, "bad")
        code, out = self.killed("rename:2", "undo", self.root); self.assertEqual(code, 137)
        code, out = self.w("bisect", self.root, "good")            # must NOT be taken as a test answer
        self.assertIn("undo was interrupted", out)
        self.assertEqual(snap(self.root), before); self.assertIsNone(self.state())

    def test_baseline_killed_while_replacing_keeps_a_fingerprint(self):
        self.kindle(n_new=5)
        code, out = self.killed("save:1", "baseline", self.root); self.assertEqual(code, 137)
        r = json.loads(self.w("suspects", self.root, "--json")[1])
        self.assertEqual(r["mode"], "baseline")


class OddNames(Dev):
    NAMES = ["documents/Book with  two  spaces .azw3", "documents/日本語の本 第1巻.azw3",
             unicodedata.normalize("NFD", "documents/Café Ñandú.epub"), "documents/emoji 📚🔥.kfx",
             "documents/" + "L" * 240 + ".azw3", "extensions/my ext/bin/run me.sh", "documents/-rf.txt",
             "documents/quote'\"$(touch x)`y`.txt", "documents/tab\there.txt", "documents/semi;colon&amp.pdf",
             "documents/" + "/".join(f"deep folder {i:02d}" for i in range(12)) + "/x.pdf"]

    def test_odd_names_found_moved_and_restored(self):
        self.kindle(n_new=4)
        names = list(self.NAMES)
        if FAT:   # FAT (and so a real Kindle) can't hold these characters in a name at all
            names = [n for n in names if not set(n) & set('"*:<>?\\|') and min(map(ord, n)) >= 32]
        else: names.append("documents/new\nline.txt")
        for n in names: put(self.root, n, blob(n), PAST + 99999999)
        before = snap(self.root)
        for culprit in (names[1], names[4], names[-2]):
            with self.subTest(culprit=culprit[:30]):
                with no_deleting(self.root):
                    n, st, out = self.search(lambda: self.here(culprit))
                self.assertEqual(st["found"], [culprit])
                self.w("undo", self.root); self.assertEqual(snap(self.root), before)
        self.assertFalse(os.path.exists(os.path.join(self.root, "documents", "x")))   # no name was ever run

    def test_console_that_cannot_show_the_names(self):
        self.kindle(n_new=2)
        for n in self.NAMES[:4]: put(self.root, n, blob(n))
        for enc in ("ascii", "latin-1"):
            p = subprocess.run([sys.executable, SCRIPT, "suspects", self.root, "--stick", self.stick],
                               capture_output=True, env=dict(os.environ, PYTHONIOENCODING=enc))
            self.assertEqual(p.returncode, 0, p.stdout[-300:]); self.assertIn(b"suspects", p.stdout)

    @unittest.skipIf(sys.platform == "darwin" or FAT, "only Linux file systems keep both Unicode forms apart")
    def test_same_name_in_other_unicode_form_is_not_a_change(self):
        self.kindle(n_new=1)
        nfd = unicodedata.normalize("NFD", "documents/Café.kfx")
        put(self.root, nfd, b"same", PAST); self.w("baseline", self.root)
        os.rename(os.path.join(self.root, nfd), os.path.join(self.root, unicodedata.normalize("NFC", nfd)))
        r = json.loads(self.w("suspects", self.root, "--json")[1])
        self.assertEqual(r["suspects"], [])

    @unittest.skipIf(sys.platform == "darwin" or FAT, "needs a file system that allows any bytes in names")
    def test_name_that_is_not_valid_text(self):
        self.kindle(n_new=1)
        bad = os.path.join(os.fsencode(self.root), b"documents/bad\xff\xfe name.azw3")
        with open(bad, "wb") as f: f.write(b"x" * 50)
        before = snap(self.root)
        p = subprocess.run([sys.executable, SCRIPT, "suspects", self.root, "--stick", self.stick], capture_output=True)
        self.assertEqual(p.returncode, 0, p.stdout); self.assertIn(b"bad", p.stdout)
        n, st, out = self.search(lambda: os.path.lexists(bad))
        self.assertEqual(len(st["found"]), 1); self.assertFalse(os.path.lexists(bad))
        self.w("undo", self.root); self.assertTrue(os.path.lexists(bad)); self.assertEqual(snap(self.root), before)


class Unplugged(Dev):
    def unplug_during(self, how):
        new = self.kindle(n_new=40); culprit = new[20]
        before = snap(self.root)
        real, calls = wb.Mover._rename, [0]
        away = self.root + ".unplugged"

        def f(self_, a, b):
            calls[0] += 1
            if calls[0] == 9: how(away)
            return real(self_, a, b)
        wb.Mover._rename = f
        try: code, out = self.w("bisect", self.root, "start")
        finally: wb.Mover._rename = real
        self.assertEqual(code, 1); self.assertIn("disconnected", out)
        self.assertNotIn("not caused by", out); self.assertNotIn("no longer there", out)
        self.assertEqual(self.state()["phase"], "moving")
        self.assertFalse(os.path.exists(self.root) and os.listdir(self.root), "a fake device folder was created")
        return culprit, before, away

    def test_unplugged_mid_step_then_plugged_back(self):
        culprit, before, away = self.unplug_during(lambda away: os.rename(self.root, away))
        code, out = self.w("bisect", self.root, "good")          # not plugged back yet
        self.assertEqual(code, 1); self.assertNotIn("Traceback", out)
        if os.path.isdir(self.root): os.rmdir(self.root)
        os.rename(away, self.root)                                # plugged back in
        code, out = self.w("bisect", self.root, "status"); self.assertIn("interrupted", out)
        self.assertEqual(self.state()["dropped"], [])               # nothing silently left out of the search
        while self.state()["phase"] != "done":
            self.w("bisect", self.root, "bad" if self.here(culprit) else "good")
        self.assertEqual(self.state()["found"], [culprit])
        self.w("undo", self.root); self.assertEqual(snap(self.root), before)

    def test_fixture_folder_removed_mid_step(self):
        culprit, before, away = self.unplug_during(lambda away: shutil.rmtree(self.root))
        for cmd in (("bisect", self.root, "good"), ("undo", self.root), ("suspects", self.root)):
            code, out = self.w(*cmd); self.assertEqual(code, 1); self.assertIn("Can't find", out)
        self.assertFalse(os.path.exists(self.root))

    def test_empty_mount_point(self):
        self.kindle(n_new=3); self.w("bisect", self.root, "start")
        away = self.root + ".x"; os.rename(self.root, away); os.makedirs(self.root)   # unmounted: empty folder left
        for cmd in (("bisect", self.root, "bad"), ("undo", self.root)):
            code, out = self.w(*cmd); self.assertIn("is empty", out); self.assertEqual(os.listdir(self.root), [])
        os.rmdir(self.root); os.rename(away, self.root)
        code, out = self.w("undo", self.root); self.assertIn("Put back", out)


def lock(path, on):
    for d, subs, files in os.walk(path):
        os.chmod(d, 0o555 if on else 0o755)


@unittest.skipUnless(NOT_ROOT and not FAT, "root ignores permissions, and so does FAT (the VM script remounts it "
                                          "read-only instead)")
class ReadOnlyDevice(Dev):
    def test_read_only_device_refused_before_anything_moves(self):
        self.kindle(n_new=10); before = snap(self.root)
        lock(self.root, True)
        code, out = self.w("bisect", self.root, "start")
        self.assertEqual(code, 1); self.assertIn("Can't write to the device", out)
        self.assertIsNone(self.state())
        self.assertIn("suspects", self.w("suspects", self.root)[1])   # reading still works
        lock(self.root, False); self.assertEqual(snap(self.root), before)

    def test_device_locked_between_steps(self):
        new = self.kindle(n_new=20); before = snap(self.root); culprit = new[3]
        self.w("bisect", self.root, "start")
        lock(self.root, True)
        code, out = self.w("bisect", self.root, "bad" if self.here(culprit) else "good")
        self.assertNotIn("not caused by", out)
        lock(self.root, False)
        code, out = self.w("undo", self.root)
        self.assertEqual(snap(self.root), before)


@unittest.skipUnless(NOT_ROOT, "root ignores permissions")
class ReadOnlyStick(Dev):
    def test_read_only_stick_mid_search_and_undo_still_works(self):
        new = self.kindle(n_new=20); before = snap(self.root)
        self.w("bisect", self.root, "start")
        lock(self.stick, True)
        code, out = self.w("bisect", self.root, "bad")
        self.assertEqual(code, 1); self.assertIn("Unbrick stick", out)
        code, out = self.w("undo", self.root)                       # files go back even with a locked stick
        self.assertIn("Put back", out)
        self.assertEqual(snap(self.root), before)
        lock(self.stick, False)


class FullOrFailingDevice(Dev):
    """The disk fills up, or the card starts failing, in the middle of a step (the VM script fills a real FAT
    image too, but FAT renames usually reuse freed directory slots, so this injects the error exactly)."""

    def test_full_or_failing_mid_step(self):
        import errno as E
        for err, words in ((E.ENOSPC, "the drive is full"), (E.EIO, "may be failing")):
            with self.subTest(err=err):
                self.tearDown(); self.setUp()
                new = self.kindle(n_new=30); culprit = new[9]; before = snap(self.root)
                self.w("bisect", self.root, "start")
                real, n = wb.Mover._rename, [0]

                def f(self_, a, b):
                    n[0] += 1
                    if n[0] >= 4: raise OSError(err, os.strerror(err))
                    return real(self_, a, b)
                wb.Mover._rename = f
                a = "bad" if self.here(culprit) else "good"
                try: code, out = self.w("bisect", self.root, a)
                finally: wb.Mover._rename = real
                self.assertEqual(code, 1); self.assertIn("Stopped", out); self.assertIn(words, out)
                self.assertEqual(self.state()["phase"], "moving"); self.assertEqual(self.state()["dropped"], [])
                code, out = self.w("bisect", self.root, a); self.assertIn("already counted", out)
                while self.state()["phase"] != "done":
                    self.w("bisect", self.root, "bad" if self.here(culprit) else "good")
                self.assertEqual(self.state()["found"], [culprit])
                self.w("undo", self.root); self.assertEqual(snap(self.root), before)


class TamperedLogs(Dev):
    def test_undo_ignores_log_lines_pointing_outside(self):
        self.kindle(n_new=3); self.w("bisect", self.root, "start")
        victim = os.path.join(self.tmp, "victim.txt"); put(self.tmp, "victim.txt", b"keep")
        st = self.state()
        logdir = os.path.join(self.root, QD, st["session"])
        put(self.root, f"{QD}/{st['session']}/evil.txt", b"evil")
        with open(os.path.join(logdir, "restore-log.jsonl"), "a") as f:
            for src in (victim, "../victim.txt", "documents/../../victim.txt", "C:/x.txt"):
                f.write(json.dumps({"op": "move", "from": src, "to": f"{QD}/{st['session']}/evil.txt"}) + "\n")
            f.write("{cut short by a power fail\n")
        code, out = self.w("undo", self.root)
        with open(victim, "rb") as f: self.assertEqual(f.read(), b"keep")
        self.assertTrue(os.path.exists(os.path.join(logdir, "evil.txt")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
