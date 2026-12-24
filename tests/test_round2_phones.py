#!/usr/bin/env python3
"""Round two tests for the phone, iPhone, Chromebook and Kindle tools. Temp folders and stand-in commands only, no network.
python3 -m unittest tests/test_round2_phones.py"""
import contextlib, hashlib, io, json, os, pty, shutil, subprocess, sys, tempfile, time, unittest, zipfile
from unittest import mock

SF = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ScanAndFix")
TMP = tempfile.mkdtemp(prefix="phones-r2-"); os.environ.setdefault("UNBRICK_STICK", os.path.join(TMP, "stick"))
for p in (os.path.join(SF, "devices"), SF): sys.path.insert(0, p)
sys.dont_write_bytecode = True
import chromeos, iosrestore, kindle, phonereviver as pr  # noqa: E402

def tearDownModule(): shutil.rmtree(TMP, ignore_errors=True)

ADB = r'''#!/bin/bash
echo "adb $*" >> "$RAN"
[ "$1" = "-s" ] && shift 2
case "$*" in
 "devices -l") echo "List of devices attached"; [ -n "$PH" ] && echo -e "$PH"; exit 0;;
 "get-state") echo device;;
 *getprop*) printf '[ro.product.brand]: [samsung]\n[ro.product.model]: [SM-1]\n[sys.boot.reason]: [%s]\n' "$WHY";;
 *"logcat -b crash -d"*) [ -n "$CRASH" ] && [ ! -e "$D/off" ] && for i in 1 2 3; do echo "Process: $CRASH, PID: $i"; done; exit 0;;
 *"pm list packages -3"*) echo "package:com.shop.app"; echo "package:com.shop.app.extra";;
 *"dumpsys package"*) printf 'Packages:\n  Package [com.shop.app] (1a):\n    lastUpdateTime=2026-12-20 10:00:00\n';;
 *disable-user*) touch "$D/off"; echo "new state: disabled-user";;
 *"pm enable"*) rm -f "$D/off"; echo "new state: enabled";;
 *"pm path"*) echo "package:/data/app/x/base.apk";;
 "uninstall "*|"install "*) echo Success;;
 *"cd /sdcard && find"*) cd "$D/phone" && find DCIM Download -type f -exec stat -c '%s %n' {} +;;
 "pull "*) shift; [ "$1" = -a ] && shift; [ -n "$NOCOPY" ] && exit 0; to="${@: -1}"; rc=0; for f in "${@:1:$#-1}"; do f="${f#/sdcard/}"
   case $f in *unreadable*) rc=1;; /data*) echo apk > "$to";; *) cp "$D/phone/$f" "$to";; esac; done; exit $rc;;
 "sideload "*) echo "$SL"; exit 1;;
esac
'''

class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(dir=TMP); self.stick = os.path.join(self.d, "stick"); os.makedirs(self.stick)
        self.put("bin/adb", ADB, 0o755); self.put("bin/fastboot", "#!/bin/bash\n", 0o755)
        self.put("phone/DCIM/Camera/a.jpg", "photo"); self.put("phone/DCIM/Camera/b 2.jpg", "photo two"); self.put("phone/Download/c.pdf", "pdf")
    def put(self, rel, text="x", mode=0o644):
        p = os.path.join(self.d, *rel.split("/")); os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f: f.write(text)
        os.chmod(p, mode); return p
    def env(self, **k):
        return {**os.environ, "PATH": self.d + "/bin" + os.pathsep + os.environ["PATH"], "HOME": self.d, "UNBRICK_HOME": self.d, "D": self.d, "RAN": self.d + "/ran",
                "UNBRICK_STICK": self.stick, "UNBRICK_USB_IDS": "", "UNBRICK_RETEST_WAIT": "0", "PH": "ABC device device:o1s", "WHY": "reboot", "CRASH": "", "SL": "", **k}
    def go(self, script, *a, **k):
        r = subprocess.run([sys.executable, os.path.join(SF, script), *a], env=self.env(**k), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=25)
        self.assertNotIn("Traceback", r.stdout + r.stderr); return r.stdout
    def ran(self):
        try:
            with open(self.d + "/ran") as f: return f.read()
        except OSError: return ""
    def files(self, top): return sorted(f for _, _, fs in os.walk(top) for f in fs)


class PhonesMenu(Base):
    def test_from_the_app_it_answers_even_when_a_terminal_is_attached(self):
        """The app opened from a Terminal: /dev/tty opens, but reading it from the background stops the program for ever."""
        out = self.d + "/out"; pid, _ = pty.fork()
        if pid == 0:
            try:
                p = subprocess.Popen(["bash", os.path.join(SF, "phones.sh")], env=self.env(MODE="auto", CRASH="com.shop.app"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, preexec_fn=os.setpgrp, text=True)
                try: o = p.communicate(timeout=15)[0]
                except subprocess.TimeoutExpired: p.kill(); o = "HUNG"
                with open(out, "w") as f: f.write(o)
            finally: os._exit(0)
        os.waitpid(pid, 0)
        with open(out) as f: o = f.read()
        self.assertTrue(o.strip().splitlines()[-1].startswith("Next step:"), o)
        for w in ("disable-user", "pull", "reboot"): self.assertNotIn(w, self.ran())      # it only looks, even though the button says Start

    def test_the_stick_is_free_to_eject_afterwards(self):
        self.go("phonereviver.py")
        with contextlib.suppress(OSError):
            import socket; socket.create_connection(("127.0.0.1", 5037), 1).close(); self.skipTest("an adb server is already running here")
        self.assertIn("adb kill-server", self.ran())


class Reviver(Base):
    def test_every_state_ends_with_one_next_step_and_no_wall(self):
        for k in ({"PH": ""}, {"PH": "A unauthorized"}, {"PH": "A offline"}, {"PH": "A recovery"}, {"PH": "A sideload"}, {"PH": "A no permissions (x)"}, {"PH": "A rescue"}, {"PH": "A bootloader"},
                  {"PH": "A device\\nB device"}, {}, {"CRASH": "com.shop.app"}, {"PH": "", "UNBRICK_USB_IDS": "05ac:1281"}, {"PH": "", "UNBRICK_USB_IDS": "05ac:12a8"}, {"PH": "", "UNBRICK_USB_IDS": "05c6:9008"}):
            o = self.go("phonereviver.py", **k).strip().splitlines()
            self.assertTrue(o[-1].startswith("Next step: "), (k, o)); self.assertEqual(sum(x.startswith("Next step") for x in o), 1); self.assertLessEqual(len(o), 22, k)

    def test_fix_then_undo(self):
        o = self.go("phonereviver.py", MODE="auto", CRASH="com.shop.app"); self.assertIn("FIXED turned off com.shop.app", o); self.assertIn("No crashes since", o)
        self.assertEqual([f for f in self.files(self.stick) if not f.startswith("phonereviver")], ["a.jpg", "b 2.jpg", "c.pdf"])
        self.assertIn("FIXED turned com.shop.app back on", self.go("phonereviver.py", "undo")); self.assertIn("Nothing to undo", self.go("phonereviver.py", "undo"))

    def test_two_phones_are_never_guessed_between(self):
        o = self.go("phonereviver.py", MODE="auto", CRASH="com.shop.app", PH="A device\\nB device"); self.assertIn("unplug all but", o); self.assertNotIn("disable-user", self.ran())

    def test_one_bad_file_does_not_stop_the_other_photos(self):
        self.put("phone/DCIM/Camera/0 unreadable.jpg"); self.put("phone/DCIM/Camera/10:30.mp4", "clip")
        o = self.go("phonereviver.py", MODE="auto"); self.assertIn("1 file couldn't be copied", o); self.assertIn("Don't erase the phone yet", o)
        self.assertEqual([f for f in self.files(self.stick) if not f.startswith("phonereviver")], ["10_30.mp4", "a.jpg", "b 2.jpg", "c.pdf"])

    def test_photos_that_do_not_fit_on_the_stick_go_on_the_computer(self):
        big = [(3 << 30, "DCIM/v.mp4")]
        for free, there in ((1 << 30, True), (8 << 30, False)):
            with mock.patch.object(pr, "phone_files", return_value=big), mock.patch.object(pr, "HOME", self.stick), mock.patch.object(pr, "person_home", return_value=self.d), mock.patch.object(pr, "give_back"), \
                 mock.patch.object(pr, "room", side_effect=lambda f: (free if f == self.stick else 50 << 30, (4 << 30) - 1)), mock.patch.object(pr, "copy_files", return_value=("1 file", "")) as c, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(pr.backup("S").startswith(os.path.join(self.d, "Unbrick phone backup")), there); self.assertTrue(c.called)

    def test_no_room_anywhere_says_so_and_copies_nothing(self):
        b = io.StringIO()
        with mock.patch.object(pr, "phone_files", return_value=[(9 << 30, "DCIM/v.mp4")]), mock.patch.object(pr, "HOME", self.stick), mock.patch.object(pr, "room", return_value=(1 << 30, 1 << 62)), \
             mock.patch.object(pr, "copy_files") as c, contextlib.redirect_stdout(b): self.assertIsNone(pr.backup("S"))
        self.assertFalse(c.called); self.assertIn("isn't enough room", b.getvalue())

    def test_removed_app_keeps_its_undo_when_another_name_starts_the_same(self):
        self.assertIn("also deletes what it keeps", self.go("phonereviver.py", "uninstall-recent")); self.assertNotIn("uninstall com", self.ran())
        self.put("bin/adb", ADB.replace('echo "package:com.shop.app"; echo', '[ -e "$D/gone" ] || echo "package:com.shop.app"; echo').replace('"uninstall "*|', '"uninstall "*) touch "$D/gone"; echo Success;;\n '), 0o755)
        self.assertIn("FIXED removed com.shop.app", self.go("phonereviver.py", "uninstall-recent", "--confirm", "com.shop.app"))
        self.assertIn("FIXED reinstalled com.shop.app", self.go("phonereviver.py", "undo"))

    def test_an_app_is_never_removed_without_a_saved_copy(self):
        o = self.go("phonereviver.py", "uninstall-recent", "--confirm", "com.shop.app", NOCOPY="1"); self.assertIn("so it was not removed", o); self.assertNotIn("uninstall com", self.ran())

    def test_an_update_that_ends_without_a_word_is_not_called_refused(self):
        z = os.path.join(self.d, "ota.zip")
        with zipfile.ZipFile(z, "w") as f:
            for n in ("META-INF/com/android/otacert", "payload.bin"): f.writestr(n, "x")
            f.writestr("META-INF/com/android/metadata", "pre-device=o1s\n")
        for sl, want in (("adb: failed to read command: Success", "Look at its screen"), ("Total xfer: 0.50x", "refused the update")):
            self.assertIn(want, self.go("phonereviver.py", "sideload", z, "--confirm", "SIDELOAD", PH="A sideload device:o1s", SL=sl))

    def test_restart_reasons_name_the_real_one(self):
        for br, want in (("reboot,bootloop", "over and over"), ("reboot,kernel_panic", "core of Android"), ("cold,powerkey", "switched off"), ("reboot,userrequested", "normal restart")):
            self.assertIn(want, next(v for k, v in pr.REASONS.items() if k in br))

    def test_stick_programs_are_used_only_where_they_can_run(self):
        t = os.path.join(self.stick, "Tools", "Linux", "platform-tools"); os.makedirs(t)
        with open(os.path.join(t, "adb"), "w") as f: f.write("#!/bin/sh\n")
        with mock.patch.object(pr, "STICK", self.stick), mock.patch.object(pr, "OS", "Linux"), mock.patch.object(pr.shutil, "which", return_value=None), mock.patch.object(pr, "COPY", ""):
            with mock.patch.object(pr.platform, "machine", return_value="aarch64"): self.assertIsNone(pr.tool("adb"))
            with mock.patch.object(pr.platform, "machine", return_value="x86_64"):          # a FAT32 stick opens with nothing allowed to run
                c = pr.tool("adb"); self.assertTrue(os.access(c, os.X_OK)); self.assertFalse(c.startswith(self.stick)); shutil.rmtree(os.path.dirname(c))


class IPhone(Base):
    def setUp(self):
        super().setUp(); self.put("bin/lsusb", '#!/bin/bash\necho "$USB"\n', 0o755)
        self.put("bin/idevicerestore", '#!/bin/bash\necho "$PWD|$*" >> "$RAN"\necho "Downloading latest firmware (x)"\nfor i in $(seq 300); do printf "\\r[==] %5.1f%%" $i; done\n[ -z "$BAD" ] || { echo "ERROR: no room"; exit 1; }\n', 0o755)
    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux")
    def test_apples_download_never_lands_on_the_stick(self):
        o = self.go("iosrestore.py", "update", MODE="auto", USB="ID 05ac:1281", UNBRICK_IOS_ROOM="1"); self.assertIn("FIXED iOS was reinstalled", o); self.assertLess(len(o.splitlines()), 10)
        want = os.path.join(self.d, "Downloads", "Unbrick iPhone software"); self.assertEqual(self.ran().split("|")[0], want); self.assertFalse(os.path.exists(want))
    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux")
    def test_failure_keeps_the_download_and_gives_the_reason(self):
        o = self.go("iosrestore.py", "update", MODE="auto", USB="ID 05ac:1281", UNBRICK_IOS_ROOM="1", BAD="1"); self.assertIn("ERROR: no room", o); self.assertNotIn("FIXED", o)
    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux")
    def test_nothing_starts_on_a_working_phone_or_without_room(self):
        for k in ({"USB": "ID 05ac:12a8", "UNBRICK_IOS_ROOM": "1"}, {"USB": "ID 05ac:1281", "UNBRICK_IOS_ROOM": str(10 ** 18)}):
            o = self.go("iosrestore.py", "update", MODE="auto", **k); self.assertIn("Nothing was changed", o); self.assertEqual(self.ran(), "")


    def test_dfu_on_a_mac_never_points_at_the_button_that_erases(self):
        for f in (lambda: pr.iphone_help(["dfu"]), lambda: iosrestore.main([])):
            b = io.StringIO()
            with mock.patch.object(pr, "OS", "Darwin"), mock.patch.object(iosrestore, "OS", "Darwin"), mock.patch.object(iosrestore, "find", return_value=iosrestore.MODES["1227"]), \
                 mock.patch.object(iosrestore.shutil, "which", return_value=None), contextlib.redirect_stdout(b): r = f()
            o = b.getvalue() + str(r); self.assertIn("only offers Restore, which erases", o); self.assertNotIn("Finder", o)


class Chromebook(Base):
    def e(self, **k): return {"name": "N", "model": "N", "hwidmatch": "^KRANE-ZDKS.*", "channel": "STABLE", "url": "u", "filesize": 10, "zipfilesize": 5, "file": "f.bin", **k}
    def out(self, f, *a):
        b = io.StringIO()
        with contextlib.redirect_stdout(b): r = f(*a)
        return r, b.getvalue()

    def test_first_word_of_the_code_is_enough(self):
        with mock.patch.object(chromeos, "entries", return_value=[self.e(), self.e(name="Other", model="O", hwidmatch="^(BOBBA [DEF].*)|(BOBBA [G].*)", url="v")]):
            for q, n in (("krane", "N"), ("KRANE-ZDKS C4B", "N"), ("bobba", "Other"), ("other", "Other")): self.assertEqual([x["name"] for x in chromeos.match(q)], [n], q)
            self.assertEqual(chromeos.match("zz"), [])

    def test_read_only_stick_or_sign_in_page_is_not_no_internet(self):
        lst = json.dumps([self.e()]).encode()
        with mock.patch.object(chromeos.urllib.request, "urlopen", return_value=io.BytesIO(lst)), mock.patch.object(chromeos.os, "makedirs", side_effect=OSError(30, "ro")):
            r, o = self.out(chromeos.entries, "chromebook"); self.assertEqual(len(r), 1); self.assertNotIn("no internet", o)
        with mock.patch.object(chromeos, "STICK", self.stick):
            with mock.patch.object(chromeos.urllib.request, "urlopen", return_value=io.BytesIO(lst)): self.out(chromeos.entries, "chromebook")
            with mock.patch.object(chromeos.urllib.request, "urlopen", return_value=io.BytesIO(b"<html>sign in")): r, _ = self.out(chromeos.entries, "chromebook")
        self.assertEqual(len(r), 1)

    def test_download_check_and_write_end_to_end(self):
        img = os.urandom(1 << 20); z = io.BytesIO()
        with zipfile.ZipFile(z, "w") as f: f.writestr("f.bin", img)
        e = self.e(url="https://x/f.bin.zip", filesize=len(img), zipfilesize=len(z.getvalue()), sha1=hashlib.sha1(img).hexdigest()); d = os.path.join(self.d, "dl")
        with mock.patch.object(chromeos.urllib.request, "urlopen", return_value=io.BytesIO(z.getvalue())): p, o = self.out(chromeos.download, e, d)
        self.assertIn("FIXED", o); self.assertEqual(os.listdir(d), ["f.bin"])
        stick = self.put("drive", "old" * 500000)          # a file stands in for the stick
        with mock.patch.object(chromeos, "safe_drive", return_value=("/stand-in/sdz", stick)), mock.patch.object(chromeos, "OS", "Linux"), mock.patch.object(chromeos.subprocess, "run"), mock.patch.object(chromeos, "open_at", return_value=[]):
            with self.assertRaises(SystemExit): self.out(chromeos.write, p, "sdz", "")
            with open(stick, "rb") as f: self.assertTrue(f.read(3) == b"old")
            _, o = self.out(chromeos.write, p, "sdz", "sdz"); self.assertIn("FIXED the recovery stick is ready", o)
            with open(stick, "rb") as f: self.assertEqual(f.read(len(img)), img)
        with mock.patch.object(chromeos, "safe_drive", return_value=("/stand-in/sdz", stick)), mock.patch.object(chromeos, "OS", "Linux"), mock.patch.object(chromeos.subprocess, "run"), \
             mock.patch.object(chromeos, "open_at", return_value=["/media/x"]), self.assertRaisesRegex(SystemExit, "in use"): self.out(chromeos.write, p, "sdz", "sdz")

    def test_mac_short_name_is_a_real_drive_and_the_running_disk_is_refused(self):
        ext = dict(WholeDisk=True, Internal=False, Ejectable=True, DeviceIdentifier="disk4", TotalSize=10 ** 10)
        info = lambda t: {"/": {"ParentWholeDisk": "disk3", "APFSPhysicalStores": [{"APFSPhysicalStore": "disk9s2"}]}}.get(t, ext)
        with mock.patch.object(chromeos, "OS", "Darwin"), mock.patch.object(chromeos, "mac_info", side_effect=info), mock.patch.object(chromeos, "STICK", "/"):
            self.assertEqual(chromeos.safe_drive("disk4"), ("/dev/disk4", "/dev/rdisk4"))      # not a file called disk4
        for bad in (dict(ext, DeviceIdentifier="disk9"), dict(ext, VirtualOrPhysical="Virtual")):
            with mock.patch.object(chromeos, "OS", "Darwin"), mock.patch.object(chromeos, "mac_info", side_effect=lambda t: info(t) if t == "/" else bad), self.assertRaises(SystemExit): chromeos.safe_drive("disk9")


class Kindle(Base):
    def test_check_and_fix_end_with_one_next_step(self):
        k = os.path.join(self.d, "Kindle"); self.put("Kindle/documents/x.azw3.partial"); self.put("Kindle/system/version.txt", "Kindle 5.16.2")
        s = self.go("devices/kindle.py", "--root", k, MODE="scan").strip().splitlines(); self.assertRegex(s[-1], "^Next step: 1 thing on the Kindle"); self.assertLess(len(s), 40)
        f = self.go("devices/kindle.py", "--root", k, MODE="auto").strip().splitlines(); self.assertRegex(f[-1], "^Next step: eject the Kindle")
        self.assertIn("FIXED 1 item", self.go("devices/kindle.py", "undo", "--root", k, MODE="auto")); self.assertTrue(os.path.exists(k + "/documents/x.azw3.partial"))


if __name__ == "__main__": unittest.main()
