#!/usr/bin/env python3
"""Round two for the slow-computer, start-up, sound, screen, Bluetooth, battery and peripheral doctors: python3 tests/test_round2_speed.py"""
import contextlib, io, json, os, plistlib, re, shutil, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock
ROOT = Path(__file__).resolve().parents[1]; SF = str(ROOT / "ScanAndFix"); sys.path.insert(0, SF); sys.dont_write_bytecode = True
import audiodoctor as A, batterydoctor as BD, btdoctor as BT, displaydoctor as D, doctorkit as K, peripherals as P, slowpc as S, startupcleaner as C

def out(f, *a):
    b = io.StringIO()
    with contextlib.redirect_stdout(b): rc = f(*a)
    return rc, b.getvalue()
def last(text): return [l for l in text.splitlines() if l.strip()][-1]

class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d, True)
        for l in (K.PROBLEMS, K.TODO, K.DONE, K.CURED, K.UNCHECKED, K._AHEAD, P.PROBLEMS, P.UNSEEN, P.FIXES, P.UNREAD, S.CAUSES, S.SKIPPED, S.NOTES, S.STARTUP, S.SAMPLED, S.SAMPLED_MEM): l.clear()
        for m, n, v in ((K, "STICK", self.d), (S, "STICK", self.d), (S, "HOME", self.d), (S, "_PC", "aaaa1111"), (P, "LOG", self.d + "/p.log"), (P, "UNDO", self.d + "/p.json"), (P, "OLD_UNDO", self.d + "/old.json")):
            p = mock.patch.object(m, n, v); p.start(); self.addCleanup(p.stop)

class AsAdmin(Base):
    """In the app these tools run as admin: they must look at the person's things, not root's."""
    def admin(self, os_, uid="501"): return mock.patch.multiple(K, OS=os_, session=lambda u: {"DISPLAY": ":5"}), mock.patch.object(K.os, "geteuid", lambda: 0), mock.patch.dict(os.environ, {"UNBRICK_UID": uid})
    def test_mac_settings_are_the_persons(self):
        a, b, c = self.admin("Darwin")
        with a, b, c:
            self.assertEqual(K.personal(["defaults", "read", "x"]), ["launchctl", "asuser", "501", "sudo", "-n", "-H", "-u", "#501", "defaults", "read", "x"])
            self.assertEqual(K.personal(["pmset", "-g"]), ["pmset", "-g"]); ran = []
            Path(self.d, "a.plist").write_bytes(plistlib.dumps({"Label": "com.junk"}))
            with mock.patch.object(S, "OS", "Darwin"), mock.patch.object(S, "run", lambda c, t=0: ran.append(c)): out(S.switch_off_mac, (1, "com.junk", self.d + "/a.plist"), [])
            self.assertIn("gui/501/com.junk", ran[0]); self.assertEqual(ran[0][:3], ["launchctl", "asuser", "501"])   # it said gui/0: nothing was stopped
    def test_not_admin_changes_nothing(self):
        with mock.patch.object(K.os, "geteuid", lambda: 501), mock.patch.dict(os.environ, {"UNBRICK_UID": "501"}): self.assertEqual(K.personal(["pactl", "info"]), ["pactl", "info"])
    @unittest.skipUnless(hasattr(os, "geteuid") and os.geteuid() == 0 and shutil.which("runuser") and sys.platform == "linux", "needs root on Linux")
    def test_linux_really_runs_as_the_person(self):
        import pwd
        with mock.patch.dict(os.environ, {"UNBRICK_UID": str(pwd.getpwnam("nobody").pw_uid)}): o = subprocess.run(K.as_user(["env", "LC_ALL=C", "sh", "-c", "id -un; echo $XDG_RUNTIME_DIR"]), capture_output=True, text=True).stdout.split()
        self.assertEqual(o[0], "nobody"); self.assertTrue(o[1].startswith("/"))
    def test_home_is_the_persons(self):
        for m in ("doctorkit", "slowpc", "startupcleaner"):
            r = subprocess.run([sys.executable, "-c", f"import {m}; print({m}.HOME)"], cwd=SF, capture_output=True, text=True, env={**os.environ, "UNBRICK_HOME": "/Users/zoe", "PYTHONDONTWRITEBYTECODE": "1"}); self.assertEqual(r.stdout.strip(), "/Users/zoe", r.stderr)

class Ahead(Base):
    def test_side_by_side_and_only_once(self):
        t = time.time(); K.ahead(lambda c, n: time.sleep(0.3) or f"{c[0]}{n}", (["a"], 1), (["b"], 2), (["c"], 3)); self.assertEqual([K.asked([x]) for x in "abc"], ["a1", "b2", "c3"])
        self.assertLess(time.time() - t, 0.8); self.assertIsNone(K.asked(["a"]))
    def test_one_that_broke_is_asked_again(self):
        K.ahead(lambda c: 1 / 0, (["a"],)); self.assertIsNone(K.asked(["a"]))
    def test_every_windows_question_is_found_again(self):
        """Asked ahead under one text and looked up under another would silently ask everything twice."""
        seen = []
        def now(cmd, t=0, *more): seen.append(cmd[-1]); return ""
        with mock.patch.object(P, "run_now", now), mock.patch.object(P, "act", lambda *a: True): out(P.windows, False)
        self.assertEqual(len(seen), 7); self.assertEqual(len(set(seen)), 7); self.assertFalse(K._AHEAD); seen.clear()
        with mock.patch.object(S, "run_now", now), mock.patch.object(S, "OS", "Windows"), mock.patch.object(S, "DISKGUARD", "/none"): out(lambda: [f() for f in (S.ask_ahead, S.step_memory, S.step_startup, S.step_updates, S.step_av)])
        self.assertEqual(len(seen), 6); self.assertEqual(len(set(seen)), 6); self.assertTrue(all(s.startswith(K.PS_UTF8) for s in seen))   # "Müller" came back garbled: Fix wrote a wrong name and said FIXED

class SlowHonest(Base):
    def cpu(self, name, secs):
        n = iter((0, secs * 100))
        with mock.patch.object(S, "cpu_times", lambda: {9: (next(n), name)}), mock.patch.object(S, "SAMPLE", 0), mock.patch.object(S.time, "time", mock.Mock(side_effect=[0, 100])): return out(S.step_cpu)[1]
    def test_busy_defender_and_python_are_not_kept_quiet(self):
        t = self.cpu("MsMpEng", 2); self.assertIn("Defender", S.CAUSES[0][1]); self.assertIsNone(re.search(r"SLOWING IT DOWN: '(.+)' is using (\d+)%", t))   # lifesupport.py lowers the priority of what this matches
        S.CAUSES.clear(); t = self.cpu("python3", 2); self.assertTrue(re.search(r"SLOWING IT DOWN: '(.+)' is using (\d+)% of a processor core", t))
        S.CAUSES.clear(); self.assertIn("ok:", self.cpu("python3", 0.1))
    def test_waiting_updates_are_not_blamed(self):
        with mock.patch.object(S, "OS", "Darwin"), mock.patch.object(S, "run", lambda c, t=0: "* Label: macOS 15\n"): out(S.step_updates)
        self.assertEqual(S.CAUSES, []); self.assertEqual(len(S.NOTES), 1)
    def test_tabs_are_fine_while_memory_is_free(self):
        for free, n in ((60, 0), (12, 1), (None, 1)):
            S.CAUSES.clear(); S.SAMPLED_MEM[:] = [free] if free else []
            with mock.patch.object(S, "proc_mem", lambda: [("chrome", 2e8)] * 50): out(S.step_browsers)
            self.assertEqual(len(S.CAUSES), n, free)
    def test_no_start_up_record_is_not_fine(self):
        with mock.patch.object(S, "OS", "Windows"), mock.patch.object(S, "ps_json", lambda s, t=0: []): out(S.step_startup)
        self.assertTrue(S.SKIPPED)
    def test_malware_named_like_apple_is_looked_at(self):
        d = Path(self.d, "Library/LaunchAgents"); d.mkdir(parents=True); (d / "com.apple.fake.plist").write_bytes(plistlib.dumps({"Program": "/x/fake"}))
        self.assertIn("com.apple.fake", [a[0] for a in S.mac_agents()])
    def main(self, mode, **steps):
        steps = {**{n: (lambda: None) for n in ("ask_ahead", "step_cpu", "step_memory", "step_space", "step_speed", "step_heat", "step_startup", "step_browsers", "step_updates", "step_indexing", "step_av")}, **steps}
        with mock.patch.object(S, "MODE", mode), mock.patch.object(sys, "argv", ["slowpc.py"]), mock.patch.object(S.time, "sleep", lambda s: None), mock.patch.multiple(S, **steps): return out(S.main)[1]
    def test_the_last_line_is_the_answer(self):
        t = self.main("scan", step_cpu=lambda: S.cause(60, "small", "do b"), step_space=lambda: S.cause(90, "big", "do a")); self.assertTrue(last(t).startswith("RESULT:")); self.assertIn("big. What to do: do a", last(t))
        S.CAUSES.clear(); t = self.main("scan", step_updates=lambda: S.note("install the updates", "x")); self.assertIn("nothing is slowing", last(t)); self.assertIn("install the updates", last(t))
        S.NOTES.clear(); self.assertIn("isn't an all-clear", last(self.main("scan", step_av=lambda: S.skip("couldn't"))))
    def test_what_was_fixed_is_not_still_to_do(self):
        t = self.main("auto", step_indexing=lambda: S.CAUSES or S.cause(45, "stuck index", "x", "indexer"), step_cpu=lambda: None, fix_indexer=lambda u: S.CAUSES.append((0, "never", "", "indexer")) or 1)
        self.assertIn("1 thing fixed", last(t)); self.assertNotIn("stuck index", last(t))
    def test_undo_survives_a_stick_pulled_out(self):
        for save, load in ((S.save_undo, S.load_undo), (lambda x: K.save_undo("t", x), lambda: K.load_undo("t"))):
            save([{"a": 1}])
            with self.assertRaises(TypeError): save([{"a": object()}])   # stops halfway through writing
            self.assertEqual(load(), [{"a": 1}])

class Doctors(Base):
    def test_bluetooth_page_old_and_new(self):
        new = [{"controller_properties": {"controller_state": "attrib_off"}, "device_connected": [{"Mouse": {"device_batteryLevelMain": "7%"}}], "device_not_connected": [{"Pods": {}}]}]
        self.assertEqual(K.mac_bluetooth(new), (False, [("Mouse", True, 7), ("Pods", False, None)]))
        old = [{"local_device_title": {"general_power": "attrib_on"}, "device_title": [{"Keys": {"device_isconnected": "attrib_Yes"}}]}]
        self.assertEqual(K.mac_bluetooth(old), (True, [("Keys", True, None)])); self.assertEqual(K.mac_bluetooth(None), (None, [])); self.assertEqual(K.mac_bluetooth([{}])[0], None)
    def test_a_mac_in_another_language(self):
        """System Information's text is in the Mac's own language: only its JSON names things the same everywhere."""
        page = [{"_items": [{"_name": "Lautsprecher", "coreaudio_default_audio_output_device": "spaudio_yes"}, {"_name": "Mikrofon", "coreaudio_default_audio_input_device": "spaudio_yes"}]}]
        with mock.patch.object(A, "mac_page", lambda k: page), mock.patch.object(A, "run", lambda c, t=0: "output volume:40, input volume:50, output muted:false" if c[0] == "osascript" else "1"): t = out(A.mac)[1]
        self.assertIn("Lautsprecher", t); self.assertEqual(K.PROBLEMS, [])
        with mock.patch.object(A, "mac_page", lambda k: page[:0]), mock.patch.object(A, "run", lambda c, t=0: "1"): out(A.mac)
        self.assertFalse([p for p in K.PROBLEMS if "microphone" in p])   # a Mac mini has none: nothing is wrong
    def test_restarted_only_when_a_new_one_runs(self):
        for after, want in (("222", True), ("111", False), ("", False)):
            seen = iter(["111"]); clock = iter(range(99))
            with mock.patch.object(K, "sudo_ok", lambda c: True), mock.patch.object(K, "run", lambda c, t=0: next(seen, after)), mock.patch.object(K.time, "sleep", lambda s: None), mock.patch.object(K.time, "time", lambda: next(clock)): self.assertEqual(K.restart("x"), want)
    def test_summary_ends_with_the_next_step(self):
        out(K.problem, "a is off", "turn it on."); out(K.problem, "b is off", "turn b on."); self.assertIn("Start with: a is off. Turn it on.", last(out(K.summary)[1]))
        with mock.patch.object(K, "MODE", "auto"):
            out(K.fixed, "a", "a is off"); self.assertIn("Still to do: b is off", last(out(K.summary)[1])); out(K.fixed, "b", "b is off"); self.assertIn("2 things fixed, nothing else", last(out(K.summary)[1]))
    def test_two_batteries_and_what_keeps_it_awake(self):
        def run(c, t=0): Path(c[-1]).write_text("<td>DESIGN CAPACITY</td><td>23,530 mWh</td><td>23,480 mWh</td><td>FULL CHARGE CAPACITY</td><td>22,000 mWh</td><td>9,000 mWh</td>"); return ""
        req = "DISPLAY:\nKeine.\n\nSYSTEM:\n[DRIVER] Realtek Audio (HDAUDIO\\FUNC_01)\nEin Audiostream wird verwendet.\n[PROCESS] \\Device\\HarddiskVolume3\\Zoom\\Zoom.exe\n"
        with mock.patch.object(BD, "run", run), mock.patch.object(BD, "ps", lambda s, t=0: req), mock.patch.object(BD, "ps_json", lambda s, t=0: []): t = out(BD.win)[1]
        self.assertEqual(len(K.PROBLEMS), 1); self.assertIn("  Realtek Audio is keeping", t); self.assertIn("  Zoom.exe is keeping", t); self.assertNotIn("Keine", t)
    def test_linux_battery_files(self):
        b = Path(self.d, "BAT0"); b.mkdir(); m = Path(self.d, "hid"); m.mkdir(); (m / "type").write_text("Battery"); (m / "scope").write_text("Device")
        with mock.patch.object(BD, "POWER", self.d):
            self.assertEqual(out(BD.lin)[0], "none")   # a mouse isn't this computer's battery
            for k, v in dict(type="Battery", energy_full="20000000", energy_full_design="50000000", capacity="80", status="Discharging").items(): (b / k).write_text(v + "\n")
            t = out(BD.lin)[1]
        self.assertIn("Health: 40%", t); self.assertEqual(len(K.PROBLEMS), 1)
    def test_colour_filter_and_inverted(self):
        with mock.patch.object(D, "mac_page", lambda k: []), mock.patch.object(D, "run", lambda c, t=0: "{\n    grayscale = 0;\n    whiteOnBlack = 1;\n}"): out(D.mac)
        self.assertEqual(K.PROBLEMS, ["the colours are inverted"]); K.PROBLEMS.clear()
        with mock.patch.object(D, "ps_json", lambda s, t=0: [{"Active": 1, "FilterType": 0}] if "ColorFiltering" in s else [{"Name": "Intel", "Status": "OK"}] * 2): out(D.win)
        self.assertEqual(len(K.PROBLEMS), 1)

class StartUp(Base):
    ITEMS = [{"Hive": "HKCU", "Key": "K1", "Name": "Zoom", "Cmd": "z", "Off": False}, {"Hive": "HKCU", "Key": "K1", "Name": "Spotify", "Cmd": "s", "Off": True}, {"Hive": "HKLM", "Key": "HKLM:\\S\\Run32", "Name": "Old32", "Cmd": '"C:\\p\\old32.exe"', "Off": False}]
    def test_switched_off_ones_are_not_switched_off_again(self):
        with mock.patch.object(C, "OS", "Windows"), mock.patch.object(C, "ps_json", lambda s, t=0: self.ITEMS), mock.patch.object(C, "ps", side_effect=AssertionError):
            self.assertEqual([k for k, n, _ in C.win_items()], ["Run key (yours)", "Run key (yours) (already off)", "Run key (all users)"]); self.assertIn("already switched off", out(C.disable, "spotify")[1])
    def test_32_bit_programs_use_their_own_switch(self):
        ev = [{"Id": 100, "Boot": "90000"}, {"Id": 101, "File": "OLD32.exe", "Ms": "9000"}]; did = []
        with mock.patch.object(S, "OS", "Windows"), mock.patch.object(S, "ps_json", lambda s, t=0: ev if "WinEvent" in s else self.ITEMS), mock.patch.object(S, "ps", lambda s, t=0: did.append(s) or ("AwAA" if len(did) > 2 else "")): out(S.step_startup); out(S.fix_startup, [])
        self.assertIn("'HKLM:\\S\\Run32'", did[1])
    def test_a_name_like_apples_in_your_own_folder(self):
        self.assertIn("Scam check", C.what_is("com.apple.update", "LaunchAgent (yours)")); self.assertNotIn("Logitech", C.what_is("LoginHelper"))

class Peripherals(Base):
    def win(self, **a):
        with mock.patch.object(P, "ps", lambda s, t=0, name=None: a.get(name, "")), mock.patch.object(P, "ahead", lambda *a: None): return out(P.windows, False)[1]
    def test_desktop_programs_blocked_from_the_microphone(self):
        self.win(privacy="microphone|Allow\nmicrophone|Allow\nmicrophone|Deny\nwebcam|Allow\n"); self.assertEqual(len([p for p in P.PROBLEMS if "microphone is blocked" in p]), 1)
    def test_unread_privacy_is_not_allowed(self):
        t = self.win(); self.assertNotIn("- apps are allowed", t); self.assertNotIn("no Bluetooth", t); self.assertEqual(P.PROBLEMS, []); self.assertGreaterEqual(len(P.UNSEEN), 6)
    def test_a_desktop_without_a_camera_is_fine(self):
        for cams, n in (("DONE", 0), ("DONE\nLAPTOP", 1), ("", 0), ("OK|Cam\nDONE\nLAPTOP", 0)):
            P.PROBLEMS.clear(); self.win(cams=cams); self.assertEqual(len([p for p in P.PROBLEMS if "camera" in p]), n, cams)
    def test_reconnecting_does_not_take_minutes(self):
        did = []; pairs = "".join(f"Device AA:{i} Thing{i}\n" for i in range(9))
        with mock.patch.object(P, "MOCK", self.d), mock.patch.object(P, "run", lambda c, t=0, name=None: {"bluetoothctl-show": "Powered: yes", "bluetoothctl-paired": pairs}.get(name, "")), mock.patch.object(P, "act", lambda c, t=0: did.append(c)): out(P.linux, True)
        self.assertEqual(len([c for c in did if "connect" in c]), 3)
    def test_the_second_look_is_quiet_and_only_after_a_fix(self):
        def body(fix):
            P.say("[1/7] x")
            if fix: P.problem("muted."); P.fixed("unmuted")
        with mock.patch.object(P, "OS", "Linux"), mock.patch.object(P, "MODE", "auto"), mock.patch.object(sys, "argv", ["p"]), mock.patch.object(P, "linux", body): t = out(P.main)[1]
        self.assertEqual(t.count("[1/7]"), 1); self.assertIn("1 of 1 put right", t); self.assertIn("no problems left", last(t))

if __name__ == "__main__": unittest.main()
