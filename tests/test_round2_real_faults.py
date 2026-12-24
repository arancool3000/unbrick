#!/usr/bin/env python3
"""Faults only the real computers showed: opened-up secret folders, endless Windows folders.  python3 tests/test_round2_real_faults.py"""
import os, stat, sys, tempfile, shutil, time, unittest
from pathlib import Path
from unittest import mock
SF = Path(__file__).resolve().parent.parent / "ScanAndFix"
sys.path[:0] = [str(SF), str(SF / "fixers/brokenfiles")]
import checkfiles, fixfile

class Permissions(unittest.TestCase):
    """find_problems() with a pretend dpkg: {path: (mode now, mode in the package)}; the files are real, in a temp folder."""
    def look(self, files):
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True); real = {}
        for p, (now, _, isdir) in files.items():
            f = os.path.join(d, p.strip("/").replace("/", "_")); os.mkdir(f) if isdir else open(f, "w").close(); os.chmod(f, now); real[p] = f
        lstat = os.lstat
        class St:
            def __init__(s, r): s.st_mode, s.st_dev, s.st_ino, s.st_uid, s.st_gid = r.st_mode, r.st_dev, r.st_ino, 0, 0
        ref = {p: (m, "root", "root", isdir) for p, (_, m, isdir) in files.items()}
        with mock.patch.object(checkfiles, "owners", lambda: {p: "pkg" for p in files}), mock.patch.object(checkfiles, "statoverrides", dict), mock.patch.object(checkfiles, "TABLE", {}), \
             mock.patch.object(checkfiles.os, "lstat", lambda p: St(lstat(real[p]))), mock.patch.object(checkfiles.Debs, "modes", lambda s, pkg: ref):
            return {f["path"]: f for f in checkfiles.find_problems(None, False)}
    def test_a_folder_of_secrets_is_never_opened_up(self):
        self.assertEqual(self.look({"/etc/credstore": (0o700, 0o755, True), "/etc/credstore.encrypted": (0o700, 0o755, True), "/var/lib/private": (0o700, 0o755, True)}), {})
    def test_broken_program_folders_still_get_fixed(self):
        f = self.look({"/usr/lib/thing": (0o700, 0o755, True), "/etc/open": (0o777, 0o755, True), "/etc/shut": (0o000, 0o755, True)})
        self.assertEqual((f["/usr/lib/thing"]["want"], f["/etc/open"]["want"], f["/etc/shut"]["want"]), (0o755, 0o755, 0o755)); self.assertTrue(all(x["sure"] for x in f.values()))
    def test_admin_bits_a_set_up_script_gave_are_kept(self):
        f = self.look({"/usr/bin/fusermount3": (0o4755, 0o755, False), "/usr/bin/houseprogram": (0o4755, 0o755, False), "/usr/bin/find": (0o4755, 0o755, False)})
        self.assertNotIn("/usr/bin/fusermount3", f); self.assertFalse(f["/usr/bin/houseprogram"]["sure"]); self.assertEqual((f["/usr/bin/find"]["want"], f["/usr/bin/find"]["sure"]), (0o755, True))

class Windows(unittest.TestCase):
    def test_folders_that_only_point_elsewhere_are_skipped(self):
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)
        for n in ("Pictures", "Application Data"): os.mkdir(os.path.join(d, n)); open(os.path.join(d, n, "a.jpg"), "w").close()
        open(os.path.join(d, "NTUSER.DAT"), "w").close()
        with mock.patch.object(fixfile, "_signpost", lambda p: p.endswith("Application Data")): got = [os.path.relpath(p, d) for p in fixfile.walk(d)]
        self.assertEqual(got, [os.path.join("Pictures", "a.jpg")])
    def test_the_time_limit_works_without_an_alarm(self):
        import signal
        with mock.patch.object(signal, "signal", side_effect=ValueError):
            t = time.time()
            def endless():       # a repair that never ends; in its own function, as every real one is
                while time.time() - t < 5: sum(range(50))
            with self.assertRaises(fixfile._TimeUp) as e:
                with fixfile._Limit(0.1): endless()
            self.assertLess(time.time() - t, 2); self.assertIn("too long", str(e.exception))
            with fixfile._Limit(0.05): pass
            time.sleep(0.15); sum(range(1000))       # nothing left behind to go off later

if __name__ == "__main__": unittest.main()
