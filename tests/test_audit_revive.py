#!/usr/bin/env python3
"""Bug-hunt tests for the "revive" tools: every one failed before its fix.  python3 tests/test_audit_revive.py
Stand-in commands and temp folders only: nothing on this computer is changed."""
import contextlib, io, json, os, stat, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
ROOT = Path(__file__).resolve().parent.parent
os.environ["UNBRICK_STICK"] = tempfile.mkdtemp(); os.environ["MODE"] = "scan"
sys.path.insert(0, str(ROOT / "ScanAndFix"))
import audiodoctor as A, batterydoctor as BD, btdoctor as BT, displaydoctor as D, louder as L, morememory as M, peripherals as P, revive as R, slowpc as S, startupcleaner as C

def out(f, *a):
    b = io.StringIO()
    with contextlib.redirect_stdout(b): rc = f(*a)
    return rc, b.getvalue()

class Base(unittest.TestCase):
    def setUp(self):
        self.stick = tempfile.mkdtemp(); self.home = tempfile.mkdtemp(prefix="Zoë B ")
        for m in (A, BD, BT, D): m.UNCHECKED.clear(); m.PROBLEMS.clear()
        P.PROBLEMS.clear(); P.UNREAD.clear()
        for l in (S.CAUSES, S.SKIPPED, S.STARTUP): l.clear()
        S.SAMPLED.clear()
        import doctorkit
        for p in (mock.patch.object(S, "STICK", self.stick), mock.patch.object(doctorkit, "STICK", self.stick), mock.patch.object(S, "HOME", self.home), mock.patch.object(S, "_PC", "aaaa1111"),
                  mock.patch.object(P, "REPORTS", self.stick), mock.patch.object(P, "LOG", self.stick + "/p.log"), mock.patch.object(P, "UNDO", self.stick + "/p-undo.json"), mock.patch.object(P, "OLD_UNDO", self.stick + "/old.json")):
            p.start(); self.addCleanup(p.stop)

class Slow(Base):
    def memory(self, pressure):
        with mock.patch.object(S, "OS", "Darwin"), mock.patch.object(S, "run", lambda c, t=0: {"sysctl": "17179869184" if "hw.memsize" in c else "total = 2048,00M  used = 1,00M", "memory_pressure": pressure}.get(c[0], "")): out(S.step_memory)
    def test_unread_memory_is_not_a_full_memory(self):
        self.memory(""); self.assertEqual(S.CAUSES, []); self.assertTrue(S.SKIPPED)
        self.memory("System-wide memory free percentage: 3%"); self.assertEqual(len(S.CAUSES), 1)
    def test_processor_time_with_a_comma(self):
        with mock.patch.object(S, "OS", "Darwin"), mock.patch.object(S, "run", lambda c, t=0: "  12   3:04,50 /usr/bin/thing\n"): self.assertEqual(S.cpu_times(), {12: (184.5, "thing")})
    def test_no_processor_reading_is_not_all_clear(self):
        with mock.patch.object(S, "cpu_times", lambda: {}), mock.patch.object(S, "SAMPLE", 0): text = out(S.step_cpu)[1]
        self.assertNotIn("ok:", text); self.assertTrue(S.SKIPPED)
    def test_big_disk_with_plenty_free(self):
        for free, n in ((190e9, 0), (4e9, 1), (45e9, 1)):
            S.CAUSES.clear()
            with mock.patch.object(S.shutil, "disk_usage", lambda p: mock.Mock(free=free, total=4000e9)): out(S.step_space)
            self.assertEqual(len(S.CAUSES), n, free)
    def disk(self, rc, text):
        S.CAUSES.clear(); S.SKIPPED.clear()
        with mock.patch.object(S.subprocess, "run", lambda *a, **k: mock.Mock(stdout=text, returncode=rc)): return out(S.disk_health)
    def test_disk_health_verdicts(self):
        self.assertTrue(self.disk(1, "Something unexpected went wrong. Nothing on the failing drive was changed.")[0]); self.assertEqual(S.CAUSES, []); self.assertTrue(S.SKIPPED)   # a crash was reported as a failing disk
        self.assertNotIn("ok:", self.disk(0, "  Couldn't tell how healthy the drives are.")[1])
        drives = lambda *g: "text\n" + json.dumps({"disks": [{"name": f"sd{c}", "desc": "1 TB", "system": False, "grade": x, "reasons": ["it lost data"], "cable": x == "cable"} for c, x in zip("ab", g)]}) + "\n"
        self.assertIn("ok:", self.disk(0, drives("healthy", "healthy"))[1]); self.assertNotIn("ok:", self.disk(0, drives("healthy", "unknown"))[1])
        self.assertFalse(self.disk(3, drives("failing", "healthy"))[0]); self.assertIn("sda (1 TB) is failing: it lost data", S.CAUSES[0][1])
        self.assertFalse(self.disk(3, drives("cable"))[0]); self.assertIn("cable", S.CAUSES[0][1]); self.assertFalse(self.disk(3, "no list")[0]); self.assertEqual(len(S.CAUSES), 1)
    def test_a_failing_disk_is_not_written_to(self):
        with mock.patch.object(S, "disk_health", lambda: False), mock.patch.object(S.os, "urandom", side_effect=AssertionError("wrote")): self.assertIn("skipped", out(S.step_speed)[1])
    def test_background_jobs_are_not_blamed_for_the_start(self):
        with mock.patch.object(S, "OS", "Linux"), mock.patch.object(S, "run", lambda c, t=0: "2min 3.0s apt-daily-upgrade.service\n40.0s dev-sda1.device\n35.1s fstrim.service\n" if "blame" in c else ""): out(S.step_startup)
        self.assertEqual(S.CAUSES, [])
    def agents(self, *names):
        d = Path(self.home, "Library/LaunchAgents"); d.mkdir(parents=True); import plistlib
        for label, prog in names: (d / f"{label}.plist").write_bytes(plistlib.dumps({"Label": label, "ProgramArguments": [prog]}))
        run = lambda c, t=0: "{ sec = 1, usec = 0 }" if "kern.boottime" in c else "\n" if c[0] == "osascript" else ""
        with mock.patch.object(S, "OS", "Darwin"), mock.patch.object(S, "run", run), mock.patch.object(S.time, "time", lambda: 1000.0), mock.patch.object(S, "cpu_times", lambda: {i: (900.0, os.path.basename(p)) for i, (_, p) in enumerate(names)}), \
             mock.patch.object(S.glob, "glob", lambda p, g=S.glob.glob: g(p) if self.home in p else []):
            out(S.step_startup)
            if not S.STARTUP: return d, None
            undo = []; out(S.fix_startup, undo); return d, undo
    def test_own_scripts_backup_and_protection_stay_on(self):
        d, undo = self.agents(("com.me.nightly", "/bin/bash"), ("com.backblaze.bzbmenu", "/x/bzbmenu"), ("com.sophos.agent", "/x/SophosAgent"))
        self.assertIsNone(undo); self.assertEqual(len(list(d.iterdir())), 3)
    def test_a_junk_helper_goes_off_and_comes_back(self):
        d, undo = self.agents(("com.junk.helper", "/x/junkhelper"),); self.assertEqual(list(d.iterdir()), []); self.assertEqual(len(S.load_undo()), 1)
        with mock.patch.object(S, "run", lambda c, t=0: ""): rc, _ = out(S.do_undo)
        self.assertEqual(rc, 0); self.assertTrue((d / "com.junk.helper.plist").is_file())
    def reg(self, works):
        store = {}; calls = []
        def ps(s, t=0):
            calls.append(s)
            if "Set-ItemProperty" in s and works: store["v"] = "AwAAAAAAAAAAAAAA"
            if "Remove-ItemProperty" in s: store.clear()
            return store.get("v", "") if "ToBase64String" in s else ""
        with mock.patch.object(S, "OS", "Windows"), mock.patch.object(S, "ps", ps):
            S.STARTUP[:] = [{"Hive": "HKCU", "Name": "It's Junk"}]; undo = []; text = out(S.fix_startup, undo)[1]; und = out(S.do_undo)
        return text, calls, und
    def test_windows_startup_switch(self):
        text, calls, und = self.reg(True); self.assertIn("FIXED", text); self.assertEqual(und[0], 0)
        self.assertTrue(all(r"HKCU:\Software" in c for c in calls)); self.assertTrue(all("Test-Path" in c for c in calls if "New-Item " in c))   # -Force on an existing key empties it
        text, _, und = self.reg(False); self.assertNotIn("FIXED", text); self.assertIn("Nothing to undo", und[1])
    def test_undo_is_for_this_computer_only(self):
        S.save_undo([{"kind": "mac-agent", "from": "/a", "to": "/b"}])
        with mock.patch.object(S, "_PC", "bbbb2222"): self.assertIn("Nothing to undo", out(S.do_undo)[1])
        self.assertEqual(len(S.load_undo()), 1)
    def test_presets_are_not_antivirus(self):
        with mock.patch.object(S, "OS", "Darwin"), mock.patch.object(S.os.path, "isdir", lambda p: True), mock.patch.object(S.os, "listdir", lambda r: ["Presets.app", "Avast.app"]): out(S.step_av)
        self.assertEqual(S.CAUSES, [])
    def test_offline_mac_is_not_up_to_date(self):
        for o, n in (("Can't connect", 1), ("Finding...\nNo new software available.", 0)):
            S.SKIPPED.clear()
            with mock.patch.object(S, "OS", "Darwin"), mock.patch.object(S, "run", lambda c, t=0: o): text = out(S.step_updates)[1]
            self.assertEqual(len(S.SKIPPED), n); self.assertEqual("up to date" in text, not n)
    def test_indexer_fixed_only_if_it_was(self):
        for ok in (True, False):
            with mock.patch.object(S, "OS", "Windows"), mock.patch.object(S, "did", lambda c, t=0: ok): self.assertEqual("FIXED" in out(S.fix_indexer, [])[1], ok)
    def test_finding_something_is_not_a_crash(self):
        with mock.patch.object(S, "MODE", "scan"), mock.patch.object(sys, "argv", ["slowpc.py"]), mock.patch.multiple(S, **{n: (lambda: None) for n in ("ask_ahead", "step_memory", "step_space", "step_speed", "step_heat", "step_startup", "step_browsers", "step_updates", "step_indexing", "step_av")}), \
             mock.patch.object(S, "step_cpu", lambda: S.cause(50, "x", "y")): self.assertEqual(out(S.main)[0], 0)

class Startup(Base):
    def test_exact_name_wins(self):
        items = [("LaunchAgent (yours)", "Zoom", "/z"), ("LaunchAgent (yours)", "ZoomUpdater", "/u")]
        with mock.patch.object(C, "OS", "Darwin"), mock.patch.object(C, "mac_items", lambda: items), mock.patch.object(C, "switch_off", lambda *a: True): self.assertIn("switched off Zoom ", out(C.disable, "zoom")[1])
    def mac(self, path, can_delete=True):
        st = {"here": True}; calls = []
        def run(c, t=0):
            calls.append(c[-1])
            if "get the path" in c[-1]: return path if st["here"] else ""
            if "delete" in c[-1] and can_delete: st["here"] = False
            if "make login item" in c[-1]: st["here"] = True
            return "true\n" if "hidden of" in c[-1] else ""
        with mock.patch.object(C, "OS", "Darwin"), mock.patch.object(C, "mac_items", lambda: [("Login Item", "App", None)]), mock.patch.object(C, "run", run): return out(C.disable, "App")[1], out(C.undo_all)[1], calls
    def test_login_items(self):
        text, und, calls = self.mac("/Applications/App.app\n"); self.assertIn("FIXED", text); self.assertIn("put back App", und); self.assertIn("hidden:true", "".join(calls))
        text, _, calls = self.mac(""); self.assertNotIn("FIXED", text); self.assertNotIn("delete", "".join(calls))   # no path = no way back
        text, und, _ = self.mac("/A.app\n", False); self.assertNotIn("FIXED", text); self.assertIn("Nothing to undo", und)
    def test_one_lost_item_does_not_block_the_others(self):
        d = Path(self.home); (d / "off").mkdir(); (d / "off/b.lnk").write_text("b")
        C.save_undo(C.undo_name(), [{"type": "move", "from": str(d / "off/b.lnk"), "to": str(d / "on/b.lnk")}, {"type": "move", "from": str(d / "off/gone"), "to": str(d / "on/gone")}])
        rc, _ = out(C.undo_all); self.assertEqual(rc, 2); self.assertEqual((d / "on/b.lnk").read_text(), "b"); self.assertEqual(len(C.load_undo(C.undo_name())), 1)
    def test_all_users_items_are_left_alone(self):
        with mock.patch.object(C, "OS", "Windows"), mock.patch.object(C, "win_items", lambda: [("Run key (all users)", "SecurityHealth", "HKLM|x")]), mock.patch.object(C, "ps", side_effect=AssertionError): self.assertIn("Task Manager", out(C.disable, "SecurityHealth")[1])

class Loud(Base):
    def linux(self, name, desc="Built-in", port="analog-output-speaker", there=True, old_pactl=False):
        st = {"v": 40}; sets = []
        def run(c, t=0):
            if "get-default-sink" in c: return "" if old_pactl else name + "\n"
            if "info" in c: return f"Default Sink: {name}\n"
            if "list" in c: return f"Sink #1\n\tName: {name}\n\tDescription: {desc}\n\tMute: no\n\tVolume: front-left: 1 / {st['v']}% / 0 dB,   front-right: 1 / {st['v']}% / 0 dB\n\tActive Port: {port}\n" if there else ""
            if "set-sink-volume" in c: sets.append(c[3:]); st["v"] = int(c[3].rstrip("%"))
            return ""
        with mock.patch.object(L, "run", run), mock.patch.object(L, "OS", "Linux"), mock.patch.object(L, "wants_fix", lambda: True), mock.patch.object(L.shutil, "which", lambda n: "/x"):
            text = out(L.main, [])[1]; there = there and name != "gone"; return text, sets, out(L.main, ["undo"])
    def test_only_built_in_speakers(self):
        for name, desc, port in (("alsa_output.usb-HyperX_Cloud_II-00.analog-stereo", "HyperX Cloud II", "analog-output"), ("alsa_output.pci-0000_01_00.1.hdmi-stereo", "TV", "hdmi-output-0"), ("easyeffects_sink", "Easy Effects", ""), ("auto_null", "Dummy Output", ""),
                                 ("alsa_output.pci-0000_00_1f.3.analog-stereo", "Built-in", "analog-output-headphones")): self.assertEqual(self.linux(name, desc, port)[1], [], name)
    def test_boost_and_undo(self):
        for old in (False, True):
            text, sets, und = self.linux("alsa_output.pci-0000_00_1f.3.analog-stereo", old_pactl=old); self.assertIn("FIXED", text); self.assertEqual(sets, [["125%"], ["40%", "40%"]]); self.assertEqual(und[0], 0); self.assertIn("wears small speakers out", text)
    def test_undo_that_did_nothing_says_so(self):
        L.save_undo(L.undo_name(), {"sink": "x", "vols": [40], "muted": False})
        with mock.patch.object(L, "run", lambda c, t=0: ""), mock.patch.object(L, "OS", "Linux"): rc, text = out(L.main, ["undo"])
        self.assertEqual(rc, 2); self.assertNotIn("FIXED", text); self.assertTrue(L.load_undo(L.undo_name()))
    def test_windows_waits_for_headphones_to_go(self):
        d = tempfile.mkdtemp(); c = Path(d, "config.txt"); c.write_text("mine")
        ps = lambda s, t=0: d if "EqualizerAPO" in s else "Headphones (Realtek)" if "AudioEndpoint" in s else "3"
        with mock.patch.object(L, "OS", "Windows"), mock.patch.object(L, "ps", ps), mock.patch.object(L, "wants_fix", lambda: True): out(L.main, [])
        self.assertEqual(c.read_text(), "mine")
    def test_one_computers_settings_never_land_on_another(self):
        L.save_undo(L.undo_name(), {"apo": "x", "apo_old": "y"})
        with mock.patch.object(S, "_PC", "bbbb2222"): self.assertIn("Nothing to undo", out(L.main, ["undo"])[1])

class Memory(Base):
    def test_undo_never_switches_off_another_computers_compression(self):
        M.save_undo(M.undo_name(), ["windows-compression"])
        with mock.patch.object(S, "_PC", "bbbb2222"), mock.patch.object(M, "ps", side_effect=AssertionError): self.assertEqual(out(M.windows_undo)[0], 0)
    def test_zswap_without_swap_is_not_on(self):
        files = {"/proc/meminfo": "MemTotal: 8000000 kB", "/proc/swaps": "Filename Type Size Used Priority\n", "/sys/module/zswap/parameters/enabled": "Y"}
        with mock.patch.object(M, "read", lambda p: files.get(p, "")): self.assertNotIn("ok:", out(M.linux)[1])
    def test_a_crashed_step_is_not_a_success(self):
        with mock.patch.object(R, "RESCUE", False), mock.patch.object(R, "tool", lambda n, *a, mode=None: 1 if n == "morememory.py" else 0): self.assertEqual(out(R.main, [])[0], 2)
    def test_rescue_does_not_say_restart_when_it_is_still_broken(self):
        with mock.patch.object(R, "RESCUE", True), mock.patch.object(R, "tool", lambda n, *a, mode=None: 1 if n == "bootdoctor.py" else 0): self.assertNotIn("take the stick out", out(R.main, [])[1])

class Doctors(Base):
    def test_nothing_read_is_not_all_clear(self):
        for m, f in ((A, A.mac), (A, A.lin), (A, A.win), (D, D.mac), (D, D.win), (BT, BT.win), (BD, BD.lin)):
            m.UNCHECKED.clear(); m.PROBLEMS.clear()
            with mock.patch.object(m, "run", lambda c, t=0: "1" if c[0] == "pgrep" else ""), mock.patch.object(m, "ps_json", lambda s, t=0: []), mock.patch.object(BD, "POWER", "/nowhere"): out(f); text = out(m.finish)[1]
            self.assertNotIn("no problems found", text, f"{m.__name__}.{f.__name__}"); self.assertIn("isn't an all-clear", text, f"{m.__name__}.{f.__name__}")
    def test_a_refused_restart_is_not_fixed(self):
        for m in (A, BT):
            with mock.patch.object(m, "wants_fix", lambda: True), mock.patch.object(m, "ps", lambda s, t=0: ""), mock.patch.object(m, "ps_json", lambda s, t=0: [{"Name": "Audiosrv", "Status": 4}]): self.assertNotIn("FIXED", out(m.win)[1])
    def test_old_battery_report_from_another_laptop(self):
        import doctorkit; f = Path(doctorkit.reports_dir(), "battery-report.html"); f.write_text("<td>DESIGN CAPACITY</td><td>50,000 mWh</td><td>FULL CHARGE CAPACITY</td><td>20,000 mWh</td>")
        with mock.patch.object(BD, "run", lambda c, t=0: ""): self.assertNotIn("Health", out(BD.win)[1])
    def test_battery_numbers_with_spaces(self):
        import doctorkit; f = Path(doctorkit.reports_dir(), "battery-report.html")
        def run(c, t=0): f.write_text("<td>DESIGN CAPACITY</td><td>50\u00a0000 mWh</td><td>FULL CHARGE CAPACITY</td><td>30\u00a0000 mWh</td>", encoding="utf-8"); return ""
        with mock.patch.object(BD, "run", run), mock.patch.object(BD, "ps_json", lambda s, t=0: []), mock.patch.object(BD, "ps", lambda s, t=0: ""): self.assertIn("Health: 60%", out(BD.win)[1])
    def test_macbook_air_charger_is_fine(self):
        for watts, bad in ((29, 0), (12, 1)):
            BD.PROBLEMS.clear(); io_ = f'"DesignCapacity" = 5000\n"AppleRawMaxCapacity" = 4900\n"AdapterDetails" = {{"Watts"={watts},"Current"=1}}\n'
            with mock.patch.object(BD, "run", lambda c, t=0: io_ if c[0] == "ioreg" else ""), mock.patch.object(BD, "mac_page", lambda k: [{"sppower_battery_health_info": {"sppower_battery_health": "Good"}}]): out(BD.mac)
            self.assertEqual(len(BD.PROBLEMS), bad)
    def test_sharp_screens_are_not_called_blurry(self):
        scr = lambda n, real, ui, **k: {"_name": n, "_spdisplays_pixels": real, "_spdisplays_resolution": ui + " @ 60.00Hz", **k}
        page = [{"spdisplays_ndrvs": [scr("LG 1080", "1920 x 1080", "1920 x 1080"), scr("Dell 4K", "3840 x 2160", "1920 x 1080"), scr("Skärm", "3024 x 1964", "1800 x 1169", spdisplays_connection_type="spdisplays_internal", spdisplays_pixelresolution="spdisplays_3024x1964Retina")]}]
        with mock.patch.object(D, "run", lambda c, t=0: ""), mock.patch.object(D, "mac_page", lambda k: page): text = out(D.mac)[1]
        self.assertEqual(D.PROBLEMS, []); self.assertIn("LG 1080, Dell 4K\n", text)

class Periph(Base):
    def linux(self, fix=True, **cmds):
        did = []
        def run(c, t=0, name=None): return cmds.get((name or c[0]).replace("-", "_"), "")
        with mock.patch.object(P, "run", run), mock.patch.object(P, "act", lambda c, t=0: did.append(c) or True), mock.patch.object(P, "have", lambda t: t != "bluetoothctl"), mock.patch.dict(os.environ, {"DISPLAY": ":9"}): text = out(P.linux, fix)[1]
        return text, did
    SOUND = dict(pactl_info="Default Sink: spk\n", pactl_sinks="1\tspk\tx\n2\thdmi\tx\n", pactl_mute="Mute: no", pactl_vol="50%")
    def test_old_pactl_keeps_the_chosen_speaker(self):
        self.assertFalse([c for c in self.linux(**self.SOUND)[1] if "set-default-sink" in c])
    def test_no_sound_card_is_not_fixed(self):
        text, did = self.linux(pactl_info="x", pactl_sinks="0\tauto_null\tx\n", pactl_default="auto_null"); self.assertNotIn("sound now goes to", text); self.assertFalse([c for c in did if "restart" in c])
    def test_screen_layout_is_kept(self):
        xr = "eDP-1 connected (normal left)\nHDMI-1 connected primary 1920x1080+0+0 (normal\nDP-1 connected (normal left inverted)\nDP-2 disconnected (normal)\n"
        text, did = self.linux(xrandr=xr); self.assertEqual([c for c in did if c[0] == "xrandr"], [["xrandr", "--output", "DP-1", "--auto"]]); self.assertEqual(P.load_undo()[-1]["output"], "DP-1")
    def test_usb_retry_is_not_a_fault(self):
        self.linux(dmesg="usb 1-1: device descriptor read/64, error -71\n"); self.assertFalse([p for p in P.PROBLEMS if "USB port" in p]); P.PROBLEMS.clear()
        self.linux(dmesg="usb usb1-port1: unable to enumerate USB device\n" * 3); self.assertEqual(len([p for p in P.PROBLEMS if "USB port" in p]), 1)
    def test_windows_leaves_switched_off_devices_and_the_screen_alone(self):
        errs = [{"Name": "Webcam", "PNPClass": "Camera", "ConfigManagerErrorCode": 22, "PNPDeviceID": "A"}, {"Name": "GPU", "PNPClass": "Display", "ConfigManagerErrorCode": 43, "PNPDeviceID": "B"}, {"Name": "Dongle", "PNPClass": "USB", "ConfigManagerErrorCode": 43, "PNPDeviceID": "C"}]; did = []
        ps = lambda s, t=0, name=None: json.dumps(errs) + "\nDONE" if name == "pnp-errors" else ""
        with mock.patch.object(P, "ps", ps), mock.patch.object(P, "act", lambda c, t=0: did.append(" ".join(c)) or True): out(P.windows, True)
        dev = [c for c in did if "PnpDevice" in c]; self.assertEqual(len(dev), 1); self.assertIn("'C'", dev[0])
    def test_windows_that_did_not_answer(self):
        with mock.patch.object(P, "ps", lambda s, t=0, name=None: ""): text = out(P.windows, False)[1]
        self.assertNotIn("every device reports OK", text); self.assertNotIn("no keyboard seen", text)
    def test_mac_hardware_is_not_blamed_for_an_unread_page(self):
        with mock.patch.object(P, "run", lambda c, t=0, name=None: "InternalBattery" if name == "pmset" else ""): text = out(P.mac, False)[1]
        self.assertEqual(P.PROBLEMS, []); self.assertNotIn("hardware fault", text)
    def test_undo_keeps_what_it_could_not_put_back(self):
        P.remember("mac_volume", muted=True, level=None); P.remember("pa_mute", sink="s"); did = []
        with mock.patch.object(P, "act", lambda c, t=0: did.append(c) or c[0] == "osascript"): rc, _ = out(P.undo)
        self.assertEqual(rc, 2); self.assertEqual([e["kind"] for e in P.load_undo()], ["pa_mute"]); self.assertNotIn("output volume 0", str(did))

class Zram(Base):
    def test_a_name_windows_cannot_print(self):
        for f in ("displaydoctor.py", "startupcleaner.py", "peripherals.py"):
            r = subprocess.run([sys.executable, str(ROOT / "ScanAndFix" / f), "undo" if f != "displaydoctor.py" else ""], capture_output=True, text=True, timeout=40, env={**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONDONTWRITEBYTECODE": "1", "MODE": "scan"}); self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('reconfigure(errors="replace")', (ROOT / "ScanAndFix" / f).read_text(encoding="utf-8"))

if __name__ == "__main__": unittest.main()
