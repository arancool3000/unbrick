#!/usr/bin/env python3
"""The app's own server (gui.py) and page (gui.html): results must be honest, Stop must stop, inputs must be safe.
Runs on a pretend stick whose tools are stand-ins; no real tool is ever started."""
import http.client, json, os, re, subprocess, sys, tempfile, threading, time, types, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "ScanAndFix")); sys.dont_write_bytecode = True
os.environ["UNBRICK_NO_BRAIN"] = "1"
import gui

HTML = open(os.path.join(ROOT, "ScanAndFix", "gui.html"), encoding="utf-8").read()

@unittest.skipUnless(sys.platform.startswith("linux"), "uses Linux stand-ins")
class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(); self.addCleanup(self.d.cleanup)
        self.stick = os.path.join(self.d.name, "my stick é"); self.home = os.path.join(self.d.name, "home")
        self.here = os.path.join(self.stick, "ScanAndFix"); os.makedirs(self.here); os.makedirs(self.home)
        for k, v in (("STICK", self.stick), ("HERE", self.here), ("JOBS", {}), ("SETTINGS", os.path.join(self.stick, "settings.json"))):
            p = mock.patch.object(gui, k, v); p.start(); self.addCleanup(p.stop)
        p = mock.patch.dict(os.environ, {"UNBRICK_USER_HOME": self.home, "HOME": "/nonexistent-root"}); p.start(); self.addCleanup(p.stop)
        os.environ.pop("UNBRICK_UID", None)
        real = gui.shutil.which   # never sudo in a test
        p = mock.patch.object(gui.shutil, "which", lambda n, *a: None if n == "sudo" else real(n, *a)); p.start(); self.addCleanup(p.stop)
    def tool(self, name, text=""):
        f = os.path.join(self.here, name); os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(f, "w") as h: h.write(text)
        return f
    def start(self, cmd, env, action):
        gui.JOBS["j"] = {"q": gui.queue.Queue(), "done": False}
        th = threading.Thread(target=gui.run, args=("j", cmd, env, None, action), daemon=True); th.start(); return th
    def job(self, script, action="scan", name="t.sh"):
        th = self.start(["bash", self.tool(name, script)], None, action); th.join(20); self.assertFalse(th.is_alive()); return self.lines()
    def lines(self):
        out = []
        while (x := gui.JOBS["j"]["q"].get(timeout=5)) is not None: out.append(x)
        return out

class Results(Base):
    def auto(self, script):
        f = self.tool("t.sh", script)
        with mock.patch.object(gui, "scan_cmd", lambda m: (["bash", f], {"MODE": m}, None)):
            th = self.start(["bash", f], {"MODE": "auto"}, "auto"); th.join(20); return self.lines()
    def test_broken_repair_is_never_all_clear(self):
        out = self.auto("echo looking; exit 3")
        self.assertFalse([l for l in out if l.startswith(("[[pass-result", "[[verify-result", "[[prepare", "[[finished"))], out)
        self.assertTrue(out[-1].startswith("[[fail "))
    def test_check_after_repair_that_dies_is_said(self):
        out = self.auto('[ "$MODE" = auto ] && { echo "FOUND: x"; exit 0; }; exit 9')
        self.assertFalse([l for l in out if l.startswith("[[verify-result")]); self.assertIn("can't say whether", out[-1])
    def test_good_repair_still_finishes(self):
        out = self.auto('[ "$MODE" = auto ] && echo "FOUND: x"; exit 0'); self.assertIn("[[verify-result 0]]", out); self.assertEqual(out[-1], "[[finished]]")
    def test_exit_codes_read_right(self):
        for rc in (1, 2, 3): self.assertTrue(self.job(f"echo 'PROBLEM: old battery'; exit {rc}", "tool")[-1].startswith("[[look "), rc)
        self.assertTrue(self.job("echo why; exit 3", "tool", "backups.py")[-1].startswith("[[nocheck "))
        for rc, want in ((1, "[[look "), (3, "[[look "), (4, "[[nocheck ")): self.assertTrue(self.job(f"echo disk; exit {rc}", "tool", "diskguard.py")[-1].startswith(want), rc)
        self.assertTrue(self.job("exit 1", "tool")[-1].startswith("[[fail ")); self.assertTrue(self.job("echo x; exit 9", "tool")[-1].startswith("[[fail "))
        self.assertEqual(self.job("echo fine", "tool"), ["fine"])

class Stop(Base):
    def test_stop_ends_the_children_too(self):
        th = self.start(["bash", self.tool("t.sh", "sleep 47 & echo $!; wait; echo LATE")], None, "scan")
        pid = int(gui.JOBS["j"]["q"].get(timeout=5)); gui.stop_job(gui.JOBS["j"]); th.join(5); self.assertFalse(th.is_alive())
        self.assertNotIn("LATE", self.lines()); time.sleep(.2)
        try:
            with open(f"/proc/{pid}/stat") as h: state = h.read().split(")")[1].split()[0]
        except OSError: state = "Z"
        self.assertEqual(state, "Z")
    def test_stop_during_the_check_starts_no_new_repair(self):
        f = self.tool("t.sh", f'echo $MODE >> "{self.home}/log"; echo "FOUND: x"; [ "$MODE" = scan ] && {{ echo here; sleep 47; }}; exit 0')
        with mock.patch.object(gui, "scan_cmd", lambda m: (["bash", f], {"MODE": m}, None)):
            th = self.start(["bash", f], {"MODE": "auto"}, "auto")
            while gui.JOBS["j"]["q"].get(timeout=5) != "here": pass
            gui.stop_job(gui.JOBS["j"]); th.join(5)
        with open(self.home + "/log") as h: self.assertEqual(h.read().split(), ["auto", "scan"])

class OwnStick(Base):
    def setUp(self):
        super().setUp(); p = mock.patch.object(gui, "HEAL", {"started": False, "done": False, "damaged": False}); p.start(); self.addCleanup(p.stop)
    def heal(self, text):
        self.tool("selfcheck.py", text); gui.HEAL.pop("proc", None); gui.heal_stick(); return {k: v for k, v in gui.HEAL.items() if k != "proc"}
    def test_heal_speaks_only_for_what_it_could_not_mend(self):
        self.assertEqual(self.heal("print('  1 still damaged:'); raise SystemExit(1)"), {"started": False, "done": True, "damaged": True})
        for t in ("", "raise SystemExit(2)", "print('aren\\'t part of Unbrick'); raise SystemExit(1)"): self.assertFalse(self.heal(t)["damaged"], t)
    def test_update_waits_for_heal_and_names_the_definitions(self):
        f = self.tool("selfcheck.py", "print('  WARNING: no internet'); raise SystemExit(1)"); gui.STICK_FILES.acquire()
        th = self.start([sys.executable, f, "update"], None, "selfcheck"); self.assertIn("Waiting", gui.JOBS["j"]["q"].get(timeout=5)); time.sleep(.2); self.assertTrue(th.is_alive())
        gui.STICK_FILES.release(); th.join(10); self.assertIn("Only the virus definitions", self.lines()[-1]); self.assertFalse(gui.STICK_FILES.locked())
    def test_no_python_is_said_plainly(self):
        self.tool("selfcheck.py")
        with mock.patch.object(gui, "PY", ""), mock.patch.object(gui.subprocess, "run", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(gui.Nope, "couldn't start the part that runs this tool"): gui.build("selfcheck", {"what": "update"})

class Commands(Base):
    def setUp(self):
        super().setUp()
        for f in ("chromeos.py", "scamcheck.py", "fileopen.py", "fixers/apps/apps-windows.ps1", "fixers/brokenfiles/fixfile.py"): self.tool(f)
    def test_chromebook_undo_never_writes(self):
        for w in ("undo", "update", "check"): self.assertNotIn("make", gui.tool_cmd("chromebook", w, {"name": "eve"})[0])
        self.assertIn("make", gui.tool_cmd("chromebook", "fix", {"name": "eve"})[0])
    def test_scamcheck_fix_only(self):
        self.assertIn("--remote-off", gui.tool_cmd("scamcheck", "fix", {})[0])
        for w in ("undo", "check"): self.assertNotIn("--remote-off", gui.tool_cmd("scamcheck", w, {})[0])
        self.assertIn("id==='scamcheck'&&what==='fix'&&!await sure('Switch these off?','Fix switches off the remote-control programs", HTML)
    def test_windows_everyday_undo_undoes(self):
        with mock.patch.object(gui, "OS", "Windows"): c = gui.tool_cmd("apps", "undo", {})[0]
        self.assertEqual(c[-2:], ["-Undo", "last"])
    def test_home_is_the_persons_not_roots(self):
        os.makedirs(self.home + "/Downloads"); os.makedirs(self.home + "/Pics")
        self.assertEqual(gui.tool_cmd("brokenfiles", "check", {})[0][-1], self.home)
        self.assertEqual(gui.tool_cmd("fileopen", "check", {})[0][-1], self.home + "/Downloads")
        self.assertEqual(gui.check_folder("~/Pics"), self.home + "/Pics"); self.assertEqual(gui.browse("~")["path"], self.home)

class Drives(Base):
    def test_system_disk_through_lvm_is_blocked(self):
        tree = {"blockdevices": [{"name": "zram0", "type": "disk", "size": 5},
            {"name": "sda", "type": "disk", "size": 5e11, "tran": "sata", "rm": False, "children": [{"name": "sda3", "type": "part", "children": [{"name": "vg-root", "type": "lvm", "mountpoint": "/"}]}]},
            {"name": "sdb", "type": "disk", "size": 6e10, "tran": "usb", "rm": True, "children": [{"name": "sdb1", "type": "part", "label": "MY CARD", "mountpoint": "/media/x"}]}]}
        def run(cmd, **k): return types.SimpleNamespace(stdout=json.dumps(tree) if "-J" in cmd else "/dev/mapper/vg-root\n" if cmd[-1] == "/" else "", returncode=0)
        with mock.patch.object(gui.subprocess, "run", run):
            ds = {d["dev"]: d for d in gui.drives()}
            self.assertEqual(sorted(ds), ["/dev/sda", "/dev/sdb"]); self.assertTrue(ds["/dev/sda"]["system"]); self.assertFalse(ds["/dev/sdb"]["system"])
            self.assertEqual(ds["/dev/sdb"]["name"], "MY CARD")
            with self.assertRaises(gui.Nope): gui.check_drive("/dev/sda", "erase")

class Server(Base):
    def setUp(self):
        super().setUp(); self.srv = gui.S(("127.0.0.1", 0), gui.H); threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close); self.addCleanup(self.srv.shutdown)
    def ask(self, method, path, body=None, tok=None):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=15)
        c.request(method, path + ("&" if "?" in path else "?") + "t=" + (gui.TOKEN if tok is None else tok), None if body is None else json.dumps(body))
        r = c.getresponse(); d = r.read(); c.close()
        return r.status, (json.loads(d) if "json" in (r.getheader("Content-Type") or "") else d)
    def put(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as h: h.write(text)
        return path
    def test_no_token_no_service(self):
        for m, p in (("GET", "/"), ("GET", "/info"), ("GET", "/browse"), ("POST", "/run"), ("POST", "/quit"), ("POST", "/keep")):
            self.assertEqual(self.ask(m, p, {} if m == "POST" else None, tok="wrong")[0], 403, p)
    def test_report_stays_in_reports(self):
        self.put(self.stick + "/Reports/a.txt", "fine"); self.put(self.stick + "/hidden.txt", "topsecret")
        self.assertEqual(self.ask("GET", "/report?f=a.txt")[1], b"fine")
        for f in ("../hidden.txt", "%2e%2e/hidden.txt", "..", "/etc/passwd"):
            self.assertIn(b"isn't on the stick", self.ask("GET", "/report?f=" + f)[1], f)
    def test_one_job_at_a_time(self):
        self.tool("Linux and Pi - Scan and Fix.sh", "echo hi; sleep 47")
        a = self.ask("POST", "/run", {"action": "scan"})[1]; b = self.ask("POST", "/run", {"action": "scan"})[1]
        self.assertIn("job", a); self.assertEqual(b.get("busy"), a["job"]); self.assertEqual(self.ask("POST", "/stop", {"job": a["job"]})[1], {"stopped": True})
    def test_keep_never_overwrites_or_lies(self):
        fs = [self.put(f"{self.stick}/Recovered/{x}/f1.jpg", x) for x in "ab"]
        r = self.ask("POST", "/keep", {"files": fs + ["/etc/passwd"]})[1]; self.assertEqual(r["copied"], 2)
        self.ask("POST", "/keep", {"files": fs})                            # twice: still two files
        got = []
        for f in os.listdir(r["dir"]):
            with open(os.path.join(r["dir"], f)) as h: got.append(h.read())
        self.assertEqual(sorted(got), ["a", "b"])
        self.assertIn("Couldn't copy", self.ask("POST", "/keep", {"files": ["/etc/passwd"]})[1]["error"])
    def test_missing_tool_is_plain(self):
        self.assertTrue(self.ask("GET", "/privacy")[1]["error"].startswith("Privacy check is not on this stick yet."))
    def test_last_check_is_this_computers(self):
        self.put(self.stick + "/Reports/pi4-2026-01-01_1000.txt", "FOUND: x\n")
        with mock.patch("socket.gethostname", lambda: "pi"): self.assertNotIn("last_check", gui.facts())

class Token(unittest.TestCase):
    def test_token_is_read_from_a_private_file(self):
        with tempfile.TemporaryDirectory() as d:
            with open(d + "/token", "w") as h: h.write("tok123")
            p = subprocess.Popen([sys.executable, gui.__file__, "--serve", d + "/port"], env={k: v for k, v in os.environ.items() if k != "UNBRICK_TOKEN"})
            try:
                for _ in range(100):
                    if os.path.exists(d + "/port"): break
                    time.sleep(.1)
                self.assertFalse(os.path.exists(d + "/token"))
                with open(d + "/port") as h: port = int(h.read())
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=5); c.request("GET", "/folders?t=tok123"); self.assertEqual(c.getresponse().status, 200); c.close()
            finally: p.terminate(); p.wait(5)
        with open(gui.__file__, encoding="utf-8") as h: self.assertNotIn('"UNBRICK_TOKEN": TOKEN', h.read())

class Page(unittest.TestCase):
    def test_each_card_once(self):
        ids = re.findall(r"^ \['([a-z]+)','", HTML, re.M); self.assertEqual(len(ids), len(set(ids))); self.assertGreater(len(ids), 40)
        for i in ids: self.assertIn(i, gui.TOOLS)
    def test_no_untrue_claims(self):
        for t in ("Everything looks healthy", "All good now", "Nothing wrong. Nice", "out of 42", "can safely undo", "stay on this computer and this stick", "All undoable"): self.assertNotIn(t, HTML)
    def test_usb_restart_is_asked_first(self):
        self.assertIn("id==='mcureviver'&&what==='fix'&&!await sure('Is anything printing?','This restarts anything plugged in by USB, including a 3D printer.", HTML)

if __name__ == "__main__": unittest.main()
