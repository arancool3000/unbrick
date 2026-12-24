#!/usr/bin/env python3
"""Round two tests for the drive tools: no drive is called fake or failing for being unplugged, a drive in use is never
written, and Windows and Mac drives are handled as they really are. Files and stand-ins only, never /dev.
python3 tests/test_round2_drives.py"""
import errno, io, json, os, plistlib, shutil, signal, struct, subprocess, sys, tempfile, time, unittest
from contextlib import redirect_stdout
from unittest import mock

SF = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ScanAndFix"); sys.path.insert(0, SF)
sys.dont_write_bytecode = True
STICK = tempfile.mkdtemp(prefix="unbrick-drives2-"); os.environ["UNBRICK_STICK"] = STICK; os.environ["MODE"] = "ask"
import drivetools as dt, formatter as fm
MB = 1 << 20

def tearDownModule(): shutil.rmtree(STICK, ignore_errors=True)
def out(fn, *a, **k):
    b = io.StringIO()
    with redirect_stdout(b): r = fn(*a, **k)
    return r, b.getvalue()
def drive(name="sdz", size=256 * MB, serial="AAA", raw="", **k):
    d = dt.Disk(); d.name = name; d.node = "/nowhere/" + name; d.raw = raw; d.size = size; d.serial = serial; d.model = "Stick"; d.bus = "usb"
    d.extra["number"] = 9
    for a, v in k.items(): setattr(d, a, v)
    return d
last = lambda text: [l for l in text.splitlines() if l.strip()][-1]

class Fake:
    """A stand-in for RawDev: a stick that claims more than its 'real' size, breaks, is locked or is pulled out."""
    real, kind, dies, there = 256 * MB, "good", None, True
    def __init__(s, disk, write=False): s.disk = disk; s.size = disk.size; Fake.mem = getattr(Fake, "mem", None) or bytearray(Fake.real)
    def __enter__(s): return s
    def __exit__(s, *a): pass
    def sync(s): pass
    def check(s, off):
        if Fake.dies is not None and off >= Fake.dies: Fake.there = Fake.kind != "pulled"; raise OSError(errno.EIO, "x")
    def write(s, off, data):
        if Fake.kind == "locked": raise OSError(errno.EACCES, "x")
        s.check(off)
        if Fake.kind == "wrap": off %= Fake.real
        elif off >= Fake.real or Fake.kind == "ignores": return
        Fake.mem[off:off + len(data)] = data
    def read(s, off, n):
        s.check(off)
        if Fake.kind == "wrap": off %= Fake.real
        return bytes(Fake.mem[off:off + n]).ljust(n, b"\0")

class Sizes(unittest.TestCase):
    def go(self, cmd, kind, real=128, dies=None, size=128, quick=True):
        Fake.mem, Fake.real, Fake.kind, Fake.dies, Fake.there = None, real * MB, kind, dies and dies * MB, True
        with mock.patch.object(dt, "RawDev", Fake), mock.patch.object(dt, "all_disks", lambda: [drive(size=size * MB)] if Fake.there else [drive("sdq")]), \
             mock.patch.object(dt, "is_admin", return_value=True), mock.patch.object(dt, "countdown"), mock.patch.object(dt, "release_disk"), \
             mock.patch.object(dt, "give_back_disk") as back, mock.patch.object(dt, "quick_fake_check", dt.quick_fake_check if quick else lambda *a: None):
            try: r = out(cmd, ["sdz"], ["--yes-erase-sdz"])
            except dt.Stop as e: r = "stop", str(e)
            back.assert_called_once(); return r
    def test_genuine(self):
        rc, o = self.go(dt.cmd_capacity, "good"); self.assertEqual(rc, 0, o); self.assertIn("genuine", last(o)); self.assertNotIn("FAKE", o)
    def test_fakes_are_caught_early(self):
        for kind, real, most in (("wrap", 64, "67.1 MB"), ("loses", 70, None)):
            rc, o = self.go(dt.cmd_capacity, kind, real); self.assertEqual(rc, 1, o); self.assertIn("ALERT FAKE", o); self.assertIn("return it", last(o)); self.assertNotIn("[2/3]", o)
            if most: self.assertIn("at most " + most, o)
    def test_fakes_the_quick_look_misses(self):
        for kind in ("wrap", "loses"):
            rc, o = self.go(dt.cmd_capacity, kind, 70, quick=False); self.assertEqual(rc, 1, o); self.assertIn("ALERT FAKE", o); self.assertIn("only about 7", o)
    def test_pulled_out_is_not_fake(self):
        for cmd in (dt.cmd_capacity, dt.cmd_wipe):
            for quick in (True, False):
                rc, o = self.go(cmd, "pulled", dies=100, quick=quick); self.assertEqual(rc, "stop", o); self.assertIn("disappeared", o); self.assertNotIn("FAKE", o)
    def test_write_protected_is_not_fake(self):
        for cmd in (dt.cmd_capacity, dt.cmd_wipe):
            rc, o = self.go(cmd, "locked"); self.assertEqual(rc, "stop", o); self.assertIn("nothing was changed", o); self.assertIn("lock switch", o)
    def test_worn_out(self):
        rc, o = self.go(dt.cmd_capacity, "ignores"); self.assertEqual(rc, 1); self.assertIn("didn't keep anything", o); self.assertNotIn("FAKE", o)
        rc, o = self.go(dt.cmd_wipe, "ignores"); self.assertEqual(rc, 1); self.assertIn("destroy it", o)
        rc, o = self.go(dt.cmd_capacity, "breaks", dies=100); self.assertEqual(rc, 1); self.assertIn("fake or failing", o); self.assertNotIn("FAKE", o)
    def test_wipe(self):
        rc, o = self.go(dt.cmd_wipe, "good"); self.assertEqual(rc, 0, o); self.assertIn("is wiped", last(o))
    def test_health_of_a_pulled_drive(self):
        with mock.patch.object(dt, "need_admin"), mock.patch.object(dt, "find_tool", return_value=""), mock.patch.object(dt, "OS", "linux"):
            Fake.mem, Fake.kind, Fake.dies, Fake.there, Fake.real = None, "pulled", 9 * MB, True, 256 * MB
            with mock.patch.object(dt, "RawDev", Fake), mock.patch.object(dt, "all_disks", lambda: [drive()] if Fake.there else [drive("sdq")]):
                with self.assertRaisesRegex(dt.Stop, "disappeared"): out(dt.cmd_health, ["sdz"], [])
                Fake.there, Fake.dies = True, None; o = out(dt.cmd_health, ["sdz"], [])[1]
        self.assertIn("only by reading parts", last(o)); self.assertNotIn("healthy", o)
    def test_long_jobs_print_little(self):
        now = [0.0]
        with mock.patch.object(dt.time, "time", lambda: now[0]):
            def job():
                p = dt.Progress("written", 40000)
                for i in range(1, 40001): now[0] = float(i); p.at(i)
            o = out(job)[1]
        self.assertLess(len(o.splitlines()), 110); self.assertIn("100%", last(o))

class InUse(unittest.TestCase):
    def test_writing_asks_linux_for_the_drive_alone(self):
        img = os.path.join(STICK, "x.img"); open(img, "wb").close(); seen = []; real = os.open
        with mock.patch.object(dt, "OS", "linux"), mock.patch.object(dt.os, "open", side_effect=lambda p, f, *a: seen.append(f) or real(p, f)):
            dt.RawDev(drive(raw=img)).close(); dt.RawDev(drive(raw=img), write=True).close()
        self.assertFalse(seen[0] & os.O_EXCL); self.assertTrue(seen[-1] & os.O_EXCL)
        with mock.patch.object(dt, "OS", "linux"), mock.patch.object(dt.os, "open", side_effect=OSError(errno.EBUSY, "x")):
            with self.assertRaisesRegex(dt.Stop, "in use"): dt.RawDev(drive(raw=img), write=True)
    def test_formatter_stops_when_in_use(self):
        D = dict(dev="/dev/zz", size=32 * 10**9, fs="", label="X", mounts=[], model="S", bus="usb", readonly=False, is_stick=False, serial="1", parts=["/dev/zz1"])
        calls = []; tty = mock.Mock(); tty.isatty.return_value = True
        def fake(c, **k): calls.append(c); return mock.Mock(returncode=1 if "-n" in c else 0)
        with mock.patch.object(fm, "OS", "Linux"):
            for action in ("fat32", "exfat", "ntfs", "ext4", "fixsize", "erase", "raw"):
                steps = fm.plan(D, action, "")[0]; self.assertIn("umount", steps[0]); calls.clear()
                with mock.patch.object(fm.sys, "stdin", tty), mock.patch("builtins.input", return_value="zz 32.0 GB"), mock.patch.object(fm, "disks", return_value=[D]), \
                     mock.patch.object(fm.shutil, "which", side_effect=lambda x: x), mock.patch.object(fm, "still_open", return_value=[]), mock.patch.object(fm.subprocess, "run", side_effect=fake):
                    r, o = out(fm.apply, D, steps, action)
                self.assertEqual((r, len(calls)), (1, 1), action); self.assertIn("Nothing was changed", last(o))
                if action != "erase": self.assertEqual(steps[1], ["sudo", "wipefs", "-a", "/dev/zz1", "/dev/zz"])
    def test_same_reader_other_card(self):
        card = lambda l: drive(serial="READER", parts=[{"name": "sdz1", "size": 5, "label": l}])
        with mock.patch.object(dt, "all_disks", return_value=[card("WEDDING")]):
            with self.assertRaisesRegex(dt.Stop, "WEDDING"): dt.check_same_drive(card("OLD"))
        with mock.patch.object(dt, "all_disks", return_value=[card("OLD")]): dt.check_same_drive(card("OLD"))
    def test_no_erase_that_reaches_other_drives(self):
        d = drive("nvme0n2", bus="nvme")
        with mock.patch.object(dt, "OS", "linux"), mock.patch.object(dt.shutil, "which", return_value="x"), mock.patch.object(dt, "run", return_value=(0, "", "")) as r:
            with mock.patch.object(dt.glob, "glob", return_value=["nvme0n1", "nvme0n2"]): self.assertEqual(out(dt.builtin_erase, d)[0], "")
            r.assert_not_called()
            with mock.patch.object(dt.glob, "glob", return_value=["nvme0n2"]): self.assertTrue(out(dt.builtin_erase, d)[0])
    def test_ssd_password_is_told_first(self):
        sent = []
        def run(c, t=0): sent.append((c, buf.getvalue())); return 0, "supported: enhanced erase\n", ""
        buf = io.StringIO()
        with mock.patch.object(dt, "OS", "linux"), mock.patch.object(dt.shutil, "which", return_value="x"), mock.patch.object(dt, "run", run), redirect_stdout(buf):
            dt.builtin_erase(drive(bus="sata", ssd=True))
        c, said = next(x for x in sent if "--security-set-pass" in x[0]); self.assertIn("it is: " + c[c.index("--security-set-pass") + 1], said)
    def test_stop_button(self):
        p = subprocess.Popen([sys.executable, "-B", "-c", f"import sys, time; sys.path.insert(0, {SF!r}); import drivetools as d\n"
                              "def m(a): d.WRITING.append('sdz'); print('go', flush=True); time.sleep(20)\nd.main = m; d.entry()"], stdout=subprocess.PIPE, text=True)
        self.assertEqual(p.stdout.readline(), "go\n"); p.send_signal(signal.SIGTERM); o = p.communicate(timeout=10)[0]
        self.assertEqual(p.returncode, 130); self.assertIn("only partly erased", o)

class Windows(unittest.TestCase):
    """The volume locking, with a stand-in for Windows' own functions."""
    def lock(self, disk, busy=(), number=9):
        log = []; vols = {"\\\\?\\Volume{a}": 0, "\\\\?\\Volume{b}": number}; order = list(vols); self.log = log; at = [0]
        class K:
            def FindFirstVolumeW(s, buf, n): buf.value = order[0] + "\\"; return 77
            def FindNextVolumeW(s, h, buf, n):
                at[0] += 1
                if at[0] >= len(order): return 0
                buf.value = order[at[0]] + "\\"; return 1
            def FindVolumeClose(s, h): pass
            def CreateFileW(s, path, access, *a): h = 100 + order.index(path) + (1000 if access else 0); log.append(("open", path, bool(access))); return h
            def CloseHandle(s, h): log.append(("close", h))
            def DeviceIoControl(s, h, code, a, b, buf, size, got, o):
                n = vols[order[h % 100]]
                if code == dt.EXTENTS: b = struct.pack("<IIIIQQ", 1, 0, n, 0, MB, 5 * MB); buf[:len(b)] = b; got._obj.value = len(b); return 1
                if code == dt.DEVNUM: return 0
                log.append((code, h)); return 0 if code in busy else 1
        with mock.patch.object(dt, "win_api", return_value=K()), mock.patch.object(dt.time, "sleep"): return dt.win_lock(disk)
    def test_only_this_drive_is_locked_and_let_go(self):
        d = drive("disk9", parts=[{"name": "disk9p1", "letter": "E"}]); self.lock(d)
        self.assertEqual([x for x in self.log if x[0] == "open" and x[2]], [("open", "\\\\?\\Volume{b}", True)])
        self.assertEqual([x for x in self.log if x[0] in (dt.LOCK, dt.DISMOUNT)], [(dt.LOCK, 1101), (dt.DISMOUNT, 1101)]); self.assertNotIn(("close", 1101), self.log)
        dt.win_unlock(d); self.assertIn(("close", 1101), self.log)
    def test_open_file_stops_it(self):
        d = drive("disk9")
        with self.assertRaisesRegex(dt.Stop, "still using it"): self.lock(d, busy=(dt.LOCK,))
        self.assertIn(("close", 1101), self.log); self.assertNotIn(dt.DISMOUNT, [x[0] for x in self.log]); self.assertNotIn("locks", d.extra)
    def test_unknown_volumes_stop_it(self):
        with self.assertRaisesRegex(dt.Stop, "isn't safe"): self.lock(drive("disk9", parts=[{"name": "disk9p1", "letter": "E"}]), number=3)
    D = dict(dev="disk2", n=2, size=64 * 10**9, fs="", label="X", mounts=["E:"], model="S", bus="USB", readonly=False, is_stick=False, serial="1")
    def test_big_fat32_is_a_real_file_system(self):
        with mock.patch.object(fm, "OS", "Windows"):
            steps = fm.plan(self.D, "camera", "my card")[0]; self.assertEqual(steps[-1], ["(built-in)", "fat32", "32768", "MY CARD"])
            self.assertIsNone(fm.plan(dict(self.D, size=3 * 10**12), "fat32", "")[0])
        if not shutil.which("fsck.vfat"): self.skipTest("no fsck.vfat")
        img = os.path.join(STICK, "f.img"); size = 64 * 10**9
        with open(img, "wb") as f:
            f.truncate(size)
            for off, data in fm.fat32_blocks(size, MB, 32768, "MY CARD"): f.seek(off); f.write(data)
        r = subprocess.run(["fsck.vfat", "-n", img], capture_output=True, text=True); os.remove(img); self.assertEqual(r.returncode, 0, r.stdout)
    def test_policy_only_touched_when_set(self):
        for answer, want in (("", 1), ("    WriteProtect    REG_DWORD    0x0\r\n", 1), ("    WriteProtect    REG_DWORD    0x1\r\n", 2)):
            with mock.patch.object(fm, "OS", "Windows"), mock.patch.object(fm, "run", return_value=answer): self.assertEqual(len(fm.plan(self.D, "unlock", "")[0]), want, answer)

class Mac(unittest.TestCase):
    """What diskutil says on an Apple silicon MacBook with an APFS disk, an SD card in its slot and a stick."""
    WHOLE = [{"DeviceIdentifier": "disk0", "Partitions": [{"DeviceIdentifier": "disk0s2", "Content": "Apple_APFS"}]},
             {"DeviceIdentifier": "disk4", "Size": 10**12, "Partitions": [{"DeviceIdentifier": "disk4s1", "Content": "EFI", "VolumeName": "EFI"}, {"DeviceIdentifier": "disk4s2", "Content": "Apple_APFS"}]},
             {"DeviceIdentifier": "disk6", "Size": 64 * 10**9, "Partitions": [{"DeviceIdentifier": "disk6s1", "Content": "Windows_NTFS", "VolumeName": "WEDDING", "MountPoint": "/Volumes/WEDDING"}]}]
    BOX = [{"DeviceIdentifier": "disk3", "APFSPhysicalStores": [{"DeviceIdentifier": "disk0s2"}], "APFSVolumes": [{"DeviceIdentifier": "disk3s1", "VolumeName": "Macintosh HD", "MountPoint": "/"}]},
           {"DeviceIdentifier": "disk5", "APFSPhysicalStores": [{"DeviceIdentifier": "disk4s2"}], "APFSVolumes": [
               {"DeviceIdentifier": "disk5s1", "VolumeName": "Photos 2010", "MountPoint": "/Volumes/Photos 2010"}, {"DeviceIdentifier": "disk5s2", "VolumeName": "Preboot", "OSInternal": True}]}]
    INFO = {"/": {"ParentWholeDisk": "disk3", "APFSPhysicalStores": [{"APFSPhysicalStore": "disk0s2"}]}, "disk0": {"Internal": True, "BusProtocol": "Apple Fabric"},
            "disk4": {"Internal": False, "BusProtocol": "USB"}, "disk6": {"Internal": True, "BusProtocol": "Secure Digital", "RemovableMedia": True, "MediaName": "SDXC Reader"}}
    def ask(self, cmd):
        if cmd[1] == "list": return {"AllDisksAndPartitions": self.WHOLE + ([] if cmd[-1] == "physical" else self.BOX)}
        return self.INFO.get(cmd[-1], {})
    def test_formatter(self):
        def listed():
            with mock.patch.object(fm, "run", lambda c, t=0: plistlib.dumps(self.ask(c)).decode()), mock.patch.object(fm, "stick_mount", return_value="/"): return {d["dev"]: d for d in fm.mac_disks()}
        d = listed(); self.assertEqual(sorted(d), ["disk4", "disk6"]); self.assertIn("Photos 2010", d["disk4"]["label"]); self.assertIn("/Volumes/Photos 2010", d["disk4"]["mounts"])
        with mock.patch.dict(self.INFO, {"/": {"ParentWholeDisk": "disk9"}}), mock.patch.object(self, "WHOLE", self.WHOLE + [{"DeviceIdentifier": "disk7", "Partitions": [{"Content": "Apple_CoreStorage"}]}]), \
             mock.patch.dict(self.INFO, {"disk7": {"Internal": False}}): self.assertNotIn("disk7", listed())
        with mock.patch.dict(self.INFO, {"/": {}}), self.assertRaises(fm.Unsure): listed()
    def test_drivetools_opens_the_box(self):
        with mock.patch.object(dt, "plist", self.ask), mock.patch.object(dt, "OS", "mac"):
            d = {x.name: x for x in dt.mac_disks()}
            self.assertTrue(d["disk0"].system); self.assertFalse(d["disk4"].system); self.assertIn("Photos 2010", d["disk4"].about())
            self.assertEqual([p["mount"] for p in d["disk4"].mounted()], ["/Volumes/Photos 2010"]); self.assertEqual(dt.find_disk("disk5s1")[0].name, "disk4")
            seen = []
            with mock.patch.object(dt, "walk_volume", side_effect=lambda r, *a: seen.append(r) or (1, 0, 0, [])), mock.patch.object(dt, "clam_scan", return_value=[]):
                o = out(dt.cmd_inspect, ["disk4"], [])[1]
        self.assertIn("/Volumes/Photos 2010", seen); self.assertNotIn("disk4s2", o)

class Reading(unittest.TestCase):
    def test_look_inside_is_short_and_never_hangs(self):
        v = tempfile.mkdtemp(dir=STICK)
        for i in range(500): open(os.path.join(v, f"p{i:03}.jpg"), "wb").close()
        open(os.path.join(v, "a.jpg.exe"), "wb").write(b"MZ..."); os.mkfifo(os.path.join(v, "x.lnk"))
        d = drive(parts=[{"name": "sdz1", "fs": "vfat", "label": "", "mount": v}])
        with mock.patch.object(dt, "all_disks", return_value=[d]), mock.patch.object(dt, "is_admin", return_value=True), mock.patch.object(dt, "clam_scan", return_value=[]): rc, o = out(dt.cmd_inspect, ["sdz"], [])
        self.assertEqual(rc, 1); self.assertLess(len(o.splitlines()), 60); self.assertLess(o.index("FOUND:"), o.index("What's on")); self.assertIn("WARNING", last(o))
        rep = os.path.join(STICK, o.split("saved on the stick: ")[1].splitlines()[0]); self.assertIn("p499.jpg", open(rep).read())
    def fix(self, b):
        img = os.path.join(STICK, "u.img"); open(img, "wb").write(b)
        with mock.patch.object(dt, "all_disks", lambda: [drive(raw=img, size=len(b))]), mock.patch.object(dt, "is_admin", return_value=True), mock.patch.object(dt, "release_disk"), \
             mock.patch.object(dt, "give_back_disk"), mock.patch.object(dt.time, "sleep"): r = out(dt.cmd_fixunreadable, ["sdz"], ["--yes-fix-sdz"])
        return r + (open(img, "rb").read() != bytes(b),)
    def test_unreadable_drive(self):
        fs = bytearray(2 * MB); fs[3:11] = b"EXFAT   "; fs[0x6C] = 9; fs[0x48:0x50] = struct.pack("<Q", 4096); fs[510:512] = b"\x55\xaa"
        b = bytearray(MB) + fs + bytearray(9 * MB)
        rc, o, changed = self.fix(b); self.assertEqual((rc, changed), (0, True), o); self.assertIn("FIXED", o); self.assertIn("your files may be in another part", o)
        b[-512:-504] = b"EFI PART"; rc, o, changed = self.fix(b); self.assertEqual((rc, changed), (1, False), o); self.assertIn("Disk surgeon", o)
    def test_free_space_test_of_a_pulled_stick(self):
        D = dict(dev="/dev/zz", size=5)
        with mock.patch.object(fm.shutil, "disk_usage", return_value=mock.Mock(free=3 << 30, used=0)), mock.patch.object(fm.hashlib, "sha256", side_effect=OSError(errno.EIO, "I/O error")):
            with mock.patch.object(fm, "disks", return_value=[]): r, o = out(fm.fakecheck, STICK, D); self.assertFalse(r); self.assertIn("NO RESULT", o); self.assertNotIn("fake", o)
            with mock.patch.object(fm, "disks", return_value=[D]): r, o = out(fm.fakecheck, STICK, D); self.assertFalse(r); self.assertIn("PROBLEM", o)
        self.assertFalse(os.path.exists(os.path.join(STICK, "UNBRICK-F3")))

class DiskCopy(unittest.TestCase):
    """diskcopy.sh's functions with image files for disks."""
    def sh(self, body, stdin):
        d = tempfile.mkdtemp(dir=STICK); src = open(os.path.join(SF, "diskcopy.sh")).read().split('[ -n "$(under "$STICK")" ]')[0]
        s = src + f"""
cd {d}; lsblk() {{ case "$*" in *SERIAL*) stat -c %s "${{@: -1}}";; *MOUNTPOINT*) ;; *LABEL*) echo "sdz1 64G exfat WEDDING";; *) echo "${{@: -1}}";; esac; }}
umount() {{ :; }}; blockdev() {{ [ "$1" = --getsize64 ] && stat -c %s "$2"; true; }}; disks() {{ printf '%s\\n' {d}/src {d}/dst; }}
head -c 9000000 /dev/urandom > src; head -c 9000000 /dev/zero > dst
""" + body
        return subprocess.run(["bash", "-c", s, SF + "/diskcopy.sh"], input=stdin, capture_output=True, text=True, env=dict(os.environ, STICK=d), timeout=25).stdout
    def test_copy_shows_what_will_go_and_how_far_it_is(self):
        o = self.sh("copy_disk; cmp -n 9000000 src dst && echo SAME", "1\n2\ndst\n"); self.assertIn("SAME", o); self.assertRegex(o, r"MB of 9\.0MB done, .*/s"); self.assertLess(o.index("WEDDING"), o.index("type its name")); self.assertIn("Next: switch off", o)
    def test_target_in_a_disk_set_is_left_alone(self):
        for job in ("copy_disk", "save_image; restore_image"):
            o = self.sh("wipefs() { return 1; }; " + job + "; cmp -n 9000000 dst /dev/zero && echo UNTOUCHED", "1\n2\ndst\n" if job == "copy_disk" else "1\n1\n2\ndst\n"); self.assertIn("still in use", o); self.assertIn("UNTOUCHED", o)

if __name__ == "__main__": unittest.main()
