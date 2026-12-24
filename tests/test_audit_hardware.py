#!/usr/bin/env python3
"""Audit tests for the hardware doctors (cars, printers, meeting rooms, kiosks, sensors, drivers). Stand-ins and temp folders only."""
import contextlib, io, json, os, pty, shutil, subprocess, sys, tempfile, threading, time, tty, types, unittest
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__)); SF = os.path.join(HERE, "..", "ScanAndFix")
STICK = tempfile.mkdtemp(); os.environ["UNBRICK_STICK"] = STICK
sys.path[:0] = [SF, os.path.join(HERE, "..", "tests-printer")]
import cardoctor as car, cardtc, printerdoctor as pr, bambudoctor as bam, paperprinter as pp, meetingroom as mr, kioskguard as kg, hwdetective as hw, drivers as dr
import fake_marlin

def tearDownModule(): shutil.rmtree(STICK, ignore_errors=True)

def cap(fn, *a, **k):
    b = io.StringIO()
    with contextlib.redirect_stdout(b): r = fn(*a, **k)
    return r, b.getvalue()

class Elm:
    """Answers OBD requests from a dict: cmd -> (status, [payload hex])."""
    def __init__(self, ans, rv="12.6V"): self.ans, self.rv, self.can, self.sent = ans, rv, True, []
    def query(self, c, t=0):
        self.sent.append(c); s, p = self.ans.get(c, ("nodata", [])); return s, [bytes.fromhex(x) for x in p]
    def raw(self, c, t=0): return [self.rv]
    mode01 = car.ELM.mode01

class Car(unittest.TestCase):
    def test_unread_codes_are_not_no_codes(self):
        for st in (("timeout", []), ("error", []), ("ok", ["7F0312"])):
            r, o = cap(car.step5_codes, Elm({"03": st, "07": ("ok", ["4700"])}), set())
            self.assertIn("could NOT be read", o); self.assertNotIn("ok: no fault", o); self.assertTrue(r["unread"])
        r, o = cap(car.step5_codes, Elm({"03": ("ok", ["4300"]), "07": ("ok", ["4700"])}), set()); self.assertIn("ok: no fault codes", o)
    def test_count_byte_never_becomes_a_code(self):
        e = Elm({"03": ("ok", ["43010420"])}); e.can = False      # adapter that can't say which protocol it uses
        self.assertEqual(car.read_dtcs(e, "03")[1], ["P0420"])
    def test_light_reported_by_second_computer(self):
        r, _ = cap(car.step5_codes, Elm({"0101": ("ok", ["410100070000", "4101810765E5"])}), {1}); self.assertTrue(r["mil"])
    def test_battery_no_fake_reading(self):
        r, o = cap(car.step4_battery, Elm({}, "0.0V"), set()); self.assertIsNone(r["ok"]); self.assertNotIn("0.0 V", o)
        r, o = cap(car.step4_battery, Elm({}, "27.8V"), set()); self.assertIsNone(r["ok"]); self.assertIn("24 V", o)
        r, o = cap(car.step4_battery, Elm({"010C": ("ok", ["410C0C80"])}, "12.8V"), {0x0C}); self.assertIsNone(r["ok"]); self.assertIn("smart charging", o)
    def live(self, ans, sup):
        with mock.patch.object(car.time, "sleep"): return cap(car.step6_live, Elm(ans), sup, 2, None)
    def test_live(self):
        r, o = self.live({"010C": ("ok", ["410C0C80"]), "0105": ("ok", ["410500"])}, {5, 12}); self.assertIn("unplugged", o); self.assertFalse(r["ok"])
        r, o = self.live({}, {5, 12}); self.assertIsNone(r["ok"])
        r, o = self.live({"010C": ("ok", ["410C"]), "0105": ("ok", ["410580"])}, {5, 12}); self.assertNotIn("None", o)
        r, o = self.live({"010C": ("ok", ["410C0C80"]), "0105": ("ok", ["41053C"]), "0106": ("ok", ["4106A0"])}, {5, 6, 12}); self.assertNotIn("PROBLEM", o)
    def test_no_clear_without_a_saved_copy(self):
        e = Elm({"04": ("ok", ["44"])})
        with mock.patch("builtins.input", return_value="CLEAR"): r, o = cap(car.clear_codes, e, set(), {}, lambda: None)
        self.assertFalse(r); self.assertNotIn("04", e.sent)
        e = Elm({"04": ("ok", ["44"]), "03": ("timeout", [])})
        with mock.patch("builtins.input", return_value="CLEAR"): r, o = cap(car.clear_codes, e, set(), {}, lambda: "x")
        self.assertNotIn("  Cleared.", o); self.assertIn("WARNING", o)
    def test_chatty_port_ends(self):
        class L(car.TcpLink):
            def __init__(s): pass
            def read(s, t): return b"$GPGGA\r\n"
        t = time.time(); L().drain(); self.assertLess(time.time() - t, 3)
    def test_locked_port_is_explained(self):
        with mock.patch.object(car, "open_link", side_effect=PermissionError(13, "no")), mock.patch.object(car, "WIFI", []):
            _, o = cap(car.step2_talks, "/dev/ttyUSB0", False)
        self.assertIn("isn't allowed to open it", o); car.BLOCKED.clear()
    def test_wording(self):
        self.assertIn("scald", cardtc.explain("P0217")["check"]); self.assertIn("can't tell", cardtc.explain("C1234")["drive_text"])
        self.assertIn("brakes", cardtc.explain("C1234")["drive_text"])

class Printer(unittest.TestCase):
    def go(self, fn, port, *a, **k):
        return cap(fn, *a, port=port, **k)
    def test_klipper_hold_is_a_real_hold(self): self.assertIn("G4 P60000", pr.selftest_gcode("k1"))
    def test_parked_switch_is_not_a_fault(self): self.assertEqual(cap(pr.check_endstops, ["x_min: TRIGGERED", "y_min: open"])[0], 0)
    def test_klipper_one_line(self): self.assertIn("y is pressed", cap(pr.check_endstops, ["x:open y:TRIGGERED z:open"])[1])
    def test_hotter_than_asked(self): self.assertIn("stuck on", cap(pr.check_temps, {"T": (260, 200)})[1])
    def test_restore_refuses_other_printer(self):
        p = os.path.join(STICK, "b.gcode")
        with open(p, "w") as f: f.write("; FIRMWARE_NAME:Marlin MACHINE_TYPE:Big Printer EXTRUDER_COUNT:1\nM851 Z-3.0\n")
        name, sent, keep = fake_marlin.start("healthy")
        with self.assertRaises(pr.Stop): self.go(pr.restore, name, p, yes=True)
        self.assertNotIn("M851 Z-3.0", sent); self.assertNotIn("M500", sent)
    def test_restore_skips_saved_defaults(self):
        P = mock.Mock(transcript=["echo:EEPROM version mismatch (EEPROM=V55 Marlin=V86)"])
        with mock.patch.object(pr, "PRINTER_DIR", tempfile.mkdtemp(dir=STICK)):
            self.assertIn("-DEFAULTS-", pr.backup_settings(P, ["MACHINE_TYPE:X"], ["M92 X80"]))
            with self.assertRaises(pr.Stop): cap(pr.restore)
    def test_rejected_setting_is_never_stored(self):
        p = os.path.join(STICK, "c.gcode")
        with open(p, "w") as f: f.write("M92 X80\n")
        P = mock.Mock(transcript=[]); P.ask = mock.Mock(side_effect=lambda c, t=0: ["M92 X1"] if c == "M503" else ['echo:Unknown command: "M92"'])
        with mock.patch.object(pr, "connect", return_value=(P, "p", 1, [])), self.assertRaises(pr.Stop): cap(pr.restore, p, yes=True)
        self.assertNotIn("M500", [c.args[0] for c in P.ask.call_args_list])
    def test_250000_baud_on_linux(self):
        if sys.platform != "linux": self.skipTest("linux only")
        import fcntl, struct
        m, s = pty.openpty(); q = pr.Serial(os.ttyname(s), 250000)
        self.assertEqual(struct.unpack("4IB19s2I", fcntl.ioctl(q.fd, 0x802C542A, b"\0" * 44))[-1], 250000); q.close(); os.close(m); os.close(s)

class Bambu(unittest.TestCase):
    def test_humidity_right_way_up(self):
        ams = lambda h: {"ams": {"ams": [{"id": "0", "humidity": h}]}}
        self.assertNotIn("damp", cap(bam.check_ams, ams("5"))[1]); self.assertIn("damp", cap(bam.check_ams, ams("1"))[1])
        self.assertIn("not reported", cap(bam.check_ams, ams(None))[1])
    def test_missing_error_list(self): self.assertIn("NOT checked", cap(bam.check_hms, {"gcode_state": "IDLE"}, "x1")[1])
    def test_codes(self):
        self.assertIn("belt", bam.hms_lookup("0300_1000_0002_0001")[0]); self.assertIn("short circuit", bam.hms_lookup("0300_0100_0001_0001")[0])
        self.assertIn("pull the plug", cap(bam.explain_hms, "0300_0100_0001_0007")[1])
    def test_card_and_firmware_match(self):
        d = tempfile.mkdtemp(dir=STICK); os.mkdir(os.path.join(d, "model")); self.assertFalse(bam.looks_like_bambu_card(d))
        self.assertIsNone(bam.FW_NAME.match("Plan1_10.20.30.40.zip")); self.assertEqual(bam.fw_family("X1C_offline_firmware_01.08.02.00.zip"), "x1")
        self.assertEqual(bam.fw_family("offline-ota-p1_v01.07.00.00-2024.zip"), "p1"); self.assertEqual(bam.fw_family("a1-mini_01.02.03.04.zip"), "a1mini")
        with mock.patch.multiple(bam, CONFIRMED=True, find_cards=lambda: [d], find_firmware=lambda: ["/x/X1C_offline_firmware_01.08.02.00.zip"], check_card=lambda c: 0, lay_out_firmware=mock.Mock()):
            _, o = cap(bam.auto_actions, "", "", {}, "a1"); bam.lay_out_firmware.assert_not_called(); self.assertIn("different model", o)

class Paper(unittest.TestCase):
    def test_lpstat_in_english(self):
        with mock.patch.object(pp.subprocess, "run") as r:
            pp.run(["lpstat", "-p"]); self.assertTrue(r.call_args.kwargs["env"]["LC_ALL"].startswith(("C", "en")))
    def test_waste_box_and_second_tray(self):
        l, b = pp.describe_printer({"printer-state": [3], "marker-names": ["Waste Toner Box", "Cyan"], "marker-levels": [0, 3], "printer-state-reasons": ["media-empty-warning"]})
        self.assertFalse(b); self.assertNotIn("PROBLEM", "\n".join(l))
    def win(self, st, fix, ps=None):
        calls = []
        def run(s, e=None, t=0): calls.append((s, e)); return True, ""
        with mock.patch.multiple(pp, OS="Windows", win_state=lambda: st, ps_run=ps or run, usb_devices=lambda: "", ask_printer=lambda *a: None), mock.patch.object(pp.time, "sleep"):
            r, o = cap(pp.chain, fix)
        return r, o, calls
    Q = dict(name="HP", model="IPP Class Driver", uri="USB001", kind="usb", host=None, port=None, path=None, enabled=True, status="Normal", accepting=True, default=True, uuid="", virtual=False)
    def test_stopped_spooler_is_not_no_printer(self):
        r, o, c = self.win(([], {"Spooler": "Stopped"}), False); self.assertIn("print service", o); self.assertNotIn("no printer is set up", o); self.assertEqual(c, [])
        r, o, c = self.win(([], {}), False); self.assertIn("could NOT be checked", o)
    def test_only_stuck_jobs_cleared_and_others_files_kept(self):
        jobs = [{"Id": 3, "Doc": "a", "Status": "Error", "Submitted": ""}, {"Id": 4, "Doc": "b", "Status": "Normal", "Submitted": ""}, {"Id": 5, "Doc": "c", "Status": "Paused", "Submitted": "2020-01-01T10:00:00+00:00"}]
        _, o, c = self.win(([dict(self.Q, jobs=jobs), dict(self.Q, name="B", default=False, jobs=[])], {"Spooler": "Running", "Default": "HP", "OldSpoolFiles": 2}), True)
        self.assertEqual([e["UNB_JOBS"] for s, e in c if s == pp.PS_FIX["clear"]], ["3"]); self.assertNotIn(pp.PS_FIX["spooler"], [s for s, _ in c])
    def test_old_printer_removed_only_after_new_one_works(self):
        for k in ("readd", "restore"): s = pp.PS_FIX[k]; self.assertLess(s.index("Add-Printer -Name $tmp"), s.index("Remove-Printer"))
    def test_undo_goes_back_to_the_first_copy(self):
        pp.RUN.clear()
        with mock.patch.multiple(pp, OS="Linux", SAVE=tempfile.mkdtemp(dir=STICK), run=lambda *a, **k: "", ok_run=mock.Mock(return_value=True)):
            pp.backup_queue({"name": "Q", "uri": "ipp://old/"}); pp.backup_queue({"name": "Q", "uri": "ipp://new/"}); pp.backup_queue({"name": "R", "uri": "ipp://r/"})
            r, _ = cap(pp.undo); got = [c.args[0][5] for c in pp.ok_run.call_args_list]
        self.assertEqual((r, got), (0, ["ipp://r/", "ipp://old/"]))
    def test_two_same_printers_no_guess(self):
        q = {"name": "Office", "uri": "ipp://127.0.0.9:9/ipp/print", "enabled": True, "accepting": True, "model": "HP LaserJet M404", "uuid": "", "default": True}
        d = [{"name": "HP LaserJet M404", "host": "h", "ip": ip, "port": 631, "rp": "", "ty": "", "uuid": ""} for ip in ("10.9.9.1", "10.9.9.2")]
        with mock.patch.multiple(pp, OS="Linux", cups_running=lambda: True, cups_queues=lambda: ([dict(q)], "Office"), browse_mdns=lambda s=4: d, tcp=lambda *a: False, readd_driverless=mock.Mock()), mock.patch.object(pp.shutil, "which", return_value="x"):
            _, o = cap(pp.chain, True); pp.readd_driverless.assert_not_called(); self.assertIn("won't guess", o)

class Rooms(unittest.TestCase):
    def test_cache_stays_while_app_runs(self):
        d = tempfile.mkdtemp(dir=STICK); c, z = (os.path.join(d, n, "Cache") for n in ("Teams", "Zoom")); os.makedirs(z); os.makedirs(c); open(os.path.join(c, "f"), "w").close()
        with mock.patch.object(mr, "wants_fix", lambda: True), mock.patch.object(mr, "OS", "Windows"):
            for x, procs in ((c, "ms-teams"), (z, "Zoom"), (c, "")):
                _, o = cap(mr.caches, [x], procs); self.assertIn("nothing was changed", o); self.assertTrue(os.path.isdir(x))
            _, o = cap(mr.caches, [c], "explorer"); self.assertIn("FIXED", o); self.assertFalse(os.path.isdir(c))
    def test_privacy_not_read_is_not_ok(self):
        with mock.patch.multiple(mr, ps=lambda *a: "", ps_json=lambda *a: [], CACHES_WIN=[]): _, o = cap(mr.windows)
        self.assertNotIn("access allowed", o); self.assertNotIn("no camera found", o); self.assertIn("NOT checked", o); mr.UNCHECKED.clear()

class Kiosk(unittest.TestCase):
    def test_uninstall(self):
        d = tempfile.mkdtemp(dir=STICK); seen = []
        with mock.patch.multiple(kg, DIR=d, UNDO=os.path.join(d, "u"), CFG=os.path.join(d, "c"), run=lambda c, t=0: (0, ""), ps=lambda s, t=0: seen.append(s)): r, o = cap(kg.uninstall)
        self.assertEqual(r, 1); self.assertNotIn("FIXED", o); self.assertIn("-ne $PID", seen[0])
    def test_name_with_apostrophe(self):
        with mock.patch.object(kg, "ps", return_value=(0, "S-1-5-21")) as p: kg.user_sid("O'Brien"); self.assertIn("'O''Brien'", p.call_args.args[0])

class Detective(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(dir=STICK); self.put = lambda p, t: (os.makedirs(os.path.dirname(self.d + p), exist_ok=True), open(self.d + p, "w").write(t))
        os.makedirs(self.d + "/cmd"); hw.FIND.clear(); hw.UNREAD.clear(); vars(hw.kernel_log).pop("c", None)
    def run_(self, fn, os_="Linux"):
        with mock.patch.multiple(hw, ROOT=self.d, FAKE=self.d, OS=os_): return cap(fn)[1]
    def test_no_sensor_is_not_normal(self):
        o = self.run_(hw.heat); self.assertNotIn("temperatures are normal", o); self.assertIn("couldn't read any temperature sensor", o)
        self.put("/sys/class/thermal/thermal_zone0/temp", "-274000"); self.assertNotIn("temperatures are normal", self.run_(hw.heat))
        self.put("/sys/class/thermal/thermal_zone0/temp", "45000"); self.assertIn("ok: temperatures are normal\n", self.run_(hw.heat))
    def test_busy_laptop_and_bogus_input(self):
        self.put("/sys/class/hwmon/hwmon0/temp1_input", "127000"); self.put("/sys/class/thermal/thermal_zone0/temp", "91000"); self.run_(hw.heat); self.assertEqual(hw.FIND, [])
    def test_edac_boot_line_is_not_an_error(self):
        os.makedirs(self.d + "/sys/devices/system/edac/mc/mc0")
        self.put("/cmd/dmesg", "EDAC MC0: Giving out device to module skx_edac controller Skylake\nata1.00: error: { UNC } uncorrectable\n"); self.assertIn("no memory errors", self.run_(hw.memory_errors)); self.assertEqual(hw.FIND, [])
        vars(hw.kernel_log).pop("c"); self.put("/cmd/dmesg", "EDAC MC0: 1 UE memory read error on DIMM_A1"); self.run_(hw.memory_errors); self.assertEqual(hw.FIND[0][0], "bad")
    def test_no_log_is_not_all_good(self):
        for fn in (hw.memory_errors, hw.usb): self.assertIn("NOT CHECKED", self.run_(fn))
    def test_mac_panic_hex_is_not_memory(self):
        p = "/Library/Logs/DiagnosticReports/panic-full-1.ips"
        self.put(p, '{"bug_type":"210"}\n{"panicString":"panic(cpu 1 caller 0xfffffe0ecc01): watchdog timeout\\nDebugger message: panic\\nDRAM","x":"aeccdcs"}'); self.run_(hw.memory_errors, "Darwin"); self.assertEqual(hw.FIND[0][0], "warn")
        hw.FIND.clear(); self.put(p, '{"bug_type":"210"}\n{"panicString":"panic(cpu 1): AMCC0 DCS error"}'); self.run_(hw.memory_errors, "Darwin"); self.assertEqual(hw.FIND[0][0], "bad")
    def test_mouse_battery_is_not_the_laptops(self):
        for k, v in (("AC/type", "Mains"), ("AC/online", "1"), ("m/type", "Battery"), ("m/scope", "Device"), ("m/status", "Discharging")): self.put("/sys/class/power_supply/" + k, v)
        self.run_(hw.charger); self.assertEqual(hw.FIND, [])
    def test_apple_silicon_percentage_is_not_mah(self):
        self.put("/cmd/ioreg_rn_AppleSmartBattery", '"DesignCapacity" = 4400\n"MaxCapacity" = 100\n'); self.assertNotIn("2%", self.run_(hw.battery, "Darwin"))

class Drivers(unittest.TestCase):
    def test_windows(self):
        with mock.patch.object(dr, "ps", return_value=(1, "")): r, o = cap(dr.windows, False); self.assertEqual(r, 1); self.assertIn("could NOT be checked", o)
        off = json.dumps([{"id": "x", "name": "Webcam", "cls": "Camera", "code": 22, "hw": []}]) + "\nUNBRICK-DONE"
        with mock.patch.object(dr, "ps", return_value=(0, off)): r, o = cap(dr.windows, True); self.assertEqual(r, 0); self.assertIn("left alone", o)
    def test_linux_firmware(self):
        log = "iwlwifi 0000:00:14.3: Direct firmware load for iwlwifi-cc-a0-77.ucode failed with error -2\n"
        with mock.patch.object(dr, "run", return_value=(0, log)): self.assertIn("firmware-iwlwifi", dr.lin_missing_firmware())
        with mock.patch.object(dr, "run", return_value=(0, log + "iwlwifi 0000:00:14.3: loaded firmware version 72.daa05125.0")): self.assertEqual(dr.lin_missing_firmware(), {})
    def test_linux_module_match_and_blind(self):
        al = "alias pci:v*d*sv*sd*bc01sc06i01* ahci\nalias pci:v00008086d00002723sv*sd*bc*sc*i* iwlwifi\n"
        pci = "00:14.3 Network controller [0280]: Intel [8086:2723]\n01:00.0 Network controller [0280]: Other [1234:5678]\n"; real = open
        with mock.patch.object(dr, "run", return_value=(0, pci)), mock.patch("builtins.open", lambda p, *a, **k: io.StringIO(al) if "modules.alias" in str(p) else real(p, *a, **k)):
            self.assertEqual([m for _, m, _ in dr.lin_no_driver()], ["iwlwifi", None])
        with mock.patch.object(dr, "run", return_value=(-1, "")): r, o = cap(dr.linux, False); self.assertEqual(r, 1); self.assertIn("NOT complete", o)
    def test_failed_undo_keeps_notes(self):
        with mock.patch.multiple(dr, UNDO=os.path.join(STICK, "u.json"), run=lambda *a: (1, "")):
            dr.note_undo({"os": "Linux", "done": [["apt", "x"]]}); r, o = cap(dr.undo); self.assertEqual(r, 1); self.assertTrue(os.path.isfile(dr.UNDO))

if __name__ == "__main__": unittest.main()
