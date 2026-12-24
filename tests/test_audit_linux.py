#!/usr/bin/env python3
"""Bug-hunt tests for the Linux tools. Temp folders and stand-in commands only.  python3 tests/test_audit_linux.py"""
import importlib.util, os, re, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
sys.dont_write_bytecode = True
import warnings; warnings.simplefilter("ignore", ResourceWarning)
SF = Path(__file__).resolve().parent.parent / "ScanAndFix"
MAIN = (SF / "Linux and Pi - Scan and Fix.sh").read_text()


def load(name):
    spec = importlib.util.spec_from_file_location("audit_" + name, SF / (name + ".py")); m = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "argv", [name, "/nonexistent-stick"]): spec.loader.exec_module(m)
    return m


class Box(unittest.TestCase):
    """A temp folder with stand-in commands first on PATH; every stand-in writes its call to calls.txt."""
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="unbrick audit ")); self.addCleanup(shutil.rmtree, self.d, True)
        (self.d / "bin").mkdir(); (self.d / "etc").mkdir(); (self.d / "stick/ScanAndFix").mkdir(parents=True)
        for c in ("systemctl", "apt-get", "umount", "mount", "e2fsck", "smartctl", "nmcli", "ip", "ping", "getent", "chattr", "swapoff", "swapon", "dphys-swapfile", "debsums", "wall", "journalctl"): self.stub(c)
    def stub(self, name, body="exit 0"):
        p = self.d / "bin" / name; p.write_text(f'#!/bin/bash\necho "{name} $*" >>"{self.d}/calls.txt"\n{body}\n'); p.chmod(0o755)
    def calls(self):
        p = self.d / "calls.txt"; return p.read_text() if p.exists() else ""
    def sh(self, code, stdin=subprocess.DEVNULL, **env):
        e = dict(os.environ, PATH=f"{self.d}/bin:" + os.environ["PATH"], **env)
        return subprocess.run(["bash", "-c", code], capture_output=True, text=True, env=e, timeout=25, stdin=stdin)
    def section(self, title, mode="auto", before="", after=""):
        """One step of Scan & Fix, with /etc, /forcefsck and the sleeps pointing into the temp folder."""
        pre = MAIN[MAIN.index("say_() {"):MAIN.index('say_ "=== Scan & Fix')]
        a = MAIN.index(title); a = MAIN.rindex("\n", 0, a) + 1; b = MAIN.find("# ====================", a)
        code = pre + "CHROOT=''\n" + before + "\n" + MAIN[a:b if b > 0 else None] + "\n" + after
        code = code.replace("/forcefsck", '"$ROOTD"/forcefsck').replace("/var/spool/cron", "$ROOTD/none").replace("/home/*/.config", "$ROOTD/none").replace("/root/.config", "$ROOTD/none")
        code = re.sub(r'(?<![\w./\\|(*])/etc/(?=(fstab|hosts|resolv\.conf|crontab|crypttab|cron\.|\.fstab))', "$ROOTD/etc/", code)
        code = re.sub(r"\bsleep \d+", "sleep 0", code)
        head = f'MODE={mode}; ROOTD=$(cd "{self.d}" && pwd); IFS_=x; STICK="$ROOTD/stick"; HOST=t; STAMP=s; REPORT="$ROOTD/r.txt"; BK="$ROOTD/bk"; LBK="$ROOTD/lbk"; QDIR="$ROOTD/q"; PY=python3\nexec 2>/dev/null\n'
        return self.sh(head + code).stdout


class ScanAndFix(Box):
    def setUp(self):
        super().setUp()
        # unquoted $ROOTD in for-loops: give this class a folder without a space
        nd = Path(tempfile.mkdtemp(prefix="unbrick-audit-")); self.addCleanup(shutil.rmtree, nd, True)
        self.d = nd; (nd / "bin").mkdir(); (nd / "etc").mkdir(); (nd / "stick/ScanAndFix").mkdir(parents=True)
        for c in ("systemctl", "apt-get", "umount", "mount", "e2fsck", "smartctl", "nmcli", "ip", "ping", "getent", "journalctl"): self.stub(c)

    def test_failed_services_are_never_switched_off_by_themselves(self):
        self.stub("systemctl", '''case "$1 $2" in "--failed "*) printf 'web.service x\\nonce.service x\\nbackup.service x\\n';;
          "show -p") case "$5" in backup*) echo backup.timer;; esac;; "is-active -q") [ "$3" != web.service ] && exit 3; exit 3;;
          "is-active web.service") echo failed; exit 3;; "is-active once.service") echo inactive; exit 3;; esac''')
        out = self.section('step "Failed services"')
        self.assertNotIn("systemctl disable", self.calls()); self.assertIn("WARNING: web.service fails again", out)
        self.assertIn("once.service: ran again and finished", out); self.assertNotIn("restart backup.service", self.calls())
    def test_no_service_manager_is_not_all_good(self):
        self.stub("systemctl", "exit 1"); self.assertNotIn("no failed services", self.section('step "Failed services"'))

    def test_kernel_log(self):
        self.stub("dmesg", 'echo "check: Scanning 1 areas for low memory corruption"; echo "I/O error, dev sr0, sector 0"')
        self.assertIn("no disk errors logged", self.section('step "File system errors'))
        self.stub("dmesg", "exit 1"); self.assertNotIn("no disk errors", self.section('step "File system errors'))
    def test_scan_books_no_disk_check(self):
        self.stub("dmesg", 'echo "EXT4-fs error (device null): x"'); self.stub("findmnt", "echo /")
        before = "[() { if [[ $1 = -b ]]; then return 0; fi; builtin [ \"$@\"; }"
        out = self.section('step "File system errors', "scan", before)
        self.assertFalse((self.d / "forcefsck").exists()); self.assertIn("needs a full check", out)
        self.section('step "File system errors', "auto", before); self.assertTrue((self.d / "forcefsck").exists())
        self.assertNotIn("e2fsck", self.calls())

    def fstab(self, text):
        (self.d / "etc/fstab").write_text(text)
        self.stub("blkid", '[ "$2" = "My Disk" ] && exit 0; exit 2'); self.stub("findmnt")
        return self.section('step "Disks the computer mounts'), (self.d / "etc/fstab").read_text()
    def test_fstab_good_entries_stay(self):
        t = "LABEL=My\\040Disk /data ext4 defaults 0 2\n/mnt/disk* /pool fuse.mergerfs defaults 0 0\nUUID=dead-1 /usb ext4 x-systemd.automount 0 0\n"
        out, now = self.fstab(t); self.assertEqual(now, t); self.assertNotIn("WARNING", out)
    def test_fstab_missing_disk_is_still_found(self):
        out, now = self.fstab("UUID=dead-2 /old ext4 defaults 0 2\n")
        self.assertIn("#unbrick-off", now); self.assertIn("dead-2", (self.d / "bk/etc__fstab").read_text() if (self.d / "bk/etc__fstab").exists() else "".join(p.read_text() for p in (self.d / "bk").iterdir()))

    def test_fstab_notes_name_the_folder_in_plain_words(self):
        self.stub("blkid", "exit 0")
        self.stub("findmnt", "printf '0 parse errors, 2 errors\\n/mnt\\n   [E] cannot detect on-disk filesystem type (No such file or directory)\\n/gone\\n   [W] unreachable source: /x: No such file or directory\\n   [E] cannot detect on-disk filesystem type (No such file or directory)\\n/a\\n   [E] target is not a directory\\n'; exit 1")
        (self.d / "etc/fstab").write_text("UUID=a /mnt auto defaults,nofail 0 2\n"); out = self.section('step "Disks the computer mounts')
        self.assertIn("/mnt: its disk is here, but", out); self.assertIn("/a: target is not a directory", out); self.assertNotIn("/gone", out); self.assertNotIn("on-disk filesystem", out)

    def test_left_out_manuals_are_not_damage(self):
        self.stub("dpkg"); self.stub("debsums", 'echo "debsums: missing file /usr/share/man/man1/x.1.gz (from x package)"; echo "debsums: missing file /usr/share/doc/x/README (from x package)"')
        self.assertIn("all system files match", self.section("CHK() {")); self.assertNotIn("apt-get", self.calls())
    def test_a_changed_file_is_kept_before_reinstall(self):
        f = self.d / "tool.js"; f.write_text("my own version"); self.stub("dpkg"); self.stub("debsums", f'echo "debsums: changed file {f} (from x package)"')
        self.section("CHK() {"); self.assertIn("my own version", [p.read_text() for p in (self.d / "bk").iterdir()]); self.assertIn("--no-remove", self.calls())

    def cron(self, text, mode="auto"):
        (self.d / "etc/crontab").write_text(text); self.stub("dpkg", "exit 1"); self.stub("systemctl", "exit 1")
        return self.section('step "Scheduled tasks', mode)
    def test_cron_backup_is_the_original(self):
        t = "1 1 * * * root rm -rf /etc\n2 2 * * * root mkfs.ext4 /dev/sda\n"
        out = self.cron(t); self.assertEqual(out.count("FIXED"), 2, out)
        self.assertEqual([p.read_text() for p in (self.d / "bk").iterdir() if p.name != "undo.sh"], [t])
    def test_cron_no_false_alarms(self):
        s = self.d / "job.sh"; s.write_text("#!/bin/bash\n# careful: never run rm -rf / here\ntar czf /srv/b.tgz /home\n")
        out = self.cron(f"1 1 * * * root {s}\n2 2 * * * root cp /etc/fstab /srv/backup/\n")
        self.assertNotIn("wipes", out); self.assertNotIn("changes system", out)
        self.assertIn("CHANGES SYSTEM FILES", self.cron("2 2 * * * root cp /tmp/x /etc/fstab\n"))

    def net(self, sysctl, hosts="127.0.0.1 localhost\n", resolv="nameserver 9.9.9.9\n", dns=True, ip="echo default via 1.1.1.1"):
        (self.d / "etc/hosts").write_text(hosts); (self.d / "etc/resolv.conf").write_text(resolv)
        self.stub("systemctl", sysctl); self.stub("ip", ip); self.stub("getent", "exit 0" if dns else "exit 2")
        return self.section('step "Internet and name')
    def test_networkmanager_is_not_started_on_a_server(self):
        self.net('case "$*" in list-unit-files*) echo x enabled;; "is-active -q systemd-networkd") exit 0;; *) exit 3;; esac')
        self.assertNotIn("enable --now NetworkManager", self.calls())
        self.net('case "$*" in list-unit-files*) echo x enabled;; *) exit 3;; esac', ip="exit 0"); self.assertIn("enable --now NetworkManager", self.calls())
    def test_own_name_server_is_left_alone(self):
        self.net('case "$*" in list-unit-files*) echo x disabled;; *) exit 3;; esac', dns=False)
        self.assertNotIn("systemd-resolved\n", re.sub(r"(list-unit|is-).*", "", self.calls())); self.assertEqual((self.d / "etc/resolv.conf").read_text(), "nameserver 9.9.9.9\n")
    def test_hosts(self):
        t = "127.0.0.1 localhost\n0.0.0.0 metrics.ubuntu.com popcon.ubuntu.com\n192.168.1.5 archive.ubuntu.com\n"
        out = self.net("exit 3", t); self.assertEqual((self.d / "etc/hosts").read_text(), t); self.assertNotIn("redirects", out)
        self.assertIn("FIXED", self.net("exit 3", "127.0.0.1 localhost\n6.6.6.6 security.debian.org\n")); self.assertIn("#unbrick-off", (self.d / "etc/hosts").read_text())
    def test_a_full_disk_never_empties_a_file(self):
        pre = MAIN[MAIN.index("write_over() {"):MAIN.index("# keep a copy of a system file before")]
        (self.d / "h").write_text("keep"); (self.d / "empty").write_text("")
        self.assertNotEqual(self.sh(pre + f'write_over "{self.d}/empty" "{self.d}/h"').returncode, 0); self.assertEqual((self.d / "h").read_text(), "keep")

    def virus(self, body, before=""):
        self.stub("clamscan", body); self.stub("nice", 'shift 2; exec "$@"')
        (self.d / "stick/Tools/clamav-db").mkdir(parents=True, exist_ok=True); (self.d / "stick/Tools/clamav-db/x").write_text("x")
        (self.d / "stick/ScanAndFix/quarantine.sh").write_text(f'echo "Q $1" >>"{self.d}/calls.txt"')
        return self.section('step "Virus scan').split("[ransomware]")[0]
    def test_virus_scan_cut_short_is_not_all_good(self):
        out = self.virus("exit 124"); self.assertIn("stopped after 2 hours", out); self.assertNotIn("nothing found", out)
        self.assertIn("nothing found", self.virus("exit 0"))
    def test_a_mailbox_is_never_removed(self):
        self.stub("zip"); out = self.virus('echo "/home/a/.thunderbird/p/Mail/Inbox: Bad FOUND"; echo "/home/a/x.exe: Bad FOUND"; exit 1')
        self.assertIn("left in place", out); self.assertNotIn("Q /home/a/.thunderbird", self.calls()); self.assertIn("Q /home/a/x.exe", self.calls())

    def test_scan_opens_no_password_window(self):
        self.stub("id", "echo 1000"); self.stub("sudo", "exit 1"); self.stub("pkexec", "exit 126")
        run = lambda m: self.sh(f'bash "{SF}/Linux and Pi - Scan and Fix.sh"', MODE=m, DISPLAY=":0")
        self.assertEqual(run("scan").returncode, 1); self.assertNotIn("pkexec", self.calls()); self.assertIn("sudo -n -v", self.calls())


class Small(Box):
    def test_a_failed_heal_never_protects(self):
        t = (SF / "menu.sh").read_text(); part = t[t.index("       # never protect after"):t.index("    8) bash")].rsplit(";;", 1)[0]
        (self.d / "protect-heal.sh").write_text(f'echo "$1" >>"{self.d}/calls.txt"; exit 1')
        self.sh(f'DIR="{self.d}"; ph=h; fo=/x\n' + part); self.assertEqual(self.calls(), "heal\n")
    def test_recover_refuses_its_own_drive(self):
        shutil.copy(SF / "recover.sh", self.d / "stick/ScanAndFix/"); self.stub("photorec"); self.stub("lsblk", 'echo "/dev/sdz1 part"; echo "/dev/sdz disk"')
        r = self.sh(f'bash "{self.d}/stick/ScanAndFix/recover.sh"', RS_DEV="/dev/null"); self.assertEqual(r.returncode, 1); self.assertNotIn("photorec", self.calls()); self.assertIn("same drive", r.stdout)
    def test_recover_nothing_found_is_said(self):
        shutil.copy(SF / "recover.sh", self.d / "stick/ScanAndFix/"); self.stub("photorec", "exit 1"); self.stub("lsblk", 'case "$3" in /dev/null) echo "/dev/sdb disk";; *) echo "/dev/sda disk";; esac')
        self.assertIn("No files were recovered", self.sh(f'bash "{self.d}/stick/ScanAndFix/recover.sh"', RS_DEV="/dev/null").stdout)
    def test_prepare_leaves_out_packages_that_cannot_be_downloaded(self):
        t = (SF / "prepare.sh").read_text(); prog = re.search(r"2>/dev/null \| awk '(/\^\[\^ \]/.*)'\)", t).group(1)
        pol = "bash:\n  Installed: 5\n  Version table:\n *** 5 500\n        500 http://a noble/main amd64 Packages\n        100 /var/lib/dpkg/status\nzoom:\n  Version table:\n *** 9 100\n        100 /var/lib/dpkg/status\nold:\n  Version table:\n     2 500\n        500 http://a x\n *** 1 100\n        100 /var/lib/dpkg/status\n"
        self.assertEqual(subprocess.run(["awk", prog], input=pol, capture_output=True, text=True).stdout, "bash=5\n")
    def test_live_migrate_refuses_a_drive_in_use(self):
        self.stub("lsblk", 'case "$*" in *MOUNTPOINT*) echo /home;; *TYPE*) echo disk;; *) echo sda;; esac')
        t = (SF / "live-migrate.sh").read_text().replace('[ "$(id -u)" = 0 ]', "true").replace('[ -b "$DST" ]', "true").replace("for t in rsync sfdisk mkfs.ext4 mkfs.vfat", "for t in cat")
        self.stub("findmnt", "echo /dev/sda1"); self.stub("sfdisk"); (self.d / "lm.sh").write_text(t)
        r = self.sh(f'bash "{self.d}/lm.sh" /dev/unbrick-none <<<MIGRATE'); self.assertIn("in use by this computer", r.stdout); self.assertNotIn("sfdisk", self.calls())


class ActiveRepair(Box):
    def setUp(self):
        super().setUp()
        t = (SF / "activerepair.sh").read_text()
        self.root = tempfile.mkdtemp(prefix="unbrick-ar-"); self.addCleanup(shutil.rmtree, self.root, True)
        for p in ("etc", "var/log/nginx", "usr/local/sbin", "etc/systemd/system"): os.makedirs(os.path.join(self.root, p))
        for a in ("/etc/", "/var/lib/activerepair", "/usr/local/sbin/"): t = t.replace(a, self.root + a)
        t = t.replace("find /var/log", f"find {self.root}/var/log").replace("mount -o remount", "true ").replace('[ "$(id -u)" = 0 ]', "true")
        self.p = Path(self.root, "ar.sh"); self.p.write_text(t); self.f = Path(self.root, "etc/fstab")
    def go(self, *a): return self.sh(f'bash "{self.p}" ' + " ".join(a)).stdout
    FS = "PARTUUID=1-02\t/\text4\tdefaults,noatime\t0\t1\nUUID=5\t/data\text4\tdefaults,commit=30\t0\t2\ntmpfs\t/tmp\ttmpfs\tsize=2G\t0\t0\n"
    def test_on_off_is_exact(self):
        self.f.write_text(self.FS); self.assertIn("ON.", self.go("on")); now = self.f.read_text()
        self.assertIn("defaults,commit=30", now); self.assertIn("defaults,noatime,commit=600", now); self.assertEqual(now.count("\t/tmp\t") + now.count(" /tmp "), 1)
        self.assertIn("nginx", Path(self.root, "etc/tmpfiles.d/activerepair.conf").read_text())
        self.go("off"); self.assertEqual(self.f.read_text(), self.FS)
    def test_off_keeps_later_edits(self):
        self.f.write_text(self.FS); self.go("on"); self.f.write_text(self.f.read_text() + "UUID=9 /new ext4 defaults 0 2\n"); self.go("off")
        self.assertEqual(self.f.read_text(), self.FS + "UUID=9 /new ext4 defaults 0 2\n")
    def test_backup_never_lands_on_the_card(self):
        self.stub("rsync"); self.stub("dmesg"); os.makedirs(self.root + "/var/lib/activerepair")
        self.stub("df", "echo h; echo /dev/card"); Path(self.root, "etc/activerepair.conf").write_text("DEST=/mnt/nothere-unbrick\n")
        self.go("check"); self.assertNotIn("rsync", self.calls()); self.assertFalse(os.path.exists("/mnt/nothere-unbrick"))
        Path(self.root, "var/lib/activerepair/last-try").unlink(); Path(self.root, "etc/activerepair.conf").write_text("DEST=pi@nas:/b\n")
        self.go("check"); self.assertIn("/b/activerepair-", self.calls())


class Offline(Box):
    SRC = (SF / "offline-repair.sh").read_text()
    def cut(self, a, b): return self.SRC[self.SRC.index(a):self.SRC.index(b, self.SRC.index(a))]
    def fs(self, kinds, probe="exit 0"):
        """Step 2 with made-up disks: kinds is {name: file system}."""
        for c in ("xfs_repair", "ntfsfix", "fsck.fat", "dumpe2fs"): self.stub(c)
        self.stub("e2fsck", "exit 4"); self.stub("ntfs-3g.probe", probe)
        case = " ".join(f"{d}) echo {t};;" for d, t in kinds.items())
        code = 'MODE=auto; say(){ echo "$*"; }; done_(){ echo "SUM $*"; }; logrun(){ "$@"; }; disk_failing(){ false; }; fstype(){ case $1 in ' + case + ' esac; }\n'
        return self.sh(code + f'LIST="{" ".join(kinds)}"; MACS=""\n' + self.cut('HIBERNATED=" "; NTFS', "# ---------- 3. find")).stdout
    def test_a_sleeping_linux_is_only_looked_at(self):
        self.fs({"a": "ext4", "b": "swsuspend"}); self.assertNotIn("e2fsck -f -p", self.calls())
        self.fs({"a": "ext4", "b": "swap"}); self.assertIn("e2fsck -f -p", self.calls())
    def test_a_sleeping_windows_protects_its_other_disks(self):
        self.fs({"d": "ntfs", "c": "ntfs"}, '[ "$2" = c ] && exit 14; exit 15'); self.assertNotIn("ntfsfix", self.calls())
        self.fs({"d": "ntfs"}, "exit 15"); self.assertIn("ntfsfix d", self.calls())
    def quarantine(self, sig="Bad.Virus", stubs=()):
        w = self.d / "win"; shutil.rmtree(w, True); (w / "Users/Bo b").mkdir(parents=True); f = w / "Users/Bo b/v.exe"; f.write_text("virus"); shutil.rmtree(self.d / "q", True)
        self.stub("zip", 'cp "${@: -1}" "${@: -2:1}"'); self.stub("unzip", 'cat "$4"')
        for n, b in stubs: self.stub(n, b)
        out = self.sh(f'say(){{ echo "$*"; }}; quiet(){{ :; }}; lower(){{ printf %s "$1" | tr A-Z a-z; }}; MODE=auto; QDIR="{self.d}/q"; LOG=/dev/null; WIN_LEFT=0; WIN_REMOVED=0\n'
                      + self.cut("quarantine_win() {", "repair_windows() {") + f'quarantine_win "{f}" {sig} "{w}" rw; echo "left=$WIN_LEFT removed=$WIN_REMOVED"').stdout
        return f.exists(), out
    def test_a_virus_is_removed_only_after_its_copy_is_checked(self):
        there, out = self.quarantine(); self.assertFalse(there, out); self.assertIn("removed=1", out)
        for bad in ([("unzip", "echo damaged")], [("unzip", "exit 1")], [("zip", "exit 0")], [("zip", "exit 1")]):
            there, out = self.quarantine(stubs=bad); self.assertTrue(there, bad); self.assertIn("left=1 removed=0", out); self.assertEqual([p for p in (self.d / "q").iterdir()], [])
        self.assertTrue(self.quarantine("Heuristics.Phishing")[0])
    def test_not_checked_reaches_the_summary(self):
        self.assertIn("SUM a is encrypted", self.fs({"a": "crypto_LUKS"}))
    def boot(self, files, cfg=None):
        T = self.d / "t"; shutil.rmtree(T, True); (T / "lib/modules/6").mkdir(parents=True); (T / "boot").mkdir()
        for f in files: (T / f).parent.mkdir(parents=True, exist_ok=True); (T / f).write_bytes(b"070701" + b"x" * 600000)
        if cfg is not None: (T / "boot/grub").mkdir(exist_ok=True); (T / "boot/grub/grub.cfg").write_text(cfg)
        body = self.cut("  # (not judged when", "    B=\"$RDIR").replace("sync;", "")
        return self.sh(f'say(){{ echo "$*"; }}; done_(){{ :; }}; dev=x; rw=ro; works=yes; H=h; T="{T}"; unopened=""\n' + self.cut("initramfs_ok() {", "repair_linux() {") + "r(){ local f c;\n" + body + ":; fi; }; r").stdout
    def test_start_up_files(self):
        self.assertIn("look fine", self.boot(["boot/vmlinuz-6-default", "boot/initrd-6-default"]))                # openSUSE
        self.assertIn("look fine", self.boot(["boot/kernel8.img"])); self.assertIn("No Linux kernel", self.boot([]))   # Raspberry Pi; really missing
        deb = ["boot/vmlinuz-6", "boot/initrd.img-6"]; sec = "### BEGIN /etc/grub.d/{0} ###\nmenuentry x {{ linux /boot/vmlinuz-{1} }}\n### END /etc/grub.d/{0} ###\n"
        self.assertIn("look fine", self.boot(deb, sec.format("10_linux", 6) + sec.format("30_os-prober", 5)))       # another Linux on another disk
        self.assertIn("GRUB) is missing", self.boot(deb, sec.format("10_linux", 5)))
    def test_a_damaged_zstd_start_up_file_is_noticed(self):
        self.stub("zstd", "exit 1"); f = self.d / "i"; f.write_bytes(b"\x28\xb5\x2f\xfd" + b"x" * 600000)
        self.assertNotEqual(self.sh(self.cut("initramfs_ok() {", "repair_linux() {") + f'initramfs_ok "{f}"').returncode, 0)
    def test_a_normal_computer_is_never_restarted(self):
        end = self.SRC[self.SRC.index("# started by hand on a normal"):]; self.stub("reboot")
        if os.path.isdir("/run/archiso") or os.path.isdir("/run/live"): self.skipTest("rescue system")
        r = self.sh('LINUX=""; WINDOWS=""; cleanup(){ :; }; wait_key(){ false; }\n' + end); self.assertIn("not restarted", r.stdout); self.assertNotIn("reboot", self.calls())


class WinRecover(Box):
    def go(self, action, code="", stdin=None):
        t = (SF / "winrecover.sh").read_text().replace("W=/mnt/unbrick-windows; E=/mnt/unbrick-esp", f'W="{self.d}/w"; E="{self.d}/e"').replace("/tmp/ub.reg", str(self.d / "ub.reg"))
        t = t.replace('[ "$(id -u)" = 0 ]', "true").replace('case "${1:-menu}" in', code + '\ncase "${1:-menu}" in')
        (self.d / "wr.sh").write_text(t); env = {"STICK": str(self.d / "stick")}
        return self.sh(f'bash "{self.d}/wr.sh" {action} <<<"{stdin or ""}"', **env).stdout
    FAKE = 'find_windows(){ WINDEV=/dev/w; }; win_id(){ echo "${WID:-PC1}"; }; find_esp(){ return 0; }; close_windows(){ :; }'
    CHANGE = '\nopen_windows_rw && p="$W/Windows/WinSxS/pending.xml" && backup "$p" && rm "$p" && say FIXED; exit'     # any change made the way the tool makes them
    def setUp(self):
        super().setUp(); self.stub("ntfs-3g"); self.stub("findmnt", "echo rw"); self.p = self.d / "w/Windows/WinSxS/pending.xml"
        self.p.parent.mkdir(parents=True); self.p.write_text("P"); self.undo = self.d / "stick/Undo/windows-recover"
    def test_files_are_really_copied(self):
        for n in ("Users/Bo b", "My stuff"): (self.d / "w" / n).mkdir(parents=True)
        self.stub("python3", f'printf "%s\\n" "$@" >"{self.d}/args"; exit ${{RC:-0}}'); out = self.go("files", self.FAKE)
        a = (self.d / "args").read_text().splitlines()[1:]; self.assertEqual(a, ["grab", "--from", f"{self.d}/w/My stuff", "--from", f"{self.d}/w/Users"]); self.assertNotIn("WARNING", out)
        self.assertEqual(load("diskguard").parse(a[1:])[2]["from"], a[2::2])            # diskguard understands exactly this
        self.assertIn("WARNING your files were not all copied", self.go("files", "export RC=1\n" + self.FAKE))
    def test_read_only_windows_is_not_fixed(self):
        self.stub("findmnt", "echo ro,relatime"); out = self.go("x", self.FAKE + self.CHANGE); self.assertNotIn("FIXED", out); self.assertIn("hibernated", out)
    def test_no_copy_no_change(self):
        self.stub("cp", "exit 1"); self.assertNotIn("FIXED", self.go("x", self.FAKE + self.CHANGE)); self.assertTrue(self.p.exists())
    def test_undo_newest_only_once_and_only_here(self):
        self.assertIn("FIXED", self.go("x", self.FAKE + self.CHANGE)); self.assertFalse(self.p.exists())
        self.assertIn("Nothing to undo", self.go("undo", self.FAKE.replace("PC1", "PC2"))); self.assertFalse(self.p.exists())
        self.assertIn("FIXED", self.go("undo", self.FAKE)); self.assertEqual(self.p.read_text(), "P")
        self.p.write_text("newer"); self.assertIn("Nothing to undo", self.go("undo", self.FAKE)); self.assertEqual(self.p.read_text(), "newer")
    def test_the_sticks_own_boot_partition_is_not_used(self):
        self.stub("lsblk", '''case "$*" in *PARTTYPE*) echo "/dev/sda2 0xef vfat"; echo "/dev/sdb1 c12a7328-f81f-11d2-ba4b-00a0c93ec93b vfat";;
          *sda*) echo "/dev/sda1 part"; echo "/dev/sda disk";; *) echo "/dev/sdb3 part"; echo "/dev/sdb disk";; esac''')
        self.stub("findmnt", "echo /dev/sda1"); self.stub("mountpoint", "exit 1"); (self.d / "e/EFI/Microsoft").mkdir(parents=True)
        self.assertIn("GOT /dev/sdb1", self.go("x", 'WINDEV=/dev/sdb3; find_esp && echo "GOT $ESPDEV"; exit'))
    def test_unknown_driver_is_not_called_fixed(self):
        d = self.d / "w/Windows/System32/drivers"; d.mkdir(parents=True); (d / "odd.sys").write_text("x"); c = self.d / "w/Windows/System32/config"; c.mkdir(); (c / "SYSTEM").write_text("hive")
        self.stub("hivexregedit"); self.stub("hivexget", 'case "$2" in *Select) echo 2;; *odd) exit 1;; esac')
        self.assertNotIn("FIXED", self.go("drivers", self.FAKE, "1")); self.assertNotIn("hivexregedit", self.calls()); self.assertIn("ControlSet002", self.calls())


class Live(unittest.TestCase):
    def setUp(self):
        self.L = load("live"); self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d, True); self.said = []; self.ran = []
        self.L.say = self.said.append
    def run_(self, answer):
        def run(cmd, timeout=0, **k): self.ran.append(cmd); return subprocess.CompletedProcess(cmd, *answer(cmd))
        self.L.run = run
    def test_an_update_is_not_damage(self):
        L = self.L; p = os.path.join(self.d, "prog"); Path(p).write_text("new"); L.SUMS[p] = "old"; L.OWNER[p] = "pkg"; done = []
        L.reinstall = lambda *a: done.append(a); busy = iter([True, False]); L.pkg_busy = lambda: next(busy)
        def fresh(only=None): L.SUMS[p] = L.md5(p); L.OWNER[p] = "pkg"
        L.load_sums = fresh
        with mock.patch.object(L.time, "sleep"): L.check_sysfile(p)
        self.assertEqual(done, [])
        os.remove(p); L.SUMS[p] = "x"; L.OWNER[p] = "pkg"; L.pkg_busy = lambda: False; L.load_sums = lambda only=None: None
        L.check_sysfile(p); self.assertEqual(done, [])                        # the package was removed on purpose
        L.SUMS[p] = "x"; L.OWNER[p] = "pkg"; L.load_sums = lambda only=None: (L.SUMS.update({p: "x"}), L.OWNER.update({p: "pkg"}))
        L.check_sysfile(p); self.assertEqual(done, [("pkg", p + " was deleted")])  # really deleted
    def test_dpkg_lock_probe_works(self): self.assertIn(self.L.pkg_busy(), (True, False))
    def test_one_locked_file_is_not_an_attack(self):
        L = self.L; f = lambda i: os.path.join(self.d, f"s{i}.enc")
        for i in range(6): Path(f(i)).write_text("x")
        self.assertEqual([L.many_locked(f(i)) for i in range(5)], [False] * 4 + [True])
        L.LOCKED.clear()
        for i in range(6): Path(self.d, f"s{i}").write_text("the original is still here")
        self.assertFalse(any(L.many_locked(f(i)) for i in range(6)))
    def attack(self, rc, names):
        L = self.L; L.LOCKED.clear(); self.ran.clear(); self.said.clear(); L.up_links = lambda: ["eth9"]; L.routes = lambda: []
        self.run_(lambda c: (rc, "", ""))
        with mock.patch.object(L.time, "sleep"), mock.patch("builtins.print"):
            for n in names: p = os.path.join(self.d, n); Path(p).write_text("x"); L.check_userfile(p)
        t = str(self.ran); return "memcatch" in t, "'down'" in t
    def test_the_network_is_cut_only_on_real_evidence(self):
        many = [f"m{i}.locked" for i in range(5)]
        self.assertEqual(self.attack(0, ["mine.enc"]), (False, False))
        self.assertEqual(self.attack(1, many), (True, False)); self.assertIn("network was left on", self.said[-1])   # copied by hand: nobody caught
        self.assertEqual(self.attack(0, many), (True, True))
        self.assertEqual(self.attack(1, ["Unbrick reference - do not delete.txt.locked"]), (True, True))
    def test_making_a_reference_file_is_no_alarm(self):
        L = self.L; L.STICK = self.d; n = "Unbrick reference - do not delete.txt"; v = Path(self.d, "Vault", L.HOST.split(".")[0]); v.mkdir(parents=True); (v / n).write_text("x")
        self.assertEqual(self.attack(0, [n]), (False, False)); (v / n).write_text("original"); self.assertEqual(self.attack(0, [n]), (True, False))
    def test_services(self):
        L = self.L; now = [1000.0]
        def ans(c):
            if "--failed" in c: return 0, "a.service loaded failed failed\n", ""
            if "is-active" in c: return 3, "failed\n", ""
            return 0, "", ""
        self.run_(ans); n = [0]
        def sleep(s):
            now[0] += 61
            if s == 5:
                n[0] += 1
                if n[0] > 12: raise KeyboardInterrupt
        with mock.patch.object(L.time, "sleep", sleep), mock.patch.object(L.time, "time", lambda: now[0]), self.assertRaises(KeyboardInterrupt): L.services()
        self.assertFalse([c for c in self.ran if "disable" in c]); self.assertEqual(len([c for c in self.ran if "restart" in c]), 3); self.assertEqual(len(self.said), 1)
    def test_many_new_files_one_scanner(self):
        L = self.L; ps = []
        for i in range(50): p = os.path.join(self.d, f"f{i}"); Path(p).write_text("x"); ps.append(p); L.check_userfile(p)
        self.assertEqual(self.ran, []); self.assertEqual(len(L.TO_SCAN), 50)
        self.run_(lambda c: (1, f"{ps[3]}: Bad.Virus FOUND\n", "")); L.clam = lambda: ("clamscan", {}); L.enough_memory = lambda db: True; q = []; L.quarantine = lambda *a: q.append(a)
        L.scan_batch(list(L.TO_SCAN)); self.assertEqual(len(self.ran), 1); self.assertEqual(q, [(ps[3], "Bad.Virus")])
    def test_no_scanner_is_said_once(self):
        self.L.clam = lambda: (None, {}); self.L.scan_batch(["x"]); self.L.scan_batch(["x"]); self.assertEqual(len(self.said), 1)
    def test_routes_come_back(self):
        self.run_(lambda c: (0, "default via 10.0.0.1 dev eth0 onlink\n10.0.0.0/24 dev eth0 proto kernel scope link\n" if c[1] == "-4" and "show" in c else "", ""))
        old = self.L.routes(); self.ran.clear(); self.L.restore_routes(old)
        self.assertEqual(self.ran, [["ip", "-4", "route", "replace", "default", "via", "10.0.0.1", "dev", "eth0", "onlink"]])


class Behaviour(unittest.TestCase):
    def setUp(self):
        self.B = load("behaviour"); self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d, True)
        self.B.STATE_DIR = self.d; self.B.STATE = os.path.join(self.d, "b.json"); self.B.say = lambda t: None
    def info(self, **k): return dict(dict(pid=5, startticks=1, ident="bash -c", name="bash -c", uid=1, cmd=["bash", "-c", "a"], inline=True, exe="/bin/bash", deleted=False), **k)
    def test_two_shells_are_not_the_same_program(self):
        S = self.B.Suspect; a, b, c = S(self.info()), S(self.info(cmd=["bash", "-c", "b"])), S(self.info(pid=6))
        self.assertNotEqual(a.what, b.what); self.assertEqual(a.what, c.what)
        x = dict(ident="/tmp/evil.py", inline=False); self.assertEqual(S(self.info(cmd=["python3", "/tmp/evil.py", "1"], **x)).what, S(self.info(cmd=["python3", "/tmp/evil.py", "2"], **x)).what)
    def test_programs_are_trusted_without_a_package_list(self):
        self.B.PKG.clear(); self.assertTrue(self.B.packaged(os.path.realpath("/bin/sh"))); p = os.path.join(self.d, "x"); Path(p).write_text("x"); self.assertFalse(self.B.packaged(p))
    def test_an_update_reloads_the_list(self):
        B = self.B; n = []; B.pkg_stamp = lambda: (1,); B.PKG_STAMP[:] = [(1,), 0]; B.load_packages = lambda: n.append(1)
        B.reload_packages(); self.assertEqual(n, []); B.PKG_STAMP[0] = (0,); B.reload_packages(); self.assertEqual(n, [1])
    def test_a_busy_program_alone_is_never_frozen(self):
        B = self.B
        def score(exe):
            n = [0]; got = []
            def sleep(s):
                n[0] += 1
                if n[0] > 60: raise KeyboardInterrupt
            i = self.info(exe=exe, ident=exe, inline=False, base="x", trusted=False)
            with mock.patch.multiple(B, pinfo=lambda p: i, protected=lambda i: False, responsible=lambda p: (i, i), demand=lambda p: None, stat_of=lambda p: ("x", 1, 0, n[0] * 5 * B.HZ, 1), sig=lambda *a, **k: got.append(k.get("once"))), \
                    mock.patch.object(B.os, "listdir", lambda p: ["5"]), mock.patch.object(B.time, "sleep", sleep), self.assertRaises(KeyboardInterrupt): B.cpu_loop()
            return set(got)
        self.assertEqual(score("/home/a/game/game"), {"cpu"}); self.assertEqual(score("/dev/shm/miner"), {None})
    def test_resume_covers_the_helpers(self):
        B = self.B; B.unfreeze = lambda f: 2
        with B.State() as st: st["frozen"]["5"] = {"name": "x", "ident": "x", "start": 1, "pids": [[5, 1, ""], [6, 2, ""]]}
        B.cmd_resume(5)
        with B.State(write=False) as st: self.assertEqual(st["resumed"], {"5": 1, "6": 2})


if __name__ == "__main__": unittest.main()
