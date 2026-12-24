#!/usr/bin/env python3
"""Mac Guardian, the behaviour watch and auto-start: second review.  python3 tests/test_round2_mac_guard.py
Runs the real scripts on Linux with stand-ins for the Mac-only commands, in temp folders only."""
import importlib.util, json, os, queue, re, shutil, subprocess, sys, tempfile, time, unittest
from pathlib import Path
SF = Path(__file__).resolve().parent.parent / "ScanAndFix"
sys.dont_write_bytecode = True

def load(name):
    old, sys.argv = sys.argv, [name, "--dry-run"]
    try: s = importlib.util.spec_from_file_location("r2_" + name[:4], SF / name); m = importlib.util.module_from_spec(s); s.loader.exec_module(m); return m
    finally: sys.argv = old

class Lab(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp()).resolve(); self.addCleanup(shutil.rmtree, self.t, True); self.b = self.t / "bin"; self.b.mkdir()
    def stub(self, n, body): f = self.b / n; f.write_text("#!/bin/bash\n" + body + "\n"); f.chmod(0o755)
    def sub(self, text, *pairs):       # every stand-in path has to be found, or the real one would be used
        for a, b in pairs: self.assertIn(a, text); text = text.replace(a, b)
        return text

class GuardianPython(Lab):
    src = (SF / "guardian-unix.sh").read_text()
    def fn(self, *names): return "\n".join(re.search(rf"^{n}\(\) \{{.*?^\}}", self.src, re.S | re.M).group(0) for n in names)
    def test_only_an_administrators_files_are_trusted(self):
        for line, ok in (("drwxr-xr-x 5 0 0", 1), ("drwxr-xr-x@ 5 0 80", 1), ("drwxrwxr-x 5 0 0", 1), ("lrwxr-xr-x 1 0 0", 1), ("drwxrwxr-x 5 0 80", 0), ("drwxrwxrwt 5 0 0", 0),
                         ("-rwxr-xr-x 1 501 80", 0), ("-rwxr-xr-x 1 501 0", 0), ("lrwxrwxrwx 1 501 0", 0), ("", 0)):
            self.stub("ls", f'echo "{line} 9 Jan 1 1:00 /x y"')
            r = subprocess.run(["bash", "-c", self.fn("root_only") + "\nroot_only /x"], env={"PATH": f"{self.b}:/usr/bin:/bin"}); self.assertEqual(r.returncode == 0, bool(ok), line)
    def test_a_python_others_can_change_is_never_even_started(self):
        d = self.t / "tools/usr/bin"; d.mkdir(parents=True); p = d / "python3"; p.write_text(f"#!/bin/bash\ntouch {self.t}/ran\n"); p.chmod(0o755); self.stub("xcode-select", f"echo {self.t}/tools")
        code = "KIND=mac; " + self.fn("root_only", "root_path", "py_safe", "pick_python") + "\n" + re.search(r"^py_ok\(\).*$", self.src, re.M).group(0) + '\npick_python; echo "$? $PY"'
        code = self.sub(code, ("/Library/Developer/CommandLineTools/usr/bin/python3", str(p)))
        self.assertEqual(subprocess.run(["bash", "-c", code], env={"PATH": f"{self.b}:/usr/bin:/bin"}, capture_output=True, text=True).stdout.strip(), "1"); self.assertFalse((self.t / "ran").exists())
        for n in ("homebrew/bin/python3", "/usr/local/bin/python3"): self.assertNotIn(n, self.src)

class GuardianFlow(Lab):
    def test_install_status_and_removal_say_what_is_true(self):
        real = Path(os.path.realpath("/usr/bin/python3"))
        if not real.is_file() or real.stat().st_uid != 0: self.skipTest("needs a system Python")
        t = self.t; st = t / "stick/ScanAndFix"; st.mkdir(parents=True); (t / "stick/Quarantine").mkdir(); (t / "LD").mkdir(); sam = t / "Users/sam"
        for d in ("Documents", "Desktop", "Pictures"): (sam / d).mkdir(parents=True)
        for f in ("live.py", "memcatch.py", "unlock.py", "quarantine.sh", "tripwire-mac.py"): shutil.copy(SF / f, st / f)
        (st / "canary.py").write_text(self.sub((SF / "canary.py").read_text(), ('base = "/Users" if platform.system() == "Darwin" else "/home"', f'base = "{t}/Users"')))
        g = st / "guardian-unix.sh"; src = self.sub((SF / "guardian-unix.sh").read_text(), ("/Library/LaunchDaemons/", f"{t}/LD/"), ("/Library/Developer/CommandLineTools/usr/bin/python3", "/usr/bin/python3")); g.write_text(src)
        self.stub("uname", 'case "$1" in -s) echo Darwin;; *) exec /bin/uname "$@";; esac'); self.stub("id", "echo 0"); self.stub("plutil", "exit 0"); self.stub("xcode-select", "exit 2"); self.stub("chown", "exit 0")
        for n in ("osascript", "networksetup"): self.stub(n, "exit 0")
        self.stub("launchctl", f'''P={t}/pid; case "$1" in print) kill -0 "$(cat $P 2>/dev/null)" 2>/dev/null && echo "state = running";; bootout) kill "$(cat $P 2>/dev/null)" 2>/dev/null; rm -f $P;;
bootstrap) {sys.executable} -c 'import plistlib, subprocess, sys; p = plistlib.load(open(sys.argv[1], "rb")); print(subprocess.Popen(p["ProgramArguments"], stdin=-3, stdout=open(p["StandardOutPath"], "a"), stderr=-3, start_new_session=True).pid)' "$3" > $P;; esac''')
        self.addCleanup(lambda: (t / "pid").exists() and subprocess.run(["kill", (t / "pid").read_text().strip()], capture_output=True))
        def go(what): return subprocess.run(["bash", str(g), what], env={"PATH": f"{self.b}:/usr/bin:/bin", "UNBRICK_GUARDIAN_DEST": str(t / "in stalled")}, capture_output=True, text=True, timeout=40).stdout
        o = go("install"); self.assertIn("FIXED Guardian is running", o); self.assertEqual(o.splitlines()[-1], "Guardian is on. You can unplug the stick."); self.assertIn("<string>-I</string>", (t / "LD/com.unbrick.guardian.plist").read_text())
        self.assertEqual(go("status").splitlines()[-1], "Guardian is on and has caught nothing. Nothing for you to do."); self.assertEqual(len(list(sam.glob("*/Unbrick reference*"))), 3)
        # a copy set up by an older Unbrick with Homebrew's Python, and no safe one to replace it with
        br = t / "brew/python3"; br.parent.mkdir(); br.write_text(f"#!/bin/bash\ntouch {t}/ran\n"); br.chmod(0o755)
        g.write_text(src.replace("/usr/bin/python3 ", f"{br} ")); pl = t / "LD/com.unbrick.guardian.plist"; pl.write_text(pl.read_text().replace("<string>/usr/bin/python3<", f"<string>{br}<"))
        self.assertIn("set up again to be safe", go("status").splitlines()[-1]); o = go("install"); self.assertIn("it has been switched off", o); self.assertIn("xcode-select --install", o.splitlines()[-1]); self.assertFalse(pl.exists()); self.assertFalse((t / "ran").exists())
        (sam / "Desktop/Unbrick reference - do not delete.pdf").write_text("mine now"); o = go("uninstall"); self.assertIn("removed 2 unchanged", o); self.assertIn("1 of its reference files stayed", o.splitlines()[-1]); self.assertEqual([p.read_text() for p in sam.glob("*/Unbrick reference*")], ["mine now"]); self.assertFalse((t / "in stalled").exists())

class Tripwire(Lab):
    def setUp(self): super().setUp(); self.tw = load("tripwire-mac.py"); self.tw.SAMPLE = 0; self.tw.LIBPROC = None; self.tw.exe_path = lambda p: ""; self.tw.one_file_helpers = lambda *a: None
    def world(self, procs, looks, wrote, ended=None):
        looks = list(looks); n = {}
        def step(d): return lambda p: d[p][min(n.__setitem__((id(d), p), n.get((id(d), p), -1) + 1) or n[(id(d), p)], 1)] if p in d else 0
        self.tw.processes = lambda: procs; self.tw.open_in_homes = lambda r, parents=None: looks.pop(0) if len(looks) > 1 else looks[0]; self.tw.written = step(wrote); self.tw.ended_children = step(ended or {}); self.tw.os.kill, k = (lambda p, s: None), os.kill; self.addCleanup(setattr, os, "kill", k)
    def test_an_idle_photo_catalogue_is_not_frozen_instead_of_the_attacker(self):
        cat = {f"/Users/a/Pictures/c{i}": True for i in range(3)}; procs = {10: ("Lightroom", "/Applications/L", 1), 11: ("evil", "/Users/a/evil", 1)}
        self.world(procs, [{10: cat, 11: {"/Users/a/Documents/1": True}}, {10: cat, 11: {"/Users/a/Documents/2": True}}], {10: (5, 5), 11: (0, 90000)}); self.assertEqual(self.tw.find_culprit(["/Users/a"])[0], 11)
        self.world(procs, [{10: cat}, {10: cat}], {10: (5, 5), 11: (0, 0)}); self.assertIsNone(self.tw.find_culprit(["/Users/a"]))
    def test_a_script_that_starts_one_program_per_file_is_found(self):
        def saw(roots, first, found): found[99] = 20
        procs = {20: ("bash", "/bin/bash", 1), 30: ("zsh", "/bin/zsh", 1)}
        self.tw.one_file_helpers = saw; self.world(procs, [{}, {}], {}, {20: (4, 9)}); self.assertEqual(self.tw.find_culprit(["/Users/a"])[0], 20)
        self.world(procs, [{}, {}], {}, {20: (4, 4)}); self.assertIsNone(self.tw.find_culprit(["/Users/a"]))       # a single one: could be anything
    def test_what_it_says_about_the_network_is_true(self):
        wifi, route = "On", "interface: en7"; self.tw.shutil.which, w = (lambda n: "/x"), shutil.which; self.addCleanup(setattr, shutil, "which", w)
        def run(cmd, timeout=30, **k):
            if cmd[0] == "route": return 0, "  " + route
            return 0, {"-listallhardwareports": "Hardware Port: Wi-Fi\nDevice: en0\n", "-getairportpower": f"Wi-Fi Power (en0): {wifi}\n"}.get(cmd[1], "")
        self.tw.run = run; self.assertEqual(self.tw.wifi_off(), "Wi-Fi switched off"); self.assertTrue(self.tw.cable_in_use()); route = "interface: en0"; self.assertFalse(self.tw.cable_in_use()); wifi = "Off"; self.assertEqual(self.tw.wifi_off(), "Wi-Fi was already off")
        said = []; self.tw.DEST = str(self.t); (self.t / "Reports").mkdir(); self.tw.find_culprit = lambda r: None; self.tw.homes = lambda: []; self.tw.say = lambda s: None; self.tw.notify = lambda a, b, dialog=False: said.append(b); route = "interface: en7"; self.tw.respond(["/x"]); self.assertIn("unplug the cable now", said[0]); self.assertNotIn("has been switched off", said[0])
    def watch(self, private, act):
        tw = self.tw; c = tw.canary; home = self.t / "h"; tw.DEST = str(self.t); (self.t / "Reports").mkdir(exist_ok=True); tw.homes = lambda: [str(home)]; hit, said, real = [], [], tw.sha; tw._expected.clear()
        for d, (n, mk) in c.FILES.items(): (home / d).mkdir(parents=True, exist_ok=True); (home / d / n).write_bytes(mk(n))
        def sha(p):
            if any(f"/{d}/" in p for d in private): raise PermissionError(1, "Operation not permitted")
            return real(p)
        class Stop(Exception): pass
        def nap(s):
            if said and "acted" in said: raise Stop
            act(home); said.append("acted")
        tw.sha = sha; tw.respond = hit.extend; tw.say = said.append; tw.time.sleep, z = nap, time.sleep
        try:
            with self.assertRaises(Stop): tw.main()
        finally: time.sleep = z; tw.sha = real
        return [Path(p).parent.name for p in hit], said, (self.t / "Reports/tripwire-status.txt").read_text()
    def test_folders_macos_keeps_private_are_still_watched_by_size_and_date(self):
        name = lambda h: next((h / "Documents").iterdir())
        hit, said, status = self.watch(("Documents", "Desktop"), lambda h: name(h).write_bytes(b"scrambled")); self.assertEqual(hit, ["Documents"]); self.assertIn("watching 3 reference file(s), 2 of them by size and date only", status)
        self.assertEqual(self.watch(("Documents", "Desktop"), lambda h: None)[0], [])
    def test_the_same_picture_packed_by_another_python_is_not_a_changed_one(self):
        import zlib; c = self.tw.canary; real = zlib.compress; mk = c.FILES["Pictures"]; self.addCleanup(c.FILES.__setitem__, "Pictures", mk); n = [0]
        def other(name):
            n[0] += 1; c.zlib.compress = (lambda b, l: real(b, 1)) if n[0] == 1 else real
            try: return mk[1](name)
            finally: c.zlib.compress = real
        c.FILES["Pictures"] = (mk[0], other); hit, said, status = self.watch((), lambda h: None); self.assertIn("watching 3", status); self.assertFalse([s for s in said if "already changed" in s])

class Behaviour(Lab):
    def setUp(self):
        super().setUp(); self.bm = load("behaviour-mac.py"); self.said = []; self.bm.say = self.said.append; self.bm.TEMPISH = re.compile("^/nope"); self.st = self.bm.State(str(self.t / "s")); self.st.data["known"] = ["x"]; self.st.save = lambda: None
        self.e = self.bm.Engine(str(self.t), [str(self.t)], self.st, clipboard=False)
    def proc(self, pid, exe, args, ppid=1): p = self.bm.Proc(pid); p.exe, p.args, p.ident, p.name, p.ppid = exe, args, self.bm.identity(exe, args), os.path.basename(exe), ppid; self.e.procs[pid] = p; return p
    def test_a_password_managers_browser_helper_is_not_an_alarm_but_an_unknown_script_is(self):
        app = self.t / "My Helpers"; app.mkdir(); known, other = app / "host.py", app / "evil.py"; known.write_text(""); other.write_text(""); self.bm.addon_helpers = lambda: {os.path.realpath(known)}; now = time.time()
        self.proc(5, "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "chrome"); py = "/opt/py/bin/python3"
        def score(pid, args, ppid=5): p = self.proc(pid, py, args, ppid); self.e.on_new(p, {}, now); return p.score(now)
        self.assertEqual(score(10, f"python3 {known} chrome-extension://abc/"), 10); self.assertEqual(score(11, "python3 -c print(1)", 10), 10)     # what it starts itself, too
        self.assertEqual(score(12, f"python3 {other}"), 40); self.assertEqual(score(13, f"python3 -c {known}"), 40); self.assertEqual(score(14, f"bash -lc {known}"), 40)
        self.proc(6, "/Applications/Microsoft Word.app/Contents/MacOS/Microsoft Word", "word"); self.assertEqual(score(15, f"python3 {known}", 6), 40)       # Word has no add-on helpers
        self.assertEqual(len([s for s in self.said if "WARNING" in s]), 4)
    def test_registered_helpers_are_read_from_the_browsers_own_folders(self):
        d = self.t / "Library/Application Support/Google/Chrome/NativeMessagingHosts"; d.mkdir(parents=True); (d / "a.json").write_text(json.dumps({"path": "/opt/a b/host"})); (d / "b.json").write_text("{broken"); self.bm.HOMES = [str(self.t)]
        self.assertEqual(self.bm.addon_helpers(), {"/opt/a b/host"})
    def test_a_script_in_a_folder_with_spaces_keeps_its_full_name(self):
        d = self.t / "Application Support"; d.mkdir(); (d / "a.sh").write_text(""); self.assertEqual(self.bm.identity("/bin/bash", f"/bin/bash {d}/a.sh go now"), f"/bin/bash {d}/a.sh")
    def test_a_signed_app_that_is_busy_and_online_is_not_malware(self):
        for good, want in ((True, 29), (False, 35)):
            self.bm.signed_app = lambda p: good; p = self.proc(20, "/Applications/Game.app/Contents/MacOS/Game", "game"); now = time.time(); self.e.add(p, "net", 15, "a", now); self.e.add(p, "cpu", 20, "b", now); self.assertEqual(p.score(now), want)
        p.signed = True; self.e.add(p, "mass", 60, "c", now); self.assertEqual(p.score(now), 95)       # with anything else seen it all counts
    def test_files_changed_just_before_the_freeze_do_not_cut_the_network(self):
        p = self.proc(30, "/x/evil", "evil"); now = time.time(); self.e.blame([p], now); self.st.data["frozen"]["30"] = {}; self.e.blame([p], now); self.assertEqual(p.score(now), 60)
    def test_the_freeze_comes_before_the_paperwork(self):
        self.bm.DRY = False; order = []; self.bm.os.kill, k = (lambda pid, s: order.append("freeze")), os.kill; self.addCleanup(setattr, os, "kill", k); self.bm.notify = lambda m: order.append("tell"); self.bm.rusage = lambda pid: (0, 1, 0)
        def run(cmd, timeout=20, **k): time.sleep(.2 if cmd[0] == "vmmap" else 0); order.append(cmd[0]); return subprocess.CompletedProcess(cmd, 0, "T", "")
        self.bm.run = run; t = time.time(); self.e.freeze(self.proc(31, "/x/evil", "evil"), t); self.assertLess(time.time() - t, .2); [x.join() for x in self.e.saving]; self.assertEqual(order[:3], ["freeze", "ps", "tell"]); self.assertIn("vmmap", order)
        self.e.goodbye(); self.assertIn("run Scan and Fix now", self.said[-1]); self.assertTrue(any("allow 31" in s and str(SF) in s for s in self.said))
    def test_a_quiet_watch_ends_with_a_plain_answer(self): self.e.goodbye(); self.assertEqual(self.said, ["Live protection stopped. Nothing harmful was seen."])
    def test_a_backup_wiped_by_a_program_that_is_gone_still_counts(self): self.e.check_backup_delete(self.proc(40, "/usr/bin/tmutil", "tmutil deletelocalsnapshots 2026-01-01"), {}, time.time()); self.assertEqual(self.e.global_events[0][1], 70)
    def pace(self, walks, took=4.0):       # the folder watch on a pretend clock: returns the waits between looks
        bm, clock = self.bm, [1000.0]; naps = []; fw = bm.FileWatch([], queue.Queue()); walks = list(walks)
        class T: time = staticmethod(lambda: clock[0]); sleep = staticmethod(lambda s: (naps.append(s), clock.__setitem__(0, clock[0] + s)))
        def walk(): clock[0] += took; return walks.pop(0)
        fw.walk = walk; old, bm.time = bm.time, T
        try:
            with self.assertRaises(IndexError): fw.watch()
        finally: bm.time = old
        return naps
    def test_a_big_library_is_not_left_alone_during_an_attack(self):
        fs = {}
        for i in range(40): p = self.t / f"{i}.txt"; p.write_text("ordinary words " * 90); s = p.stat(); fs[str(p)] = (s.st_mtime_ns, s.st_size)
        self.assertEqual(sum(self.pace([fs])), 36.0)                                                    # quiet: at most a tenth of the time
        for p in list(fs)[:9]: Path(p).write_bytes(os.urandom(2000)); os.utime(p, (1, 1))
        self.assertEqual(self.pace([fs]), [5.0])                                                        # files changing: look again at once
        self.bm.scrambled = lambda p: True; new = {p: (os.stat(p).st_mtime_ns, 2000) for p in fs}; self.assertEqual(self.pace([fs, new])[-1], 6.0)      # scrambled: keep close
    def test_private_folders_are_one_line_not_one_each(self):
        class FW:
            def __init__(s, r, q): s.q = q
            def start(s): [s.q.put(("blocked", f"/Users/{u}/{d}")) for u in "ab" for d in ("Documents", "Desktop")]; s.q.put(("baseline", 3))
        e = self.e; self.bm.FileWatch = FW; e.refresh = e.check_network = e.check_persistence = e.check_snapshots = lambda *a: None; e.loop(0.1)
        w = [s for s in self.said if "won't let" in s]; self.assertEqual(len(w), 1); self.assertEqual(w[0].count("Documents"), 1)

class AutoStart(Lab):
    def setUp(self):
        super().setUp(); t = self.t; self.v = v = t / "Volumes/Unbrick/System files"; self.lib = t / "Library/Application Support/Unbrick-AutoStart"; self.log = t / "Library/Logs/Unbrick-AutoStart.log"
        for d in (v / "ScanAndFix", v / "Reports", t / "Library/LaunchDaemons", t / "Library/Logs"): d.mkdir(parents=True)
        self.stub("uname", 'case "$1" in -s) echo Darwin;; *) exec /bin/uname "$@";; esac'); self.stub("id", "echo 0"); self.stub("stat", "echo root"); self.stub("xcode-select", "exit 2"); self.stub("mount", "exit 0")
        for n in ("launchctl", "osascript", "chown", "sleep"): self.stub(n, "exit 0")
        self.disk(); self.stub("df", f'case "$1" in -Pk) printf "H\\n/dev/disk9s1 1 1 9000000 1%% x\\n";; *) printf "H\\n/dev/disk9s1 1 1 1 1%% {t}/Volumes/Unbrick\\n";; esac')
        (v / "ScanAndFix/autostart-install.sh").write_text(self.sub((SF / "autostart-install.sh").read_text(), ("PATH=/usr/sbin:/usr/bin:/sbin:/bin", f"PATH={self.b}:/usr/bin:/bin"), ("/Library/", f"{t}/Library/"), ("/Volumes/", f"{t}/Volumes/")))
        (v / "ScanAndFix/Mac - Scan and Fix.command").write_text('R=$(cd "$(dirname "$0")/.." && pwd); echo "$PYTHONNOUSERSITE" > "$R/Reports/r.txt"; echo "Done. Report saved to $R/" >> "$R/Reports/r.txt"\n'); (v / "ScanAndFix/a tool.py").write_text("x")
        sums = subprocess.run("find . -type f | xargs -d '\\n' sha256sum", shell=True, cwd=v, capture_output=True, text=True).stdout; (v / "MANIFEST.sha256").write_text(sums.replace("  ./", "  "))
    def disk(self, fs="msdos"): self.stub("diskutil", f'printf "   Volume Name:   UNBRICK\\n   Device Node:   /dev/disk9s1\\n   Type (Bundle):   {fs}\\n"')
    def go(self, *a, script=None): return subprocess.run(["bash", str(script or self.v / "ScanAndFix/autostart-install.sh"), *a], capture_output=True, text=True, timeout=30, env={"PATH": f"{self.b}:/usr/bin:/bin"})
    def test_only_the_trusted_files_run_and_nothing_of_the_persons_own_is_loaded(self):
        r = self.go("install", "--yes"); self.assertEqual(r.returncode, 0, r.stdout); self.go("run", script=self.lib / "unbrick-autostart"); self.assertIn("all match", self.log.read_text()); rep = self.v / "Reports/r.txt"; self.assertEqual(rep.read_text().splitlines()[0], "1"); rep.unlink()
        (self.v / "ScanAndFix/a tool.py").write_text("y"); self.go("run", script=self.lib / "unbrick-autostart"); self.assertIn("differs from the trusted copy (ScanAndFix/a tool.py)", self.log.read_text()); self.assertFalse(rep.exists()); self.assertEqual(list((self.lib / "work").iterdir()), [])
    def test_it_is_not_called_on_when_it_could_never_start(self):
        self.disk("apfs"); r = self.go("install", "--yes"); self.assertEqual(r.returncode, 1); self.assertIn("wasn't turned on", r.stdout); self.assertFalse(self.lib.exists())

if __name__ == "__main__": unittest.main()
