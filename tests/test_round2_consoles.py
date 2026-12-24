#!/usr/bin/env python3
"""Round two: consoles, TVs, projectors, touch boards, microcontrollers, gadget cards and the hardware check.
Temp folders and stand-in commands only.  python3 -m unittest tests/test_round2_consoles.py"""
import contextlib, io, json, os, shutil, struct, subprocess, sys, tempfile, unittest, zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); SF = os.path.join(ROOT, "ScanAndFix")
GAD = os.path.join(SF, "fixers", "gadgets")
TMP = tempfile.mkdtemp(prefix="round2-consoles-")
_old = {k: os.environ.get(k) for k in ("UNBRICK_STICK", "UNBRICK_HOME", "MODE")}
os.environ["UNBRICK_STICK"] = os.path.join(TMP, "stick"); os.makedirs(os.environ["UNBRICK_STICK"])
for p in (GAD, SF): sys.path.insert(0, p)
sys.dont_write_bytecode = True
import consoles, consolerescue, tvrescue, projector, touchboard, mcureviver, doctorkit, cardcore, gadgets, media  # noqa: E402
LINUX = sys.platform.startswith("linux")


def tearDownModule():
    for k, v in _old.items(): os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    shutil.rmtree(TMP, ignore_errors=True)


def out_of(f, *a, **k):
    b = io.StringIO()
    with contextlib.redirect_stdout(b): r = f(*a, **k)
    return r, b.getvalue()


class Base(unittest.TestCase):
    def setUp(self): self.d = os.path.realpath(tempfile.mkdtemp(dir=TMP))
    def path(self, *p): return os.path.join(self.d, *p)
    def put(self, rel, data=b"x", size=0):
        p = self.path(*rel.split("/")); os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f: f.write(data); f.truncate(max(size, len(data)))      # sparse: takes no room
        return p
    def zip(self, rel, files):
        p = self.put(rel)
        with zipfile.ZipFile(p, "w") as z:
            for n, b in files.items(): z.writestr(n, b)
        return p
    def stub(self, name, body):
        p = self.put("bin/" + name, ("#!/bin/bash\n" + body + "\n").encode()); os.chmod(p, 0o755)
    def read(self, *p):
        with open(self.path(*p), "rb") as f: return f.read()


@unittest.skipUnless(LINUX, "Linux")
class ConsoleStick(Base):
    """The whole tool, run as the app runs it, with a folder standing in for the USB stick."""
    EPK = os.urandom(1 << 20)

    def setUp(self):
        super().setUp(); os.makedirs(self.path("usb")); os.makedirs(self.path("stick"))
        tree = {"blockdevices": [{"name": "fake0", "type": "disk", "size": 8 * 10 ** 9, "rm": True, "tran": "usb", "children": [
            {"name": "fake01", "type": "part", "size": 8 * 10 ** 9, "rm": True, "fstype": "vfat", "label": "S", "mountpoint": self.path("usb")}]}]}
        self.stub("lsblk", f"""case "$*" in *-J*) echo '{json.dumps(tree)}';; *PKNAME*) echo fake0;; *PTTYPE*) echo dos;; esac""")
        self.stub("findmnt", "echo /dev/fake01 vfat")

    def go(self, *a, mode="auto"):
        env = {**os.environ, "PATH": self.path("bin") + os.pathsep + os.environ["PATH"], "HOME": "/nonexistent", "UNBRICK_HOME": self.path("home"),
               "UNBRICK_STICK": self.path("stick"), "MODE": mode}
        return subprocess.run([sys.executable, os.path.join(SF, "consoles.py"), *a], env=env, capture_output=True, text=True, timeout=30)

    def test_check_fix_fix_again_undo(self):
        self.put("home/Downloads/tv.epk", self.EPK, 51 << 20); self.put("usb/LG_DTV/other-model.epk", b"old"); self.put("usb/holiday.jpg", b"mine")
        r = self.go(mode="scan"); self.assertIn("Press Fix", r.stdout); self.assertEqual(os.listdir(self.path("usb", "LG_DTV")), ["other-model.epk"])
        r = self.go(); self.assertEqual(r.returncode, 0, r.stdout); self.assertIn("FIXED put LG_DTV", r.stdout); self.assertEqual(os.listdir(self.path("usb", "LG_DTV")), ["tv.epk"])
        self.assertTrue(r.stdout.strip().splitlines()[-1].startswith("Next: eject the stick"))
        runs = self.path("stick", "Quarantine", "consoles"); self.assertEqual(len(os.listdir(runs)), 1)
        r = self.go(); self.assertIn("already on the stick", r.stdout); self.assertNotIn("FIXED", r.stdout); self.assertEqual(len(os.listdir(runs)), 1)
        r = self.go("undo"); self.assertIn("FIXED", r.stdout)
        self.assertEqual(os.listdir(self.path("usb", "LG_DTV")), ["other-model.epk"]); self.assertEqual(self.read("usb", "holiday.jpg"), b"mine")

    def test_nothing_in_downloads_is_short_and_ends_with_the_next_step(self):
        os.makedirs(self.path("home", "Downloads")); r = self.go(mode="scan")
        self.assertLess(len(r.stdout.splitlines()), 20); self.assertIn("\nNext:", r.stdout); self.assertNotIn("FOUND", r.stdout)

    def test_no_stick_is_an_answer_not_a_success(self):
        self.stub("lsblk", "echo '{}'"); self.put("home/Downloads/tv.epk", self.EPK, 51 << 20)
        self.assertIn("FOUND: no USB stick", self.go().stdout)


class ConsoleFiles(Base):
    def layout(self, dev, src, target):
        s = consoles.Session(); s.dir = self.path("q"); return s, lambda: out_of(consoles.layout, dev, src, target, s)

    def test_a_stick_that_changes_the_file_is_caught_and_tidied(self):
        src = self.put("dl/PS5UPDATE.PUP", b"SLB2" + b"n" * 5000); usb = self.path("usb"); self.put("usb/PS5/UPDATE/PS5UPDATE.PUP", b"old one")
        real = consoles.sha
        with mock.patch.object(consoles, "sha", side_effect=lambda p, prog=None: "bad" if p.startswith(usb) else real(p, prog)):
            s, go = self.layout("ps5", src, usb)
            with self.assertRaisesRegex(consoles.Stop, "doesn't match"): go()
            self.assertTrue(out_of(consoles.take_back, s)[0])
        self.assertEqual(self.read("usb", "PS5", "UPDATE", "PS5UPDATE.PUP"), b"old one"); self.assertTrue(os.path.exists(self.path("q", "undone")))

    def test_a_failed_first_copy_leaves_an_empty_stick_empty(self):
        src = self.put("dl/PS5UPDATE.PUP", b"SLB2" + b"n" * 5000); os.makedirs(self.path("usb"))
        with mock.patch.object(consoles, "copy_checked", side_effect=OSError(28, "No space left")):
            s, go = self.layout("ps5", src, self.path("usb"))
            with self.assertRaises(OSError): go()
        consoles.take_back(s); self.assertEqual(os.listdir(self.path("usb")), []); self.assertTrue(os.path.exists(src))

    def test_only_the_firmware_folder_leaves_the_zip(self):
        z = self.zip("OSU1.zip", {"$SystemUpdate/a.xvd": b"1" * 99, "readme.txt": b"r"}); self.put("usb/readme.txt", b"mine")
        _, go = self.layout("xbox", z, self.path("usb")); self.assertEqual(go()[0], ["$SystemUpdate"]); self.assertEqual(self.read("usb", "readme.txt"), b"mine")
        self.assertEqual(go()[0], [])       # the same files again: nothing to do

    def test_cut_short_move_is_put_back_together(self):
        self.put("saved/LG_DTV/a", b"a"); self.put("saved/LG_DTV/b", b"b"); self.put("usb/LG_DTV/b", b"b")
        consoles.put_back({"saved": self.path("saved", "LG_DTV"), "orig": self.path("usb", "LG_DTV")})
        self.assertEqual(sorted(os.listdir(self.path("usb", "LG_DTV"))), ["a", "b"])

    def test_ordinary_zips_never_hide_the_real_update(self):
        pup = self.put("Downloads/PS5UPDATE.PUP", b"SLB2"); os.utime(pup, (1, 1)); self.put("Downloads/update.zip", b"PK", 60 << 20); self.zip("Downloads/LG party.zip", {"a.jpg": b"x"})
        with mock.patch.dict(os.environ, {"UNBRICK_HOME": self.d}): f = consoles.find_files()
        self.assertEqual(f[0], ("ps5", pup)); self.assertNotIn("lg", [k for k, _ in f])

    def test_unbrick_stick_in_the_beginner_layout_is_never_a_target(self):
        self.put("U/System files/ScanAndFix/consoles.py"); self.put("U/System files/ScanAndFix/gui.py"); os.makedirs(self.path("plain"))
        self.assertTrue(consoles.is_unbrick(self.path("U"))); self.assertTrue(cardcore._is_stick(self.path("U")))
        self.assertFalse(consoles.is_unbrick(self.path("plain"))); self.assertFalse(cardcore._is_stick(self.path("plain")))

    def test_mac_with_an_ntfs_stick_is_told_before_not_after(self):
        z = self.zip("OSU1.zip", {"$SystemUpdate/a": b"1"}); os.makedirs(self.path("usb"))
        with mock.patch.object(consoles, "check_file", return_value=([], 100)), mock.patch.object(consoles, "OS", "Darwin"), mock.patch.object(consoles, "MODE", "auto"), \
             mock.patch.object(consoles, "vol_info", return_value=("ntfs", "mbr", "/dev/disk9")), mock.patch.object(consoles.os, "access", return_value=False):
            _, o = out_of(consoles.main, ["--file", z, "--target", self.path("usb")])
        self.assertIn("use a Windows PC", o); self.assertEqual(os.listdir(self.path("usb")), [])


class Rescue(Base):
    def test_older_consoles_are_not_given_the_newer_file(self):
        for w in ("xbox 360", "Xbox360", "ps3", "playstation 3"): self.assertIsNone(consolerescue.which(w), w)
        for w, k in (("ps 5", "ps5"), ("PlayStation 5 Slim", "ps5"), ("Xbox Series X", "xbox"), ("Nintendo Switch OLED", "switch")): self.assertEqual(consolerescue.which(w), k)
        rc, o = out_of(consolerescue.main, ["xbox", "360"]); self.assertEqual(rc, 1); self.assertIn("too old", o)

    def prepare(self, src):
        with mock.patch.object(consolerescue, "default_out", return_value=self.path("Unbrick-xbox")), mock.patch.object(consolerescue, "show_drives"):
            return out_of(consolerescue.prepare, "xbox", mock.Mock(file=src, out=None, to=None))[1]

    def test_xbox_versions_never_mix_and_a_second_prepare_is_quick(self):
        self.assertIn("FIXED", self.prepare(self.zip("1.zip", {"$SystemUpdate/old.xvd": b"1"})))
        two = self.zip("2.zip", {"$SystemUpdate/new.xvd": b"22"}); self.assertIn("FIXED", self.prepare(two))
        self.assertEqual(os.listdir(self.path("Unbrick-xbox", "$SystemUpdate")), ["new.xvd"]); self.assertNotIn("FIXED", self.prepare(two))

    def test_half_a_download_is_called_that(self):
        with self.assertRaisesRegex(consolerescue.Stop, "partly downloaded"): self.prepare(self.put("OSU1.zip", b"PK\x03\x04" + b"x" * 99))

    def test_no_download_that_cannot_fit(self):
        with mock.patch.object(consolerescue.shutil, "disk_usage", return_value=mock.Mock(free=10 ** 9)):
            with self.assertRaisesRegex(consolerescue.Stop, "Nothing was downloaded"): consolerescue.room_for(self.path("x"), 8 * 10 ** 9)

    def test_tv_tool_passes_over_other_zips(self):
        real = self.zip("Downloads/T-KTM2DEUC_1.zip", {"T-KTM2DEUC/i.img": b"1"}); os.utime(real, (1, 1)); self.zip("Downloads/T-SHIRTDESIGNS.zip", {"a.png": b"1"})
        with mock.patch.object(tvrescue, "downloads_dirs", return_value=[self.path("Downloads")]), mock.patch.object(tvrescue, "MB", 0):
            self.assertEqual(tvrescue.find_firmware(tvrescue.BR["samsung"]), real)


class Screens(Base):
    LAPTOP = {"_name": "Écran LCD couleur", "_spdisplays_resolution": "1512 x 982 @ 120.00Hz", "spdisplays_connection_type": "spdisplays_internal", "spdisplays_main": "spdisplays_yes"}
    BEAMER = {"_name": "EPSON PJ", "_spdisplays_pixels": "3840 x 2160", "_spdisplays_resolution": "1920 x 1080 @ 60.00Hz"}

    def mac(self, f, *screens, usb=None):
        doctorkit.PROBLEMS.clear()
        def page(kind):
            if kind == "SPDisplaysDataType": return [{"_name": "Apple M1", "spdisplays_ndrvs": list(screens)}]
            return usb if kind.startswith("SPUSB") else None
        with mock.patch.object(projector, "mac_page", side_effect=page), mock.patch.object(touchboard, "mac_page", side_effect=page), \
             mock.patch.object(projector, "run", return_value=""), mock.patch.object(touchboard, "run", return_value=""):
            return out_of(f)[1]

    def test_a_french_mac_is_understood(self):
        o = self.mac(projector.mac, self.LAPTOP); self.assertIn("PROBLEM: the Mac sees no projector", o)
        o = self.mac(projector.mac, self.LAPTOP, self.BEAMER); self.assertNotIn("PROBLEM", o); self.assertIn("older projector can't always show 4K", o)

    def test_touch_board_on_a_mac_by_its_number(self):
        usb = [{"_name": "Bus USB 3.1", "_items": [{"_name": "Concentrateur", "_items": [{"_name": "Tableau", "vendor_id": "0x0b8c  (x)"}]}]}]
        self.assertIn("ok: touch device: Tableau (SMART Technologies)", self.mac(touchboard.mac, self.LAPTOP, usb=usb))
        self.assertIn("no touch board found", self.mac(touchboard.mac, self.LAPTOP, usb=[{"_name": "Bus"}])); doctorkit.UNCHECKED.clear()
        self.assertIn("Couldn't check", self.mac(touchboard.mac, self.LAPTOP)); doctorkit.UNCHECKED.clear()

    def test_an_app_that_is_not_there_is_not_called_stopped(self):
        ans = lambda c, t=30: "List\nPANEL\tdevice\n" if c[:2] == ["adb", "devices"] else ""
        with mock.patch.object(touchboard, "run", side_effect=ans), mock.patch.object(touchboard.shutil, "which", return_value="adb"), \
             mock.patch.object(touchboard, "wants_fix", return_value=True), mock.patch.object(touchboard, "SERIAL", None), mock.patch.object(touchboard.time, "sleep"):
            o = out_of(touchboard.android, ["clear", "com.example.typo"])[1]; self.assertNotIn("FIXED", o); self.assertIn("no app called", o)
            o = out_of(touchboard.android, ["reboot"])[1]; self.assertNotIn("FIXED", o)      # it is still answering: it didn't restart
        doctorkit.PROBLEMS.clear()


class Boards(Base):
    def look(self, mode="scan", **over):
        e = {"MCU_FAKE_USB": '[["1a86","7523","USB Serial"]]', "MCU_FAKE_PORTS": "COM3", "MCU_RP2_DIR": "/nonexistent"}
        with mock.patch.dict(os.environ, e), mock.patch.object(mcureviver, "MODE", mode), contextlib.ExitStack() as st:
            for k, v in over.items(): st.enter_context(mock.patch.object(mcureviver, k, v))
            return out_of(mcureviver.main, ["doctor"])

    def test_windows_never_claims_a_port_is_free(self):
        rc, o = self.look(OS="Windows"); self.assertNotIn("and free", o); self.assertIn("port COM3 is there", o); self.assertIn("\nNext: the computer sees your board", o); self.assertEqual(rc, 0)

    def test_an_arduino_is_not_offered_commands_it_refuses(self):
        r = {"baud": 115200, "signature": "1e950f", "chip": "ATmega328P"}
        _, o = self.look("auto", port_busy=lambda p: "", esp_probe=lambda p, wake=False: None, stk500v1=lambda p: r)
        self.assertNotIn("flash-test", o); self.assertIn("Next: the board is alive", o)

    def test_a_mega_is_found_for_the_test_program(self):
        with mock.patch.object(mcureviver, "esp_probe", return_value=None), mock.patch.object(mcureviver, "stk500v1", return_value=None), \
             mock.patch.object(mcureviver, "stk500v2", return_value={"baud": 115200, "chip": "ATmega2560"}): self.assertEqual(mcureviver.pick("/p")[2]["chip"], "ATmega2560")

    def test_undo_without_the_typed_yes_shows_the_whole_command(self):
        with mock.patch.object(mcureviver, "load_state", return_value=[{"kind": "esp", "file": "f", "time": "t"}]):
            rc, o = out_of(mcureviver.main, ["undo"])
        self.assertEqual(rc, 1); self.assertIn('mcureviver.py" undo --confirm RESTORE', o)


class Cards(Base):
    def test_camcorder_clips_are_not_called_broken(self):
        p188, p192 = b"\x47" + b"a" * 187, b"\0\0\0\0\x47" + b"a" * 187
        for name, data, want in (("a.TS", p188 * 20, "ok"), ("b.MTS", p192 * 20, "ok"), ("c.MTS", p192 * 20 + b"xx", "truncated"), ("d.MTS", b"nonsense" * 500, "not_video")):
            self.assertEqual(media.check_video(self.put(name, data))[0], want, name)

    def test_photos_with_padding_are_fine_and_cut_ones_are_not(self):
        head = b"\xff\xd8\xff\xe1" + (302).to_bytes(2, "big") + b"t" * 298 + b"\xff\xd9" + b"\xff\xda"      # the preview has an end mark of its own
        self.assertTrue(gadgets._jpeg_ok(self.put("a.jpg", head + b"p" * 5000 + b"\xff\xd9" + b"\0" * 4000)))
        self.assertFalse(gadgets._jpeg_ok(self.put("b.jpg", head + b"p" * 5000)))

    def run_tool(self, mode, root):
        env = {**os.environ, "MODE": mode, "UNBRICK_HOME": self.path("home"), "UNBRICK_STICK": self.path("stick")}
        return subprocess.run([sys.executable, os.path.join(GAD, "gadgets.py"), "--root", root], env=env, capture_output=True, text=True, timeout=30).stdout

    def test_damaged_clip_ends_with_where_to_go_next(self):
        os.makedirs(self.path("home")); self.put("card/DCIM/100GOPRO/GX010001.MP4", struct.pack(">I4s", 16, b"ftyp") + b"mp42mp42" + struct.pack(">I4s", 9999, b"mdat") + b"v" * 500)
        o = self.run_tool("scan", self.path("card")); self.assertNotIn("stopped unexpectedly", o); self.assertIn("Press Fix", o.strip().splitlines()[-1])
        o = self.run_tool("auto", self.path("card")); last = o.strip().splitlines()[-1]
        self.assertIn("Repair broken files", last); self.assertTrue(os.path.isdir(last.split("choose this folder: ")[1]))
        self.assertTrue(last.split("choose this folder: ")[1].startswith(self.path("home")))

    @unittest.skipUnless(LINUX and os.geteuid() == 0, "needs root")
    def test_copies_made_as_administrator_belong_to_the_person(self):
        os.makedirs(self.path("home")); os.chown(self.path("home"), 1234, 1234); self.put("card/DCIM/100GOPRO/GX010001.MP4", struct.pack(">I4s", 9999, b"mdat") + b"v" * 500)
        with mock.patch.dict(os.environ): os.environ.pop("SUDO_UID", None); os.environ.pop("SUDO_GID", None); self.run_tool("auto", self.path("card"))
        made = [os.path.join(r, n) for r, ds, fs in os.walk(self.path("home")) for n in ds + fs]
        self.assertGreater(len(made), 2); self.assertEqual({os.stat(p).st_uid for p in made}, {1234})


@unittest.skipUnless(LINUX, "Linux")
class Hardware(Base):
    def hw(self, *a, klog="[1.0] kernel starts", mode="scan", **env):
        k = self.put("klog", klog.encode())
        return subprocess.run(["bash", os.path.join(GAD, "hwfix.sh"), *a], env={**os.environ, "PATH": self.path("bin") + os.pathsep + os.environ["PATH"], "HOME": self.d,
                              "UNBRICK_STICK": self.path("stick"), "MODE": mode, "HWFIX_KLOG": k, **env}, capture_output=True, text=True, timeout=30).stdout

    def test_failing_partition_names_the_right_disk_to_copy(self):
        for part, disk in (("nvme0n1p2", "nvme0n1"), ("mmcblk0p1", "mmcblk0"), ("sda1", "sda"), ("nvme0n1", "nvme0n1")):
            o = self.hw("disk", klog=f"[5] I/O error, dev {part}, sector 9 op 0x0:(READ)\n"); self.assertIn(f"clone /dev/{disk} ", o)
        self.assertIn("Result: 1 thing found. disk nvme0n1", o)

    def test_unread_log_is_not_an_all_clear(self):
        o = self.hw("ram", klog=""); self.assertIn("not an all-clear".replace("not an", "isn't an"), o.strip().splitlines()[-1])
        self.assertIn("nothing wrong found", self.hw("ram").strip().splitlines()[-1])

    def test_change_that_cannot_take_effect_is_put_back(self):
        g = self.put("r/etc/default/grub", b'GRUB_CMDLINE_LINUX_DEFAULT="quiet"\n')
        o = self.hw("display-fix", "psr", mode="auto", HWFIX_ROOT=self.path("r"), HWFIX_GRUB_UPDATE="false")
        self.assertNotIn("FIXED added", o); self.assertEqual(self.read("r", "etc", "default", "grub"), b'GRUB_CMDLINE_LINUX_DEFAULT="quiet"\n', g)
        o = self.hw("display-fix", "psr", mode="auto", HWFIX_ROOT=self.path("r"), HWFIX_GRUB_UPDATE="true"); self.assertIn("FIXED added", o)

    def test_full_check_ends_with_one_result_line(self):
        o = self.hw("scan"); self.assertTrue(o.strip().splitlines()[-1].startswith("Result: "))
        reports = self.path("stick", "Reports")
        for f in os.listdir(reports) if os.path.isdir(reports) else []: self.assertGreater(len(self.read("stick", "Reports", f).splitlines()), 1)      # no empty temperature file


if __name__ == "__main__": unittest.main()
