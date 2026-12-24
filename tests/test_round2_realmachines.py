#!/usr/bin/env python3
"""The program that runs Unbrick on GitHub's real Macs and PCs must itself be right: it has to catch every kind of
failure it promises to catch, and let a good tool pass. Runs on made-up tools in a temporary folder; nothing real is started."""
import contextlib, importlib.util, io, os, re, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); RC = os.path.join(ROOT, ".github", "scripts", "real-check")
sys.dont_write_bytecode = True

@unittest.skipUnless(os.path.isdir(RC), "only in the repository, not on the stick")
@unittest.skipIf(sys.platform == "win32", "the made-up tools are shell scripts")
class RealCheck(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup); self.d = os.path.realpath(d.name)
        self.stick = os.path.join(self.d, "my stick"); self.home = os.path.join(self.d, "home"); os.makedirs(os.path.join(self.stick, "ScanAndFix")); os.makedirs(self.home)
        env = {"REALCHECK_STICK": self.stick, "REALCHECK_OUT": os.path.join(self.d, "out"), "HOME": self.home, "REALCHECK_FAST": "1"}
        p = mock.patch.dict(os.environ, env); p.start(); self.addCleanup(p.stop); os.environ.pop("GITHUB_ACTIONS", None); os.environ.pop("GITHUB_STEP_SUMMARY", None)
        sp = importlib.util.spec_from_file_location("realcheck_under_test", os.path.join(RC, "realcheck.py")); self.rc = importlib.util.module_from_spec(sp); sp.loader.exec_module(self.rc)
        with contextlib.redirect_stdout(io.StringIO()): self.rc.stand_ins()
    def go(self, script, mode="look", limit=20, name="t.sh", person=True):
        f = os.path.join(self.stick, "ScanAndFix", name)
        with open(f, "w") as h: h.write(script)
        r = self.rc.run([sys.executable if name.endswith(".py") else "bash", f], limit=limit, admin=False, person=person); return self.rc.judge(r, mode)
    def bad(self, script, want, **k):
        bad, _ = self.go(script, **k); self.assertTrue(any(re.search(want, b) for b in bad), f"wanted {want!r}, got {bad}")

    def test_a_good_tool_passes(self):
        self.assertEqual(self.go('echo "[1/2] Looking"; echo "  WARNING: enter your password when asked, then press Fix."; echo "Nothing wrong. Next: nothing to do."; exit 1')[0], [])
    def test_script_errors(self):
        self.bad("echo hello; no_such_program_here", "shell script error")
        self.bad('echo hi; [ x -gt 1 ]', "shell script error")
        self.bad("print('hi')\n{}['a']", "traceback", name="t.py")
        self.bad("echo 'At C:\\t.ps1:3 char:5'", "PowerShell")
    def test_covered_up_crash_is_named(self):
        bad, notes = self.go("def f(): return nmae\ntry: f()\nexcept Exception: print('The check hit something unexpected and stopped.')", name="t.py")
        self.assertTrue(any("covered up" in b for b in bad), bad)
        if sys.version_info >= (3, 12): self.assertTrue(any("NameError in t.py line 1" in b for b in bad), (bad, notes))
    def test_error_hidden_in_the_details_file(self):
        self.bad('d="$(dirname "$0")/../Quarantine/me"; mkdir -p "$d"; exec 2>>"$d/details.log"; echo fine; stat_that_is_not_here -f x', "hidden in its details file")
    def test_command_the_computer_does_not_know_is_noted(self):
        _, notes = self.go("import subprocess\nsubprocess.run(['ls', '--no-such-option'], capture_output=True); print('done')", name="t.py")
        self.assertTrue(any("didn't understand" in n for n in notes), notes)
    def test_hang_and_flood_and_silence(self):
        self.bad("echo start; sleep 60 & sleep 60", "didn't finish in 1 sec", limit=1)
        self.assertFalse([c for _, c in self.rc.processes().values() if self.stick in c])          # and it was really ended
        self.bad("for i in $(seq 201); do echo $i; done", "201 lines")
        self.assertEqual(self.go("for i in $(seq 200); do echo $i; done")[0], [])
        self.bad("true", "said nothing")
    def test_passwords(self):
        self.bad("printf 'Password: '", "password"); self.bad("echo '[sudo] password for sam:'", "password")
        self.bad("echo hi; sudo ls /root", "asked for a password: sudo ls /root"); self.bad("echo hi; sudo -v", "asked for a password")
        self.assertEqual(self.go("echo hi; sudo -n true || sudo -nv || sudo -u root -n true || echo 'needs admin rights'")[0], [])
    def test_mac_password_window(self):
        with mock.patch.object(self.rc, "OS", "mac"): self.rc.stand_ins()
        self.bad("""echo hi; osascript -e 'do shell script "id" with administrator privileges'; true""", "asked for a password: osascript")
        self.assertIn('exec /usr/bin/osascript "$@"', self.rc.tools.read(os.path.join(self.d, "out", "standins-person", "osascript")))
    def test_program_left_running(self):
        self.bad('echo hi; (exec -a "$0" sleep 30) >/dev/null 2>&1 &', "left a program running")
    def test_changes_are_seen_and_noise_is_not(self):
        state = {"n": 0, "extra": {}}
        def snap(): state["n"] += 1; return {"setting: clock": str(state["n"]), "setting: proxy": "off\nx", **state["extra"]}
        with mock.patch.object(self.rc, "snapshot", snap), mock.patch.object(self.rc.time, "sleep", lambda s: None), contextlib.redirect_stdout(io.StringIO()):
            a = self.rc.settle(); self.assertEqual(self.rc.real_changes(a, snap())[0], [])
            state["extra"] = {"setting: proxy": "on\nx", "file: /etc/new": "1 bytes"}; ch, _ = self.rc.real_changes(a, snap())
        self.assertEqual(len(ch), 2); self.assertIn("-off", " ".join(ch)); self.assertIn("+on", " ".join(ch))
    def test_state_sees_a_changed_file_and_the_stick(self):
        sp = importlib.util.spec_from_file_location("state_under_test", os.path.join(RC, "state.py")); st = importlib.util.module_from_spec(sp); sp.loader.exec_module(st)
        f = os.path.join(self.home, "Documents", "a.txt"); self.rc.tools.write(f, "one"); a = st.person(self.home); self.rc.tools.write(f, "two"); b = st.person(self.home)
        self.assertEqual([k for k in b if a.get(k) != b[k]], ["file: " + f])
    def test_a_check_that_cannot_see_fails(self):
        with mock.patch.object(self.rc.subprocess, "run", side_effect=OSError("no")), contextlib.redirect_stdout(io.StringIO()): self.assertEqual(self.rc.snapshot(), {}); self.rc.snapshot()
        self.assertEqual([r[0] for r in self.rc.ROWS], ["PROBLEM"])
    def test_fix_and_auto_refuse_a_real_computer(self):
        for job in ("fix", "auto"):
            with self.assertRaises(SystemExit) as e: self.rc.main([job])
            self.assertIn("throwaway", str(e.exception))
    def test_a_round_trip_that_leaves_something_behind_fails(self):
        left = os.path.join(self.home, "left.txt"); t = self.rc.tools
        with open(os.path.join(self.stick, "ScanAndFix", "fake.sh"), "w") as h: h.write(f'if [ "$1" = undo ]; then echo undone; [ "$2" = all ] && rm -f "{left}"; else echo fixed; touch "{left}"; fi; exit 0')
        snap = lambda: {"file: left": "there"} if os.path.exists(left) else {"file: x": "1"}
        for undo, want in (("some", 1), ("all", 0)):
            self.rc.ROWS.clear(); os.path.exists(left) and os.remove(left); trip = t.simple("fake", "linux mac", [["SH", "fake.sh", "fix"]], [["SH", "fake.sh", "undo", undo]])
            with mock.patch.dict(os.environ, {"REALCHECK_THROWAWAY": "yes"}), mock.patch.object(t, "TRIPS", [trip]), mock.patch.object(self.rc, "snapshot", snap), mock.patch.object(self.rc.time, "sleep", lambda s: None), \
                 mock.patch.object(self.rc.os, "geteuid", lambda: 0), contextlib.redirect_stdout(io.StringIO()) as o: rc = self.rc.cmd_fix()
            self.assertEqual(rc, want, o.getvalue())

    def test_every_listed_script_exists_and_every_script_is_listed(self):
        t = self.rc.tools; here = os.path.join(ROOT, "ScanAndFix")
        for n, (_, argv, _) in t.MORE.items(): self.assertTrue(os.path.isfile(os.path.join(here, argv[1])), f"{n}: {argv[1]} is gone")
        for trip in t.TRIPS:
            for argv in list(trip.fix) + list(trip.undo or []): self.assertTrue(os.path.isfile(os.path.join(here, *argv[1].split("/"))), f"{trip.name}: {argv[1]} is gone")
    def test_the_workflow_only_reads(self):
        y = self.rc.tools.read(os.path.join(ROOT, ".github", "workflows", "real-check.yml"))
        self.assertIn("permissions:\n  contents: read\n", y); self.assertNotIn("secrets.", y); self.assertNotIn("write", y.replace("writes", ""))

if __name__ == "__main__": unittest.main()
