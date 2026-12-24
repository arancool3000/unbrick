"""Round two: starting computers (boot doctor, the rescue system, reinstalling, Secure Boot). Temp folders and stand-ins only.
   python3 -m unittest tests/test_round2_boot.py      (PWSH=/path/to/pwsh also runs the Windows parts, with every tool faked)"""
import gzip, os, re, shutil, subprocess, sys, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__)); sys.dont_write_bytecode = True
sys.path.insert(0, HERE); import test_audit_stick as base; sys.path.remove(HERE)
REPO, SRC, load, out_of, write, read, dev = base.REPO, base.SRC, base.load, base.out_of, base.write, base.read, base.dev
RESCUE = os.path.join(REPO, "rescue"); SBIN = os.path.join(RESCUE, "rootfs/usr/local/sbin")
U1, U2 = base.U1, base.U2
PWSH = os.environ.get("PWSH") or shutil.which("pwsh")


def cpio(names):
    out = b""
    for n in names + ["TRAILER!!!"]:
        size = 200000 if n == "big" else 0
        h = b"070701" + b"".join(b"%08X" % x for x in (0, 0o100644, 0, 0, 1, 0, size, 0, 0, 0, 0, len(n) + 1, 0)) + n.encode() + b"\0"
        out += h + b"\0" * (-len(h) % 4) + b"\0" * size
    return out


class Doctor(base.Boot):
    for _n in [n for n in dir(base.Boot) if n.startswith("test_")]: locals()[_n] = None   # only the set-up is shared
    del _n
    OK = {"order": ["0001"], "entries": [{"num": "0001", "active": True, "label": "x", "partuuid": "p1", "file": "\\EFI\\debian\\shimx64.efi"}]}

    def system_on_disk(self, ver="6.1.0-13-amd64", modules=None, initrd="initrd.img-{}", ident="debian", fstab=None, cfg=None):
        self.devs = [dev("/dev/sda"), dev("/dev/sda1", "/dev/sda", fstype="vfat", uuid="aaaa-bbbb", parttype="ef", partuuid="p1"), dev("/dev/sda2", "/dev/sda", fstype="ext4", uuid=U1)]
        self.linux("/dev/sda2", fstab or f"UUID={U1} / ext4 defaults 0 1\n", ident); m, e = self.mp("/dev/sda2"), self.mp("/dev/sda1")
        write(f"{m}/boot/vmlinuz-{ver}", b"MZ" + bytes(1 << 20)); write(f"{m}/boot/" + initrd.format(ver), gzip.compress(cpio(["init", "big"]), 0))
        os.makedirs(f"{m}/lib/modules/{modules or ver}"); os.makedirs(m + "/var/log/journal/x")
        write(m + "/boot/grub/grub.cfg", cfg or f"menuentry 'D' {{\n search --fs-uuid --set=root {U1}\n linux /boot/vmlinuz-{ver} root=UUID={U1} ro\n initrd /boot/{initrd.format(ver)}\n}}\n")
        write(e + f"/EFI/{ident}/shimx64.efi", "MZ"); write(e + "/EFI/BOOT/BOOTX64.EFI", "MZ"); return m

    def run_doctor(self, mode="scan", efi=OK):
        b = self.b; b.MODE = mode; real = os.path.isdir
        with mock.patch.object(b.os.path, "isdir", lambda p: efi is not None if str(p).startswith("/sys/firmware/efi") else real(p)), mock.patch.object(b, "efi_entries", lambda: efi), \
             mock.patch.object(b.os, "geteuid", lambda: 0), mock.patch.object(b, "have", lambda t: t == "findmnt"), mock.patch.object(b, "boot_gate", lambda d: True):
            return out_of(b.doctor, None)

    def last(self, o): return o.strip().splitlines()[-1]

    def test_healthy_ends_with_one_answer(self):
        self.system_on_disk(); rc, o = self.run_doctor(); self.assertEqual(rc, 0, o); self.assertIn("RESULT: every start-up stage", o); self.assertTrue(self.last(o).startswith("Next step:"), o)

    def test_broken_then_fixed(self):
        m = self.system_on_disk(fstab=f"UUID={U1} / ext4 defaults 0 1\nUUID={U2} /data ext4 defaults 0 2\n")
        rc, o = self.run_doctor(); self.assertEqual(rc, 1); self.assertIn("can't start yet", o); self.assertIn("press Fix", self.last(o)); self.assertNotIn(b"nofail", read(m + "/etc/fstab"))
        rc, o = self.run_doctor("auto"); self.assertEqual(rc, 0, o); self.assertIn("FIXED", o); self.assertIn("should start now", o)
        self.assertEqual(o.count("[1/6]"), 1, "the second look must not print every step again")

    def test_fedora_entries_are_not_a_fault(self):
        """Fedora's grub.cfg has no menuentry at all: every healthy Fedora was called broken."""
        m = self.system_on_disk("6.11.4-301.fc41.x86_64", initrd="initramfs-{}.img", ident="fedora", cfg="insmod blscfg\nblscfg\n"); v = "6.11.4-301.fc41.x86_64"
        write(m + "/boot/vmlinuz-0-rescue-abc", b"MZ" + bytes(1 << 20)); write(m + "/boot/loader/entries/a-0-rescue.conf", "linux /boot/none\n")
        ent = m + f"/boot/loader/entries/a-{v}.conf"; write(ent, f"title F\nlinux /boot/vmlinuz-{v}\ninitrd /boot/initramfs-{v}.img\noptions root=UUID={U1} ro\n")
        fw = {"order": ["0001"], "entries": [dict(self.OK["entries"][0], file="\\EFI\\fedora\\shimx64.efi")]}
        rc, o = self.run_doctor(efi=fw); self.assertEqual(rc, 0, o); self.assertNotIn("BROKEN", o)
        write(ent, f"linux /boot/vmlinuz-{v}\ninitrd /boot/initramfs-{v}.img\noptions root=UUID={U2} ro\n")                       # a cloned disk: the right file is corrected
        rc, o = self.run_doctor("auto", fw); self.assertEqual(rc, 0, o); self.assertIn(U1.encode(), read(ent))
        os.remove(ent); rc, o = self.run_doctor(efi=fw); self.assertEqual(rc, 1); self.assertIn("no start-up entries", o)

    def test_arch_kernel_names(self):
        m = self.system_on_disk("linux", "6.12.1-arch1-1", "initramfs-{}.img", "arch"); write(m + "/lib/modules/6.12.1-arch1-1/pkgbase", "linux\n")
        rc, o = self.run_doctor(efi={"order": ["0001"], "entries": [dict(self.OK["entries"][0], file="\\EFI\\arch\\shimx64.efi")]}); self.assertEqual(rc, 0, o); self.assertNotIn("no matching drivers", o)
        os.rename(m + "/lib/modules/6.12.1-arch1-1", m + "/lib/modules/other"); os.remove(m + "/lib/modules/other/pkgbase"); self.assertIn("no matching drivers", self.run_doctor()[1])

    def test_kernels_on_the_efi_partition(self):
        m = self.system_on_disk(fstab=f"UUID={U1} / ext4 defaults 0 1\nUUID=AAAA-BBBB /boot vfat defaults 0 2\n", ident="arch"); e = self.mp("/dev/sda1")
        for f in os.listdir(m + "/boot"): shutil.move(m + "/boot/" + f, e)
        fw = {"order": ["0001"], "entries": [dict(self.OK["entries"][0], file="\\EFI\\arch\\shimx64.efi")]}
        write(e + "/grub/grub.cfg", read(e + "/grub/grub.cfg").replace(b"/boot/", b"/").replace(U1.encode(), b"AAAA-BBBB", 1)); rc, o = self.run_doctor(efi=fw); self.assertEqual(rc, 0, o); self.assertNotIn("no Linux kernel", o)

    def test_a_step_that_broke_is_not_all_clear(self):
        self.system_on_disk()
        with mock.patch.object(self.b, "STAGES_LINUX", self.b.STAGES_LINUX[:-1] + [("x", lambda *a: 1 / 0)]): rc, o = self.run_doctor()
        self.assertIn("1 step couldn't be checked", o); self.assertNotIn("checks out", o)

    def test_older_way_of_starting(self):
        """Linux and Windows set up the BIOS way have no EFI partition, and need none."""
        self.system_on_disk(); self.devs = [d for d in self.devs if d["name"] != "/dev/sda1"]; real = self.b.readf
        with mock.patch.object(self.b, "readf", lambda p, n=None: b"\xeb\x63 GRUB \0Geom" if p == "/dev/sda" else real(p, n)): rc, o = self.run_doctor()
        self.assertEqual(rc, 0, o)
        self.devs = [dev("/dev/sdb"), dev("/dev/sdb1", "/dev/sdb", fstype="ntfs"), dev("/dev/sdb2", "/dev/sdb", fstype="ntfs")]; os.makedirs(self.mp("/dev/sdb2") + "/Windows/System32/config")
        write(self.mp("/dev/sdb1") + "/bootmgr", "x"); write(self.mp("/dev/sdb1") + "/Boot/BCD", b"regf"); rc, o = self.run_doctor(efi=None); self.assertEqual(rc, 0, o)
        write(self.mp("/dev/sdb1") + "/Boot/BCD", b"\0\0\0\0"); rc, o = self.run_doctor(efi=None); self.assertEqual(rc, 1); self.assertIn("installation stick", self.last(o))

    def test_firmware_entry_on_an_old_style_disk(self):
        o = "BootOrder: 0001\nBoot0001* debian\tHD(2,MBR,0x6f20736b,0x800,0x100000)/File(\\EFI\\debian\\shimx64.efi)\n"
        with mock.patch.object(self.b, "run", lambda *a, **k: (0, o)), mock.patch.object(self.b, "have", lambda t: True), mock.patch.object(self.b.os.path, "isdir", lambda p: True):
            self.assertEqual(self.b.efi_entries()["entries"][0]["partuuid"], "6f20736b-02")

    def test_nothing_to_repair_says_what_is_there(self):
        for devs, want in (([dev("/dev/sda"), dev("/dev/sda2", "/dev/sda", fstype="apfs")], "Command-R"), ([dev("/dev/sda"), dev("/dev/sda3", "/dev/sda", fstype="crypto_LUKS")], "gate /dev/sda3 read"),
                           ([dev("/dev/sda")], "Disk surgeon"), ([], "reseat")):
            self.devs = devs; rc, o = self.run_doctor(); self.assertEqual(rc, 1); self.assertIn(want, self.last(o)); self.assertEqual("may have failed" in o, not devs, o)


class Tools(base.Temp):
    def test_tiny_system_not_on_the_stick(self):
        """The ordinary download has no tiny system: "copy all the files again" sent people round in circles."""
        ty = load("tinyos", UNBRICK_STICK=self.t, MODE="scan"); import types
        for res, code, want in (({"ready": True, "reasons": []}, 0, "Nothing to do"), ({"ready": False, "reasons": ["the stick is exFAT"], "files_in": ""}, 1, "FAT32 stick"),
                                ({"ready": False, "fixable": True, "files_in": "Unbrick-USB", "reasons": ["x"]}, 1, "open the Unbrick-USB folder")):
            fake = types.SimpleNamespace(check=lambda s, r=res: r)
            with mock.patch.dict(sys.modules, stickcheck=fake), mock.patch.object(sys, "argv", ["tinyos.py"]): rc, o = out_of(ty.main)
            self.assertEqual(rc, code, o); self.assertIn(want, o); self.assertIn("isn't part of the ordinary download", o)

    def test_phone_steps_are_short_and_end_with_one(self):
        bl = load("bootloop")
        with mock.patch.object(bl.pr, "ADB", "adb"), mock.patch.object(bl.pr, "find_phones", lambda: []), mock.patch.object(bl.pr, "usb_ids", lambda: []): _, o = out_of(bl.doctor)
        self.assertLess(len(o.splitlines()), 50); self.assertTrue(o.strip().splitlines()[-1].startswith("Next step: do step 1")); self.assertIn("hold Volume Up + Volume Down and plug in", o)
        _, o = out_of(bl.steps, ["samsung"], {"mode": "device"}); self.assertIn("press Back up first", o)

    def test_reinstall_finds_the_persons_downloads(self):
        write(self.t + "/me/Downloads/Win11_25H2.iso", "x"); r = load("reinstall", UNBRICK_HOME=self.t + "/me", UNBRICK_STICK=self.t + "/stick", MODE="scan"); calls = []
        with mock.patch.object(r, "OS", "Windows"), mock.patch.object(r, "ps", lambda s, t=0: calls.append(s) or "K=AAAAA-BBBBB\r\nE=Windows 11 Pro\r\nV=25H2"): rc, o = out_of(r.main, ["repair"])
        self.assertEqual((rc, len(calls)), (0, 1)); self.assertIn("Win11_25H2.iso", o); self.assertIn("press Fix", o.strip().splitlines()[-1])
        self.assertIn(b"AAAAA-BBBBB", read(self.t + "/stick/Prepared/" + os.uname().nodename + "/windows-key.txt"))

    def test_mac_installer_of_the_right_version(self):
        import plistlib; r = load("reinstall"); vol = self.t + "/USB"; os.makedirs(vol); apps = []
        for n, v in (("Mojave", "10.14.6"), ("Catalina", "10.15.7")): a = f"{self.t}/Install macOS {n}.app"; write(a + "/Contents/Info.plist", plistlib.dumps({"DTPlatformVersion": v[:5]})); apps.append(a)
        class V(str):
            def startswith(self, *a): return a[0] == "/Volumes/" or str.startswith(self, *a)
        with mock.patch.object(r.glob, "glob", lambda p: apps): _, o = out_of(r.mac_stick, "10.14.6", V(vol))
        self.assertIn("Mojave", o); self.assertNotIn("Catalina", o)

    def test_downloads_are_the_persons_own(self):
        """Under Linux's admin prompt "~" is root's home, so a file in the person's Downloads was never found."""
        me = self.t + "/me"; write(me + "/Downloads/E7C91AMS.1D0", "x"); write(self.t + "/root/Downloads/E7C91AMS.9Z9", "x")
        with mock.patch.dict(os.environ, UNBRICK_HOME=me, HOME=self.t + "/root"):
            rk = load("rescuekit"); self.assertEqual(rk.find_download(r"\.\w{3}$"), me + "/Downloads/E7C91AMS.1D0"); out = rk.default_out("bios", "x"); self.assertTrue(out.startswith(me + "/Downloads/"))
            os.makedirs(out + "/a"); own = []
            with mock.patch.object(rk.os, "geteuid", lambda: 0), mock.patch.object(rk.os, "lchown", lambda p, u, g: own.append((p, u))): rk.give_back(out); rk.give_back("/usr")   # only inside their home
        self.assertEqual({p for p, _ in own}, {os.path.realpath(out), os.path.realpath(out) + "/a"}); self.assertEqual({u for _, u in own}, {os.stat(me).st_uid})
        with mock.patch.dict(os.environ, HOME=self.t + "/root"):
            os.environ.pop("UNBRICK_HOME", None); os.environ.pop("SUDO_USER", None); self.assertEqual(rk.downloads_dirs(), [self.t + "/root/Downloads"])

    def test_big_stick_on_windows(self):
        """Windows refuses FAT32 over 32 GB, and said so only after the stick had been erased."""
        rk = load("rescuekit"); ran = []
        def run(c, t=0): ran.append(c[-1]); return 0, self.t + "\n"
        with mock.patch.object(rk, "OS", "Windows"), mock.patch.object(rk, "run", run):
            for size, part in ((64 << 30, "-Size 32000MB"), (16 << 30, "-UseMaximumSize")):
                d = {"name": "KEY", "size": size, "whole": "3", "mount": self.t}; _, o = out_of(rk.format_drive, d, "vfat", rk.drive_tag(d)); self.assertIn(part, ran[-1])
        self.assertIn("RAW", ran[-1])

    def test_too_big_is_noticed_before_erasing(self):
        rk = load("rescuekit"); write(self.t + "/out/f", bytes(3 << 20)); done = []
        with mock.patch.object(rk, "pick_drive", lambda m: {"name": "K", "size": 2 << 20, "fs": "exfat", "whole": "x", "mount": m}), mock.patch.object(rk, "format_drive", lambda *a: done.append(a)):
            with self.assertRaises(rk.Stop): rk.copy_to_drive(self.t + "/out", self.t, ("vfat",), "vfat", "K 2 MB")
        self.assertEqual(done, [])


class TwoRestarts(base.Temp):
    """Microsoft's certificate update needs two restarts; the encryption check pauses BitLocker for only one."""
    def go(self, notes=("BitLocker paused for one restart so ...",), paused="paused", left="0", started="started"):
        sb = load("secureboot2026", MODE="auto"); sys.path.insert(0, SRC); self.addCleanup(sys.path.remove, SRC); import encryption; sent = []
        g = encryption.Gate(encryption.PROCEED, "", "C:", "bitlocker", notes=list(notes))
        def ps(x):
            sent.append(x)
            return ("True" if "Confirm-" in x else started if "AvailableUpdates" in x else paused if "DisableKeyProtectors" in x else left if "GetSuspendCount" in x else "Microsoft Corporation UEFI CA 2011")
        with mock.patch.object(sb, "ps", ps), mock.patch.object(sb, "OS", "Windows"), mock.patch.object(encryption, "encryption_gate", lambda *a, **k: g): rc, o = out_of(sb.windows)
        return rc, o, sent, any("AvailableUpdates" in x for x in sent)

    def test_paused_for_both(self):
        rc, o, sent, started = self.go(); self.assertEqual(rc, 0, o); self.assertTrue(started); self.assertIn("next 2 restarts", o); self.assertNotIn("one restart", o)
        order = [i for i, x in enumerate(sent) if "DisableKeyProtectors" in x or "AvailableUpdates" in x]; self.assertIn("DisableKeyProtectors", sent[order[0]]); self.assertIn("[uint32]2", sent[order[0]])
        rc, o, _, started = self.go(paused="no"); self.assertEqual(rc, 1); self.assertFalse(started)
        rc, _, sent, _ = self.go(started=""); self.assertEqual(rc, 1); self.assertIn("-protectors -enable C:", sent[-1])       # nothing will change: not left paused

    def test_a_pause_the_person_made_is_left_alone(self):
        note = ("BitLocker protection is already paused on this PC.",)
        _, _, sent, started = self.go(note); self.assertTrue(started); self.assertFalse([x for x in sent if "KeyProtectors" in x])
        rc, o, _, started = self.go(note, left="1"); self.assertEqual(rc, 1); self.assertFalse(started); self.assertIn("restart once", o)

    @unittest.skipUnless(PWSH, "PowerShell isn't here")
    def test_the_real_command(self):
        sb = load("secureboot2026"); got = []
        with mock.patch.object(sb, "ps", lambda x: got.append(x) or ""): sb.pause_bitlocker("C:\\"); self.assertFalse(sb.pause_bitlocker("'; evil")); self.assertEqual(len(got), 1)
        for reads, want in (("2", "paused"), ("1", "no")):
            f = self.t + "/p.ps1"; write(f, """$global:log=@(); function Get-CimInstance { param($Namespace,$ClassName,$Filter) $global:log+=$Filter; 'vol' }
              function Invoke-CimMethod { param($InputObject,$MethodName,$Arguments) $global:log+="$MethodName $($Arguments.DisableCount)"; [pscustomobject]@{ReturnValue=0; SuspendCount=""" + reads + """} }
              function manage-bde { $global:log+="$args" }
              """ + got[0] + "\n'LOG ' + ($global:log -join '|')")
            o = subprocess.run([PWSH, "-NoProfile", "-File", f], capture_output=True, text=True, timeout=60, env=dict(os.environ, DOTNET_SYSTEM_GLOBALIZATION_INVARIANT="1")).stdout.split("\n")
            self.assertEqual(o[0], want, o); self.assertIn("DriveLetter='C:'", o[1]); self.assertLess(o[1].index("EnableKeyProtectors"), o[1].index("DisableKeyProtectors 2")); self.assertEqual("-protectors -enable C:" in o[1], want == "no", o)


def functions(path, *names):
    """Shell functions cut out of a script, to run on their own."""
    s = read(path).decode(); return "\n".join(re.search(rf"^{n}\(\) \{{.*?^\}}$", s, re.M | re.S).group(0) for n in names)


class RescueSystem(base.Temp):
    def sh(self, script, **stubs):
        for n, body in stubs.items(): write(f"{self.t}/bin/{n}", "#!/bin/bash\n" + body + "\n"); os.chmod(f"{self.t}/bin/{n}", 0o755)
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=20, cwd=self.t, env=dict(os.environ, PATH=f"{self.t}/bin:" + os.environ["PATH"])); return r.stdout + r.stderr

    def test_running_from_memory_is_said(self):
        """"Let me take the stick out" saved reports and rescued files into memory and called it the stick."""
        f = functions(SBIN + "/unbrick-start", "make_writable", "reports_where", "recover_files"); os.makedirs(self.t + "/Reports")
        pre = f"STICK='{self.t}'; WRITABLE=no; IN_MEMORY=no; clear() {{ :; }}; pause() {{ :; }}; ask() {{ KEY=q; }}\n{f}\nmake_writable; reports_where; recover_files; ls '{self.t}'"
        o = self.sh(pre, findmnt="echo tmpfs", photorec="echo RAN"); self.assertIn("in memory only", o); self.assertIn("would be lost", o); self.assertNotIn("Recovered\n", o)
        o = self.sh(pre, findmnt="echo vfat"); self.assertIn("on the stick, in the Reports folder", o); self.assertIn("Recovered\n", o)

    def test_undo_of_a_repair_is_offered_only_for_this_computer(self):
        f = functions(SBIN + "/unbrick-start", "can_undo", "undo_repair", "menu_plain"); d = self.t + "/Undo/offline-repair/2026-12-24_100000"
        write(self.t + "/ScanAndFix/offline-repair.sh", 'echo "RAN $1 for $STICK"\n')
        go = lambda key="y": self.sh(f"STICK='{self.t}'; clear() {{ :; }}; pause() {{ :; }}; ask() {{ KEY={key}; }}\n{f}\nundo=; can_undo && undo='Put the disk back'\nmenu_plain info \"$undo\" </dev/null; [ -n \"$undo\" ] && undo_repair", blkid='[ "$4" = UUID=here ] && echo /dev/sda2; exit 0')
        self.assertNotIn("Put the disk back", go()); write(d + "/sda2.e2undo", "x"); write(d + "/sda2.txt", "elsewhere pu\n"); self.assertNotIn("Put the disk back", go())
        write(d + "/sda2.txt", "here pu\n"); o = go(); self.assertIn("  b  Put the disk back\n  3  ", o); self.assertIn(f"RAN undo for {self.t}", o); self.assertNotIn("RAN", go("n"))
        os.rename(d + "/sda2.e2undo", d + "/sda2.e2undo.undone"); self.assertNotIn("Put the disk back", go())                    # already put back

    INSTALL = property(lambda s: functions(SBIN + "/unbrick-install", "has_marker", "is_card", "may_list"))

    def test_installer_never_offers_an_unbrick_stick(self):
        os.makedirs(self.t + "/m/unbrick"); write(self.t + "/m/unbrick/unbrick-stick.txt", "x"); os.makedirs(self.t + "/other")
        lsblk = 'case "$*" in *sdb) echo "/dev/sdb "; echo "/dev/sdb1 vfat";; *sdc) echo "/dev/sdc1 vfat";; *) echo "/dev/sda1 ntfs";; esac'
        o = self.sh(f"W='{self.t}/w'\n{self.INSTALL}\nfor d in /dev/sda /dev/sdb /dev/sdc; do has_marker $d && echo $d; done", lsblk=lsblk,
                    findmnt=f'case "$*" in *sdb1) echo "{self.t}/m";; *sdc1) echo "{self.t}/other";; esac', mount="exit 1", umount=":")
        self.assertEqual(o.split(), ["/dev/sdb"])

    def test_installer_asks_before_changing_the_start_up_list(self):
        def go(verdict, disks="/dev/sda disk\\n/dev/sdb disk", gate=True):
            shutil.rmtree(self.t + "/s", True); os.makedirs(self.t + "/s")
            if gate: write(self.t + "/s/ScanAndFix/encryption-gate.sh", f"enc_gate() {{ echo GATE $1 $2; ENC_REASON='needs its key'; return {verdict}; }}")
            return self.sh(f"M='{self.t}/s'; W='{self.t}/w'; TARGET=/dev/sda; STICKDEV=sdz; YES=1; FORCE_CARD=0; WHYNOT=\n{self.INSTALL}\nmay_list && echo LIST || echo \"KEEP $WHYNOT\"",
                           lsblk=f'case "$*" in "-dnpo NAME,TYPE") printf "{disks}\\n";; esac')
        self.assertEqual(go(0).split("\n")[:2], ["GATE /dev/sdb boot", "LIST"]); self.assertIn("KEEP needs its key", go(10)); self.assertIn("LIST", go(11)); self.assertIn("KEEP", go(0, gate=False))
        self.assertEqual(go(10, "/dev/sda disk").strip(), "LIST")          # only the disk being erased: nobody to ask

    def test_start_menu(self):
        g = read(RESCUE + "/grub.cfg").decode(); b = read(RESCUE + "/build-rescue.sh").decode()
        self.assertRegex(g, r"if fwsetup --is-supported; then\s+menuentry \"Open BIOS")          # a Mac has no such screen
        self.assertEqual(len(re.findall(r"^\s*if ", g, re.M)), len(re.findall(r"\bfi\b", g)) ); self.assertEqual(g.count("{"), g.count("}"))
        self.assertIn("chainloader /EFI/BOOT//BOOTX64.EFI", g)     # with one slash Ventoy 1.1.19 stops: "Failed to open grubx64.efi"
        self.assertNotRegex(g, r"(?m)^search .*VTOYEFI")          # printed "error: no such device" at every start of an ordinary stick
        for f in ("vmlinuz", "initrd.img", "filesystem.squashfs"): self.assertIn(f'"$OUT/unbrick/$LIVE/{f}"', b)
        self.assertIn('"$OUT/EFI/BOOT/$BOOTNAME"', b); self.assertIn("BOOTNAME=BOOTX64.EFI", b)   # what a PC and an Intel Mac look for


@unittest.skipUnless(PWSH, "PowerShell isn't here")
class WindowsMenu(base.Temp):
    def menu(self, keys, windows=True, codes={}, scanner=0):
        root = self.t + "/stick"; shutil.rmtree(root, True); os.makedirs(root + "/ScanAndFix")
        shutil.copy(SRC + "/winpe-menu.ps1", root + "/ScanAndFix/"); write(root + "/ScanAndFix/encryption.ps1", "function Invoke-EncryptionGate { param($Volume,$RepairKind,$Mode) [pscustomobject]@{Verdict='proceed';Scheme='none';Notes=@();Reason=''} }")
        write(root + "/Tools/Windows/clamav/clamscan.exe", f"#!/bin/bash\necho \"SCAN $*\"\nexit {scanner}\n"); os.chmod(root + "/Tools/Windows/clamav/clamscan.exe", 0o755); os.makedirs(root + "/Tools/clamav-db")
        disk = self.t + "/disk"; os.makedirs(disk + "/Users", exist_ok=True); shutil.rmtree(disk + "/Windows", True)
        if windows: write(disk + "/Windows/System32/config/SYSTEM", "x")
        fakes = "\n".join(f"function {n} {{ 'RAN {n} ' + ($args -join ' ') | Out-Host; $global:LASTEXITCODE = {codes.get(n, 0)} }}" for n in ("bcdboot", "Dism", "sfc", "chkdsk", "bcdedit"))
        write(self.t + "/run.ps1", "$global:keys = [System.Collections.Queue]@(" + ",".join(f"'{k}'" for k in keys) + ",'9')\n" + fakes + """
          function Read-Host { if ($global:keys.Count) { $global:keys.Dequeue() } else { exit } }   # a key for the menu, then one for "press Enter"
          function Clear-Host { }; function wpeutil { exit }; function cmd { }
          function Get-PSDrive { [pscustomobject]@{Root='""" + disk + """\\'} }
          function Get-Partition { param($DriveLetter,$DiskNumber,$PartitionNumber) [pscustomobject]@{DiskNumber=0;PartitionNumber=1;DriveLetter=[char]'S';GptType='{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}';IsActive=$false} }
          . '""" + root + "/ScanAndFix/winpe-menu.ps1'\n")
        r = subprocess.run([PWSH, "-NoProfile", "-File", self.t + "/run.ps1"], capture_output=True, text=True, timeout=60, env=dict(os.environ, DOTNET_SYSTEM_GLOBALIZATION_INVARIANT="1")); return r.stdout + r.stderr

    def test_every_choice_ends_with_an_answer(self):
        o = self.menu(["1", ""]); self.assertIn("RAN bcdboot", o); self.assertIn("were rebuilt", o)
        o = self.menu(["1", ""], codes={"bcdboot": 1}); self.assertIn("couldn't be rebuilt", o); self.assertNotIn("were rebuilt", o)
        o = self.menu(["3", "", "4", ""], codes={"chkdsk": 1, "Dism": 87}); self.assertIn("was repaired", o); self.assertIn("Try 5", o)
        o = self.menu(["6", "off", ""], codes={"bcdedit": 1}); self.assertIn("already off", o)

    def test_no_windows_is_said(self):
        o = self.menu(["1", "", "7", ""], windows=False); self.assertNotIn("RAN", o); self.assertGreaterEqual(o.count("No Windows was found"), 3)

    def test_virus_check_looks_at_the_pc_not_the_menu(self):
        """Choice 7 ran the ordinary scan, which looked at the menu's own little Windows and called the PC clean."""
        o = self.menu(["7", ""], scanner=1); self.assertIn("SCAN --database", o); self.assertIn("disk", o[o.index("SCAN"):]); self.assertIn("Infected files were found", o); self.assertNotIn("--remove", o)
        self.assertIn("didn't finish", self.menu(["7", ""], scanner=2))


if __name__ == "__main__": unittest.main()
