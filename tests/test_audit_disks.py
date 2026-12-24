#!/usr/bin/env python3
"""Bug-hunt tests for the disk tools: the wrong drive is never written, and results are honest.
Image files, temp folders and stand-in functions only; never /dev.   python3 tests/test_audit_disks.py"""
import importlib, io, json, os, shutil, subprocess, sys, tempfile, time, unittest
from contextlib import redirect_stdout
from unittest import mock

SF = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ScanAndFix"); sys.path.insert(0, SF)
sys.dont_write_bytecode = True
STICK = tempfile.mkdtemp(prefix="unbrick-disks-"); os.environ["UNBRICK_STICK"] = STICK; os.environ["MODE"] = "ask"
import drivetools as dt, diskguard as dg, formatter as fm, lifesupport as ls, cardkeeper as ck, diskspace as sp, disksurgeon as ds
MB = 1 << 20

def tearDownModule(): shutil.rmtree(STICK, ignore_errors=True)
def out(fn, *a, **k):
    b = io.StringIO()
    with redirect_stdout(b): r = fn(*a, **k)
    return r, b.getvalue()
def drive(name="sdz", size=16 * MB, serial="AAA", raw="", **k):
    d = dt.Disk(); d.name = name; d.node = "/nowhere/" + name; d.raw = raw; d.size = size; d.serial = serial; d.model = "Stick"; d.bus = "usb"
    for a, v in k.items(): setattr(d, a, v)
    return d

class DriveTools(unittest.TestCase):
    def setUp(self): dt.STICK = STICK; dt.MODE = "ask"; shutil.rmtree(os.path.join(STICK, "Reports"), ignore_errors=True)
    def test_go_ahead_for_another_drive_is_refused(self):
        a, b = drive(serial="AAA"), drive(serial="BBB")
        with self.assertRaises(dt.Stop): dt.need_erase_flag(a, [], "wipe")
        with self.assertRaisesRegex(dt.Stop, "not the drive it was"): dt.need_erase_flag(b, ["--yes-erase-sdz"], "wipe")
        with self.assertRaises(dt.Stop): dt.need_erase_flag(a, [], "wipe")
        dt.need_erase_flag(a, ["--yes-erase-sdz"], "wipe")
    def test_swapped_during_countdown(self):
        with mock.patch.object(dt, "all_disks", return_value=[drive(serial="BBB")]), mock.patch.object(dt, "run") as r:
            with self.assertRaisesRegex(dt.Stop, "different drive now"): dt.release_disk(drive(serial="AAA"))
            r.assert_not_called()
        with mock.patch.object(dt, "all_disks", return_value=[drive(system=True)]):
            with self.assertRaisesRegex(dt.Stop, "system disk"): dt.release_disk(drive())
    def test_scan_never_erases(self):
        dt.MODE = "scan"
        with self.assertRaisesRegex(dt.Stop, "check only"): dt.need_erase_flag(drive(), ["--yes-erase-sdz"], "wipe")
    def test_wipe_image_and_refusals(self):
        img = os.path.join(STICK, "w.img"); open(img, "wb").write(b"photo" * 2000000 + b"\0" * 1000); size = os.path.getsize(img) // 512 * 512
        for bad in ({"system": True}, {"stick": True}, {"busy": ["sdz1 is in use as swap"]}):
            with mock.patch.object(dt, "all_disks", return_value=[drive(raw=img, size=size, **bad)]):
                with self.assertRaises(dt.Stop): out(dt.cmd_wipe, ["sdz"], ["--yes-erase-sdz"])
        self.assertIn(b"photo", open(img, "rb").read(100))
        with mock.patch.object(dt, "all_disks", lambda: [drive(raw=img, size=size)]), mock.patch.object(dt, "is_admin", return_value=True), \
             mock.patch.object(dt, "countdown"), mock.patch.object(dt, "give_back_disk"):
            rc, o = out(dt.cmd_wipe, ["sdz"], ["--yes-erase-sdz"])
        self.assertEqual(rc, 0, o); self.assertNotIn(b"photo", open(img, "rb").read()[:size])
    def test_mac_unknown_system_disk_is_protected(self):
        L = {"AllDisksAndPartitions": [{"DeviceIdentifier": "disk0", "Partitions": []}, {"DeviceIdentifier": "disk4", "Partitions": []}]}
        def pl(cmd): return L if cmd[1] == "list" else {} if cmd[-1].startswith("/") else {"Internal": cmd[-1] == "disk0", "TotalSize": 5}
        with mock.patch.object(dt, "plist", pl): d = {x.name: x for x in dt.mac_disks()}
        self.assertTrue(d["disk0"].system); self.assertFalse(d["disk4"].system)
    def test_unreadable_table_with_gpt_is_left_alone(self):
        img = os.path.join(STICK, "g.img"); b = bytearray(4 * MB); b[512:520] = b"EFI PART"; open(img, "wb").write(b)
        with mock.patch.object(dt, "all_disks", lambda: [drive(raw=img, size=len(b))]), mock.patch.object(dt, "is_admin", return_value=True):
            rc, o = out(dt.cmd_fixunreadable, ["sdz"], ["--yes-fix-sdz"])
        self.assertEqual(rc, 1); self.assertIn("GPT", o); self.assertEqual(open(img, "rb").read(), bytes(b))
    def inspect(self, hits):
        v = os.path.join(STICK, "vol"); os.makedirs(v, exist_ok=True); open(os.path.join(v, "a.txt"), "w").write("hi")
        d = drive(parts=[{"name": "sdz1", "fs": "vfat", "label": "", "mount": v}])
        with mock.patch.object(dt, "all_disks", return_value=[d]), mock.patch.object(dt, "is_admin", return_value=True), mock.patch.object(dt, "clam_scan", return_value=hits):
            return out(dt.cmd_inspect, ["sdz"], [])[1]
    def test_inspect_without_virus_scan_isnt_safe(self):
        self.assertIn("no virus scan could be done", self.inspect(None)); self.assertIn("Nothing dangerous was found", self.inspect([]))
    def test_smart_silence_isnt_a_pass(self):
        with mock.patch.object(dt, "find_tool", return_value="x"), mock.patch.object(dt, "run", return_value=(0, '{"smart_status":{}}', "")):
            self.assertNotIn("passed", dt.smart_data(drive()))

class Guard(unittest.TestCase):
    def setUp(self): dg.STICK = STICK; dg.MODE = "auto"
    def test_finished_nvme_selftest_is_a_pass(self):
        t = lambda v, s: {"smart_status": {"passed": True}, "nvme_self_test_log": {"table": [{"self_test_result": {"value": v, "string": s}}]}}
        self.assertNotIn("selftest_read_failure", dg.facts_from_smartctl(t(0, "Completed without error")))
        self.assertIn("selftest_read_failure", dg.facts_from_smartctl(t(7, "Completed: failed segments")))
    def test_quiet_log_alone_isnt_healthy(self):
        with mock.patch.object(dg, "smart_json", return_value={}), mock.patch.object(dg, "log_counts", return_value={"medium": 0, "io": 0, "link": 0}), \
             mock.patch.object(dg, "OS", "linux"):
            self.assertEqual(dg.check_disk(drive(), False)["grade"], "unknown")
    def test_errors_of_a_drive_that_had_this_name(self):
        big = "sd 0:0:0:0: [sda] 1000 512-byte logical blocks: (x)"; me = big.replace("1000", "2000")
        L = [big, "I/O error, dev sda, sector 5", me, "I/O error, dev sda, sector 9"]
        self.assertEqual(dg.lx_same_drive(L, drive("sda", 2000 * 512)), L[2:])
    def test_dead_helper_isnt_a_dead_drive(self):
        class W:
            def send(s, **k): pass
            def get(s, t): return {"err": "crashed"}
            def close(s): pass
        with mock.patch.object(dg, "Worker", W): self.assertEqual(dg.probe(drive(size=100 * MB)), {})
    def test_image_never_reuses_another_drives_image(self):
        dest = tempfile.mkdtemp(dir=STICK); a, b = drive(serial="AAA"), drive(serial="BBB")
        f, me = dg.image_folder(dest, a); os.makedirs(f); open(os.path.join(f, "sdz.img"), "w").close(); json.dump(me, open(os.path.join(f, "drive.json"), "w"))
        self.assertEqual(dg.image_folder(dest, a)[0], f); self.assertNotEqual(dg.image_folder(dest, b)[0], f)
    def test_grab_rechecks_when_names_moved(self):
        a, b = drive(serial="A", model="Dying"), drive(serial="B", model="Good")
        st = {"time": time.time(), "host": dg.HOST, "disks": [{"name": "sdz", "desc": a.desc(), "size": a.size, "grade": "failing"}], "failing": ["sdz"]}
        with mock.patch.object(dg, "load_state", return_value=st), mock.patch.object(dg.dt, "find_disk", return_value=(b, None)), mock.patch.object(dg, "cmd_check") as c:
            self.assertEqual(out(dg.failing_disks, [])[0], []); c.assert_called_once()

    def test_exit_codes(self):
        def code(argv, **m):
            with mock.patch.object(dg.sys, "argv", ["x"] + argv), mock.patch.multiple(dg, **m), self.assertRaises(SystemExit) as c: out(dg.entry)
            return c.exception.code
        row = lambda g, s=True: mock.Mock(return_value={"name": "sdz", "desc": "x", "system": s, "grade": g, "reasons": [], "notes": [], "cable": False, "size": 1})
        for g, want in (("healthy", 0), ("worn", 1), ("failing", 3), ("unknown", 4)):
            self.assertEqual(code(["check"], pick_disks=mock.Mock(return_value=[drive()]), check_disk=row(g)), want, g)
        self.assertEqual(code(["check"], pick_disks=mock.Mock(return_value=[])), 4)
        self.assertEqual(code(["check"], pick_disks=mock.Mock(side_effect=ValueError)), 4); self.assertEqual(code(["check"], dt=None), 4)
        self.assertEqual(code(["nonsense"], dt=dt), 2)

class Formatter(unittest.TestCase):
    D = dict(dev="/dev/zz", size=32 * 10**9, fs="", label="X", mounts=[], model="S", bus="usb", readonly=False, is_stick=False, serial="1")
    def lsblk(self, *devs):
        with mock.patch.object(fm, "run", return_value=json.dumps({"blockdevices": list(devs)})): return [d["dev"] for d in fm.linux_disks()]
    def test_system_under_encryption_and_built_in(self):
        usb = dict(name="zz", size=9, rm=True, hotplug=True, tran="usb", type="disk")
        self.assertEqual(self.lsblk(usb), ["/dev/zz"])
        self.assertEqual(self.lsblk(dict(usb, children=[dict(name="zz2", children=[dict(name="root", mountpoint="/")])])), [])
        self.assertEqual(self.lsblk(dict(usb, tran="sata")), [])
        with mock.patch.object(fm, "is_emmc", return_value=True): self.assertEqual(self.lsblk(dict(usb, name="mmcblk0", tran="mmc")), [])
        with mock.patch.object(fm, "dev_of", return_value="8:1"): self.assertEqual(self.lsblk({**usb, "children": [{"name": "zz1", "maj:min": "8:1", "mountpoint": "/other"}]}), [])
    def go(self, steps, after, action="exfat", rc=0):
        calls = []; tty = mock.Mock(); tty.isatty.return_value = True
        with mock.patch.object(fm, "OS", "Linux"), mock.patch.object(fm.sys, "stdin", tty), mock.patch("builtins.input", return_value="zz 32.0 GB"), \
             mock.patch.object(fm, "disks", return_value=after), mock.patch.object(fm.shutil, "which", side_effect=lambda x: None if x == "mkfs.gone" else x), \
             mock.patch.object(fm, "still_open", return_value=[]), mock.patch.object(fm.subprocess, "run", side_effect=lambda c, **k: calls.append(c) or mock.Mock(returncode=rc)):
            r, o = out(fm.apply, self.D, steps, action)
        return r, o, calls
    def test_replug_while_typing(self):
        r, o, c = self.go([["wipefs", "-a", "/dev/zz"]], [dict(self.D, serial="2")]); self.assertEqual((r, c), (1, [])); self.assertIn("not the same drive", o)
        r, o, c = self.go([["wipefs", "-a", "/dev/zz"]], [self.D]); self.assertEqual((r, len(c)), (0, 1)); self.assertIn("FIXED", o)
    def test_missing_tool_found_before_wiping(self):
        r, o, c = self.go([["wipefs", "-a", "/dev/zz"], ["mkfs.gone", "x"]], [self.D]); self.assertEqual((r, c), (2, [])); self.assertIn("Nothing was changed", o)
    def test_unlock_checks(self):
        self.assertNotIn("FIXED", self.go([["blockdev", "x"]], [dict(self.D, readonly=True)], "unlock")[1])
    def test_erase_ends_cleanly(self):
        with mock.patch.object(fm, "OS", "Linux"): dd = [s for s in fm.plan(self.D, "erase", "")[0] if "dd" in s][0]
        img = os.path.join(STICK, "e.img"); open(img, "wb").write(b"x" * 5000000)
        self.assertIn(f"count={self.D['size']}", dd)
        c = [x.replace(str(self.D["size"]), "5000000").replace("of=/dev/zz", "of=" + img) for x in dd if x != "sudo"]
        self.assertEqual(subprocess.run(c, capture_output=True).returncode, 0); self.assertEqual(open(img, "rb").read(), b"\0" * 5000000)
    def test_fakecheck_that_tested_nothing(self):
        with mock.patch.object(fm.shutil, "disk_usage", return_value=mock.Mock(free=10**9, used=0)): r, o = out(fm.fakecheck, STICK)
        self.assertFalse(r); self.assertIn("NOT TESTED", o); self.assertNotIn("real", o)

class LifeSupport(unittest.TestCase):
    def assess(self, rc, js):
        def fake(cmd, **k):
            self.assertEqual(k["env"]["MODE"], "scan")
            return mock.Mock(returncode=rc if "diskguard.py" in cmd[1] else 0, stdout=js if "diskguard.py" in cmd[1] else "")
        with mock.patch.object(ls.subprocess, "run", fake): return out(ls.assess)
    def test_disk_only_healthy_when_checked(self):
        j = lambda *g: json.dumps({"disks": [{"grade": x} for x in g]})
        for rc, js in ((0, ""), (0, j("unknown")), (0, j("healthy", "unknown")), (2, "")):
            f, o = self.assess(rc, js); self.assertNotIn("disk is healthy", o); self.assertIn("disk", f["unchecked"])
        self.assertIn("ok: the disk is healthy", self.assess(0, j("healthy"))[1])
        self.assertTrue(self.assess(3, j("failing"))[0]["disk"]); self.assertFalse(self.assess(3, j("healthy"))[0]["disk"])
        o = self.assess(0, j("healthy"))[1]; self.assertNotIn("temperatures are fine", o); self.assertNotIn("no memory errors", o)
    def test_hog_matches_what_slowpc_prints(self):
        import slowpc
        line = out(slowpc.cause, 90, "'Web Content' is using 97% of a processor core all by itself", "x")[1]
        self.assertIn("is using {p:.0f}% of a processor core", open(os.path.join(SF, "slowpc.py")).read())
        with mock.patch.object(ls.subprocess, "run", lambda c, **k: mock.Mock(returncode=0, stdout=line if "slowpc" in c[1] else "")): self.assertEqual(out(ls.assess)[0]["hog"], [("Web Content", "97")])
    def test_calm_hog(self):
        calls = []
        def run(c, t=0): calls.append(c); return mock.Mock(returncode=0, stdout="  7 /opt/Web Content\n  8 other\n")
        with mock.patch.object(ls, "MODE", "auto"), mock.patch.object(ls, "OS", "Linux"), mock.patch.object(ls, "run", run):
            self.assertIn("FIXED", out(ls.calm_hog, "Web Content")[1]); self.assertEqual(calls[-1][-1], "7")
            calls.clear(); self.assertNotIn("FIXED", out(ls.calm_hog, "WindowServer")[1]); self.assertEqual(calls, [])
            self.assertNotIn("FIXED", out(ls.calm_hog, "gone")[1])
    def test_failed_undo_keeps_its_notes(self):
        with mock.patch.object(ls, "MODE", "auto"): ls.save([{"kind": "win-hibernate", "data": "on"}])
        with mock.patch.object(ls, "run", return_value=mock.Mock(returncode=1, stdout="")): r, o = out(ls.undo)
        self.assertEqual(r, 1); self.assertNotIn("FIXED", o); self.assertTrue(os.path.isfile(ls.LOG)); os.remove(ls.LOG)
    def test_hibernation_already_off_isnt_recorded(self):
        with mock.patch.object(ls, "MODE", "auto"), mock.patch.object(ls, "OS", "Windows"), mock.patch.object(ls, "ps", return_value="0"): o = out(ls.save_disk)[1]
        self.assertIn("already off", o); self.assertFalse(os.path.exists(ls.LOG))      # an empty note would look like something to undo
    def test_managed_update_rules_left_alone(self):
        cmds = []
        def ps(s): cmds.append(s); return "WUServer" if "Property -join" in s else "22H2"
        with mock.patch.object(ls, "MODE", "auto"), mock.patch.object(ls, "OS", "Windows"), mock.patch.object(ls, "ps", ps): out(ls.quiet_nags)
        self.assertFalse([c for c in cmds if "Set-ItemProperty" in c or "New-Item" in c])

@unittest.skipUnless(sys.platform.startswith("linux"), "Card keeper is Linux only")
class CardKeeper(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(dir=STICK); self.f = os.path.join(self.d, "a.txt"); open(self.f, "w").write("one"); os.chmod(self.f, 0o4750)
        st = os.path.join(self.d, "state")
        for k, v in dict(STATE=st, DB=st + "/fp.json", PAR=st + "/par2", LOG=st + "/log", PROTECT=[self.d]).items(): p = mock.patch.object(ck, k, v); p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(ck, "make_par"); p.start(); self.addCleanup(p.stop); self.db = ck.fingerprint({}, True)
    def test_same_date_edit_and_deleted_file_arent_rot(self):
        st = os.stat(self.f); time.sleep(0.02); open(self.f, "w").write("two"); os.utime(self.f, ns=(st.st_atime_ns, st.st_mtime_ns))
        with mock.patch.object(ck, "repair") as r:
            out(ck.scrub, self.db); r.assert_not_called(); os.remove(self.f); out(ck.scrub, self.db); r.assert_not_called()
    def test_repair_keeps_owner_and_mode(self):
        def rep(p): os.remove(p); open(p, "w").write("one"); return "rebuilt"
        real, n = ck.sha, []
        with mock.patch.object(ck, "repair", rep), mock.patch.object(ck, "sha", lambda p: n.append(1) or ("rot" if len(n) == 1 else real(p))): o = out(ck.scrub, self.db)[1]
        self.assertIn("1 rebuilt", o); self.assertEqual(os.stat(self.f).st_mode & 0o7777, 0o4750)
    def test_refresh_skips_open_files(self):
        i = os.stat(self.f).st_ino
        with open(self.f): out(ck.refresh, self.db); self.assertEqual(os.stat(self.f).st_ino, i)
        self.assertEqual(os.listdir(self.d).count("a.txt.unbrick-refresh"), 0)
        o = out(ck.refresh, self.db)[1]
        if "rewrote 1" not in o: self.skipTest("this file system has no leases")
        self.assertNotEqual(os.stat(self.f).st_ino, i); self.assertEqual(os.stat(self.f).st_mode & 0o7777, 0o4750); self.assertTrue(ck.same(self.db[self.f], os.stat(self.f)))

class DiskSpace(unittest.TestCase):
    def test_cache_cleaning_stays_in_the_cache(self):
        d = tempfile.mkdtemp(dir=STICK); mine = os.path.join(d, "photos"); os.makedirs(mine); p = os.path.join(mine, "a.jpg"); open(p, "w").write("x")
        os.utime(p, (1, 1)); c = os.path.join(d, "cache"); os.symlink(mine, c); self.assertEqual(sp.clear_cache(c), 0); self.assertTrue(os.path.exists(p))
        with mock.patch.object(sp, "elsewhere", side_effect=lambda q: q == mine): sp.clear_cache(d)      # a junction or mounted drive inside
        self.assertTrue(os.path.exists(p))
    def test_undo_never_overwrites(self):
        h = tempfile.mkdtemp(dir=STICK); rev = os.path.join(h, "rev"); os.makedirs(rev)
        for n, t in (("a.exe", "new"), ("a (restored).exe", "older"), ("rev/a.exe", "moved")): open(os.path.join(h, n), "w").write(t)
        with mock.patch.object(sp, "REVIEW", rev), mock.patch.object(sp, "MANIFEST", rev + "/m.json"):
            sp.save_manifest([{"from": h + "/a.exe", "to": rev + "/a.exe"}]); out(sp.undo)
        self.assertEqual(sorted(open(os.path.join(h, n)).read() for n in os.listdir(h) if n != "rev"), ["moved", "new", "older"])

class Surgeon(unittest.TestCase):
    def image(self, name, *bits, size=8 * MB):
        p = os.path.join(STICK, name); b = bytearray(size)
        for o, x in bits: b[o:o + len(x)] = x
        open(p, "wb").write(b); return p
    def survey(self, p): return out(ds.survey, p, {}, True)
    def test_healthy_things_it_doesnt_know_are_left_alone(self):
        fat = bytearray(512); fat[0] = 0xEB; fat[11:13] = b"\0\2"; fat[13] = 1; fat[14] = 32; fat[16] = 2; fat[32:36] = (70000).to_bytes(4, "little"); fat[36:40] = (540).to_bytes(4, "little"); fat[510:] = b"\x55\xaa"
        self.assertEqual(ds.fat_bpb(fat)["kind"], "FAT32")
        (pl, _), o = self.survey(self.image("fatlost.img", (3072, fat), size=40 * MB)); self.assertTrue(pl.writes, o)      # a really lost one is still found
        for n, bit in (("luks", (0, b"LUKS\xba\xbe")), ("btrfs", (65600, b"_BHRfS_M")), ("xfs", (0, b"XFSB")), ("lvm", (512, b"LABELONE"))):
            (pl, _), o = self.survey(self.image(n + ".img", (3072, fat), bit, size=40 * MB)); self.assertEqual(pl.writes, [], o); self.assertIn("left alone", o)
        with self.assertRaisesRegex(ds.Stop, "4 KB sectors"): self.survey(self.image("4k.img", (4096, b"EFI PART")))
    def test_undo_refuses_another_disk(self):
        a = self.image("a.img"); bd = os.path.join(STICK, "bk"); ds.save_and_write(a, [(0, b"N" * 512)], bd, [])
        with open(a, "r+b") as f: f.write(b"other")
        with self.assertRaisesRegex(ds.Stop, "isn't the disk"): out(ds.undo, bd)
        with open(a, "r+b") as f: f.write(b"N" * 512)
        with mock.patch.object(ds.sys, "stdin", io.StringIO("UNDO\n")): out(ds.undo, bd)
        self.assertEqual(open(a, "rb").read(512), b"\0" * 512)
    def test_swapped_while_confirming(self):
        fat = self.image("sw.img", (512, b"x")); before = open(fat, "rb").read(); pl = ds.Plan(); pl.add("x", [(0, b"Z" * 512)])
        n = []
        with mock.patch.object(ds, "survey", return_value=(pl, None)), mock.patch.object(ds, "confirm"), mock.patch.object(ds, "look", lambda p: n.append(1) or len(n)):
            with self.assertRaisesRegex(ds.Stop, "different disk now"): out(ds.main, ["--apply", fat])
        self.assertEqual(open(fat, "rb").read(), before)
    def test_image_never_overwrites(self):
        a, b = self.image("i1.img"), self.image("i2.img", (0, b"precious"))
        with self.assertRaisesRegex(ds.Stop, "already exists"): out(ds.main, ["image", a, b])

class DiskCopy(unittest.TestCase):
    """diskcopy.sh's functions with image files for disks."""
    def sh(self, body, stdin=""):
        d = tempfile.mkdtemp(dir=STICK); src = open(os.path.join(SF, "diskcopy.sh")).read().split('[ -n "$(under "$STICK")" ]')[0]
        s = src + f"""
cd {d}; lsblk() {{ case "$*" in *SERIAL*) echo "$(stat -c %s "${{@: -1}}") $(cat id 2>/dev/null)";; *MOUNTPOINT*) cat busy 2>/dev/null;; *) echo "${{@: -1}}";; esac; }}
umount() {{ :; }}; blockdev() {{ [ "$1" = --getsize64 ] && stat -c %s "$2"; true; }}; disks() {{ printf '%s\\n' {d}/src {d}/dst; }}
""" + body
        r = subprocess.run(["bash", "-c", s, SF + "/diskcopy.sh"], input=stdin, capture_output=True, text=True, env=dict(os.environ, STICK=d), timeout=25); return d, r.stdout
    MK = "head -c 5000704 /dev/urandom > src; head -c %d /dev/zero > dst; "
    def test_copy_same_size_and_smaller(self):
        d, o = self.sh(self.MK % 5000704 + "copy_disk; cmp -n 5000704 src dst && echo SAME", "1\n2\ndst\n"); self.assertIn("FIXED", o); self.assertIn("SAME", o)
        d, o = self.sh(self.MK % 4000 + "copy_disk", "1\n2\ndst\n"); self.assertIn("Nothing was changed", o)
    def test_busy_or_swapped_target(self):
        chk = "; cmp -n 4000 dst /dev/zero && echo UNTOUCHED"
        self.assertIn("UNTOUCHED", self.sh(self.MK % 5000704 + "echo /mnt > busy; copy_disk" + chk, "1\n2\ndst\n")[1])
        o = self.sh(self.MK % 5000704 + "ident() { date +%N; }; copy_disk" + chk, "1\n2\ndst\n")[1]; self.assertIn("different disk now", o); self.assertIn("UNTOUCHED", o)
    def test_image_roundtrip_and_too_small(self):
        if not shutil.which("zstd"): self.skipTest("no zstd")
        d, o = self.sh(self.MK % 5000704 + "save_image; restore_image; cmp src dst && echo SAME", "1\n1\n2\ndst\n"); self.assertEqual(o.count("FIXED"), 2, o); self.assertIn("SAME", o)
        d, o = self.sh(self.MK % 4000 + "save_image; restore_image; cmp -n 4000 dst /dev/zero && echo UNTOUCHED", "1\n1\n2\ndst\n"); self.assertIn("wouldn't fit", o); self.assertIn("UNTOUCHED", o)
    def test_unfinished_image_isnt_offered(self):
        d, o = self.sh(self.MK % 5000704 + "zstd() { cat >/dev/null; return 1; }; save_image; restore_image", "1\n"); self.assertIn("couldn't be finished", o); self.assertIn("No saved images", o)
    def test_stick_and_system_not_listed(self):
        src = open(os.path.join(SF, "diskcopy.sh")).read(); fn = [l for l in src.splitlines() if l.startswith("disks()")][0]
        r = subprocess.run(["bash", "-c", "lsblk() { printf '/dev/sda 1T Disk disk\\n/dev/sdb 8G Stick disk\\n/dev/sdba 9G Other disk\\n'; }; NEVER=' /dev/sdb '; " + fn + "; disks"], capture_output=True, text=True)
        self.assertEqual([l.split()[0] for l in r.stdout.splitlines()], ["/dev/sda", "/dev/sdba"])

if __name__ == "__main__": unittest.main()
