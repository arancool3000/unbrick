#!/usr/bin/env python3
"""Regression tests for the gadgets audit: phones, consoles, TVs, boards, cards and Chromebook sticks.
Temp folders and stand-in commands only.  python3 -m unittest tests/test_audit_gadgets.py"""
import contextlib, hashlib, importlib, io, json, os, shutil, struct, subprocess, sys, tempfile, unittest, zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); SF = os.path.join(ROOT, "ScanAndFix")
GAD = os.path.join(SF, "fixers", "gadgets")
TMP = tempfile.mkdtemp(prefix="gadgets-audit-")
os.environ["UNBRICK_STICK"] = os.path.join(TMP, "stick"); os.makedirs(os.environ["UNBRICK_STICK"])
for p in (GAD, os.path.join(SF, "devices"), SF): sys.path.insert(0, p)
sys.dont_write_bytecode = True
import consoles, consolerescue, tvrescue, chromeos, phonereviver, mcureviver, projector, touchboard, doctorkit, cardcore, kindle  # noqa: E402

def tearDownModule(): shutil.rmtree(TMP, ignore_errors=True)

def out_of(f, *a, **k):
    b = io.StringIO()
    with contextlib.redirect_stdout(b): r = f(*a, **k)
    return r, b.getvalue()

class Base(unittest.TestCase):
    def setUp(self): self.d = tempfile.mkdtemp(dir=TMP)
    def path(self, *p): return os.path.join(self.d, *p)
    def put(self, rel, data=b"x"):
        p = self.path(*rel.split("/")); os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f: f.write(data)
        return p
    def stub(self, name, body):
        p = self.put("bin/" + name, ("#!/bin/bash\n" + body + "\n").encode()); os.chmod(p, 0o755)
    def env(self, **k): return {**os.environ, "PATH": self.path("bin") + os.pathsep + os.environ["PATH"], "HOME": self.d, "RAN": self.path("ran"), "UNBRICK_IOS_ROOM": "1", **k}
    def ran(self): return open(self.path("ran")).read() if os.path.exists(self.path("ran")) else ""


class Consoles(Base):
    # first 16 bytes of Sony's own files, read from pc.ps5/ps4.update.playstation.net in December 2026
    REC5, SYS5 = b"SLB2\x03\0\0\0\0\0\x01\x01\x02\0\0\0", b"SLB2\x03\0\0\0\0\0\x01\0\x01\0\0\0"
    REC4, SYS4 = b"SLB2\x02\0\0\0\0\0\0\0\x04\0\0\0", b"SLB2\x02\0\0\0\0\0\0\0\x02\0\0\0"

    def pup(self, dev, head):
        p = self.put(f"{dev.upper()}UPDATE.PUP", head)
        with open(p, "r+b") as f: f.truncate(600 * 1024 * 1024)     # sparse: takes no room
        return p

    def test_genuine_playstation_files_are_accepted(self):
        for dev, h in (("ps5", self.REC5), ("ps5", self.SYS5), ("ps4", self.REC4), ("ps4", self.SYS4)):
            self.assertEqual(consoles.check_file(dev, self.pup(dev, h))[0], [])
        self.assertTrue(consoles.check_file("ps5", self.pup("ps5", b"<!doctype html>."))[0])

    def test_small_update_file_is_not_passed_off_as_reinstall_file(self):
        for dev, h in (("ps5", self.SYS5), ("ps4", self.SYS4)):
            a = mock.Mock(file=self.pup(dev, h), out=self.path("out"), to=None)
            with self.assertRaisesRegex(consolerescue.Stop, "small UPDATE file"): out_of(consolerescue.prepare, dev, a)

    def test_ordinary_downloads_are_not_samsung_firmware(self):
        for n in ("T-shirt designs.zip", "T-Mobile bill.pdf", "t-shirt.jpg", "T-mobile.zip"): self.assertIsNone(consoles.guess_device(n))
        for n in ("T-KTM2DEUC", "T-KTMDEUC_2111.zip"): self.assertEqual(consoles.guess_device(n), "samsung")

    def test_lg_old_firmware_moved_away_and_undo_restores(self):
        t = self.path("usb"); self.put("usb/LG_DTV/old-model.epk", b"old"); src = self.put("new.epk", b"new")
        s = consoles.Session(); out_of(consoles.layout, "lg", src, t, s)
        self.assertEqual(os.listdir(os.path.join(t, "LG_DTV")), ["new.epk"])
        _, o = out_of(consoles.undo); self.assertIn("FIXED", o)
        self.assertEqual(os.listdir(os.path.join(t, "LG_DTV")), ["old-model.epk"])

    def test_undo_with_the_stick_unplugged_says_so(self):
        t = self.path("usb"); os.makedirs(t); s = consoles.Session(); s.id = "zz-latest"; s.dir = os.path.join(consoles.QUAR, s.id)
        out_of(consoles.layout, "lg", self.put("n.epk"), t, s); shutil.move(t, self.path("unplugged"))
        with self.assertRaisesRegex(consoles.Stop, "isn't plugged in"): out_of(consoles.undo)
        self.assertFalse(os.path.exists(t)); shutil.move(self.path("unplugged"), t)
        self.assertIn("FIXED", out_of(consoles.undo)[1])

    def test_never_formats_the_computers_own_disk(self):
        ran = []
        with mock.patch.object(consoles, "vol_info", return_value=("ext4", "gpt", "/dev/fake0")), \
             mock.patch("rescuekit.list_drives", return_value=[]), mock.patch.object(consoles, "run", side_effect=lambda c, t=0: ran.append(c) or (0, "")):
            with self.assertRaisesRegex(consoles.Stop, "Not formatted"): out_of(consoles.format_stick, "ps5", self.d, "vfat")
        self.assertEqual(ran, [])

    def test_never_formats_a_drive_with_other_partitions(self):
        ran = []
        def run(c, t=0): ran.append(c[0]); return 0, "disk\npart\npart\n"
        with mock.patch.object(consoles, "OS", "Linux"), mock.patch.object(consoles, "vol_info", return_value=("exfat", "mbr", "/dev/fake0")), \
             mock.patch("rescuekit.list_drives", return_value=[{"mount": self.d, "whole": "/dev/fake0"}]), mock.patch.object(consoles, "run", side_effect=run):
            with self.assertRaisesRegex(consoles.Stop, "more than one part"): out_of(consoles.format_stick, "ps5", self.d, "vfat")
        self.assertEqual(ran, ["lsblk"])

    def test_missing_format_tool_erases_nothing(self):
        ran = []
        with mock.patch.object(consoles, "OS", "Linux"), mock.patch.object(consoles, "check_erasable"), mock.patch.object(consoles, "vol_info", return_value=("exfat", "mbr", "/dev/fake0")), \
             mock.patch.object(consoles.os, "geteuid", return_value=0), mock.patch.object(consoles.shutil, "which", return_value=None), \
             mock.patch.object(consoles, "run", side_effect=lambda c, t=0: ran.append(c) or (0, "")):
            with self.assertRaisesRegex(consoles.Stop, "Nothing was erased"): out_of(consoles.format_stick, "ps5", self.d, "vfat")
        self.assertEqual(ran, [])

    def test_no_internet_is_plain_english(self):
        with mock.patch.object(consolerescue, "MODE", "auto"), mock.patch.object(consolerescue, "find_download", return_value=None), \
             mock.patch.object(consolerescue, "fetch_text", side_effect=OSError("offline")):
            rc, o = out_of(consolerescue.main, ["ps5"])
        self.assertEqual(rc, 1); self.assertIn("STOPPED", o)


class TV(Base):
    def test_earlier_firmware_never_mixes_with_the_new_one(self):
        out = self.path("Unbrick-tv"); self.put("Unbrick-tv/LG_DTV/wrong.epk"); new = self.put("right.epk")
        a = mock.Mock(file=new, out=None, to=None)
        with mock.patch.object(tvrescue, "default_out", return_value=out), mock.patch.object(tvrescue, "show_drives"):
            _, o = out_of(tvrescue.prepare, "lg", "OLED55C14LB", a)
        self.assertEqual(os.listdir(os.path.join(out, "LG_DTV")), ["right.epk"]); self.assertIn("CHECK THIS YOURSELF", o)


class Phones(Base):
    def phones_sh(self, *keys):
        import pty, select, time
        self.stub("uname", "echo Linux"); self.stub("lsusb", "echo ID 05ac:1281 Apple"); self.stub("idevicerestore", 'echo "$*" >> "$RAN"')
        pid, fd = pty.fork()
        if pid == 0: os.execvpe("bash", ["bash", os.path.join(SF, "phones.sh")], self.env())
        for k in keys: time.sleep(0.4); os.write(fd, (k + "\n").encode())
        end = time.time() + 5
        while time.time() < end:
            try:
                if select.select([fd], [], [], 0.2)[0] and not os.read(fd, 4096): break
            except OSError: break
        with contextlib.suppress(OSError): os.kill(pid, 9)
        os.waitpid(pid, 0); os.close(fd)

    def test_saying_no_to_erase_does_nothing(self):
        self.phones_sh("1", "2", "no", "q"); self.assertEqual(self.ran(), "")

    def test_erase_only_after_typing_it(self):
        self.phones_sh("1", "2", "ERASE", "q"); self.assertIn("--erase", self.ran()); self.assertEqual(self.ran().count("\n"), 1)

    def test_without_a_terminal_it_stops_instead_of_flooding(self):
        r = subprocess.run(["bash", os.path.join(SF, "phones.sh")], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10, start_new_session=True)
        self.assertLess(len(r.stdout), 1500); self.assertIn("Next step:", r.stdout.splitlines()[-1])

    def ios(self, *a, usb="Bus 1 Device 2: ID 05ac:1281 Apple", mode="auto"):
        self.stub("lsusb", f'printf "{usb}\\n"'); self.stub("idevicerestore", 'echo "$*" >> "$RAN"')
        return subprocess.run([sys.executable, os.path.join(SF, "iosrestore.py"), *a], env=self.env(MODE=mode), capture_output=True, text=True, timeout=20).stdout

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux")
    def test_unknown_words_and_scan_never_start_a_restore(self):
        for a, m in ((["--help"], "auto"), (["undo"], "auto"), (["update"], "scan"), (["erase"], "auto")):
            self.ios(*a, mode=m); self.assertEqual(self.ran(), "", a)
        self.ios("update"); self.assertIn("--latest", self.ran())

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux")
    def test_two_iphones_are_never_guessed_between(self):
        self.ios("erase", "--confirm", "ERASE", usb="ID 05ac:1281 A\\nID 05ac:12a8 B"); self.assertEqual(self.ran(), "")

    def test_only_downloaded_apps_that_keep_crashing_are_turned_off(self):
        third = "package:com.shop.app\npackage:com.once.app\n"
        apps = [("com.google.android.gms", 9), ("com.shop.app", 3), ("com.once.app", 1)]
        with mock.patch.object(phonereviver, "sh", side_effect=lambda s, c, t=0: third if "list packages" in c else ""), \
             mock.patch.object(phonereviver, "crashing_apps", return_value=apps):
            self.assertEqual(out_of(phonereviver.evidence, "S", {})[0], ["com.shop.app"])

    def test_phone_linux_may_not_talk_to(self):
        ls = "List of devices attached\nABC123  no permissions (user in plugdev group; are your udev rules wrong?); see [http://x]\n"
        with mock.patch.object(phonereviver, "ADB", "adb"), mock.patch.object(phonereviver, "FASTBOOT", None), mock.patch.object(phonereviver, "run", return_value=(0, ls)):
            self.assertEqual(phonereviver.find_phones()[0]["mode"], "no permissions")

    def ota(self, dev):
        p = self.path("ota.zip")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("META-INF/com/android/metadata", f"pre-device={dev}\npost-build=x\n"); z.writestr("META-INF/com/android/otacert", "c"); z.writestr("payload.bin", "p")
        return p

    def test_update_is_matched_to_the_model(self):
        ph = lambda d: [{"serial": "S", "mode": "sideload", "info": {"device": d}}]
        sent = []
        with mock.patch.object(phonereviver, "run_long", side_effect=lambda *a, **k: sent.append(a) or (0, "")):
            with mock.patch.object(phonereviver, "find_phones", return_value=ph("oriole")):
                out_of(phonereviver.sideload, self.ota("oriole|raven"), "SIDELOAD"); self.assertEqual(len(sent), 1)
                with self.assertRaisesRegex(phonereviver.Nope, "phone is a oriole"): out_of(phonereviver.sideload, self.ota("cheetah"), "SIDELOAD")
            with mock.patch.object(phonereviver, "find_phones", return_value=ph("oriole") * 2):
                with self.assertRaisesRegex(phonereviver.Nope, "More than one"): out_of(phonereviver.sideload, self.ota("oriole"), "SIDELOAD")
        self.assertEqual(len(sent), 1)


class Boards(Base):
    def pico(self, info, current=False):
        self.put("P/INFO_UF2.TXT", info.encode())
        blk = struct.pack("<IIIIIIII", *mcureviver.UF2_MAGIC, 0, 0x10000000, 256, 0, 1, 0xE48BFF56) + b"\0" * 476 + b"\x30\x6f\xb1\x0a"
        if current: self.put("P/CURRENT.UF2", blk)
        os.makedirs(mcureviver.DL, exist_ok=True)
        with open(os.path.join(mcureviver.DL, "flash_nuke.uf2"), "wb") as f: f.write(blk)
        return self.path("P")

    def test_wipe_stops_when_the_program_cannot_be_saved(self):
        d = self.pico("Model: Raspberry Pi RP2\nBoard-ID: RPI-RP2\n")
        rc, o = out_of(mcureviver.main, ["erase", d, "--confirm", "ERASE"])
        self.assertEqual(rc, 1); self.assertIn("NOT be undone", o); self.assertEqual(os.listdir(d), ["INFO_UF2.TXT"])
        self.assertEqual(out_of(mcureviver.main, ["erase", d, "--confirm", "ERASE", "--no-backup"])[0], 0)

    def test_other_makers_boards_and_plain_folders_are_refused(self):
        d = self.pico("Model: Feather M4 Express\nBoard-ID: SAMD51J19A-Feather-v0\n", True)
        self.assertEqual(out_of(mcureviver.main, ["erase", d, "--confirm", "ERASE"])[0], 1); self.assertNotIn("flash_nuke.uf2", os.listdir(d))
        self.assertEqual(out_of(mcureviver.main, ["erase", self.d, "--confirm", "ERASE"])[0], 1)

    def test_cut_short_uf2_is_refused(self):
        p = self.put("a.uf2", struct.pack("<IIIIIIII", *mcureviver.UF2_MAGIC, 0, 0, 256, 0, 9, 0) + b"\0" * 476 + b"\x30\x6f\xb1\x0a")
        self.assertFalse(mcureviver.uf2_ok(p))

    def test_undo_only_onto_the_same_board(self):
        b = self.put("esp.bin", b"f"); ran = []
        saved = [{"kind": "esp", "file": b, "chip": "ESP32", "mac": "aa", "time": "t"}]
        with mock.patch.object(mcureviver, "load_state", return_value=saved), mock.patch.object(mcureviver, "esp_run", side_effect=lambda *a: ran.append(a)):
            for r, n in (({"chip": "ESP32-S3", "mac": "aa"}, 0), ({"chip": "ESP32", "mac": "bb"}, 0), ({"chip": "ESP32", "mac": "aa"}, 1)):
                with mock.patch.object(mcureviver, "pick", return_value=("esp", "/p", r)): out_of(mcureviver.main, ["undo", "/p", "--confirm", "RESTORE"])
                self.assertEqual(len(ran), n)

    def look(self, argv, mode):
        """Runs the doctor with a printer-like CH340 on a stand-in port. Returns what it said, and what it had said when it first opened the port."""
        b, at = io.StringIO(), []
        def opened(*a): at.append(b.getvalue()); raise OSError("stand-in")
        e = {"MCU_FAKE_USB": '[["1a86","7523","USB Serial"]]', "MCU_FAKE_PORTS": "/stand-in/ttyUSB0", "MCU_RP2_DIR": "/nonexistent"}
        with mock.patch.dict(os.environ, e), mock.patch.object(mcureviver, "MODE", mode), mock.patch.object(mcureviver, "port_busy", return_value=None), \
             mock.patch.object(mcureviver, "open_serial", side_effect=opened), contextlib.redirect_stdout(b): mcureviver.main(argv)
        return b.getvalue(), at

    def test_check_never_opens_a_port(self):
        for argv in ([], ["doctor"], ["info", "/stand-in/ttyUSB0"]):
            o, at = self.look(argv, "scan"); self.assertEqual(at, []); self.assertIn("CH340", o); self.assertIn("--restart-board", o)

    def test_restart_is_announced_before_the_port_is_opened(self):
        for argv, mode in ((["doctor", "--restart-board"], "scan"), (["doctor"], "auto")):
            _, at = self.look(argv, mode); self.assertTrue(at); self.assertIn("RESTARTS whatever is connected", at[0])

    def test_check_starts_the_board_again(self):
        s = mock.Mock()
        with mock.patch.object(mcureviver, "open_serial", return_value=s), mock.patch.object(mcureviver.EspRom, "sync", return_value=False), mock.patch.object(mcureviver, "esp_reset_run") as run:
            mcureviver.esp_probe("/p", wake=True); run.assert_called_once()


class Chromebook(Base):
    def test_normal_version_is_chosen_not_a_test_one(self):
        e = lambda c, v: dict(name="N", hwidmatch="^X.*", channel=c, version=v, url=v)
        with mock.patch.object(chromeos, "entries", return_value=[e("LTC", "1"), e("BETA", "3"), e("STABLE", "2")]):
            self.assertEqual([x["channel"] for x in chromeos.match("X1")], ["STABLE"])

    def test_big_image_does_not_go_on_the_fat32_stick(self):
        d, _ = out_of(chromeos.folder_for, {"file": "a.bin", "filesize": 5 << 30}); self.assertFalse(d.startswith(chromeos.STICK))
        self.assertTrue(chromeos.folder_for({"file": "a.bin", "filesize": 1 << 30}).startswith(chromeos.STICK))

    def test_what_was_written_is_read_back(self):
        a, b, c = self.put("a", b"1" * 9000), self.put("b", b"1" * 9000 + b"rest"), self.put("c", b"1" * 8999 + b"2")
        self.assertTrue(chromeos.same(a, b)); self.assertFalse(chromeos.same(a, c)); self.assertFalse(chromeos.same(b, a))

    def test_mac_refuses_internal_unbrick_and_small_drives(self):
        ext = dict(WholeDisk=True, Internal=False, Removable=True, DeviceIdentifier="disk4", TotalSize=10 ** 10)
        for info, need in ((dict(ext, Internal=True), 0), ({}, 0), (dict(ext, WholeDisk=False), 0), (ext, 10 ** 11), (dict(ext, ParentWholeDisk="disk4"), 0)):
            with mock.patch.object(chromeos, "OS", "Darwin"), mock.patch.object(chromeos, "mac_info", return_value=info), self.assertRaises(SystemExit): chromeos.safe_drive("/dev/disk4", need)


class Screens(Base):
    def go(self, mod, f, runs, psj=None, fix=True):
        ran = []; doctorkit.PROBLEMS.clear()
        def run(c, t=30): ran.append(c); return runs(c)
        with mock.patch.object(mod, "run", side_effect=run), mock.patch.object(mod, "ps", return_value=""), mock.patch.object(mod, "ps_json", side_effect=psj or (lambda *a: [])), \
             mock.patch.object(mod, "wants_fix", return_value=fix), mock.patch.object(mod.subprocess, "Popen", side_effect=FileNotFoundError), mock.patch.object(mod.time, "sleep"):
            _, o = out_of(f)
        return ran, o

    def test_windows_keeps_a_working_two_screen_layout(self):
        two = lambda q, *a: [{"Active": True}] * 2 if "WmiMonitorID" in q else []
        ran, o = self.go(projector, projector.windows, lambda c: "", two); self.assertEqual(ran, []); self.assertNotIn("FIXED", o)

    def test_mac_mini_with_only_the_projector_is_fine(self):
        d = "Graphics/Displays:\n\n    Apple M2:\n\n      Displays:\n        EPSON PJ:\n          Resolution: 1920 x 1080\n          Main Display: Yes\n"
        _, o = self.go(projector, projector.mac, lambda c: d if "SPDisplaysDataType" in c else "", fix=False); self.assertNotIn("PROBLEM", o)

    def test_linux_without_xrandr_claims_nothing(self):
        ran, o = self.go(projector, projector.linux, lambda c: ""); self.assertNotIn("FIXED", o); self.assertIn("Couldn't check", o)

    def test_stopped_manual_service_and_touchpad(self):
        def psj(q, *a):
            if "Get-PnpDevice" in q: return [{"FriendlyName": "Synaptics TouchPad", "Status": "OK", "Class": "HIDClass", "InstanceId": "x"}]
            return [{"Name": "TabletInputService", "DisplayName": "Touch Keyboard", "Status": 1, "StartType": 3}] if "Get-Service" in q else []
        _, o = self.go(touchboard, touchboard.windows, lambda c: "", psj)
        self.assertNotIn("Touch Keyboard' is stopped", o); self.assertIn("no touch screen", o); self.assertNotIn("FIXED", o)


class Cards(Base):
    def chk(self, rc, text, admin=True):
        c = cardcore.Card(mount="E:\\", fs="vfat")
        with mock.patch.object(cardcore, "OS", "windows"), mock.patch.object(cardcore, "is_admin", return_value=admin), mock.patch.object(cardcore, "run", return_value=(rc, text, "")):
            return cardcore.check_fs(c)[0]

    def test_windows_card_check_in_any_language_and_without_admin(self):
        self.assertEqual(self.chk(0, "Es wurden keine Probleme festgestellt."), "clean"); self.assertEqual(self.chk(3, "Fehler"), "problems")
        self.assertEqual(self.chk(3, "Access Denied", admin=False), "unknown")

    def test_kindle_check_without_admin_is_not_damage(self):
        r = kindle.Reader("kindle", self.d, "E:", None, "FAT32")
        with mock.patch.object(kindle, "OS", "windows"), mock.patch.object(kindle, "is_admin", return_value=False), mock.patch.object(kindle, "run", return_value=(3, "Access Denied", "")):
            self.assertEqual(kindle.check_fs(r)[0], "unknown")

    def test_card_that_is_not_open_is_not_formatted(self):
        import gadgets
        c = cardcore.Card(dev="/dev/fake1", fs="vfat", size=8 * 10 ** 9); ran = []
        with mock.patch.object(cardcore, "find_cards", return_value=[c]), mock.patch.object(cardcore, "FLAGS", {"--yes-format"}), mock.patch.object(cardcore, "MODE", "auto"), \
             mock.patch.object(cardcore, "run", side_effect=lambda *a, **k: ran.append(a) or (0, "", "")), self.assertRaisesRegex(cardcore.Stop, "not formatted"):
            out_of(gadgets.printer_format, c, mock.Mock(), {})
        self.assertEqual(ran, [])


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux")
class Hardware(Base):
    def hw(self, *a, klog="[1.0] kernel starts", **env):
        k = self.put("klog", klog.encode())
        return subprocess.run(["bash", os.path.join(GAD, "hwfix.sh"), *a], env=self.env(MODE="scan", HWFIX_KLOG=k, **env), capture_output=True, text=True, timeout=30).stdout

    SMART = "SMART overall-health self-assessment test result: {}\nID# ATTRIBUTE_NAME FLAG VALUE WORST THRESH TYPE UPDATED WHEN_FAILED RAW_VALUE\n  5 Reallocated_Sector_Ct 0x0033 100 100 010 Pre-fail Always - 0\n"
    def test_healthy_disk_is_not_called_failing(self):
        self.stub("lsblk", "echo sda"); self.stub("id", "echo 0")
        for word, bad in (("PASSED", False), ("FAILED!", True)):
            self.stub("smartctl", "cat <<'X'\n" + self.SMART.format(word) + "X")
            self.assertEqual("it is failing" in self.hw("disk"), bad)

    def test_normal_graphics_start_up_lines_are_not_errors(self):
        ok = "[1] amdgpu 0000:05:00.0: amdgpu: [drm] Loading DMUB firmware via PSP: version=0x0101001F\n[0] Kernel command line: quiet i915.enable_psr=0\n"
        self.assertNotIn("FOUND", self.hw("display", klog=ok))
        self.assertIn("FOUND", self.hw("display", klog=ok + "[9] i915 0000:00:02.0: [drm] *ERROR* PSR aux error\n"))

    def test_mouse_battery_is_not_the_computers(self):
        for n, v in (("type", "Battery"), ("scope", "Device"), ("capacity", "20"), ("status", "Discharging")): self.put("r/sys/class/power_supply/hidpp_battery_0/" + n, v.encode())
        self.assertIn("no battery", self.hw("battery", HWFIX_ROOT=self.path("r")))

    def test_first_megabyte_is_never_fenced_off(self):
        self.put("r/etc/default/grub", b'GRUB_CMDLINE_LINUX_DEFAULT="quiet"\n')
        o = subprocess.run(["bash", os.path.join(GAD, "hwfix.sh"), "ram-fence", "0x9f000"], env=self.env(MODE="auto", HWFIX_ROOT=self.path("r")), capture_output=True, text=True, timeout=30).stdout
        self.assertIn("first 1 MB", o); self.assertNotIn("FIXED", o)


if __name__ == "__main__": unittest.main()
