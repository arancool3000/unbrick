#!/usr/bin/env python3
"""Backups, moving to a new computer and phone backups: honest verdicts, whose files are whose, and undo.
Temporary folders and stand-in commands only.   python3 -m unittest tests.test_round2_backups"""
import errno, importlib.util, io, json, os, plistlib, shutil, signal, sqlite3, subprocess, sys, tempfile, time, unittest
from contextlib import redirect_stdout
from unittest import mock

sys.dont_write_bytecode = True
SRC = os.environ.get("AUDIT_SRC") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ScanAndFix")
ROOT = hasattr(os, "geteuid") and os.geteuid() == 0
DAY = 86400
iso = lambda days: time.strftime("%Y-%m-%dT%H:%M:%S.1234567+00:00", time.gmtime(time.time() - days * DAY))
last = lambda out: out.strip().splitlines()[-1]


def load(name, stick, mode="auto"):
    with mock.patch.dict(os.environ, {"UNBRICK_STICK": stick, "MODE": mode}):
        spec = importlib.util.spec_from_file_location("round2_" + name, os.path.join(SRC, name + ".py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def quiet(f, *a):
    out = io.StringIO()
    with redirect_stdout(out): r = f(*a)
    return r, out.getvalue()


class Base(unittest.TestCase):
    def p(self, *a): return os.path.join(self.d, *a)
    def write(self, rel, data="x"):
        p = self.p(rel); os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f: f.write(data.encode() if isinstance(data, str) else data)
        return p
    def read(self, p):
        with open(self.p(p), "rb") as f: return f.read().decode()

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="round2-backups-"); self.addCleanup(shutil.rmtree, self.d, True); self.stick = self.p("stick"); os.makedirs(self.stick)
        self.home = self.p("home", "anna"); os.makedirs(self.home)
        e = mock.patch.dict(os.environ, {"UNBRICK_HOME": self.home, "HOME": self.p("wrong")}); e.start(); self.addCleanup(e.stop)

    def files(self, top): return sorted(os.path.relpath(os.path.join(r, n), top) for r, _, fs in os.walk(top) for n in fs)


class Check(Base):
    """What the check says about each kind of backup, from the first line to the last."""
    def setUp(self):
        super().setUp(); self.b = load("backups", self.stick, "scan")
        m = mock.patch.object(self.b, "_mounts", lambda: []); m.start(); self.addCleanup(m.stop)

    def win(self, **o):
        self.b.NEXT.clear()
        with mock.patch.object(self.b, "ps", lambda *a: json.dumps(o)), mock.patch.object(self.b, "OS", "Windows"): return quiet(self.b.main, [])

    def test_windows_failed_attempts_are_not_backups(self):
        r, out = self.win(fh_on="Enabled", fh_svc="Running", fh_target="Z:\\", fh_last=iso(60.1), fh_fail=iso(0.1))
        self.assertEqual(r, 2, out); self.assertIn("60 days ago", out); self.assertIn("could not save some files", out)
        r, out = self.win(fh_on="Enabled", fh_svc="Running", fh_fail=iso(0.1)); self.assertEqual(r, 2, out); self.assertIn("no finished File History backup", out)
        r, out = self.win(fh_on="Enabled", fh_svc="Stopped", fh_last=iso(0.1)); self.assertEqual(r, 0, out)

    def test_windows_old_image_or_half_covered_onedrive_is_not_healthy(self):
        r, out = self.win(images=["D:\\WindowsImageBackup|" + iso(900.1)]); self.assertEqual(r, 2, out); self.assertIn("900 days", out)
        r, out = self.win(images=["D:\\WindowsImageBackup|"]); self.assertNotIn("never", out)
        r, out = self.win(desk="C:\\Users\\a\\OneDrive\\Desktop", docs="C:\\Users\\a\\Documents"); self.assertEqual(r, 1, out)
        r, out = self.win(**{k: "C:\\Users\\a\\OneDrive\\x" for k in ("desk", "docs", "pics")}); self.assertEqual(r, 0, out); self.assertIn("healthy", last(out))
        r, out = self.win(); self.assertEqual(r, 2); self.assertIn("Next step: open Settings", last(out))

    @unittest.skipUnless(os.environ.get("PWSH") or shutil.which("pwsh"), "no PowerShell here")
    def test_windows_script_reads_the_right_things(self):
        self.write("la/Microsoft/Windows/FileHistory/Configuration/Config1.xml", "<DataProtectionUserConfig><DPStatus>Enabled</DPStatus><Target><TargetName>Büro</TargetName><TargetUrl>E:\\</TargetUrl></Target></DataProtectionUserConfig>")
        os.makedirs(self.p("img/WindowsImageBackup/PC/Backup 2026-01-02 030405"))
        fake = """$env:LOCALAPPDATA='%s'
function Get-Service($n){[pscustomobject]@{Status='Running'}}
function Get-WinEvent{[CmdletBinding()]param($LogName,$MaxEvents) [pscustomobject]@{Id=100;TimeCreated=[DateTime]'2026-03-03'}; [pscustomobject]@{Id=201;TimeCreated=[DateTime]'2026-02-02'}}
function Get-ItemProperty{[CmdletBinding()]param([Parameter(Position=0)]$p) if("$p" -like '*CurrentVersion\\FileHistory'){[pscustomobject]@{ProtectedUpToTime=([DateTime]'2026-01-01').ToFileTime()}}}
function Get-ComputerRestorePoint{[CmdletBinding()]param()}
function Get-PSDrive{[CmdletBinding()]param($PSProvider) [pscustomobject]@{Root='%s'}}
""" % (self.p("la"), self.p("img"))
        src = (fake + self.b.WIN).replace("\\Microsoft\\Windows\\FileHistory\\Configuration\\", "/Microsoft/Windows/FileHistory/Configuration/").replace("'*\\Backup *'", "'*/Backup *'")
        p = subprocess.run([os.environ.get("PWSH") or "pwsh", "-NoProfile", "-Command", src], capture_output=True, text=True, timeout=60)
        o = json.loads(p.stdout.strip().splitlines()[-1]); self.assertEqual((o["fh_on"], o["fh_name"], o["fh_target"]), ("Enabled", "Büro", "E:\\"), p.stderr)
        self.assertIn("2026-01-01", o["fh_last"]); self.assertIn("2026-02-02", o["fh_fail"]); self.assertEqual(len(o["images"]), 1); self.assertNotEqual(o["images"][0][-1], "|")

    def mac(self, **k):
        self.b.NEXT.clear(); a = dict(info="Name : Disk\nMount Point : %s\n" % self.p("tm"), auto="1", latest="", plist="Destinations = (", mounted=""); a.update(k)
        def run(cmd, t=30, enc=None):
            j = " ".join(cmd)
            return a["info"] if "destinationinfo" in j else a["auto"] if "AutoBackup" in j else a["mounted"] if j.endswith("-m") else a["latest"] if "latestbackup" in j else a["plist"] if cmd[0] == "defaults" else ""
        with mock.patch.object(self.b, "run", run), mock.patch.object(self.b, "OS", "Darwin"): return quiet(self.b.main, [])

    def test_mac(self):
        n = time.strftime("%Y-%m-%d-%H%M%S.backup"); self.write("tm/hidden/%s/Data/Users/anna/a.txt" % n); os.makedirs(self.p("tm"), exist_ok=True)
        r, out = self.mac(latest=n, mounted=self.p("tm/hidden", n)); self.assertEqual(r, 0, out); self.assertIn("OK: the newest backup opens", out)
        r, out = self.mac(latest=n); self.assertNotIn("drive is not connected", out)
        r, out = self.mac(info="tmutil: No destinations configured.", auto="0"); self.assertEqual(r, 2); self.assertIn("Next step: plug in an empty drive", last(out)); self.assertNotIn("no finished", out)
        r, out = self.mac(latest=n, auto="0"); self.assertEqual(r, 1); self.assertNotIn("Fix turns", out); self.assertIn("System Settings", last(out))
        r, out = self.mac(plist='"SnapshotDates" = (\n"2020-01-01 10:00:00 +0000"\n)'); self.assertEqual(r, 2); self.assertIn("Next step: plug in the backup drive", last(out))

    def linux(self, files, cmds=None):
        self.b.NEXT.clear(); real = os.path.exists; ropen = open
        def run(cmd, t=30, enc=None): return next((v for k, v in (cmds or {}).items() if k in " ".join(cmd)), "")
        def opn(p, *a, **k): return ropen(files[p] if p in files else p, *a, **k)
        with mock.patch.object(self.b, "run", run), mock.patch.object(self.b.os.path, "exists", lambda p: p in files or (not str(p).startswith("/etc/") and real(p))), \
             mock.patch.object(self.b, "open", opn, create=True), mock.patch.object(self.b, "OS", "Linux"): return quiet(self.b.main, [])

    def test_linux_system_snapshots_do_not_protect_your_files(self):
        now = time.strftime("%Y-%m-%d_%H-%M-%S"); only = self.write("ts.json", json.dumps({"exclude": ["/root/**", "+ /home/anna/.**"]})); cfg = "/etc/timeshift/timeshift.json"
        r, out = self.linux({cfg: only}, {"timeshift --list": now}); self.assertEqual(r, 2, out); self.assertIn("your own files", out)
        full = self.write("ts2.json", json.dumps({"exclude": ["+ /home/anna/**"]}))
        r, out = self.linux({cfg: full}, {"timeshift --list": now}); self.assertEqual(r, 0, out)
        old = {"timeshift --list": now, "last-backup": "'2024-01-01T10:00:00Z'", "periodic": "true"}      # a fresh system snapshot must not hide it
        r, out = self.linux({cfg: only}, old); self.assertEqual(r, 2, out); self.assertIn("that is old", out)

    @unittest.skipUnless(ROOT, "needs an administrator")
    def test_linux_settings_are_asked_for_as_the_person(self):
        os.chown(self.home, 1000, 1000); cmd = self.b._person(["gsettings", "get"])
        self.assertEqual(cmd[:2], ["runuser", "-u"]); self.assertIn("HOME=" + self.home, cmd); self.assertEqual(cmd[-2:], ["gsettings", "get"])


class Restore(Base):
    def setUp(self):
        super().setUp(); self.b = load("backups", self.stick); self.root = "ts/timeshift/snapshots/2026-06-01_10-00-00/localhost/"
        m = mock.patch.object(self.b, "_mounts", lambda: [self.p("ts")]); m.start(); self.addCleanup(m.stop)

    def test_your_files_first_and_system_files_never_go_back_into_the_system(self):
        self.write(self.root + "home/anna/Documents/Wedding_Speech.txt", "mine"); self.write(self.root + "usr/share/wedding speech.txt", "sys"); self.write(self.root + "home/anna/.cache/wedding speech", "junk")
        r, out = quiet(self.b.restore, "wedding speech", None, None); got = self.files(self.home)
        self.assertEqual(r, 0, out); self.assertEqual(len(got), 1, got); self.assertTrue(got[0].startswith("Restored from backup/home/anna/Documents/Wedding_Speech (restored"), got)
        self.write(self.root + "etc/cron.d/only-here", "x"); r, out = quiet(self.b.restore, "only-here", None, None)
        self.assertIn("separate folder", out); self.assertEqual(len([f for f in self.files(self.home) if f.startswith("Restored from backup/etc/cron.d/only-here (restored")]), 1)

    def test_accents_typed_on_a_keyboard_match_names_from_a_mac(self):
        self.write(self.root + "home/anna/Cafe\u0301 menu.txt"); self.assertEqual(quiet(self.b.restore, "caf\u00e9", None, None)[0], 0)

    def test_a_backup_that_will_not_open_is_not_called_empty(self):
        self.write(self.root + "home/anna/Documents/a"); real = os.scandir
        def shut(p):
            if str(p).endswith("Documents"): raise PermissionError(errno.EPERM, "no", str(p))
            return real(p)
        with mock.patch.object(self.b.os, "scandir", shut): r, out = quiet(self.b.restore, "speech", None, None)
        self.assertEqual(r, 1); self.assertIn("may still be there", last(out)); self.assertIn("No file with", last(quiet(self.b.restore, "speech", None, None)[1]))

    def test_two_restores_are_undone_one_at_a_time(self):
        for n in ("one", "two"): self.write(self.root + "home/anna/%s.txt" % n); quiet(self.b.restore, n, None, None)
        out = quiet(self.b.undo)[1]; self.assertIn("earlier restore", out); left = self.files(self.home); self.assertEqual(len(left), 1); self.assertIn("one", left[0])
        out = quiet(self.b.undo)[1]; self.assertEqual(self.files(self.home), []); self.assertNotIn("earlier", out); self.assertIn("Nothing to undo", quiet(self.b.undo)[1])

    def test_never_fills_the_disk(self):
        self.write(self.root + "home/anna/big.txt")
        with mock.patch.object(self.b.shutil, "disk_usage", lambda p: mock.Mock(free=1000)): r, out = quiet(self.b.restore, "big", None, None)
        self.assertEqual((r, self.files(self.home)), (1, []), out)

    @unittest.skipUnless(ROOT, "needs an administrator")
    def test_restored_files_belong_to_the_person(self):
        os.chown(self.home, 1000, 1000); self.write(self.root + "home/anna/a/one.txt"); quiet(self.b.restore, "one", None, None)
        for r, ds, fs in os.walk(self.home):
            for n in ds + fs: self.assertEqual(os.lstat(os.path.join(r, n)).st_uid, 1000, n)


class Migrate(Base):
    def setUp(self):
        super().setUp(); self.m = load("migrate", self.stick); self.addCleanup(lambda: self.m.LOG and self.m.LOG.close())

    def go(self, *a, mode="auto"):
        self.m.RUN = {"when": time.time() + len(getattr(self, "n", [])), "dests": []}; self.n = getattr(self, "n", []) + [1]
        with mock.patch.object(sys, "argv", ["x", *a]), mock.patch.object(self.m, "MODE", mode): return quiet(self.m.main)

    def test_uses_the_person_s_home_and_undoes_a_copy_made_elsewhere(self):
        self.write("home/anna/Documents/cv.txt", "cv"); self.write("usb/anna/their own.txt", "keep")
        r, out = self.go("--to", self.p("usb")); self.assertEqual(r, 0, out); self.assertIn("anna (2)/Files/Documents/cv.txt", self.files(self.p("usb")))
        r, out = quiet(self.m.undo); self.assertEqual(r, 0, out); left = self.files(self.p("usb"))
        self.assertIn("anna/their own.txt", left); self.assertTrue(any(f.startswith("Unbrick undone copy") and f.endswith("cv.txt") for f in left), left); self.assertFalse(os.path.exists(self.p("usb/anna (2)")))
        self.assertIn("no copy to undo", quiet(self.m.undo)[1])

    def test_undo_takes_only_the_last_copy_and_the_stick_may_move(self):
        self.write("home/anna/Documents/a", "1"); self.write("pc/home/bob/Documents/b", "2"); self.go(); self.go("--from", self.p("pc/home/bob"))
        os.rename(self.stick, self.p("stick2"))
        for k, v in (("STICK", self.p("stick2")), ("REPORTS", self.p("stick2/Reports")), ("LAST", self.p("stick2/Reports/migrate-last.json"))): setattr(self.m, k, v)
        out = quiet(self.m.undo)[1]; self.assertEqual([x for x in os.listdir(self.p("stick2/Migrate")) if not x.startswith(".")], ["anna"], out); self.assertIn("earlier copy", out)

    def test_undo_when_the_drive_is_away_or_the_list_is_damaged(self):
        self.write("home/anna/Documents/a", "1"); os.makedirs(self.p("usb")); self.go("--to", self.p("usb")); os.rename(self.p("usb"), self.p("away"))
        r, out = quiet(self.m.undo); self.assertEqual(r, 1); self.assertIn("isn't plugged in", out)
        os.rename(self.p("away"), self.p("usb")); self.assertEqual(quiet(self.m.undo)[0], 0)
        self.write("stick/Migrate/old/x"); self.write("stick/Reports/migrate-last.json", "{"); self.assertEqual(quiet(self.m.undo)[0], 1); self.assertTrue(os.path.exists(self.p("stick/Migrate/old/x")))
        os.remove(self.p("stick/Reports/migrate-last.json")); self.assertEqual(quiet(self.m.undo)[0], 0); self.assertFalse(os.path.exists(self.p("stick/Migrate/old")))

    def test_an_unplugged_stick_stops_the_copy(self):
        for i in range(3): self.write("home/anna/Documents/%d" % i, "x")
        real, n = self.m._copy, []
        def pull(*a):
            n.append(1)
            if len(n) == 2: os.rename(self.stick, self.p("gone"))
            return real(*a)
        with mock.patch.object(self.m, "_copy", pull): r, out = self.go()
        self.assertEqual(r, 1); self.assertIn("unplugged", last(out)); self.assertFalse(os.path.exists(self.p("stick/Migrate")))

    def test_names_a_stick_cannot_store(self):
        for n in ("Who?/a.txt", "Who*/a.txt", "why?.txt", "why*.txt"): self.write("home/anna/Documents/" + n, n)
        import builtins; ropen = builtins.open
        def fat(p, mode="r", *a, **k):
            if "w" in mode and self.stick in str(p) and any(c in str(p) for c in "?*"): raise OSError(errno.EINVAL, "Invalid argument")
            return ropen(p, mode, *a, **k)
        for _ in (1, 2):
            with mock.patch.object(self.m, "open", fat, create=True): r, out = self.go()
            self.assertEqual(r, 0, out); top = self.p("stick/Migrate/anna/Files/Documents")
            self.assertEqual(sorted(self.read(os.path.join(top, f)) for f in self.files(top)), ["Who*/a.txt", "Who?/a.txt", "why*.txt", "why?.txt"])
        self.assertEqual(self.m.lp("C:\\x"), "C:\\x")
        with mock.patch.object(self.m, "OS", "Windows"): self.assertEqual([self.m.lp(p + "a" * 250)[:9] for p in ("C:\\", "\\\\nas\\s\\")], ["\\\\?\\C:\\aa", "\\\\?\\UNC\\n"])

    def test_folders_in_another_language_are_found(self):
        self.write("home/anna/Dokumente/a"); self.write("home/anna/.config/user-dirs.dirs", 'XDG_DOCUMENTS_DIR="$HOME/Dokumente"\n')
        r, out = self.go(mode="scan"); self.assertEqual(r, 0, out); self.assertIn("1 files", last(out)); self.assertIn("Press Fix", last(out)); self.assertFalse(os.path.exists(self.p("stick/Migrate")))

    def test_check_says_when_there_is_no_room_or_something_is_hidden(self):
        self.write("home/anna/Documents/a", "x" * 5000); os.makedirs(self.p("home/anna/Library/Mail"))
        with mock.patch.object(self.m.shutil, "disk_usage", lambda p: mock.Mock(free=1000)): r, out = self.go(mode="scan")
        self.assertIn("would not fit", last(out)); real = os.listdir
        def hidden(p="."):
            if str(p).endswith("Mail"): raise PermissionError(errno.EPERM, "no")
            return real(p)
        with mock.patch.object(self.m.os, "listdir", hidden), mock.patch.object(self.m, "OS", "Darwin"): r, out = self.go(mode="scan")
        self.assertIn("Full Disk Access", out); self.assertIn("can't be read", last(out))

    def test_a_long_copy_is_not_silent(self):
        m = self.m.Meter("copied", 10 ** 9); m.t0 -= 600; m.next = 0
        with redirect_stdout(io.StringIO()) as o: m.add(10 ** 8); m.add(10 ** 8)
        self.assertEqual(o.getvalue().count("\n"), 1); self.assertIn("about 90 minutes left", o.getvalue())

    def test_stop_leaves_no_half_file_and_can_be_undone(self):
        for i in range(200): self.write("home/anna/Documents/%03d" % i, b"x" * 200000)
        slow = self.p("slow.py")
        with open(slow, "w") as f: f.write("import sys, time, runpy, shutil\nimport hashlib\nr = hashlib.sha256\ndef s(*a):\n    time.sleep(.02); return r(*a)\nhashlib.sha256 = s\nsys.argv = [%r]\nrunpy.run_path(sys.argv[0], run_name='__main__')\n" % os.path.join(SRC, "migrate.py"))
        env = dict(os.environ, UNBRICK_STICK=self.stick, MODE="auto", PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1")
        p = subprocess.Popen([sys.executable, slow], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True); docs = self.p("stick/Migrate/anna/Files/Documents")
        for _ in range(300):
            if os.path.isdir(docs) and len(os.listdir(docs)) > 5: break
            time.sleep(.02)
        p.send_signal(signal.SIGTERM); out = p.communicate(timeout=20)[0]; self.assertEqual(p.returncode, 1, out); self.assertIn("carries on", last(out))
        got = os.listdir(docs); self.assertLess(len(got), 200); self.assertFalse([x for x in got if "part" in x]); self.assertGreater(len(json.loads(self.read("stick/Migrate/anna/.unbrick-manifest.json"))), 4)
        self.assertEqual(quiet(self.m.undo)[0], 0); self.assertFalse(os.path.exists(docs))


class Phone(Base):
    def setUp(self):
        super().setUp(); self.m = load("phonebackups", self.stick); self.out = self.p("out"); self.desk = os.path.join(self.home, "Desktop"); os.makedirs(self.desk)
        m = mock.patch.object(self.m, "home_dirs", lambda: []); m.start(); self.addCleanup(m.stop)

    def phone(self, udid, photos, name="iPhone"):
        d = self.p("roots", udid); os.makedirs(d)
        for f, v in (("Info", {"Device Name": name}), ("Manifest", {"IsEncrypted": False})):
            with open(os.path.join(d, f + ".plist"), "wb") as h: plistlib.dump(v, h)
        c = sqlite3.connect(os.path.join(d, "Manifest.db")); c.execute("CREATE TABLE Files(fileID,domain,relativePath,flags,file)")
        for i, (n, data) in enumerate(photos.items()):
            c.execute("INSERT INTO Files VALUES(?,?,?,1,NULL)", ("%040x" % i, "CameraRollDomain", "Media/DCIM/100APPLE/" + n)); self.write("roots/%s/00/%040x" % (udid, i), data)
        c.commit(); c.close()

    def go(self):
        with mock.patch.object(sys, "argv", ["x", "--root", self.p("roots"), "--out", self.out]): return quiet(self.m.main)
    def copied(self): return [os.path.join(r, n) for r, _, fs in os.walk(self.out) for n in fs]

    def test_goes_to_the_person_s_desktop_and_belongs_to_them(self):
        self.assertEqual(self.m.default_out(), os.path.join(self.desk, "Photos from phone backups"))
        if ROOT:
            os.chown(self.desk, 1000, 1000); self.out = self.m.default_out(); self.phone("a", {"IMG_1.JPG": "1"}); self.go()
            self.assertTrue(self.copied())
            for f in self.copied():
                while f != self.desk: self.assertEqual(os.stat(f).st_uid, 1000, f); f = os.path.dirname(f)

    def test_undo_covers_photos_from_both_times(self):
        self.phone("a", {"IMG_1.JPG": "1"}); self.go(); self.phone("b", {"IMG_2.JPG": "2"}, "iPad"); self.go(); self.assertEqual(len(self.copied()), 2)
        quiet(self.m.undo); self.assertEqual(self.copied(), [])

    def test_undo_without_room_on_the_stick_moves_nothing(self):
        self.phone("a", {"IMG_1.JPG": "1"}); self.go(); real = os.stat
        def other(p, *a, **k): return mock.Mock(st_dev=-1, st_mode=0o40755) if str(p) == self.m.REPORTS else real(p, *a, **k)
        with mock.patch.object(self.m.os, "stat", other), mock.patch.object(self.m.shutil, "disk_usage", lambda p: mock.Mock(free=0)): r, out = quiet(self.m.undo)
        self.assertEqual((r, len(self.copied())), (1, 1), out); self.assertIn("no room", out); self.assertEqual(quiet(self.m.undo)[0], 0); self.assertEqual(self.copied(), [])

    def test_backup_is_not_touched_and_no_photos_is_explained(self):
        self.phone("a", {"notes.txt": "1"}); c = sqlite3.connect(self.p("roots/a/Manifest.db")); c.execute("PRAGMA journal_mode=WAL"); c.close()
        before = sorted(os.listdir(self.p("roots/a"))); r, out = self.go(); self.assertIn("iCloud Photos", out); self.assertEqual(sorted(os.listdir(self.p("roots/a"))), before)


if __name__ == "__main__":
    unittest.main()
