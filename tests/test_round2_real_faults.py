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

class Mac(unittest.TestCase):
    def test_the_server_never_looks_a_name_up(self):
        """Python's own server asks the network for its name: a real Mac answered with "Allow Python to find devices on local networks?"."""
        import gui, socket
        with mock.patch.object(socket, "getfqdn", side_effect=AssertionError("looked a name up")), mock.patch.object(socket, "gethostbyaddr", side_effect=AssertionError("looked a name up")):
            s = gui.S(("127.0.0.1", 0), gui.H); self.assertEqual(s.server_name, "127.0.0.1"); s.server_close()
    def test_undoing_a_silent_mac_does_not_leave_it_muted(self):
        """A real Mac mutes itself when the volume is set to zero, so Undo left "muted" on where it had been off."""
        import re, audiodoctor as A
        mac = {"output volume": "50", "output muted": "false"}
        def run(c, *a, **k):
            if c[-1].startswith("set volume"):
                said = dict(re.findall(r"(output volume|output muted) (\w+)", c[-1])); mac.update(said)
                if said.get("output volume") == "0" and "output muted" not in said: mac["output muted"] = "true"
            return ", ".join(f"{k}:{v}" for k, v in mac.items())
        with mock.patch.multiple(A, OS="Darwin", run=run, load_undo=lambda n: {"out": 0}, save_undo=lambda n, x: None, undo_name=lambda: "x"), mock.patch("builtins.print"): A.undo()
        self.assertEqual(mac, {"output volume": "0", "output muted": "false"})
    def test_an_older_shell_can_read_every_script(self):
        """Macs come with bash 3.2, which trips over "case x in a) ;; esac" inside $( ): the bracket must be opened too."""
        import re
        for f in (*SF.rglob("*.sh"), *SF.rglob("*.command")):
            t = f.read_text(encoding="utf-8", errors="replace")
            for m in re.finditer(r"\| *\n? *while read[^\n]*case [^\n]* in ([^\n]*?)esac[^\n]*done[^\n]*\)", t): self.assertTrue(m[1].lstrip().startswith("("), f"{f.name}: {m[0][:120]}")
    def test_the_settings_window_lets_the_mac_choose_its_own_types(self):
        """A real Mac refused the window: "method types do not match the superclass method types"."""
        import settingsguide
        for name in ("acceptsFirstMouse:", "mouseDown:", "mouseDragged:"):
            for l in settingsguide.MAC.splitlines():
                if f"'{name}'" in l: self.assertNotIn("types:", l)
        self.assertIn("const yes = function", settingsguide.MAC)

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
