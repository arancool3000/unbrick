#!/usr/bin/env python3
"""Round trips for undo, backups and migration: change, undo, compare contents, permissions and dates; full stick,
interruptions, and files the person changed since.  Temporary folders and stand-in commands only.
  python3 -m unittest tests.test_audit_undo      (AUDIT_SRC=/other/ScanAndFix tests another copy)"""
import errno, importlib.util, io, json, os, plistlib, shutil, sqlite3, stat, subprocess, sys, tarfile, tempfile, time, unittest
from contextlib import redirect_stdout
from unittest import mock

sys.dont_write_bytecode = True
SRC = os.environ.get("AUDIT_SRC") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ScanAndFix")
ROOT = hasattr(os, "geteuid") and os.geteuid() == 0


def load(rel, stick, **env):
    with mock.patch.dict(os.environ, dict({"UNBRICK_STICK": stick, "MODE": "auto"}, **env)):
        spec = importlib.util.spec_from_file_location("audit_" + os.path.basename(rel)[:-3], os.path.join(SRC, rel))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def quiet(f, *a):
    out = io.StringIO()
    with redirect_stdout(out): r = f(*a)
    return r, out.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="audit-undo-"); self.addCleanup(shutil.rmtree, self.d, True)
        self.stick = self.p("stick"); os.makedirs(self.stick)

    def p(self, *a): return os.path.join(self.d, *a)

    def write(self, rel, data="x", mode=None, mtime=None):
        p = self.p(rel); os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f: f.write(data.encode() if isinstance(data, str) else data)
        if mode is not None: os.chmod(p, mode)
        if mtime is not None: os.utime(p, (mtime, mtime))
        return p

    def read(self, p):
        with open(p if os.path.isabs(p) else self.p(p), "rb") as f: return f.read().decode()


def fat_copy(real):
    """A FAT stick: no permissions, everything comes back 0755 with a new date."""
    def f(a, b, **k):
        if os.sep + "stick" + os.sep in b:
            if os.path.islink(a) and not k.get("follow_symlinks", True): raise OSError(errno.EPERM, "no links here")
            shutil.copyfileobj(open(a, "rb"), open(b, "wb")); os.chmod(b, 0o755); return b
        return real(a, b, **k)
    return f


class Linux(Base):
    def setUp(self):
        super().setUp(); self.u = load("fixers/undo/undo.py", self.stick); self.now = time.time()
        self.write("root/etc/machine-id", "abc\n"); self.old = self.now - 5 * 86400

    def ctx(self): return self.u.Ctx(self.p("root"), self.stick)

    def snap(self, **files):
        s = self.p("stick/Undo/1/etc.tar.gz"); os.makedirs(os.path.dirname(s))
        with tarfile.open(s, "w:gz") as t:
            for n, (data, mode) in files.items():
                ti = tarfile.TarInfo("etc/" + n); ti.size, ti.mode = len(data), mode
                ti.uid, ti.gid = os.getuid(), os.getgid(); t.addfile(ti, io.BytesIO(data.encode()))
        os.utime(s, (self.old, self.old))

    def test_etc_round_trip_keeps_permissions_and_dates_on_a_fat_stick(self):
        self.snap(app=("good", 0o640))
        f = self.write("root/etc/app", "bad", 0o600, self.now - 100.5); c = self.ctx()
        with mock.patch.object(self.u.shutil, "copy2", fat_copy(shutil.copy2)):
            quiet(lambda: self.u.etc_restore(c, self.u.etc_changes(c, self.now - 86400)))
            self.assertEqual(self.read(f), "good")
            quiet(self.u.cmd_undo, c)
        st = os.stat(f)
        self.assertEqual((self.read(f), stat.S_IMODE(st.st_mode)), ("bad", 0o600))
        self.assertAlmostEqual(st.st_mtime, self.now - 100.5, places=2)

    def test_edit_made_after_the_fix_is_kept(self):
        self.snap(app=("good", 0o644)); f = self.write("root/etc/app", "bad"); c = self.ctx()
        quiet(lambda: self.u.etc_restore(c, self.u.etc_changes(c, self.now - 86400)))
        self.write("root/etc/app", "my own edit")
        quiet(self.u.cmd_undo, c)
        self.assertEqual(self.read(f), "bad")
        texts = [self.read(os.path.join(r, n)) for r, _, fs in os.walk(self.stick) for n in fs if n == "app"]
        self.assertIn("my own edit", texts)

    def test_secrets_left_out_of_the_copy_are_not_called_new(self):
        self.snap(app=("x", 0o644)); self.write("root/etc/mysql/debian.cnf", "s"); self.write("root/etc/cloud/x.cfg", "s")
        c = self.ctx()
        self.assertEqual(self.u.etc_changes(c, self.now - 86400), [])

    def test_undone_stays_undone_when_the_stick_log_missed_it(self):
        c = self.ctx(); e = self.u.new_entry(c, "etc", "test"); e["state"] = "done"; self.u.log_write(c, e)
        stick_log = os.path.join(c.logdir, "log.jsonl"); before = self.read(stick_log)
        quiet(self.u.cmd_undo, c)
        with open(stick_log, "w") as f: f.write(before)           # as if the stick had been full
        self.assertIn("Nothing to undo", quiet(self.u.cmd_undo, c)[1])

    def test_failed_undo_can_be_tried_again(self):
        c = self.ctx()
        for n in ("older", "newer"):
            e = self.u.new_entry(c, "etc", n); e["time"] += n == "newer"; e["undo"] = {"restore": [["f", "/etc/f"]]}
            e["state"] = "done"; self.u.log_write(c, e)
        self.assertEqual(quiet(self.u.cmd_undo, c)[0], 1)
        self.assertIn("newer", quiet(self.u.cmd_undo, c)[1])

    def test_one_undo_reverses_the_whole_run_not_the_spare_copy(self):
        c = self.ctx(); c.run = "r1"
        for i, k in enumerate(("etc", "kernel", "pi-keep")):
            e = self.u.new_entry(c, k, k); e["time"] += i; e["state"] = "done"; self.u.log_write(c, e)
        out = quiet(self.u.cmd_undo, c)[1]
        self.assertIn("Undoing: etc", out); self.assertIn("Undoing: kernel", out); self.assertNotIn("pi-keep", out)

    def test_list_numbers_match_rollback_numbers(self):
        line = lambda t, p: "%s upgrade %s:amd64 1 2\n" % (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)), p)
        self.write("root/var/log/dpkg.log", line(self.now - 90000, "oldpkg") + line(self.now - 4000, "newpkg"))
        c = self.ctx(); picked = []
        with mock.patch.object(self.u, "have", lambda t: False), mock.patch.object(self.u, "rollback_set", lambda c, s, n: picked.append(s["text"]) or "nothing"):
            out = quiet(self.u.cmd_list, c)[1]; quiet(self.u.cmd_rollback, c, "1", False)
        self.assertIn("newpkg", picked[0]); self.assertIn("newpkg", [l for l in out.splitlines() if "[1]" in l][0])

    def test_one_power_cut_is_no_reason_to_roll_back(self):
        ch = {"kind": "packages", "when": self.now - 100, "events": [{"pkg": "zlib"}]}
        p = {"sig": "stop", "count": 1, "first": self.now}
        self.assertFalse(self.u.strong_link(self.ctx(), ch, p)); self.assertTrue(self.u.strong_link(self.ctx(), ch, dict(p, count=2)))
        self.assertIsNone(self.u.match_problem("123.4 host someapp[3]: BUG: harmless"))
        self.assertEqual(self.u.match_problem("123.4 host kernel: Oops: 0002")[0], "kernel")

    @unittest.skipUnless(shutil.which("git"), "git")
    def test_etckeeper_links_accents_and_permissions(self):
        etc = self.p("root/etc"); g = lambda *a, **k: subprocess.run(["git", "-C", etc, "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, stdout=subprocess.DEVNULL, **k)
        os.symlink("/lib/x.service", os.path.join(etc, "x.service")); self.write("root/etc/café.conf", "good"); self.write("root/etc/gone", "g")
        self.write("root/etc/.etckeeper", "maybe chmod 0640 'gone'\n")
        g("init", "-q"); g("add", "-A"); d = "@%d +0000" % int(self.old)
        g("commit", "-qm", "x", env=dict(os.environ, GIT_AUTHOR_DATE=d, GIT_COMMITTER_DATE=d))
        os.remove(os.path.join(etc, "x.service")); os.remove(os.path.join(etc, "gone")); self.write("root/etc/café.conf", "bad"); self.write("root/etc/été", "new")
        c = self.ctx(); quiet(lambda: self.u.etc_restore(c, self.u.etc_changes(c, self.now - 86400)))
        self.assertEqual(os.readlink(os.path.join(etc, "x.service")), "/lib/x.service"); self.assertEqual(self.read("root/etc/café.conf"), "good")
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(etc, "gone")).st_mode), 0o640); self.assertFalse(os.path.exists(os.path.join(etc, "été")))
        quiet(self.u.cmd_undo, c)
        self.assertEqual(self.read("root/etc/café.conf"), "bad"); self.assertFalse(os.path.lexists(os.path.join(etc, "x.service"))); self.assertEqual(self.read("root/etc/été"), "new")

    def test_looking_never_asks_for_a_password(self):
        b = self.p("bin"); os.makedirs(b)
        for n, t in (("id", "echo 1000"), ("sudo", 'case "$1" in -n) exit 1;; esac; echo ASKED')):
            self.write("bin/" + n, "#!/bin/sh\n%s\n" % t, 0o755)
        r = subprocess.run(["bash", os.path.join(SRC, "fixers/undo/undo-linux.sh"), "--root", self.p("root"), "--stick", self.stick], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           env=dict(os.environ, MODE="scan", PATH=b + ":" + os.environ["PATH"], PYTHONDONTWRITEBYTECODE="1"), timeout=60).stdout.decode()
        self.assertNotIn("ASKED", r); self.assertIn("What changed", r)


class Mac(Base):
    def setUp(self):
        super().setUp(); self.root = self.p("root"); self.env = dict(os.environ, UNDO_ROOT=self.root, UNBRICK_STICK=self.stick, PATH=self.p("bin") + ":" + os.environ["PATH"])
        self.write("bin/date", '#!/bin/sh\nu=; [ "$1" = -u ] && { u=-u; shift; }; case "$1" in -r) t=$2; shift 2; exec /bin/date $u -d "@$t" "$@";; -j) echo 0;; *) exec /bin/date "$@";; esac\n', 0o755)
        # a Mac's stat: -f FORMAT FILE..., where %t is a tab and %B, %m and %c are times
        self.write("bin/stat", '#!/bin/bash\nf=$2; shift 2; f=${f//%t/$(printf "\\t")}; f=${f//%[Bmc]/%Y}; exec /usr/bin/stat -c "${f//%N/%n}" "$@"\n', 0o755)
        self.items = [self.write("root/Library/LaunchDaemons/%s.plist" % n, n, 0o644, time.time() - 5400) for n in ("a", "b c")]

    def run_(self, *a):
        return subprocess.run(["bash", os.path.join(SRC, "fixers/undo/undo-mac.sh"), *a], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60).stdout.decode()

    def test_one_undo_puts_everything_back(self):
        for i, t in enumerate((3600, 600)): self.write("root/Library/Logs/DiagnosticReports/panic-full-%d.panic" % i, "p", mtime=time.time() - t)
        out = self.run_("auto"); self.assertEqual(out.count("FIXED moved"), 2, out)
        out = self.run_("undo"); self.assertTrue(all(os.path.exists(f) for f in self.items), out)
        self.assertIn("Nothing to undo", self.run_("undo"))

    def test_low_memory_moves_nothing(self):
        for i, t in enumerate((3600, 600)): self.write("root/Library/Logs/DiagnosticReports/JetsamEvent-%d.ips" % i, "p", mtime=time.time() - t)
        out = self.run_("auto"); self.assertTrue(all(os.path.exists(f) for f in self.items), out)

    def test_undo_after_a_cut_off_move_and_without_the_stick_log(self):
        self.run_("move-aside", "1")
        logs = [os.path.join(r, n) for r, _, fs in os.walk(self.d) for n in fs if n in ("log.tsv", "undo-log.tsv")]
        self.assertEqual(len(logs), 2)
        for l in logs:                                             # cut off before the "done" line
            t = self.read(l).splitlines(True)[:1]
            with open(l, "w") as f: f.writelines(t)
        self.assertIn("FIXED put", self.run_("undo")); self.assertTrue(all(os.path.exists(f) for f in self.items))


class Backups(Base):
    def setUp(self):
        super().setUp(); self.b = load("backups.py", self.stick)
        self.src = self.p("drive"); self.home = self.p("home"); os.makedirs(self.home)
        self.env = mock.patch.dict(os.environ, {"HOME": self.home}); self.env.start(); self.addCleanup(self.env.stop)
        m = mock.patch.object(self.b, "_mounts", lambda: []); m.start(); self.addCleanup(m.stop)

    def restored(self): return [os.path.join(r, n) for r, _, fs in os.walk(self.home) for n in fs]

    def test_round_trip_and_edited_copy_is_left(self):
        self.write("drive/a/speech one.txt", "1"); self.write("drive/a/speech two.txt", "2")
        r, out = quiet(self.b.restore, "speech", self.src, None); self.assertEqual((r, len(self.restored())), (0, 2), out)
        mine = [f for f in self.restored() if "one" in f][0]
        with open(mine, "a") as f: f.write(" plus an evening's work")
        r, out = quiet(self.b.undo); self.assertEqual(self.restored(), [mine], out); self.assertIn("edited since", out)
        self.assertIn("Nothing to undo", quiet(self.b.undo)[1])

    def test_failed_copy_is_not_success_and_leaves_no_half_file(self):
        self.write("drive/a/speech one.txt", "1234")
        def half(a, b, **k):
            with open(b, "w") as f: f.write("12")
            raise OSError(errno.ENOSPC, "full")
        with mock.patch.object(self.b.shutil, "copy2", half): r, out = quiet(self.b.restore, "speech", self.src, None)
        self.assertEqual((r, self.restored()), (1, []), out); self.assertNotIn("Done", out)

    def test_interrupted_restore_can_be_undone(self):
        for i in range(3): self.write("drive/a/speech %d.txt" % i, "1")
        real, n = shutil.copy2, []
        def stop(a, b, **k):
            n.append(1)
            if len(n) == 3: raise KeyboardInterrupt
            return real(a, b, **k)
        with mock.patch.object(self.b.shutil, "copy2", stop), self.assertRaises(KeyboardInterrupt): quiet(self.b.restore, "speech", self.src, None)
        quiet(self.b.undo); self.assertEqual(self.restored(), [])

    def test_undo_with_a_full_stick_says_so_and_can_be_retried(self):
        self.write("drive/a/speech.txt", "1"); quiet(self.b.restore, "speech", self.src, None)
        def full(a, b): raise OSError(errno.ENOSPC, "full")
        with mock.patch.object(self.b.shutil, "move", full): r, out = quiet(self.b.undo)
        self.assertEqual(r, 1); self.assertNotIn("Undone", out); self.assertEqual(len(self.restored()), 1)
        r, out = quiet(self.b.undo); self.assertEqual((r, self.restored()), (0, []))

    def test_newest_timeshift_by_name_and_date_limit_for_file_history(self):
        for n, m in (("2026-01-01_10-00-00", 2e9), ("2026-06-01_10-00-00", 1e9)):
            self.write("drive/timeshift/snapshots/%s/localhost/x" % n); os.utime(self.p("drive/timeshift/snapshots", n, "localhost"), (m, m))
        self.assertIn("2026-06-01", self.b._find_backups([self.src])[0][2])
        for y, t in (("2024", "old"), ("2026", "new")): self.write("fh/FileHistory/u/PC/Data/C/d/report (%s_05_01 10_00_00 UTC).txt" % y, t)
        quiet(self.b.restore, "report", self.p("fh"), "2025-01-01")
        self.assertEqual([self.read(f) for f in self.restored()], ["old"])

    def test_mac_without_permission_is_not_called_unprotected(self):
        def run(cmd, t=30):
            if cmd[:2] == ["tmutil", "destinationinfo"]: return "Name          : My Disk\nID : 1\n"
            return "The domain does not exist" if cmd[0] == "defaults" else "requires Full Disk Access" if cmd[0] == "tmutil" else ""
        with mock.patch.object(self.b, "run", run): r, out = quiet(self.b.check_mac)
        self.assertNotIn("nothing is protecting", out); self.assertEqual(r, 3)

    def test_windows_settings_unreadable_is_not_called_unprotected(self):
        with mock.patch.object(self.b, "ps", lambda *a: ""): r, out = quiet(self.b.check_win)
        self.assertNotIn("nothing backs", out); self.assertEqual(r, 3)


class Phone(Base):
    def setUp(self):
        super().setUp(); self.m = load("phonebackups.py", self.stick); self.out = self.p("out")
        m = mock.patch.object(self.m, "home_dirs", lambda: []); m.start(); self.addCleanup(m.stop)

    def phone(self, udid, photos, name="iPhone"):
        d = self.p("roots", udid); os.makedirs(d)
        with open(os.path.join(d, "Info.plist"), "wb") as f: plistlib.dump({"Device Name": name}, f)
        with open(os.path.join(d, "Manifest.plist"), "wb") as f: plistlib.dump({"IsEncrypted": False}, f)
        c = sqlite3.connect(os.path.join(d, "Manifest.db")); c.execute("CREATE TABLE Files(fileID,domain,relativePath,flags,file)")
        for i, (n, data) in enumerate(photos.items()):
            c.execute("INSERT INTO Files VALUES(?,?,?,1,NULL)", ("%040x" % i, "CameraRollDomain", "Media/DCIM/100APPLE/" + n)); self.write("roots/%s/00/%040x" % (udid, i), data)
        c.commit(); c.close()

    def go(self):
        with mock.patch.object(sys, "argv", ["x", "--root", self.p("roots"), "--out", self.out]): return quiet(self.m.main)

    def files(self): return {os.path.join(r, n): self.read(os.path.join(r, n)) for r, _, fs in os.walk(self.out) for n in fs}

    def test_two_phones_with_one_name_and_a_half_copied_photo(self):
        self.phone("a", {"IMG_1.JPG": "first phone"}); self.phone("b", {"IMG_1.JPG": "second phone"})
        r, out = self.go(); self.assertEqual(sorted(self.files().values()), ["first phone", "second phone"], out)
        self.go(); self.assertEqual(len(self.files()), 2)
        f = [f for f, t in self.files().items() if t == "first phone"][0]
        with open(f, "w") as h: h.write("fir")                      # an older Unbrick was stopped half-way through
        self.go(); self.assertIn("first phone", self.files().values())

    def test_undo_takes_only_what_was_copied(self):
        self.phone("a", {"IMG_1.JPG": "1", "IMG_2.JPG": "2"}); self.go()
        folder = os.path.dirname(next(iter(self.files())))
        with open(os.path.join(folder, "my own.jpg"), "w") as f: f.write("mine")
        with open(os.path.join(folder, "IMG_2.JPG"), "w") as f: f.write("edited")
        out = quiet(self.m.undo)[1]
        self.assertEqual(sorted(self.files().values()), ["edited", "mine"], out); self.assertIn("Nothing to undo", quiet(self.m.undo)[1])

    def test_failed_copies_and_hidden_folders_are_reported(self):
        self.phone("a", {"IMG_1.JPG": "1", "IMG_2.JPG": "2"}); real = shutil.copyfile
        def flaky(a, b, **k):
            if "IMG_2" in b: raise OSError(errno.EIO, "bad")
            return real(a, b, **k)
        with mock.patch.object(self.m.shutil, "copyfile", flaky): r, out = self.go()
        self.assertEqual(r, 1); self.assertIn("1 photos/videos", out.split("WARNING", 1)[1])
        def denied(p): raise PermissionError(errno.EPERM, "no")
        with mock.patch.object(self.m.os, "listdir", denied): self.assertEqual(self.m.find_ios([self.p("roots")]), [])
        self.assertTrue(self.m.NOLOOK)

    def test_never_fills_the_disk(self):
        self.phone("a", {"IMG_1.JPG": "1"})
        with mock.patch.object(self.m.shutil, "disk_usage", lambda p: mock.Mock(free=1000)): r, out = self.go()
        self.assertEqual((r, self.files()), (1, {}), out)


class Migrate(Base):
    def setUp(self):
        super().setUp(); self.m = load("migrate.py", self.stick); self.to = self.p("to"); os.makedirs(self.to)

    def go(self, src="pc/home/anna"):
        with mock.patch.object(sys, "argv", ["x", "--from", self.p(src), "--to", self.to]): return quiet(self.m.main)

    def copied(self): return {os.path.relpath(os.path.join(r, n), self.to): os.path.join(r, n) for r, _, fs in os.walk(self.to) for n in fs}

    def test_round_trip_and_skipped_things_are_named(self):
        self.write("pc/home/anna/Documents/a é.txt", "1", mtime=1e9); r, out = self.go(); self.assertEqual(r, 0, out); self.assertIn("Done", out)
        self.assertEqual(os.path.getmtime(self.copied()["anna/Files/Documents/a é.txt"]), 1e9)
        os.symlink("/elsewhere", self.p("pc/home/anna/Documents/link")); os.mkfifo(self.p("pc/home/anna/Documents/pipe")); self.write("pc/home/anna/Projects/x")
        self.write("pc/home/anna/Documents/.big.pdf.icloud"); r, out = self.go()
        self.assertEqual(r, 1); self.assertIn("NOT EVERYTHING", out); self.assertIn("Projects", out); self.assertIn("1 shortcuts", out)

    def test_write_failure_is_not_success(self):
        self.write("pc/home/anna/Documents/a", "1"); real = os.replace
        def full(a, b):
            if "Files" in b: raise OSError(errno.ENOSPC, "No space left")
            return real(a, b)
        with mock.patch.object(self.m.os, "replace", full): r, out = self.go()
        self.assertEqual(r, 1, out); self.assertIn("0 files", out); self.assertNotIn("\nDone.", out)

    def test_second_computer_with_the_same_user_name(self):
        for pc in ("pc", "pc2"): self.write(pc + "/home/anna/Documents/cv.txt", pc)
        self.go(); self.go("pc2/home/anna"); self.go()
        self.assertEqual(sorted(self.read(p) for n, p in self.copied().items() if n.endswith("cv.txt")), ["pc", "pc2"])

    def test_two_mail_files_with_one_name_and_a_changed_one(self):
        self.write("pc/home/anna/Documents/Outlook Files/a.pst", "one"); f = self.write("pc/home/anna/AppData/Local/Microsoft/Outlook/a.pst", "two")
        mail = lambda: sorted(self.read(p) for n, p in self.copied().items() if n.startswith("anna/Email"))
        self.go(); self.assertEqual(mail(), ["one", "two"])
        self.write(os.path.relpath(f, self.d), "TWO", mtime=time.time() + 50); self.go(); self.assertEqual(mail(), ["TWO", "one"])

    def test_carrying_on_needs_only_the_missing_room(self):
        self.write("pc/home/anna/Documents/big", "x" * 5000); self.go(); self.write("pc/home/anna/Documents/small", "y")
        with mock.patch.object(self.m.shutil, "disk_usage", lambda p: mock.Mock(free=1000)): r, out = self.go()
        self.assertEqual(r, 0, out)

    def test_folders_in_another_language(self):
        self.write("pc/home/anna/Dokumente/a", "1"); self.write("pc/home/anna/.config/user-dirs.dirs", 'XDG_DOCUMENTS_DIR="$HOME/Dokumente"\n')
        with mock.patch.object(self.m, "find_homes", lambda s: [self.p("pc/home/anna")]): r, out = self.go()
        self.assertIn("anna/Files/Dokumente/a", self.copied(), out)


class Other(Base):
    def test_whatbroke_undo_with_a_damaged_search_record(self):
        w = load("whatbroke.py", self.stick); f = [self.write("dev/f%d.ini" % i, str(i), 0o600, 1e9 + i) for i in range(4)]
        go = lambda *a: quiet(w.main, list(a) + ["--stick", self.stick, "--days", "20000"])
        go("bisect", self.p("dev"), "start"); self.assertFalse(all(os.path.exists(x) for x in f))
        for r, _, fs in os.walk(self.stick):
            if "bisect.json" in fs: self.write(os.path.relpath(os.path.join(r, "bisect.json"), self.d), "{half")
        r, out = go("undo", self.p("dev"))
        for i, x in enumerate(f): self.assertEqual((self.read(x), stat.S_IMODE(os.stat(x).st_mode), os.path.getmtime(x)), (str(i), 0o600, 1e9 + i), out)

    def test_safe_move_across_drives(self):
        s = load("safety.py", self.stick); self.write("r/dir/f", "abcd"); os.makedirs(self.p("r2")); real = shutil.copytree
        def bad(a, b, **k):
            real(a, b, **k)
            with open(os.path.join(b, "f"), "w") as f: f.write("abXd")          # same size, wrong contents
        def exdev(a, b): raise OSError(errno.EXDEV, "other drive")
        with mock.patch.object(s.os, "rename", exdev):
            with mock.patch.object(s.shutil, "copytree", bad), self.assertRaises(s.SafetyError): s.safe_move(self.p("r/dir"), self.p("r2/dir"), self.p("r"), self.p("r2"))
            self.assertEqual(self.read("r/dir/f"), "abcd"); self.assertFalse(os.path.exists(self.p("r2/dir")))
            s.safe_move(self.p("r/dir"), self.p("r2/dir"), self.p("r"), self.p("r2"))
        self.assertEqual(self.read("r2/dir/f"), "abcd"); self.assertFalse(os.path.exists(self.p("r/dir")))

    def test_undo_point_full_stick_and_round_trip(self):
        s = load("safety.py", self.stick); self.write("etc/a", "1" * 5000, 0o640); self.write("etc/b", "2"); no = lambda *a, **k: (1, "", "")
        r = s.linux_undo(self.stick, self.p("etc"), no); self.assertTrue(r.ok); self.assertNotIn("package list", r.message)
        with tarfile.open(os.path.join(r.path, "etc.tar.gz")) as t: self.assertEqual((t.extractfile("etc/a").read(), t.getmember("etc/a").mode), (b"1" * 5000, 0o640))
        def full(self_, *a, **k): raise OSError(errno.ENOSPC, "full")
        with mock.patch.object(s.tarfile.TarFile, "addfile", full): self.assertFalse(s.linux_undo(self.stick, self.p("etc"), no).ok)


if __name__ == "__main__":
    unittest.main()
