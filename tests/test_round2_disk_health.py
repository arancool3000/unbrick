#!/usr/bin/env python3
"""Round two, disk health: Disk health, Copy my files off, Life support, Disk space doctor and Disk surgeon.
Image files, temp folders and stand-in functions only; never /dev.   python3 tests/test_round2_disk_health.py"""
import io, json, os, re, shutil, stat, subprocess, sys, tempfile, time, unittest
from contextlib import redirect_stdout
from unittest import mock

SF = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ScanAndFix"); sys.path.insert(0, SF)
sys.dont_write_bytecode = True
STICK = tempfile.mkdtemp(prefix="unbrick-dh-"); os.environ["UNBRICK_STICK"] = STICK; os.environ["MODE"] = "ask"
import drivetools as dt, diskguard as dg, lifesupport as ls, diskspace as sp, disksurgeon as ds
MB = 1 << 20

def tearDownModule(): shutil.rmtree(STICK, ignore_errors=True)
def out(fn, *a, **k):
    b = io.StringIO()
    with redirect_stdout(b): r = fn(*a, **k)
    return r, b.getvalue()
def write(p, data):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f: f.write(data)
    return p
def drive(name="sda", size=500 * 10**9, **k):
    d = dt.Disk(); d.name = name; d.node = d.raw = "/nowhere/" + name; d.size = size; d.model = "Test"; d.bus = "sata"; d.kind = "SSD"; d.system = True
    for a, v in k.items(): setattr(d, a, v)
    return d
QUIET = {"medium": 0, "io": 0, "link": 0}

class Grades(unittest.TestCase):
    def grade(self, attrs=(), **j):
        j = {"smart_status": {"passed": True}, "power_on_time": {"hours": 20000}, "ata_smart_attributes": {"table": list(attrs)}, **j}
        return dg.grade_facts(dg.facts_from_smartctl(j), QUIET, None)
    def test_only_recent_read_errors_in_the_drives_log_count(self):
        log = lambda *e: {"ata_smart_error_log": {"extended": {"count": len(e), "table": [{"lifetime_hours": h, "error_description": d} for h, d in e]}}}
        g, why, notes, _ = self.grade(**log((311, "Error: UNC at LBA = 0x1"), (19990, "Error: ABRT"), (19990, "Error: ICRC, ABRT 8 sectors")))
        self.assertEqual((g, why), ("healthy", [])); self.assertIn("old or minor", notes[0])
        self.assertEqual(self.grade(**log((19990, "Error: UNC at LBA = 0x1")))[0], "worn")
        self.assertEqual(self.grade(**{"ata_smart_error_log": {"summary": {"count": 4}}})[0], "worn")          # no dates: stay careful
        self.assertEqual(dg.recent_read_errors([{"lifetime_hours": 4400, "error_description": "Error: UNC"}], 70000), 1)    # 16-bit clock went round
    def test_selftest_and_old_age_values(self):
        t = lambda ok, kind: {"type": {"string": kind}, "status": {"passed": ok, "string": "" if ok else "Completed: read failure"}}
        s = lambda *x: {"ata_smart_self_test_log": {"standard": {"table": list(x)}}}
        self.assertEqual(self.grade(**s(t(True, "Extended offline"), t(False, "Extended offline")))[0], "healthy")
        self.assertEqual(self.grade(**s(t(True, "Short offline"), t(False, "Extended offline")))[0], "failing")
        a = lambda when, pre, **k: {"id": 9, "value": 1, "when_failed": when, "flags": {"prefailure": pre}, "raw": {"value": 0}, **k}
        self.assertEqual([self.grade([a(w, p)])[0] for w, p in (("now", True), ("now", False), ("past", True))], ["failing", "worn", "worn"])
        pend = {"id": 197, "value": 100, "raw": {"value": 1}}
        self.assertEqual(self.grade([dict(pend, name="Bogus_Current_Pend_Sect")])[0], "healthy"); self.assertEqual(self.grade([dict(pend, name="Current_Pending_Sector")])[0], "failing")
    def test_lines_healthy_drives_say_too(self):
        for l in ("nvme nvme0: Shutdown timeout set to 8 seconds", "I/O error, dev sda, sector 0 op 0x3:(DISCARD) flags 0x800", "EXT4-fs error (device sda2): ext4_lookup:1700: deleted inode",
                  "blk_update_request: operation not supported error, dev sda, sector 8 op 0x9:(WRITE_ZEROES)", "ata1: link is slow to respond, please be patient (ready=0)"): self.assertEqual(dg.classify(l), "", l)
        self.assertEqual([dg.classify(l) for l in ("I/O error, dev sda, sector 5 op 0x0:(READ)", "nvme nvme0: I/O 5 QID 2 timeout, aborting", "ata1: hard resetting link", "critical medium error, dev sda")], ["io", "io", "link", "medium"])
    def test_log_reaches_past_the_last_restart(self):
        seen = []
        with mock.patch.object(dg.shutil, "which", return_value="x"), mock.patch.object(dg, "run", lambda c, t=0: seen.append(c) or (0, "x")): dg._lx_log()
        self.assertNotIn("-k", seen[0]); self.assertIn("_TRANSPORT=kernel", seen[0]); self.assertIn("-7d", seen[0])
    def test_drive_that_had_this_name_before(self):
        L = ["nvme nvme0: pci function 0000:02:00.0", "nvme0n1: old error", "nvme nvme0: pci function 0000:01:00.0", "nvme0n1: mine"]
        with mock.patch.object(dg.dt, "readf", return_value="0000:01:00.0"): self.assertEqual(dg.lx_same_drive(L, drive("nvme0n1")), L[2:])
        L = ["mmcblk0: mmc0:0001 SD32G 29.7 GiB", "mmcblk0: error", "mmcblk0: mmc0:aaaa EB1QT 29.8 GiB", "mmcblk0: mine"]
        with mock.patch.object(dg.dt, "readf", return_value="EB1QT"): self.assertEqual(dg.lx_same_drive(L, drive("mmcblk0")), L[2:])
    def test_windows_events(self):
        ev = lambda i, m, p="disk": {"Id": i, "P": p, "M": m}
        bad = ev(154, r"The IO operation at logical block address 0x4c2f80 for Disk 1 (PDO name: \Device\00000030) failed due to a hardware error.")
        slow = ev(153, 'Der E/A-Vorgang an der logischen Blockadresse "0x12" für den Datenträger "1" (PDO-Name: "\\Device\\00000030") wurde wiederholt.')
        with mock.patch.object(dg, "win_log", return_value=[bad, ev(7, r"The device, \Device\Harddisk1\DR1, has a bad block.")]): self.assertEqual(dg.win_log_counts(1), {"medium": 1, "io": 1, "link": 0}); self.assertEqual(dg.win_log_counts(0), QUIET)
        with mock.patch.object(dg, "win_log", return_value=[slow] * 50): c = dg.win_log_counts(1)
        self.assertEqual(dg.grade_facts({"passed": True}, c, None)[0], "worn")          # retries alone: never "failing"

class Check(unittest.TestCase):
    def setUp(self):
        dg.STICK = STICK; dg.MODE = "auto"; shutil.rmtree(os.path.join(STICK, "Reports"), ignore_errors=True); dg.LAST[0] = None
        for k, v in dict(is_admin=lambda: True, lx_log=lambda: ([], []), OS="linux").items(): p = mock.patch.object(dg, k, v); p.start(); self.addCleanup(p.stop)
    def check(self, *rows, flags=()):
        with mock.patch.object(dg.dt, "all_disks", return_value=[d for d, _ in rows]), mock.patch.object(dg, "check_disk", lambda d, probe=True: dict(
                {"name": d.name, "desc": d.desc(), "system": d.system, "grade": "healthy", "reasons": [], "notes": [], "cable": False, "size": d.size}, **next(r for x, r in rows if x is d))): (rc, st), o = out(dg.cmd_check, [], list(flags))
        return rc, o
    def test_an_installed_app_still_checks_the_computers_drive(self):
        d = drive(stick=True)
        with mock.patch.object(dg.dt, "all_disks", return_value=[d]):
            self.assertEqual(dg.pick_disks([]), [d])
            with mock.patch.dict(os.environ, UNBRICK_RESCUE="1"): self.assertEqual(dg.pick_disks([]), [])          # started from the stick
        d.system = False
        with mock.patch.object(dg.dt, "all_disks", return_value=[d]): self.assertEqual(dg.pick_disks([]), [])
    def test_silent_drive_gets_the_read_test(self):
        with mock.patch.object(dg, "smart_json", return_value={"smart_status": {}}), mock.patch.object(dg, "probe", return_value={"done": 24, "errors": 2, "slow": 0, "stalled": 0}) as p:
            self.assertEqual(dg.check_disk(drive())["grade"], "failing"); p.assert_called_once()
    def test_last_line_says_what_and_what_next_and_other_tools_can_read_it(self):
        last = lambda o: o.strip().splitlines()[-1]
        rc, o = self.check((drive(), {})); self.assertEqual(rc, 0); self.assertIn("drives are healthy", last(o)); self.assertNotRegex(o, r"\b(worn|failing)\b")
        rc, o = self.check((drive(), {"grade": "worn"})); self.assertEqual(rc, 1); self.assertIn("is wearing out", last(o)); self.assertNotIn("drives are healthy", o)
        rc, o = self.check((drive(), {"cable": True})); self.assertEqual(rc, 3); self.assertIn(" WARNING A drive's cable or connection", last(o)); self.assertNotRegex(o, r"\bfailing\b")
        rc, o = self.check((drive(), {}), (drive("sdb", system=False), {"grade": "failing"})); self.assertEqual(rc, 3)
        self.assertRegex(last(o), r" ALERT The drive sdb \(.*? is failing\. Press 'Copy my files off' now"); self.assertLess(o.index("FAILING"), o.index("healthy"))
        self.assertNotRegex(o, "[\u2013\u2014!]")
        o = self.check((drive(), {"grade": "failing", "reasons": ["x"]}), flags=["--json"])[1]; r = json.loads(next(l for l in o.splitlines() if l.startswith("{")))["disks"][0]
        self.assertEqual((r["grade"], r["system"], r["reasons"], r["cable"]), ("failing", True, ["x"], False))
    def test_a_tool_that_just_asked_gets_the_same_answer(self):
        self.check((drive(), {"grade": "failing"}))
        with mock.patch.dict(os.environ, UNBRICK_DISK_RECENT="1"), mock.patch.object(dg, "pick_disks") as p:
            self.assertEqual(out(dg.cmd_check, [], [])[0][0], 3); p.assert_not_called()
            with mock.patch.object(dg.time, "time", return_value=time.time() + 600): p.return_value = []; out(dg.cmd_check, [], []); p.assert_called_once()

class CopyOff(unittest.TestCase):
    def setUp(self):
        dg.STICK = STICK; dg.MODE = "auto"; dg.LAST[0] = None; self.d = tempfile.mkdtemp(dir=STICK); self.home = os.path.join(self.d, "vol", "Users", "sam"); self.dest = os.path.join(self.d, "to"); os.makedirs(self.dest)
        write(self.home + "/Documents/a.txt", b"hello"); os.makedirs(self.home + "/Desktop")
    def grab(self, grade, listing=None):
        d = drive(); st = {"time": time.time(), "host": dg.HOST, "disks": [{"name": "sda", "desc": d.desc(), "size": d.size, "system": True, "grade": grade}], "failing": ["sda"] if grade == "failing" else []}
        real = dg.Walker.listdir
        with mock.patch.object(dg, "load_state", return_value=st), mock.patch.object(dg.dt, "all_disks", return_value=[d]), mock.patch.object(dg, "volumes_of", return_value=[(self.d + "/vol", "sda1")]), mock.patch.object(dg, "lx_mount_ro", return_value=[]), \
             mock.patch.object(dg, "disks_of_path", lambda p: {"sda"} if "/vol" in p else {"usb"}), mock.patch.object(dg.Walker, "listdir", lambda s, p: listing(s, p) if listing and listing(s, p) is not None else real(s, p)):
            return out(dg.cmd_grab, [], [], {"to": self.dest})
    def saved(self): return [f for _, _, fs in os.walk(self.dest) for f in fs if f == "a.txt"]
    def test_worn_or_silent_main_drive_is_copied_when_asked(self):
        for g in ("worn", "unknown", "failing"):
            rc, o = self.grab(g); self.assertEqual(rc, 0, o); self.assertEqual(self.saved(), ["a.txt"]); self.assertEqual("then replace the drive" in o, g == "failing")
        rc, o = self.grab("healthy"); self.assertEqual(rc, 0); self.assertIn("looks healthy, so nothing was copied", o)
    def test_a_folder_the_computer_keeps_shut_is_never_called_saved(self):
        def shut(w, p):
            if p.endswith("Desktop"): w.unreadable.append((p, "denied")); return []
        rc, o = self.grab("failing", shut); self.assertEqual(rc, 1); self.assertRegex(o, r"WARNING .*Desktop.* NOT in the copy")
    def test_encrypted_or_lvm_system_is_found(self):
        d = drive(parts=[{"name": "sda2", "mount": ""}])
        with mock.patch.object(dg, "OS", "linux"), mock.patch.object(dg, "lx_mounts", return_value=[("/dev/dm-0", "/", "ext4", []), ("/dev/dm-9", "/mnt/other", "ext4", []), ("/dev/loop3", "/snap/x", "squashfs", [])]), mock.patch.object(dg, "lx_disks_of_dev", lambda k: {"dm-0": {"sda", "dm-0"}}.get(k, {"sdq"})):
            self.assertEqual(dg.volumes_of(d), [("/", "dm-0")])
    def test_never_copies_onto_the_computers_own_drive(self):
        with mock.patch.object(dg.dt, "all_disks", return_value=[drive(stick=True)]), mock.patch.object(dg, "lx_mounts", return_value=[]), mock.patch.object(dg, "OS", "linux"), mock.patch.object(dg, "disks_of_path", return_value={"sda"}):
            self.assertEqual(dg.candidates({"sdb"}), [])

FAKE = """#!/usr/bin/env python3
import json, os, sys
p = os.environ["FAKE_STATE"]; s = json.load(open(p)); a = sys.argv[1:]; n = os.path.basename(sys.argv[0])
if n == "pmset":
    if a[:1] == ["-g"]:
        for f, t in (("-b", "Battery Power:"), ("-c", "AC Power:")): print(t); [print(f" {k:20} {v}") for k, v in s[f].items()]
    else:
        for f in (["-b", "-c"] if a[0] == "-a" else [a[0]]): s[f][a[1]] = a[2]
elif a[0] == "/q": print("GUID 54533251\\n    Current AC Power Setting Index: 0x%08x\\n    Current DC Power Setting Index: 0x%08x" % tuple(s["cap"]))
elif a[0] == "/setacvalueindex": s["cap"][0] = int(a[-1])
elif a[0] == "/setdcvalueindex": s["cap"][1] = int(a[-1])
json.dump(s, open(p, "w"))
"""
class LifeSupport(unittest.TestCase):
    def assess(self, heat="  ok: fine\n", mem="  ok: fine\n", rc=0, disks=({"grade": "healthy", "system": True},), slow="  ok\n", mode="scan"):
        def fake(cmd, **k):
            n = os.path.basename(cmd[1]) if len(cmd) > 1 else ""
            if n == "diskguard.py": return mock.Mock(returncode=rc, stdout=json.dumps({"disks": list(disks)}))
            if n == "slowpc.py": self.assertEqual(k["env"]["UNBRICK_DISK_RECENT"], "1"); return mock.Mock(returncode=0, stdout=slow)
            return mock.Mock(returncode=0, stdout=heat if "heat" in cmd else mem)
        with mock.patch.object(ls.subprocess, "run", fake), mock.patch.object(ls, "MODE", mode), mock.patch.object(ls, "OS", "Linux"): return out(ls.main, [])[1]
    def test_weak_charger_isnt_called_overheating(self):
        o = self.assess(heat="  PROBLEM: the Pi is not getting enough power (under-voltage) right now.\n     What to do: use the official supply.\n")
        self.assertNotIn("overheating", o); self.assertIn("PROBLEM: the Pi is not getting enough power", o); self.assertIn("official supply", o); self.assertIn("follow 'What to do' above", o.splitlines()[-1])
    def test_heat_is_seen_on_a_mac_and_a_busy_laptop_is_left_alone(self):
        o = self.assess(heat="  WORTH KNOWING: the Mac is slowing its processor to 60% right now, usually because of heat.\n     What to do: clean the vents.\n"); self.assertIn("it's overheating", o); self.assertIn("Fix would cap", o)
        o = self.assess(heat="  WORTH KNOWING: the processor slowed itself down 900 times because it got too hot.\n"); self.assertNotIn("cap the processor", o); self.assertNotIn("not checked", o); self.assertIn("no life-threatening", o)
    def test_disk_answers(self):
        o = self.assess(rc=3, disks=[{"grade": "failing", "system": True}]); self.assertRegex(o.splitlines()[-1], "Result: its disk is failing.*press 'Copy my files off' now, then press Fix here")
        o = self.assess(rc=3, disks=[{"grade": "healthy", "system": True}, {"name": "sdb", "grade": "failing", "system": False}]); self.assertIn("sdb, a second disk, is failing", o); self.assertNotIn("the writes that wear it out", o)
        o = self.assess(slow="  SLOWING IT DOWN: 'WindowServer' is using 99% of a processor core\n"); self.assertIn("Next: restart the computer", o)
    def round_trip(self, OS, state, fix):
        d = tempfile.mkdtemp(dir=STICK); sp_ = os.path.join(d, "s.json"); json.dump(state, open(sp_, "w"))
        for n in ("pmset", "powercfg"): p = write(os.path.join(d, n), FAKE.encode()); os.chmod(p, 0o755)
        with mock.patch.dict(os.environ, FAKE_STATE=sp_, PATH=d + os.pathsep + os.environ["PATH"]), mock.patch.object(ls, "OS", OS), mock.patch.object(ls, "MODE", "auto"), mock.patch.object(ls, "STATE", d), mock.patch.object(ls, "LOG", d + "/applied.json"):
            o = out(fix)[1]; mid = json.load(open(sp_)); again = out(fix)[1]; r, u = out(ls.undo)
        self.assertIn("FIXED", o); self.assertNotIn("FIXED", again); self.assertEqual(r, 0, u); self.assertEqual(json.load(open(sp_)), state); self.assertNotIn("cpu-", u); return mid
    def test_fix_then_undo(self):
        m = self.round_trip("Darwin", {"-b": {"lowpowermode": "1", "hibernatemode": "3"}, "-c": {"lowpowermode": "0", "hibernatemode": "0"}}, lambda: (ls.cap_cpu(), ls.save_disk()))
        self.assertEqual((m["-c"]["lowpowermode"], m["-b"]["hibernatemode"]), ("1", "0"))
        self.assertEqual(self.round_trip("Windows", {"cap": [100, 60]}, ls.cap_cpu)["cap"], [70, 60])
    def test_own_update_rule_isnt_blamed_on_work(self):
        with mock.patch.object(ls, "OS", "Windows"), mock.patch.object(ls, "MODE", "auto"), mock.patch.object(ls, "saved", return_value=[{"kind": "win-nags"}]), mock.patch.object(ls, "ps", return_value="22H2"): o = out(ls.quiet_nags)[1]
        self.assertIn("Already done", o); self.assertIn("October 2025", o)

class DiskSpace(unittest.TestCase):
    def setUp(self):
        self.h = tempfile.mkdtemp(dir=STICK); self.rev = os.path.join(self.h, "Unbrick clean-up")
        for k, v in dict(HOME=self.h, REVIEW=self.rev, MANIFEST=self.rev + "/moved.json", STICK=STICK, OS="Linux", SHUT=[], LOG=[]).items(): p = mock.patch.object(sp, k, v); p.start(); self.addCleanup(p.stop)
        real = sp.places; p = mock.patch.object(sp, "places", lambda: [x for x in real() if x[1].startswith(self.h)]); p.start(); self.addCleanup(p.stop)
        now = time.time; p = mock.patch.object(sp.time, "time", lambda: now() + 40 * 86400); p.start(); self.addCleanup(p.stop)
        for n, m in (("Downloads/Setup.exe", 12), ("Documents/a.mov", 30), (".cache/app/x", 60), (".cache/rclone/wait", 11)): write(os.path.join(self.h, n), os.urandom(1024) * 1024 * m)
    def go(self, mode, *a):
        with mock.patch.object(sp, "MODE", mode), mock.patch.object(sp.sys, "argv", ["x", *a]): return out(sp.main)
    def files(self): return sorted(os.path.relpath(os.path.join(r, f), self.h) for r, _, fs in os.walk(self.h) for f in fs)
    def test_home_of_the_person_not_of_the_admin(self):
        c = "import sys; sys.dont_write_bytecode=True; sys.path.insert(0, sys.argv[1]); import diskspace; print(diskspace.HOME)"
        self.assertEqual(subprocess.run([sys.executable, "-c", c, SF], env=dict(os.environ, HOME="/root", UNBRICK_HOME=self.h), capture_output=True, text=True).stdout.strip(), self.h)
    def test_every_file_counts_once_and_for_what_it_takes(self):
        with open(os.path.join(self.h, "Documents", "vm.img"), "wb") as f: f.truncate(50 << 30)
        tops, kinds, big, by, inside = sp.walk_home(time.time() + 9 + 40 * 86400, sp.places())
        self.assertEqual(inside["Downloads"][0] // MB, 12); self.assertEqual(kinds["Videos"] // MB, 30); self.assertNotIn("Installers", kinds); self.assertLess(sum(tops.values()), 200 * MB)
        self.assertLess(abs(sum(tops.values()) - sum(kinds.values()) - sum(x[0] for x in inside.values())), 1000); self.assertEqual(inside["App caches"][1] // MB, 60)      # not rclone's unsent files
    def test_files_inside_apps_arent_offered_as_duplicates(self):
        for n in ("AppData/x/a.mov", "Pictures/Photos Library.photoslibrary/a.mov", ".steam/a.mov", "Documents/b.mov"): p = os.path.join(self.h, n); os.makedirs(os.path.dirname(p), exist_ok=True); shutil.copy(self.h + "/Documents/a.mov", p)
        by = sp.walk_home(time.time() + 99, ())[3]
        self.assertEqual(sorted(os.path.basename(p) for p in max(by.values(), key=len)), ["a.mov", "b.mov"])
    def test_check_fix_undo(self):
        before = self.files(); rc, o = self.go("scan"); self.assertEqual((rc, self.files()), (0, before)); self.assertRegex(o.strip().splitlines()[-1], r"Result: .*Next: press Fix to free about 60\.0 MB and set aside 1 old installer \(12\.0 MB\)\.")
        rc, o = self.go("auto"); self.assertRegex(o, r"(?m)^\d\d:\d\d:\d\d FIXED set aside old installer Setup\.exe"); self.assertIn(".cache/rclone/wait", self.files()); self.assertNotIn(".cache/app/x", self.files()); self.assertNotIn("Downloads/Setup.exe", self.files())
        rc, o = self.go("auto", "undo"); self.assertEqual(rc, 0); self.assertIn("Downloads/Setup.exe", self.files()); self.assertFalse(os.path.exists(self.rev))
    def test_nothing_moves_if_it_cant_be_noted(self):
        with mock.patch.object(sp, "save_manifest", side_effect=OSError(28, "full")): o = self.go("auto")[1]
        self.assertIn("left alone", o); self.assertIn("Downloads/Setup.exe", self.files())
        sp.save_manifest([{"from": "a"}])
        with mock.patch.object(sp.json, "dump", side_effect=OSError(28, "full")), self.assertRaises(OSError): sp.save_manifest([])
        self.assertEqual(sp.load_manifest(), [{"from": "a"}])                 # a full disk doesn't lose the way back
    def test_app_in_use_isnt_an_installer(self):
        p = write(self.h + "/Downloads/Tool.AppImage", b"x"); os.chmod(p, 0o755); self.assertEqual([e.name for e, _ in sp.old_installers()], ["Setup.exe"])
    @unittest.skipUnless(hasattr(os, "geteuid") and os.geteuid() == 0, "needs admin rights")
    def test_new_folders_belong_to_the_person(self):
        os.chown(self.h, 12345, 12345); self.go("auto")
        for r, dirs, fs in os.walk(self.rev): self.assertEqual(os.stat(r).st_uid, 12345, r)
        self.assertEqual(os.stat(self.rev + "/moved.json").st_uid, 12345)

def ntfs(size):
    b = bytearray(512); b[0:11] = b"\xebR\x90NTFS    "; b[11:13] = b"\0\2"; b[13] = 8; b[0x28:0x30] = (size // 512 - 1).to_bytes(8, "little"); b[510:] = b"\x55\xaa"; return bytes(b)

class Surgeon(unittest.TestCase):
    def setUp(self): ds.TOLD.clear(); self.d = tempfile.mkdtemp(dir=STICK)
    def image(self, name, size, *bits):
        p = os.path.join(self.d, name)
        with open(p, "wb") as f:
            f.truncate(size)
            for o, b in bits: f.seek(o); f.write(b)
        return p
    def main(self, *a, mode="scan", typed=""):
        with mock.patch.object(ds, "MODE", mode), mock.patch.object(ds.sys, "stdin", io.StringIO(typed)): return out(ds.main, list(a))
    def test_big_disk_is_quick(self):
        size = 400 << 30; n = 390 << 30; p = self.image("big.img", size, (MB, ntfs(n)), (MB + n - 512, ntfs(n))); reads = []
        real = ds.Disk.read
        with mock.patch.object(ds.Disk, "read", lambda s, o, k: reads.append(o) or real(s, o, k)): d = ds.Disk(p); c, o = out(ds.scan_disk, d); d.close()
        self.assertEqual([(x["start"], x["size"]) for x in c], [(MB, n)]); self.assertLess(len(reads), 25000)
        class Huge:            # --deep on 4 TB used to build a list of a billion numbers first
            size = 4 << 40
            def read(s, o, k): return ntfs(s.size - MB)[:k] if o == 0 else ntfs(s.size - MB) if o == s.size - MB - 512 else b""
        self.assertEqual(len(out(ds.scan_disk, Huge(), True)[0]), 1)
    def test_mac_formatted_drive_is_found(self):
        h = bytearray(1536); h[1024:1026] = b"H+"; h[1064:1068] = (4096).to_bytes(4, "big"); h[1068:1072] = (20000).to_bytes(4, "big")
        d = ds.Disk(self.image("mac.img", 300 * MB, (409640 * 512, bytes(h)))); self.assertEqual([(c["kind"], c["start"]) for c in out(ds.scan_disk, d)[0]], [("HFS+", 409640 * 512)]); d.close()
    @unittest.skipUnless(shutil.which("mkfs.ext4") and shutil.which("mkfs.vfat") and shutil.which("e2fsck"), "needs mkfs")
    def test_lost_table_check_repair_undo(self):
        raw = {}
        for n, size, cmd in (("ext", 40, ["mkfs.ext4", "-q", "-b", "1024"]), ("fat", 40, ["mkfs.vfat", "-F32", "-s1"])):
            p = self.image(n, size * MB); subprocess.run(cmd + [p], check=True, capture_output=True); raw[n] = bytearray(open(p, "rb").read())
        raw["ext"][1024:2048] = bytes(1024); raw["fat"][:512] = bytes(512)          # both have lost their first page
        img = self.image("disk with space.img", 100 * MB, (MB, raw["ext"]), (41 * MB, raw["fat"])); before = open(img, "rb").read()
        rc, o = self.main(img); self.assertEqual(rc, 1); self.assertIn("ext4 (the Linux file system) at 1.0 MB, size 40.0 MB", o)      # not 9 MB, where its spare is
        self.assertIn(f"--apply '{img}'", o); self.assertEqual(open(img, "rb").read(), before)
        rc, o = self.main("--apply", "--backup", self.d + "/bk", img, typed="REBUILD\n"); self.assertEqual(rc, 0, o); self.assertIn("Result: repaired", o)
        ds.TOLD.clear(); rc, o = self.main(img); self.assertEqual(rc, 0, o); self.assertEqual(o.count("  ok: "), 3); self.assertIn("Result: nothing to repair", o); self.assertLess(len(o.splitlines()), 16)
        rc, o = self.main("undo", self.d + "/bk", typed="UNDO\n"); self.assertEqual(open(img, "rb").read(), before)
    def test_damage_it_cant_repair_isnt_nothing_to_repair(self):
        e = bytearray(512); e[446 + 4] = 7; e[454:458] = (2048).to_bytes(4, "little"); e[458:462] = (20480).to_bytes(4, "little"); e[510:] = b"\x55\xaa"
        for p in (self.image("empty.img", 20 * MB), self.image("lost.img", 20 * MB, (0, bytes(e)))):
            rc, o = self.main(p); self.assertEqual(rc, 1, o); self.assertIn("can't be repaired safely", o); self.assertIn("Deep Recovery", o)
        with self.assertRaisesRegex(ds.Stop, "no backup"): self.main("undo", self.d)
    def unreadable(self, lo, hi):
        real = os.read
        def read(fd, n):
            pos = os.lseek(fd, 0, 1)
            if stat.S_ISREG(os.fstat(fd).st_mode) and pos + n > lo and pos < hi:
                if pos < lo: return real(fd, lo - pos)
                raise OSError(5, "Input/output error")
            return real(fd, n)
        return mock.patch.object(ds.os, "read", read)
    def test_a_dying_disk_is_left_alone(self):
        p = self.image("dying.img", 20 * MB); before = open(p, "rb").read()
        with self.unreadable(0, 4096), self.assertRaisesRegex(ds.Stop, "Copy my files off"): self.main("--apply", p, typed="REBUILD\n")
        with self.unreadable(0, 20 * MB), mock.patch.object(ds.Disk, "write") as w, self.assertRaisesRegex(ds.Stop, "too much of this disk can't be read"): self.main(p, mode="auto")
        w.assert_not_called(); self.assertEqual(open(p, "rb").read(), before)
        with self.unreadable(8192, 12288): rc, o = self.main("image", p, self.d + "/copy.img")
        self.assertEqual(rc, 1); self.assertIn("4.0 KB couldn't be read", o); self.assertEqual(os.path.getsize(self.d + "/copy.img"), 20 * MB)
    def test_4k_sectors_and_reserved_partitions(self):
        p = self.image("a.img", 20 * MB); real = ds.Disk.__init__
        def four(s, *a, **k): real(s, *a, **k); s.sector = 4096
        with mock.patch.object(ds.Disk, "__init__", four), self.assertRaisesRegex(ds.Stop, "4 KB sectors"): self.main(p)
        ents = bytearray(128 * 128); ents[:16] = __import__("uuid").UUID("E3C9E316-0B5C-4DB8-817D-F92DF00215AE").bytes_le; ents[16:32] = b"x" * 16; ents[32:40] = (2048).to_bytes(8, "little"); ents[40:48] = (4095).to_bytes(8, "little")
        n = 20 * MB // 512; crc = ds.zlib.crc32(bytes(ents)); g = b"g" * 16
        p = self.image("msr.img", 20 * MB, (0, ds.protective_mbr(n)), (512, ds.gpt_header(g, 1, n - 1, 34, n - 34, 2, 128, 128, crc)), (1024, bytes(ents)), ((n - 33) * 512, bytes(ents)), ((n - 1) * 512, ds.gpt_header(g, n - 1, 1, 34, n - 34, n - 33, 128, 128, crc)))
        rc, o = self.main(p); self.assertEqual(rc, 0, o); self.assertIn("Windows keeps for itself", o)

if __name__ == "__main__": unittest.main()
