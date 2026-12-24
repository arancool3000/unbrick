"""The Raspberry Pi rescue card (rescue/build-rescue-pi.sh, rescue/pi/): what can be checked without a Pi or a build.
Starting it in an emulated Raspberry Pi 4 is rescue/test-boot-pi.sh. Python standard library only."""
import contextlib, importlib.machinery, importlib.util, io, json, os, re, shutil, subprocess, sys, tempfile, unittest, zipfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESCUE = os.path.join(REPO, "rescue"); PI = os.path.join(RESCUE, "pi"); SBIN = os.path.join(PI, "rootfs", "usr", "local", "sbin")
sys.dont_write_bytecode = True


def load(name, path):
    spec = importlib.util.spec_from_loader(name, importlib.machinery.SourceFileLoader(name, path))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


pack = load("pi_pack", os.path.join(PI, "pack.py")); files = load("pi_files", os.path.join(SBIN, "unbrick-pi-files"))
def read(*p):
    with open(os.path.join(*p), encoding="utf-8") as f: return f.read()
def write(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f: f.write(data)
def quiet(fn, *a):
    out = io.StringIO()
    with contextlib.redirect_stdout(out): rc = fn(*a)
    return rc, out.getvalue()


class Tmp(unittest.TestCase):
    def setUp(self): self.t = tempfile.mkdtemp(prefix="unbrick-pi-test-"); self.addCleanup(shutil.rmtree, self.t, True)
    def card(self):
        """A folder with every file config.txt names, as the build makes it."""
        d = os.path.join(self.t, "card")
        for n in ("config.txt", "cmdline.txt"): write(os.path.join(d, "config.txt" if n == "config.txt" else "unbrick/live-pi/cmdline.txt"), read(PI, n).encode())
        for rel, _ in pack.needed(d):
            if not os.path.exists(os.path.join(d, rel)): write(os.path.join(d, rel))
        return d


class Card(Tmp):
    def test_every_file_config_names_is_asked_for(self):
        d = self.card(); self.assertEqual(pack.problems(d), [])
        need = [r for r, _ in pack.needed(d)]
        for f in ("unbrick/live-pi/kernel8.img", "unbrick/live-pi/initramfs8", "unbrick/live-pi/cmdline.txt", "unbrick/live-pi/bcm2712-rpi-500.dtb", "unbrick/live-pi/bcm2711-rpi-400.dtb",
                  "unbrick/live-pi/overlays/README", "unbrick/live-pi/overlays/bcm2712d0.dtbo", "unbrick/live-pi/overlays/vc4-kms-v3d-pi5.dtbo", "unbrick/live-pi/filesystem.squashfs", "start4.elf"): self.assertIn(f, need)
        for rel in need:
            p = os.path.join(d, rel); os.rename(p, p + "~")
            try: self.assertTrue(pack.problems(d), rel)
            finally: os.rename(p + "~", p)

    def test_config_switches_on_what_a_500_plus_needs(self):
        v5 = pack.settings(read(PI, "config.txt"), "pi5")[0]; v4 = pack.settings(read(PI, "config.txt"), "pi4")[0]
        self.assertEqual(v5["dtparam"], ["pciex1"])                # its SSD is off without this when the Pi starts from a card or stick
        self.assertNotIn("dtparam", v4); self.assertEqual(v5["usb_max_current_enable"], "1")
        self.assertTrue(v5["os_prefix"].endswith("/")); self.assertEqual(len(read(PI, "cmdline.txt").strip().splitlines()), 1)

    def test_no_name_is_shared_with_the_pc_stick(self):
        pc = {"efi", "unbrick/live", "unbrick/live-arm64", "scanandfix", "tools", "guide", "brand", "version", "manifest.sha256"}
        for rel, _ in pack.needed(self.card()):
            parts = rel.lower().split("/"); self.assertFalse({"/".join(parts[:i + 1]) for i in range(len(parts))} & pc, rel)

    def test_zip_has_one_folder_and_config_comes_last(self):
        out = os.path.join(self.t, "Unbrick-Pi.zip"); rc, said = quiet(pack.cmd_zip, REPO, self.card(), out); self.assertEqual(rc, 0, said)
        names = zipfile.ZipFile(out).namelist()
        self.assertEqual({n.split("/")[0] for n in names}, {"Unbrick-Pi"}); self.assertEqual(names[-1], "Unbrick-Pi/config.txt")
        for n in ("ScanAndFix/offline-repair.sh", "ScanAndFix/bootdoctor.py", "UNBRICK-USB.txt", "unbrick/unbrick-stick.txt"): self.assertIn("Unbrick-Pi/" + n, names)
        self.assertFalse([n for n in names if "/EFI/" in n or "__pycache__" in n])

    def test_a_card_with_files_missing_is_not_packed(self):
        d = self.card(); os.remove(os.path.join(d, "unbrick/live-pi/bcm2712-rpi-500.dtb"))
        rc, said = quiet(pack.cmd_zip, REPO, d, os.path.join(self.t, "x.zip")); self.assertEqual(rc, 1); self.assertIn("500 and 500+", said); self.assertFalse(os.path.exists(os.path.join(self.t, "x.zip")))


class Build(unittest.TestCase):
    def test_skipped_packages_are_real(self):
        have = {l.split("#")[0].split()[0] for l in read(RESCUE, "packages.txt").splitlines() if l.split("#")[0].strip()}
        for l in read(PI, "packages-skip.txt").splitlines():
            if l.split("#")[0].strip(): self.assertIn(l.split("#")[0].strip(), have)

    def test_the_pi_menu_only_uses_functions_unbrick_start_has(self):
        lib = read(RESCUE, "rootfs", "usr", "local", "sbin", "unbrick-start").split("\n# ---------- start ----------\n"); self.assertEqual(len(lib), 2)
        asked = re.search(r"for f in (.+); do\n  grep -q \"\^\$f", read(RESCUE, "build-rescue-pi.sh")).group(1).split(); pi = read(SBIN, "unbrick-pi")
        for f in asked: self.assertRegex(lib[0], rf"(?m)^{f}\(\) *{{"); self.assertRegex(pi, rf"\b{f}\b")

    def test_only_the_kernel_and_its_files_come_from_raspberry_pi(self):
        s = read(PI, "apt-preferences"); self.assertRegex(s, r"Package: \*\nPin: origin archive\.raspberrypi\.com\nPin-Priority: -1")

    def test_shell_and_words(self):
        for p in (os.path.join(RESCUE, "build-rescue-pi.sh"), os.path.join(RESCUE, "test-boot-pi.sh"), os.path.join(SBIN, "unbrick-pi")): self.assertEqual(subprocess.run(["bash", "-n", p]).returncode, 0, p)
        for d, _, fs in os.walk(PI):
            for f in fs:
                if not f.endswith(".asc"): self.assertNotRegex(read(d, f), "[\u2013\u2014]", f)


STUB = r'''
export LC_ALL=C.UTF-8 TERM=linux; RUN=$T/run; mkdir -p "$RUN"; exec 2>>"$RUN/log"; WRITABLE=yes; IN_MEMORY=no
clear() { :; }; screen_setup() { :; }; find_stick() { STICK=$T/stick; }; make_writable() { :; }; net_status() { echo "not connected"; }; reports_where() { echo here; }
ask() { printf '%s' "$1"; read -r -n 1 KEY || { echo; echo NOKEY; exit 0; }; echo; }; pause() { :; }; show_report() { :; }; wifi() { :; }; recover_files() { :; }; command_line() { :; }; can_undo() { return 1; }; undo_repair() { :; }
'''


class Screen(Tmp):
    """The first screen, with stand-ins for the disks and the repair programs."""
    def run_pi(self, keys, model=b"Raspberry Pi 500 Rev 1.0\0", ext=b"\x20\0\0\0", disks="/dev/mmcblk0 32000000000 disk\n/dev/nvme0n1 256060514304 disk nvme\n", boot_rc=0, report="ok"):
        t = self.t; write(t + "/lib.sh", STUB.encode()); write(t + "/dt/model", model); write(t + "/disks", disks.encode())
        if ext is not None: write(t + "/dt/chosen/rpi-boardrev-ext", ext)
        b = t + "/bin"
        for name, body in {"lsblk": 'case "$*" in *-dnbrpo*) cat "$T/disks";; *) echo "/dev/mmcblk0p1 part"; echo "/dev/mmcblk0 disk";; esac', "findmnt": "echo /dev/mmcblk0p1", "systemctl": 'echo "SYSTEMCTL $*" >> "$T/calls"', "sync": ":", "sleep": ":", "date": 'case "$1" in -s) echo "CLOCK $2" >> "$T/calls";; *) /bin/date "$@";; esac',
                           "unbrick-pi-files": f'echo "FILES $1" >> "$T/calls"; case $1 in can-undo|is-pi-disk) exit 1;; esac; exit {boot_rc}'}.items():
            write(f"{b}/{name}", f"#!/bin/bash\n{body}\n".encode()); os.chmod(f"{b}/{name}", 0o755)
        write(t + "/stick/ScanAndFix/offline-repair.sh", b'echo "REPAIR $MODE usb=$ALLOW_USB noreboot=$NOREBOOT" >> "$T/calls"; mkdir -p "$STICK/Reports"; n=$(ls "$STICK/Reports" | wc -l); cat "$T/report" | tee "$STICK/Reports/offline-repair-2020-$n.txt"\n'); write(t + "/report", report.encode())
        write(t + "/calls", b"")
        r = subprocess.run(["bash", os.path.join(SBIN, "unbrick-pi")], input=keys, capture_output=True, text=True, timeout=20, env={"T": t, "PATH": b + ":/usr/bin:/bin", "UNBRICK_LIB": t + "/lib.sh", "UNBRICK_DT": t + "/dt"})
        return r.stdout, [c for c in read(t, "calls").splitlines() if not re.search("can-undo|is-pi-disk", c)]

    def test_the_first_screen_waits_and_runs_nothing(self):
        out, calls = self.run_pi("")
        self.assertIn("This Raspberry Pi 500+ has started from the Unbrick memory card.", out); self.assertIn("Nothing on it has been changed.", out)
        self.assertIn("Its own disk: 256 GB built-in SSD", out); self.assertEqual(calls, [])

    def test_names(self):
        for model, ext, name in ((b"Raspberry Pi 500 Rev 1.0\0", b"\0\0\0\0", "Raspberry Pi 500 "), (b"Raspberry Pi 500 Rev 1.0\0", None, "Raspberry Pi 500 "), (b"Raspberry Pi 5 Model B Rev 1.1\0", None, "Raspberry Pi 5 Model B "), (b"Raspberry Pi 400 Rev 1.0\0", None, "Raspberry Pi 400 ")):
            shutil.rmtree(self.t + "/dt", True); self.assertIn(f"This {name}has started", self.run_pi("", model, ext)[0])

    def test_missing_ssd_is_said(self):
        out, _ = self.run_pi("", disks="/dev/mmcblk0 32000000000 disk\n"); self.assertIn("No disk of its own was found.", out); self.assertIn("A Pi 500+ has an SSD inside", out)

    def test_check_changes_nothing_and_repair_only_when_asked(self):
        out, calls = self.run_pi("1"); self.assertEqual(calls, ["REPAIR scan usb=0 noreboot=1", "FILES scan"]); self.assertEqual(out.count("Nothing on it has been changed."), 2)
        out, calls = self.run_pi("2"); self.assertEqual(calls, ["REPAIR auto usb=0 noreboot=1", "FILES auto"]); self.assertEqual(out.count("Nothing on it has been changed."), 1)

    def test_check_that_finds_something_says_so(self):
        out, _ = self.run_pi("1", boot_rc=1); self.assertIn("Something above can stop this Pi starting. Nothing was changed.", out)

    def test_the_last_lines_name_the_one_best_step(self):
        gone = "/dev/mmcblk0 32000000000 disk\n"
        for kw, found, step in ((dict(boot_rc=0), "start-up files are in order", "press 9 to switch off"), (dict(boot_rc=1), "Something above can stop", "press 2, Repair"), (dict(boot_rc=3), "No Raspberry Pi system was found", "It erases the disk."),
                                (dict(boot_rc=3, disks=gone), "own disk can't be found", "switch off and check"), (dict(report="  WARNING: the disk holding /dev/nvme0n1p2 reports it is failing. Nothing is written to it.\n"), "says it is failing", "press 5 and copy the whole disk"),
                                (dict(report="  - /dev/nvme0n1p2 has file system errors\n"), "but something above needs repair", "press 2, Repair")):
            end = self.run_pi("1", **kw)[0].split("-----\n")[-1].split("UNBRICK")[0]; self.assertIn(found, end); self.assertIn(step, end); self.assertEqual(end.count("What to do now"), 1)

    def test_damaged_files_left_over_are_not_called_in_order(self):
        out, _ = self.run_pi("2", report='  - Linux "pi": 3 package(s) still damaged (needs internet)\n'); self.assertIn("some other files are still damaged", out); self.assertNotIn("press 9 to switch off", out)

    def test_a_failing_disk_is_not_written_to_by_the_later_steps(self):
        for line in ("reports it is failing", "so nothing more is changed on this disk now"): self.assertEqual(self.run_pi("2", report=line + "\n")[1], ["REPAIR auto usb=0 noreboot=1", "FILES scan"])

    def test_the_report_of_this_run_is_used_even_when_the_clock_is_behind(self):
        old = self.t + "/stick/Reports/offline-repair-2099-9.txt"; write(old, b"reports it is failing\n"); future = 2000000000; os.utime(old, (future, future))
        out, calls = self.run_pi("2"); self.assertEqual([c for c in calls if "CLOCK" not in c], ["REPAIR auto usb=0 noreboot=1", "FILES auto"]); self.assertIn("CLOCK @2000000060", calls); self.assertIn("Report: Reports/offline-repair-2020-1.txt", out)

    def test_long_lines_wrap_between_words_and_the_pc_verdict_is_left_out(self):
        out, _ = self.run_pi("1", report="  Start-up files look fine.\n  What to do now: something else.\n    " + "word " * 40 + "\n    Result: 2 things to look at. Next: choice 1 in the menu.\n")
        self.assertNotIn("look fine", out); self.assertNotIn("something else", out); self.assertNotIn("choice 1", out); self.assertIn("Result: 2 things to look at.", out)
        self.assertTrue(all(len(l) < 80 for l in out.splitlines() if "word" in l)); self.assertEqual(out.count("word"), 40)


KERNEL, BUNDLE = b"\x1f\x8b" + os.urandom(1 << 21), b"070701" + os.urandom(1 << 20)
class StartUpFiles(Tmp):
    """unbrick-pi-files on folders standing in for the Pi's two partitions."""
    def setUp(self):
        super().setUp(); self.root, self.boot, self.stick = (os.path.join(self.t, d) for d in ("root", "boot", "stick")); os.makedirs(self.stick); r, b = self.root, self.boot; v = "6.18.65+rpt-rpi-2712"
        for v in ("6.18.65+rpt-rpi-2712", "6.18.65+rpt-rpi-v8"):
            write(f"{r}/boot/vmlinuz-{v}", KERNEL); write(f"{r}/boot/initrd.img-{v}", BUNDLE); write(f"{r}/usr/lib/linux-image-{v}/broadcom/bcm2712-rpi-500.dtb", b"D" * 100); write(f"{r}/usr/lib/linux-image-{v}/overlays/README", b"R")
        write(f"{r}/boot/vmlinuz-6.12.9+rpt-rpi-2712", b"\x1f\x8bold" * 400000)       # an older kernel that is still installed
        write(f"{r}/etc/kernel/postinst.d/z50-raspi-firmware"); write(f"{r}/etc/fstab", b"PARTUUID=aa-01 /boot/firmware vfat defaults 0 2\n")
        for n, d in (("kernel_2712.img", KERNEL), ("kernel8.img", KERNEL), ("initramfs_2712", BUNDLE), ("initramfs8", BUNDLE), ("bcm2712-rpi-500.dtb", b"D" * 100), ("overlays/README", b"R"), ("config.txt", b"[all]\n"), ("cmdline.txt", b"x")): write(f"{b}/{n}", d)
        self.parts = [dict(name="/dev/p1", fstype="vfat", uuid="U1", partuuid="AA-01", disk="/dev/p"), dict(name="/dev/p2", fstype="ext4", uuid="U2", partuuid="aa-02", disk="/dev/p")]
        test = self; self.rw = []
        class M:
            def open(self, p, rw=False): rw and test.rw.append(p["name"]); return {"/dev/p1": test.boot, "/dev/p2": test.root}[p["name"]]
            def close(self, mp): pass
            def done(self): pass
        old = files.disks, files.Mounts; files.disks, files.Mounts = (lambda stick: self.parts), M; self.addCleanup(lambda: (setattr(files, "disks", old[0]), setattr(files, "Mounts", old[1])))
    def go(self, what): return quiet(files.check, self.stick, what == "auto")

    def test_a_healthy_pi_is_left_alone(self):
        rc, out = self.go("auto"); self.assertEqual(rc, 0, out); self.assertIn("are whole", out); self.assertEqual(self.rw, [])

    def test_cut_short_kernel_is_found_put_back_and_undone(self):
        write(self.boot + "/kernel_2712.img", KERNEL[:500000]); os.remove(self.boot + "/bcm2712-rpi-500.dtb")
        rc, out = self.go("scan"); self.assertEqual(rc, 1); self.assertIn("missing or damaged: kernel_2712.img, bcm2712-rpi-500.dtb.", out); self.assertEqual(self.rw, [])
        rc, out = self.go("auto"); self.assertEqual(rc, 0, out); self.assertRegex(out, r"\d\d:\d\d:\d\d FIXED put back 2 start-up files")
        with open(self.boot + "/kernel_2712.img", "rb") as f: self.assertEqual(f.read(), KERNEL)
        self.assertEqual(self.go("scan")[0], 0); self.assertFalse([n for n in os.listdir(self.boot) if n.endswith(".unbrick")])
        self.assertTrue(files.mine(self.stick)); self.assertEqual(quiet(files.undo, self.stick)[0], 0)
        self.assertEqual(os.path.getsize(self.boot + "/kernel_2712.img"), 500000); self.assertFalse(os.path.exists(self.boot + "/bcm2712-rpi-500.dtb")); self.assertFalse(files.mine(self.stick))

    def test_missing_or_blank_config_gets_the_normal_settings(self):
        for how in ("gone", "zeros"):
            os.remove(self.boot + "/config.txt") if how == "gone" else write(self.boot + "/config.txt", b"\0" * 900)
            self.assertEqual(self.go("auto")[0], 0); self.assertIn("auto_initramfs=1", read(self.boot, "config.txt"))

    def test_a_damaged_original_is_never_copied(self):
        v = "6.18.65+rpt-rpi-2712"; write(f"{self.root}/var/lib/dpkg/info/linux-image-{v}.md5sums", b"0" * 32 + f"  boot/vmlinuz-{v}\n".encode()); write(self.boot + "/kernel_2712.img", b"short")
        rc, out = self.go("auto"); self.assertEqual(rc, 1); self.assertIn("damaged on the main partition too", out)
        with open(self.boot + "/kernel_2712.img", "rb") as f: self.assertEqual(f.read(), b"short")

    def test_a_system_with_its_own_way_is_not_judged(self):
        write(self.boot + "/.firmware_revision"); write(self.boot + "/kernel_2712.img", b"someone's own kernel"); rc, out = self.go("auto"); self.assertEqual(rc, 0, out); self.assertEqual(self.rw, [])

    def test_undo_is_only_for_the_disk_it_was_made_on(self):
        write(self.boot + "/kernel_2712.img", b"short"); self.go("auto"); self.parts[0]["uuid"] = "ANOTHER"; self.assertIsNone(files.mine(self.stick))

    def test_a_full_start_up_partition_keeps_the_old_file(self):
        write(self.boot + "/kernel_2712.img", b"short"); real = files.shutil.copyfileobj
        def full(*a, **k): raise OSError(28, "No space left on device")
        files.shutil.copyfileobj = full; self.addCleanup(setattr, files.shutil, "copyfileobj", real)
        copy = files.shutil.copyfile; files.shutil.copyfile = lambda a, b: write(b, files.slurp(a)); self.addCleanup(setattr, files.shutil, "copyfile", copy)
        rc, out = self.go("auto"); self.assertEqual(rc, 1); self.assertIn("No space left", out); self.assertEqual(sorted(os.listdir(self.boot))[-2:], ["kernel_2712.img", "overlays"])


if __name__ == "__main__": unittest.main()
