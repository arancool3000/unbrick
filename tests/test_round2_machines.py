#!/usr/bin/env python3
"""Round two tests for cars, 3D and paper printers, meeting rooms, kiosks, the hardware detective and drivers.
Stand-ins and temp folders only; nothing real is opened, printed or changed."""
import contextlib, io, json, os, shutil, sys, tempfile, time, types, unittest
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__)); SF = os.path.join(HERE, "..", "ScanAndFix")
STICK = tempfile.mkdtemp(); os.environ["UNBRICK_STICK"] = STICK
sys.path[:0] = [SF, os.path.join(HERE, "..", "tests-printer")]
import cardoctor as car, cardtc, printerdoctor as pr, bambudoctor as bam, paperprinter as pp, meetingroom as mr, kioskguard as kg, hwdetective as hw, drivers as dr, doctorkit as dk
import fake_marlin

def tearDownModule(): shutil.rmtree(STICK, ignore_errors=True)
def cap(fn, *a, **k):
    b = io.StringIO()
    with contextlib.redirect_stdout(b): r = fn(*a, **k)
    return r, b.getvalue()
last = lambda o: o.strip().splitlines()[-1]

class Car(unittest.TestCase):
    def test_answer_is_the_last_line(self):
        with mock.patch.multiple(car, candidate_ports=lambda: [], reachable=lambda s: []): r, o = cap(car.main, ["--out", tempfile.mkdtemp(dir=STICK)])
        self.assertEqual(r, 1); self.assertTrue(last(o).startswith("Result: no car adapter answered")); self.assertIn("Next: ", last(o)); self.assertTrue(o.startswith("SAFETY"))
    def test_dangerous_codes_first_and_plainly(self):
        elm = types.SimpleNamespace(can=True, query=lambda c, t=0: ("ok", [bytes.fromhex("4303042003010093")]) if c == "03" else ("nodata", []))
        car.FOUND.clear(); r, o = cap(car.step5_codes, elm, set())
        self.assertLess(o.index("P0093"), o.index("P0301")); self.assertLess(o.index("P0301"), o.index("P0420")); self.assertIn("Don't start the engine", o.split("P0093")[0])
        self.assertIn("Don't start the engine", min(car.FOUND, key=lambda f: f[0])[2])
    def test_overheating_beats_everything(self):
        elm = types.SimpleNamespace(can=False); car.FOUND.clear(); car.worst(1, "P0301", "x")
        with mock.patch.object(car, "sample_live", lambda *a: ([0x05, 0x0C], [{"Coolant temperature (C)": 121, "Engine speed (rpm)": 900}])): cap(car.step6_live, elm, {5, 12}, 1, None)
        self.assertIn("stop the engine now", min(car.FOUND, key=lambda f: f[0])[2])
    def test_other_gadgets_are_left_alone_or_last(self):
        g = {"/dev/cu.*": ["/dev/cu.Bluetooth-Incoming-Port", "/dev/cu.OBDII-Port", "/dev/cu.usbmodem1", "/dev/cu.usbserial-10"]}
        with mock.patch.multiple(car, OS="Darwin"), mock.patch.object(car.glob, "glob", lambda k: g.get(k, [])): self.assertEqual(car.candidate_ports(), ["/dev/cu.usbserial-10", "/dev/cu.OBDII-Port", "/dev/cu.usbmodem1"])
        g = {"/dev/ttyUSB*": ["/dev/ttyUSB0"], "/dev/ttyACM*": ["/dev/ttyACM0"], "/dev/serial/by-id/*": ["/dev/serial/by-id/usb-marlinfw.org_Marlin_USB_Device-if00"]}
        with mock.patch.multiple(car, OS="Linux"), mock.patch.object(car.glob, "glob", lambda k: g.get(k, [])), mock.patch.object(car.os.path, "realpath", lambda p: "/dev/ttyACM0" if "by-id" in p else p): self.assertEqual(car.candidate_ports(), ["/dev/ttyUSB0"])
    def ends(self, bat, codes, live, ready):
        E = types.SimpleNamespace(link=types.SimpleNamespace(close=lambda: None)); base = dict(stored=[], pending=[], mil=False, unread=[])
        with mock.patch.multiple(car, step1_adapter=lambda *a: 0, step2_talks=lambda *a: E, step3_car=lambda *a: {1}, read_vin=lambda e: None, step4_battery=lambda *a: dict(ok=bat), step5_codes=lambda *a: {**base, **codes},
                                 step6_live=lambda *a: live, step7_readiness=lambda c: ready): r, o = cap(car.main, ["--out", tempfile.mkdtemp(dir=STICK)])
        return r, last(o)
    def test_every_ending(self):
        self.assertEqual(self.ends(True, {}, dict(ok=True, running=True), True), (0, "Result: all checks passed. Next: nothing to do."))
        r, l = self.ends(True, {}, dict(ok=None, running=False), True); self.assertEqual(r, 0); self.assertIn("not fully checked: live data. Next: start the engine (outdoors)", l)
        r, l = self.ends(None, {}, dict(ok=True, running=True), True); self.assertIn("not fully checked: battery. Next: see", l)
        r, l = self.ends(True, dict(mil=True), dict(ok=True, running=True), False); self.assertEqual(r, 1); self.assertNotIn("passed", l); self.assertIn("fault codes", l)
        elm = types.SimpleNamespace(can=True, query=lambda c, t=0: ("ok", [bytes.fromhex("410181000000")]) if c == "0101" else ("timeout", []))
        car.FOUND.clear(); cap(car.step5_codes, elm, {1}); self.assertIn("light is on", min(car.FOUND, key=lambda f: f[0])[1])
    def test_wifi_spots_asked_together(self):
        def slow(a, t): time.sleep(0.3); raise OSError
        t = time.time()
        with mock.patch.object(car.socket, "create_connection", slow): self.assertEqual(car.reachable(car.WIFI), [])
        self.assertLess(time.time() - t, 0.8)

class Printer(unittest.TestCase):
    def test_filament_sensor_right_way_round(self):       # Marlin, endstops.cpp: TRIGGERED = filament is there
        self.assertIn("filament present", cap(pr.check_endstops, ["filament: TRIGGERED"])[1]); self.assertIn("no filament", cap(pr.check_endstops, ["filament: open"])[1])
    def test_no_settings_sent_to_a_busy_printer(self):
        p = os.path.join(STICK, "s.gcode")
        with open(p, "w") as f: f.write("M851 Z-1.5\n")
        for m27, m105 in (("SD printing byte 100/9000", "T:25.0 /0.0"), ("Not SD printing", "T:190.0 /200.0")):
            P = mock.Mock(transcript=[]); P.ask = mock.Mock(side_effect=lambda c, t=0: [m27] if c == "M27" else [m105] if c == "M105" else [])
            with mock.patch.object(pr, "connect", return_value=(P, "p", 1, [])), self.assertRaises(pr.Stop) as e: cap(pr.restore, p, yes=True)
            self.assertIn("printing", str(e.exception)); self.assertNotIn("M851 Z-1.5", [c.args[0] for c in P.ask.call_args_list])
    def test_warns_before_connecting_and_names_the_real_cause(self):
        with mock.patch.multiple(pr, candidate_ports=lambda: ["/dev/x"], Serial=mock.Mock(side_effect=PermissionError(13, "no"))), mock.patch.object(pr.time, "sleep") as z, self.assertRaises(pr.Stop) as e: _, o = cap(pr.connect)
        z.assert_called_once_with(5); self.assertIn("administrator", str(e.exception)); self.assertNotIn("another cable", str(e.exception))
    def test_runaway_is_the_answer(self):
        name, sent, keep = fake_marlin.start("runaway"); r, o = cap(pr.scan, name); self.assertIn("pull the plug from the wall", last(o)); self.assertTrue(last(o).startswith("Result: "))

class Bambu(unittest.TestCase):
    def test_own_question_is_not_a_printer(self):
        q = b"M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1990\r\nST: urn:bambulab-com:device:3dprinter:1\r\n\r\n"
        self.assertIsNone(bam.parse_ssdp(q, ("192.168.1.2", 2021))); self.assertIsNone(bam.parse_ssdp(q.replace(b"M-SEARCH", b"NOTIFY"), ("192.168.1.2", 2021)))
    def test_only_the_same_fault_is_matched(self):       # wording checked against Bambu's own list
        self.assertIsNone(bam.hms_lookup("0700_2500_0002_0001"))                     # drying on printer power, not "filament has run out"
        self.assertIn("measures", bam.hms_lookup("0700_0200_0001_0001")[0]); self.assertIn("buffer", bam.hms_lookup("0700_4000_0002_0001")[0])
        self.assertEqual(bam.hms_lookup("0702_2300_0002_0001")[2], "AMS C, slot 4"); self.assertEqual(bam.hms_lookup("1801_2000_0002_0001")[2], "AMS HT B"); self.assertEqual(bam.hms_lookup("1200_2100_0002_0002")[2], "AMS lite, slot 2")
    def test_heater_short_warns_and_no_heating_advice(self):
        e = lambda c: dict(attr=int(c[:9].replace("_", ""), 16), code=int(c[10:].replace("_", ""), 16))
        bam.FOUND.clear(); st = {"hms": [e("0300_0900_0002_0001"), e("0703_8000_0001_0003"), e("0300_0200_0001_0005")]}
        _, o = cap(bam.check_hms, st, "x1"); self.assertEqual(o.count("SAFETY"), 2); self.assertLess(o.index("0300_0200"), o.index("0300_0900"))
        self.assertIn("pull the plug out of the wall now", min(bam.FOUND, key=lambda f: f[0])[2])
        _, o = cap(bam.explain_all, st); self.assertNotIn("250 C", o); self.assertIn("Fix the heating first", o); self.assertIn("Clogged nozzle", o)
        _, o = cap(bam.explain_all, {"hms": [e("0300_0900_0002_0001")]}); self.assertIn("250 C", o); self.assertNotIn("Wi-Fi", o)
        self.assertEqual(cap(bam.explain_all, {"hms": []})[1], "")
    def test_notice_is_not_a_fault(self): self.assertFalse(cap(bam.explain_hms, "0500_0100_0003_0007")[0]); self.assertTrue(cap(bam.explain_hms, "0300_0100_0001_0001")[0])

class Paper(unittest.TestCase):
    def go(self, fix=False, default="Q", virtual=False, at=None, jobs=(), **q):
        q = {"name": "Q", "uri": "ipp://127.0.0.1:631/ipp/print", "enabled": True, "accepting": True, "model": "HP", "uuid": "", "default": default == "Q", **q}
        v = {"name": "PDF", "uri": "cups-pdf:/", "enabled": True, "accepting": True, "model": "", "uuid": "", "default": default == "PDF", "virtual": True}
        with mock.patch.multiple(pp, OS="Linux", cups_running=lambda: True, cups_queues=lambda: ([q, v], default), cups_jobs=lambda: list(jobs), tcp=lambda *a: True, ask_printer=lambda *a: at,
                                 ok_run=mock.Mock(return_value=True), browse_mdns=lambda s=4: []), mock.patch.object(pp.shutil, "which", return_value="x"):
            r, o = cap(pp.chain, fix); return r, o, pp.ok_run.call_args_list, min(pp.FOUND, key=lambda f: f[0], default=None)
    def test_waiting_documents_survive_an_empty_tray(self):
        r, o, calls, f = self.go(True, at={"printer-state": [5], "printer-state-reasons": ["media-empty-error"]}, jobs=[("7", "Q", 9999, "Q-7")])
        self.assertFalse([c for c in calls if c.args[0][0] == "cancel"]); self.assertIn("left alone", o); self.assertIn("out of paper", f[1]); self.assertIn("load paper", f[2])
    def test_jammed_up_queue_is_still_cleared(self):
        r, o, calls, f = self.go(True, at={"printer-state": [3], "printer-state-reasons": ["none"]}, jobs=[("7", "Q", 9999, "Q-7")]); self.assertIn(mock.call(["cancel", "Q-7"]), calls)
    def test_default_that_never_prints(self):
        r, o, calls, f = self.go(default="PDF", at={"printer-state": [3], "printer-state-reasons": ["none"]}); self.assertTrue(r); self.assertIn("only saves files", f[1])
    def test_network_questions_are_asked_together(self):
        t = time.time(); self.assertEqual(pp.all_at_once(lambda x: time.sleep(0.2) or x * 2, [1, 2, 3, 4]), [2, 4, 6, 8]); self.assertLess(time.time() - t, 0.6)
    def test_mac_browse(self):
        def run(c, t=0): return "12:00  Add  3  4 local.  %s.  HP Laser [AB12]\n" % c[2] if c[1] == "-B" else "HP Laser can be reached at hp.local.:631 (interface 4)\n txtvers=1 rp=ipp/print ty=HP\\ Laser\\ M404 note= UUID=AB-1\n" if c[1] == "-L" else ""
        with mock.patch.multiple(pp, OS="Darwin", run=mock.Mock(side_effect=run)), mock.patch.object(pp.shutil, "which", return_value="x"), mock.patch.object(pp.socket, "gethostbyname", return_value="10.0.0.9"):
            f = pp.browse_mdns(); self.assertEqual([(x["name"], x["ip"], x["rp"], x["ty"], x["uuid"]) for x in f], [("HP Laser [AB12]", "10.0.0.9", "ipp/print", "HP Laser M404", "ab-1")]); self.assertEqual(sum(c.args[0][1] == "-L" for c in pp.run.call_args_list), 1)
    def test_last_line(self):
        with mock.patch.multiple(pp, OS="Linux", MODE="scan"), mock.patch.object(pp.shutil, "which", return_value=None), mock.patch.object(sys, "argv", ["x"]): r, o = cap(pp.main)
        self.assertTrue(last(o).startswith("Result: this computer has no printing system. Next: "))

class Rooms(unittest.TestCase):
    def setUp(self): dk.PROBLEMS.clear(); dk.UNCHECKED.clear(); mr.GEAR.clear()
    def test_one_app_counts_once(self):
        self.assertEqual(mr.busy_procs("/Applications/zoom.us.app/Contents/MacOS/zoom.us"), ["Zoom"]); self.assertEqual(mr.busy_procs("ms-teams"), ["Teams"]); self.assertEqual(mr.busy_procs("/Applications/Microsoft Teams.app/Contents/MacOS/MSTeams"), ["Teams"])
    def test_scanner_is_not_a_camera(self):
        j = {"Devs": [{"FriendlyName": "HP OfficeJet scanner", "Status": "OK", "Class": "Image"}], "webcam": ["Allow", "Allow", ""], "microphone": ["Deny", "Allow", ""], "Procs": "explorer"}
        with mock.patch.multiple(mr, ps_json=lambda *a: [j], CACHES_WIN=[]): _, o = cap(mr.windows)
        self.assertIn("no camera found", o); self.assertIn("microphone is switched off", o); self.assertIn("camera access allowed", o)
    def test_fix_and_undo(self):
        c = os.path.join(tempfile.mkdtemp(dir=STICK), "Teams", "Cache"); os.makedirs(c); open(os.path.join(c, "old"), "w").close()
        with mock.patch.multiple(mr, OS="Windows", wants_fix=lambda: True, ps=lambda *a: "ms-teams"):
            cap(mr.caches, [c], "explorer"); self.assertFalse(os.path.isdir(c)); os.makedirs(c)          # Teams makes a fresh one
            r, o = cap(mr.undo); self.assertEqual(r, 1); self.assertEqual(os.listdir(c), [])             # still running: nothing moves
            with mock.patch.object(mr, "ps", lambda *a: "explorer"): r, o = cap(mr.undo)
        self.assertEqual((r, os.listdir(c)), (0, ["old"])); self.assertFalse(os.path.exists(dk.undo_file("meetingroom")))

class Detective(unittest.TestCase):
    def go(self, disk, *args):
        d = tempfile.mkdtemp(dir=STICK); os.makedirs(d + "/cmd")
        with open(d + "/cmd/diskguard_check", "w") as f: f.write(disk)
        hw.FIND.clear(); hw.UNREAD.clear(); vars(hw.kernel_log).pop("c", None)
        with mock.patch.multiple(hw, ROOT=d, FAKE=d, OS="Linux"), mock.patch.object(sys, "argv", ["x", *args]): return cap(hw.main)
    def test_unread_disk_is_not_a_healthy_one(self):
        r, o = self.go('{"disks":[{"name":"sda","desc":"d","grade":"unknown"}]}\nCouldn\'t tell how healthy the drives are.\n', "disks"); self.assertIn("NOT CHECKED", o); self.assertNotIn("good health", o)
    def test_failing_disk_is_the_answer_and_steps_stay_in_order(self):
        r, o = self.go('{"disks":[{"name":"sda","desc":"d","grade":"failing","reasons":["40 bad spots"]}]}\n'); self.assertEqual(r, 3)
        self.assertIn("a disk is failing: sda", last(o)); self.assertIn("copy your files off first", last(o)); at = [o.index(f"[{i}/8]") for i in range(1, 9)]; self.assertEqual(at, sorted(at)); self.assertNotIn("How it works", o)
    def throttle(self, counts, up_hours, ms=None):
        """counts: what the worst core's counter reads each time it is looked at."""
        d = tempfile.mkdtemp(dir=STICK); t = d + "/sys/devices/system/cpu/cpu%d/thermal_throttle/"; seq = iter(counts[1:])
        def put(p, v): os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "w").write(str(v))
        for c in range(8):          # every core of a chip reports the same moments
            put(t % c + "core_throttle_count", counts[0])
            if ms is not None: put(t % c + "core_throttle_total_time_ms", ms)
        put(d + "/proc/uptime", f"{up_hours * 3600} 0"); put(d + "/sys/class/thermal/thermal_zone0/temp", "45000")
        hw.FIND.clear()
        with mock.patch.multiple(hw, ROOT=d, FAKE=d, OS="Linux"), mock.patch.object(hw.time, "sleep", lambda s: put(t % 0 + "core_throttle_count", next(seq, counts[-1]))): return cap(hw.heat)[1]
    def test_weeks_of_short_slowdowns_are_not_overheating(self):
        for o in (self.throttle([5000], 24 * 21), self.throttle([5000], 24 * 21, ms=60000), self.throttle([150], 2, ms=900), self.throttle([400, 401], 24 * 7)):
            self.assertEqual(hw.FIND, []); self.assertIn("normal when it works hard", o); self.assertIn("ok: temperatures are normal", o); self.assertNotIn("too hot", o)
    def test_real_overheating_is_still_reported(self):
        for args, word in ((([20, 25, 31, 40], 24 * 21), "happening right now"), (([900], 10, 3600000), "10% of the time"), (([900], 2), "450 times an hour")):
            o = self.throttle(*args); self.assertEqual(hw.FIND[0][0], "warn"); self.assertIn("because it got too hot", hw.FIND[0][1]); self.assertIn(word, hw.FIND[0][1]); self.assertNotIn("temperatures are normal", o)
    def test_windows_slowdowns_need_several_hours(self):
        for n, want in ((1, 0), (2, 0), (3, 1)):
            hw.FIND.clear()
            with mock.patch.multiple(hw, OS="Windows", ps_json=lambda s, t=0: [n] if "Id=37" in s else []): cap(hw.heat)
            self.assertEqual(len(hw.FIND), want)
    def test_steps_run_side_by_side(self):
        def slow(): time.sleep(0.3); hw.say("x"); hw.warn("w", "t")
        hw.FIND.clear()
        with mock.patch.multiple(hw, STEPS=[(n, slow) for n in "abcd"], OS="Linux"), mock.patch.object(sys, "argv", ["x"]): t = time.time(); cap(hw.main); self.assertLess(time.time() - t, 0.9)
        self.assertEqual(len(hw.FIND), 4)

class Drivers(unittest.TestCase):
    def test_windows_answer(self):
        d = json.dumps([{"id": "a", "name": "Net", "cls": "Net", "code": 28, "hw": ["PCI\\VEN_8086&DEV_1"]}, {"id": "b", "name": "x", "cls": "MEDIA", "code": 28, "hw": []}]) + "\nUNBRICK-DONE"
        with mock.patch.multiple(dr, ps=lambda *a: (0, d), online=lambda: False): r, o = cap(dr.windows, False)
        self.assertEqual(r, 1); self.assertIn("and 1 more device have no working driver", last(o)); self.assertIn("get online first", last(o))
        with mock.patch.multiple(dr, ps=lambda *a: (0, d), online=lambda: True): self.assertIn("press Fix to install", last(cap(dr.windows, False)[1]))
    def test_other_linux_is_not_given_debian_names(self):
        calls = []
        with mock.patch.multiple(dr, distro=lambda: "", lin_missing_firmware=lambda: {"firmware-iwlwifi": ("Intel Wi-Fi", {"iwlwifi-1"})}, lin_no_driver=lambda: [], run=lambda c, t=0: calls.append(c) or (0, ""), online=lambda: True): r, o = cap(dr.linux, True)
        self.assertEqual(calls, []); self.assertIn("linux-firmware", o); self.assertNotIn("firmware-iwlwifi", o); self.assertEqual(r, 1)

class Kiosk(unittest.TestCase):
    def test_status_answers(self):
        d = tempfile.mkdtemp(dir=STICK); now = time.strftime("%Y-%m-%dT%H:%M:%S")
        def go(rc, hb):
            with open(os.path.join(d, "heartbeat.json"), "w") as f: json.dump(hb, f)
            with mock.patch.multiple(kg, DIR=d, CFG=os.path.join(d, "c"), UNDO=os.path.join(d, "u"), LOG=os.path.join(d, "l"), run=lambda *a: (rc, "")): return last(cap(kg.status)[1])
        self.assertIn("not protected", go(1, {})); self.assertIn("app is running", go(0, {"time": now, "appRunning": True, "state": "ok"}))
        self.assertIn("Out of order", go(0, {"time": now, "appRunning": False, "state": "outoforder"})); self.assertIn("hasn't reported", go(0, {"time": "2020-01-01T00:00:00", "appRunning": True, "state": "ok"}))

if __name__ == "__main__": unittest.main()
