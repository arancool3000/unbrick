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

    def test_defender_replacing_itself_is_not_unbrick(self):
        F = self.rc.by_windows; P = r"C:\ProgramData\Microsoft\Windows Defender\Platform\%s\NisSrv.exe"; old, new = P % "4.18.26100.4-0", P % "4.18.26110.10-0"; fw = r"registry: HKLM\...\RestrictedServices\Configurable\System\{x}"
        self.assertTrue(F("ImagePath", old, new)); self.assertTrue(F(fw, None, "v2.33|App=" + new)); self.assertTrue(F(fw, old, None)); self.assertTrue(F(r"registry: HKLM\X\Lsa\RunAsPPL", None, "0"))
        # the same places, changed for real
        self.assertFalse(F("ImagePath", old, r"C:\Users\Jo\evil.exe")); self.assertFalse(F(fw, None, r"v2.33|App=C:\evil.exe")); self.assertFalse(F(r"registry: HKLM\X\Lsa\RunAsPPL", "1", "0")); self.assertFalse(F(r"registry: HKLM\X\Lsa\RunAsPPL", "1", None))
        # and what is left out is said, once
        k = r"registry: HKLM\X\Services\WdNisSvc\ImagePath"; o = io.StringIO()
        with contextlib.redirect_stdout(o), mock.patch.object(self.rc, "WIN", True):
            self.assertEqual(self.rc.changes({k: old}, {k: new}), []); self.rc.changes({k: old}, {k: new}); self.assertEqual(len(self.rc.changes({k: old}, {k: r"C:\evil.exe"})), 1)
        self.assertEqual(o.getvalue().count("not counted"), 1)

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
            os.path.exists(left) and os.remove(left)
        for words, want in (("it was left on", 0), ("nothing here", 1)):      # a change that may stay, but only if the tool says so
            self.rc.ROWS.clear(); trip = t.simple("fake", "linux mac", [["SH", "fake.sh", "fix"]], [["SH", "fake.sh", "undo", "some"]], told=[("new file: left|gone file: x", "undone" if not want else words)])
            os.path.exists(left) and os.remove(left)
            with mock.patch.dict(os.environ, {"REALCHECK_THROWAWAY": "yes"}), mock.patch.object(t, "TRIPS", [trip]), mock.patch.object(self.rc, "snapshot", snap), mock.patch.object(self.rc.time, "sleep", lambda s: None), \
                 mock.patch.object(self.rc.os, "geteuid", lambda: 0), contextlib.redirect_stdout(io.StringIO()) as o: rc = self.rc.cmd_fix()
            self.assertEqual(rc, want, o.getvalue())

    def test_kept_on_purpose_is_named_and_nothing_else_is_excused(self):
        k = self.rc.on_purpose
        for c in ("new stick: Vault/pc/Unbrick reference - do not delete.pdf: 600756 bytes", "new stick: Undo/scamcheck/undone-20261224-152009/files.json: 13 bytes", "new stick: Tools/3rdparty/fetched.txt: 1001 bytes"): self.assertTrue(k(c), c)
        for c in ("new stick: Undo/scamcheck/20261224-152009/files.json: 13 bytes", "stick: Vault/pc/a.pdf: 1 bytes -> 2 bytes", "gone stick: Vault/pc/a.pdf", "new file: /Users/me/Vault/a: 1 bytes 00 644 0", "new stick: ScanAndFix/x.py: 1 bytes"): self.assertIsNone(k(c), c)
    def test_every_listed_script_exists_and_every_script_is_listed(self):
        t = self.rc.tools; here = os.path.join(ROOT, "ScanAndFix")
        for n, (_, argv, _) in t.MORE.items(): self.assertTrue(os.path.isfile(os.path.join(here, argv[1])), f"{n}: {argv[1]} is gone")
        for trip in t.TRIPS:
            for argv in list(trip.fix) + list(trip.undo or []): self.assertTrue(os.path.isfile(os.path.join(here, *argv[1].split("/"))), f"{trip.name}: {argv[1]} is gone")
    def test_the_workflow_only_reads(self):
        y = self.rc.tools.read(os.path.join(ROOT, ".github", "workflows", "real-check.yml"))
        self.assertIn("permissions:\n  contents: read\n", y); self.assertNotIn("secrets.", y); self.assertNotIn("write", y.replace("writes", ""))

def tool(name):
    """A fresh copy of one of the stick's tools."""
    here = os.path.join(ROOT, "ScanAndFix"); f = os.path.join(here, *name.split("/"))
    with mock.patch.object(sys, "path", [here, os.path.dirname(f)] + sys.path), mock.patch.object(sys, "argv", [name]):
        sp = importlib.util.spec_from_file_location("shown_" + os.path.basename(name)[:-3], f); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m
def heard(fn, *a):
    o = io.StringIO()
    with contextlib.redirect_stdout(o): r = fn(*a)
    return r, o.getvalue()

class Shown(unittest.TestCase):
    """Faults the first run on real machines showed (24 December 2026). The lines quoted are from its logs."""
    def setUp(self): d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup); self.d = d.name

    def test_a_busy_indexer_is_only_restarted_when_it_is_stuck(self):
        # Macs that had just started: Fix restarted Spotlight, and the processor went from 25% to 78% busy
        S = tool("slowpc.py")
        for hours, fix in ((0.1, None), (9, "indexer")):
            t = iter([hours * 3600, hours * 3600 + 5]); S.CAUSES.clear(); S.SAMPLED.clear()
            with mock.patch.multiple(S, OS="Darwin", SAMPLE=0.01, cpu_times=lambda: {5: (next(t), "mds_stores")}): _, o = heard(lambda: (S.step_cpu(), S.step_indexing()))
            self.assertEqual([c[3] for c in S.CAUSES if "indexing" in c[1]], [fix], o); self.assertEqual("looks stuck" in o, bool(fix), o)
    def test_a_slow_start_is_not_called_reasonable(self):
        S = tool("slowpc.py"); say = lambda total: (lambda c, *a, **k: f"Startup finished in 1.2s (kernel) + 9s (userspace) = {total} \n" if c == ["systemd-analyze"] else "")
        for total, fine in (("1min 38.631s", False), ("21.5s", True)):
            with mock.patch.multiple(S, OS="Linux", run=say(total)): self.assertEqual("start-up is reasonable" in heard(S.step_startup)[1], fine)

    def test_undo_takes_its_own_empty_folder_away(self):
        C = tool("startupcleaner.py"); agents = os.path.join(self.d, "Library/LaunchAgents"); aside = agents + " (disabled by Unbrick)"
        for other in (False, True):
            os.makedirs(agents, exist_ok=True); os.makedirs(aside, exist_ok=True); open(os.path.join(aside, "a.plist"), "w").close()
            if other: open(os.path.join(aside, "mine.plist"), "w").close()
            rec = [[{"type": "mac-agent", "from": os.path.join(aside, "a.plist"), "to": os.path.join(agents, "a.plist")}]]
            with mock.patch.multiple(C, load_undo=lambda n: rec[0], save_undo=lambda n, x: rec.__setitem__(0, x), run=lambda *a, **k: ""): r, o = heard(C.undo_all)
            self.assertEqual((r, rec[0]), (0, []), o); self.assertTrue(os.path.exists(os.path.join(agents, "a.plist"))); self.assertEqual(os.path.exists(aside), other); os.remove(os.path.join(agents, "a.plist"))

    def test_sound_fix_can_be_undone(self):
        A = tool("audiodoctor.py"); mac = {"output volume": 0, "input volume": 0, "output muted": "true"}; notes = {}
        def run(c, *a, **k):
            if c[0] != "osascript": return "123"
            m = re.match(r"set volume (output volume|input volume|output muted) (\w+)", c[2])
            if m: mac[m.group(1)] = m.group(2)
            return ", ".join(f"{k}:{v}" for k, v in mac.items())
        page = [{"_items": [{"_name": "Speakers", "coreaudio_default_audio_output_device": "spaudio_yes", "coreaudio_default_audio_input_device": "spaudio_yes"}]}]
        with mock.patch.multiple(A, OS="Darwin", run=run, mac_page=lambda p: page, wants_fix=lambda: True, restart=lambda n: True, this_pc=lambda: "pc", load_undo=lambda n: notes.get(n, []), save_undo=notes.__setitem__):
            heard(A.mac); self.assertEqual(mac, {"output volume": "50", "input volume": "75", "output muted": "false"})
            r, o = heard(A.undo); self.assertEqual((r, mac), (0, {"output volume": "0", "input volume": "0", "output muted": "true"}), o); self.assertEqual(notes, {"audio-pc": []}); self.assertIn("Nothing to undo", heard(A.undo)[1])
            mac["output volume"] = "30"; notes["audio-pc"] = {"out": 0}
            with mock.patch.object(A, "run", lambda *a, **k: "output volume:30"): r, o = heard(A.undo)
            self.assertEqual((r, notes["audio-pc"]), (2, {"out": 0}), o)
        gui = tool("gui.py"); self.assertEqual(gui.tool_cmd("audio", "undo", {})[0][2:], ["undo"])

    def test_part_of_facetime_running_is_not_facetime(self):
        M = tool("meetingroom.py")       # "Video apps running now: FaceTime", on a Mac nobody was using
        idle = "/System/Applications/FaceTime.app/Contents/PlugIns/FaceTimeNotificationExtension.appex/Contents/MacOS/FaceTimeNotificationExtension\n/usr/libexec/facetime\n"
        self.assertEqual(M.busy_procs(M.programs(idle)), []); self.assertEqual(M.busy_procs(M.programs(idle + "/System/Applications/FaceTime.app/Contents/MacOS/FaceTime\n")), ["FaceTime"])
        self.assertEqual(M.busy_procs(M.programs("/Applications/zoom.us.app/Contents/MacOS/zoom.us\n/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")), ["Zoom", "Chrome"])
    def test_no_camera_is_not_no_answer(self):
        M = tool("meetingroom.py")       # "Windows didn't answer", on a PC that had answered: it has no camera and no sound
        with mock.patch.multiple(M, ps_json=lambda *a: [{"Devs": [], "webcam": [], "microphone": [], "Procs": "explorer"}], CACHES_WIN=[]): o = heard(M.windows)[1]
        self.assertIn("no camera found", o); self.assertIn("no speakers or microphone found", o); self.assertNotIn("didn't answer", o)

    def test_sysmain_goes_back_too(self):
        M = tool("morememory.py"); notes = {}; asked = []
        def ps(s, t=0): asked.append(s); return "Disabled" if "SysMain" in s else "True" if "Enable" in " ".join(asked[-2:]) else "False"
        state = [{"total": 8000000, "free": 5000000, "on": "False", "sysmain": "Disabled", "pagefile": 1}]
        with mock.patch.multiple(M, ps=ps, ps_json=lambda s, t=0: state, wants_fix=lambda: True, this_pc=lambda: "pc", load_undo=lambda n: notes.get(n, []), save_undo=notes.__setitem__):
            heard(M.windows); self.assertEqual(notes["morememory-pc"], ["windows-compression", "sysmain-disabled"])
            self.assertEqual(heard(M.windows_undo)[0], 0); self.assertTrue(any("Set-Service SysMain -StartupType Disabled" in a for a in asked)); self.assertEqual(notes["morememory-pc"], [])

    def test_unlocking_works_where_files_have_no_owner_to_set(self):
        U = tool("unlock.py"); home, vault = os.path.join(self.d, "home"), os.path.join(self.d, "stick", "Vault", "pc"); os.makedirs(home); os.makedirs(vault)
        good = {"a.pdf": b"%PDF-1.4 " + bytes(range(256)) * 16, "b.txt": b"hello text\n" * 2000}; key = b"weak-key"        # Windows: "unlocking stopped unexpectedly (AttributeError)", each time
        for n, b in good.items():
            with open(os.path.join(home, n + ".locked"), "wb") as f: f.write(bytes(x ^ key[i % len(key)] for i, x in enumerate(b)))
        with open(os.path.join(vault, "a.pdf"), "wb") as f: f.write(good["a.pdf"])
        chown = getattr(os, "chown", None)
        if chown: del os.chown
        try: r, o = heard(U.main, os.path.join(self.d, "stick"), [home])
        finally:
            if chown: os.chown = chown
        self.assertEqual(r, 0, o)
        for n, b in good.items():
            with open(os.path.join(home, n), "rb") as f: self.assertEqual(f.read(), b)

    def test_the_pcs_own_serial_port_is_not_a_usb_device(self):
        # "Trying COM2 ... a USB device was found, but it didn't answer like a 3D printer", on a PC with nothing plugged in
        import contextlib as c, ctypes, types
        tree = {"": ["PNP0501", "PNP0C0F", "VEN_X&DEV_0501"], "PNP0501": ["0"], "VEN_X&DEV_0501": ["1"]}; port = {"PNP0501\\0": "COM2", "VEN_X&DEV_0501\\1": "COM1"}
        rel = lambda path: path.split("ACPI", 1)[1].strip("\\")
        fake = types.SimpleNamespace(HKEY_LOCAL_MACHINE=0, OpenKey=lambda h, path: c.nullcontext(rel(path)), QueryInfoKey=lambda k: (len(tree.get(k, [])), 0, 0), EnumKey=lambda k, i: tree[k][i],
                                     QueryValueEx=lambda k, n: (port[k.replace("\\Device Parameters", "")], 1))
        dos = types.SimpleNamespace(kernel32=types.SimpleNamespace(QueryDosDeviceW=lambda n, b, z: n in ("COM1", "COM2", "COM5")))
        P = tool("printerdoctor.py"); D = tool("cardoctor.py")
        with mock.patch.dict(sys.modules, {"winreg": fake, "printerdoctor": P}), mock.patch.object(ctypes, "windll", dos, create=True):
            with mock.patch.object(P, "OS", "Windows"): self.assertEqual(P.candidate_ports(), ["COM5"])
            with mock.patch.object(D, "OS", "Windows"): self.assertEqual(D.candidate_ports(), ["COM5"])

    def test_blank_memory_labels_and_a_lookalike_name(self):
        H = tool("hwdetective.py")       # "None M0001: 1 GB MHz Microsoft Corporation None"
        row = {"DeviceLocator": "M0001", "BankLabel": "None", "Capacity": 2**30, "Speed": None, "Manufacturer": "Microsoft Corporation", "PartNumber": "None"}
        with mock.patch.multiple(H, OS="Windows", ps_json=lambda *a: [row]): o = heard(H.memory_slots)[1]
        self.assertIn("M0001: 1 GB Microsoft Corporation\n", o); self.assertNotIn("None", o)
        with open(os.path.join(ROOT, "ScanAndFix", "touchboard.py"), encoding="utf-8") as f: rx = re.search(r"-match '(SMART\|[^']+)'", f.read()).group(1).replace("\\\\", "\\")
        self.assertFalse(re.search(rx, "VS Immersive Activate Helper", re.I)); self.assertTrue(re.search(rx, "ActivInspire v3", re.I))

    def test_the_window_fits_the_screen(self):
        import ctypes, types; gui = tool("gui.py")      # a 1024 x 768 screen: the window was 1180 x 780, with its buttons off the edge
        def windows(right, bottom, dpi):
            def area(a, b, r, c): r._obj.right, r._obj.bottom = right, bottom; return 1
            return types.SimpleNamespace(user32=types.SimpleNamespace(SystemParametersInfoW=area, GetDpiForSystem=lambda: dpi))
        for right, bottom, dpi, want in ((1024, 720, 96, (1008, 704)), (1366, 720, 96, (1180, 704)), (1920, 1020, 144, (1180, 664)), (2560, 1400, 96, (1180, 780)), (0, 0, 96, (1180, 780))):
            with mock.patch.object(gui, "OS", "Windows"), mock.patch.object(ctypes, "windll", windows(right, bottom, dpi), create=True): self.assertEqual(gui.window_size(None), want)
        size = types.SimpleNamespace(width=1280, height=706); screen = types.SimpleNamespace(visibleFrame=lambda: types.SimpleNamespace(size=size))
        with mock.patch.object(gui, "OS", "Darwin"), mock.patch.dict(sys.modules, {"AppKit": types.SimpleNamespace(NSScreen=types.SimpleNamespace(mainScreen=lambda: screen))}): self.assertEqual(gui.window_size(None), (1180, 658))
        with mock.patch.object(gui, "OS", "Linux"): self.assertEqual(gui.window_size(types.SimpleNamespace(screens=[])), (1180, 780))

    @unittest.skipIf(sys.platform == "win32", "a Linux tool")
    def test_a_database_that_is_switched_off_is_left_alone(self):
        S = tool("fixers/selfhosted/selfhosted.py"); c = dict(ver="18", name="main", port="5432", status="down", owner="postgres", datadir=self.d, log=None, unit="postgresql@18-main")
        for parent, off in (("disabled", True), ("enabled", False)):
            props = lambda u, *n: {"UnitFileState": parent if u == "postgresql.service" else "enabled-runtime", "ActiveState": "inactive"}
            with mock.patch.multiple(S, uprops=props, MODE="scan", stopped_cleanly=lambda u: False, journal=lambda *a: ""): o = heard(S.fix_postgres, c)[1]
            self.assertEqual("switched off on this computer" in o, off, o); self.assertEqual("PROBLEM" in o, not off, o)

    @unittest.skipUnless(sys.platform.startswith("linux"), "a Linux tool")
    def test_looking_at_activerepair_needs_no_password(self):
        for n, body in (("id", "echo 1000"), ("sudo", "echo ASKED"), ("systemctl", "exit 3"), ("findmnt", ""), ("swapon", ""), ("vcgencmd", "")):
            f = os.path.join(self.d, n)
            with open(f, "w") as h: h.write("#!/bin/sh\n" + body + "\n")
            os.chmod(f, 0o755)
        import subprocess
        go = lambda a: subprocess.run(["bash", os.path.join(ROOT, "ScanAndFix", "activerepair.sh"), a], env=dict(os.environ, PATH=self.d + ":" + os.environ["PATH"]), capture_output=True, text=True)
        r = go("status"); self.assertEqual(r.returncode, 0, r.stderr); self.assertIn("ActiveRepair: off", r.stdout); self.assertNotIn("ASKED", r.stdout); self.assertIn("ASKED", go("on").stdout)

if __name__ == "__main__": unittest.main()
