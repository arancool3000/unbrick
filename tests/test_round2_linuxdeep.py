#!/usr/bin/env python3
"""Second round: the Linux guards and the repair-from-outside tools. Temp folders, disk image files and stand-in commands only."""
import os, re, shutil, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock
sys.dont_write_bytecode = True; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_audit_linux as A
SF, Box, load = A.SF, A.Box, A.load
os.environ["PATH"] += ":/usr/sbin:/sbin"
def have(*c): return all(map(shutil.which, c))


class Guard(unittest.TestCase):
    PTS, CONSOLE = 136 << 8 | 3, 4 << 8 | 1
    def setUp(self):
        B = self.B = load("behaviour"); self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d, True); self.said = []; self.stopped = []
        B.STATE_DIR = self.d; B.STATE = os.path.join(self.d, "b.json"); B.say = self.said.append
        B.stop_tree = lambda p: self.stopped.append(p) or [p]; B.net_block = lambda r, p: {"how": "blocked"}; B.catch_keys = lambda s: None; B.take_snapshots = lambda: []
        B.stat_of = lambda p: ("x", 1, 0, 0, 1); B.protected = lambda i: False; B.warn_everyone = lambda m: None; B.routes = lambda: []
        B.Engine.start_copies = lambda e: None; B.Engine.do_lockdown = lambda e, why: self.said.append("ALERT LOCKDOWN: " + why)
    def info(self, tty, pid=5, ident="/home/bo/Downloads/setup.run"):
        return dict(pid=pid, startticks=1, ident=ident, name=os.path.basename(ident), uid=0, cmd=[ident], inline=False, exe=ident, deleted=False, base=os.path.basename(ident), tty=tty)
    SETUP = [(20, "was started from a temporary or Downloads folder", "launch", "launch"), (20, "connected to the internet the first time it ran", "net", "net"),
             (45, "added itself to start-up (a systemd service)", "persist", "persist:systemd"), (45, "added itself to start-up (a scheduled job)", "persist", "persist:cron")]
    def play(self, tty, steps):
        self.said.clear(); self.stopped.clear(); e = self.B.Engine(); i = self.info(tty)
        for s in steps: e.handle(i, *s)
        return bool(self.stopped)
    def test_an_installer_typed_in_a_terminal_is_not_frozen(self):
        self.assertFalse(self.play(self.PTS, self.SETUP)); self.assertEqual(len(self.said), 1); self.assertRegex(self.said[0], r"^WARNING 'setup.run' was started .*that's normal")
        with self.B.State(write=False) as st: self.assertEqual([i["stage"] for i in st["incidents"]], ["NOTED"])
    def test_the_same_with_nobody_there_is_frozen(self):
        for tty in (0, self.CONSOLE): self.assertTrue(self.play(tty, self.SETUP)); self.assertTrue(any("froze '" in t for t in self.said))
    def test_real_harm_is_frozen_even_from_a_terminal(self):
        for harm in ((50, "read saved browser passwords", "cred", "cred:x"), (60, "added itself", "persist", "persist:preload"), (45, "a login key", "persist", "persist:sshkey"), (40, "clipboard", "clip", "clip1"), (35, "deleted", "launch", "deleted")):
            self.assertTrue(self.play(self.PTS, self.SETUP + [harm]), harm)
        self.assertTrue(self.play(self.PTS, [(12, "rewrote files", "encrypt", f"enc:{n}") for n in range(8)]))
    def test_after_an_attack_nobody_gets_the_benefit_of_the_doubt(self):
        e = self.B.Engine(); e.handle(self.info(0), 90, "rewrote files", "encrypt", "enc:1"); self.assertEqual(self.stopped, [5])
        for s in self.SETUP: e.handle(self.info(self.PTS, 6, "/tmp/other"), *s)
        self.assertIn(6, self.stopped); self.assertTrue(any("LOCKDOWN" in t for t in self.said))
    def test_big_files_stay_open_to_an_installer_but_not_to_ransomware(self):
        B = self.B; p = os.path.join(self.d, "setup.run"); Path(p).write_bytes(b"x" * 5000); B.HOMES = [os.path.realpath(self.d)]; B.MAX_COPY = 1000; g = object.__new__(B.PermGuard); g.denied = 0
        for tty, steps, want in ((0, self.SETUP[:3], B.FAN_ALLOW), (0, [(60, "rewrote files", "encrypt", "enc:1")], B.FAN_DENY)):
            B.ENGINE = B.Engine(); [B.ENGINE.handle(self.info(tty), *s) for s in steps]; fd = os.open(p, os.O_RDONLY)
            try: self.assertEqual(g.copy(fd, 5), want)
            finally: os.close(fd)
    def test_unbricks_own_tools_are_not_suspects(self):
        B = self.B; ch = [dict(self.info(0), pid=9, trusted=False), dict(self.info(0), pid=8, trusted=False)]; B.chain_of = lambda p: ch
        self.assertEqual(B.responsible(9)[0]["pid"], 9); B.APP.add(8); self.assertIsNone(B.responsible(9))
    def test_a_game_is_not_a_miner(self):
        B = self.B; self.assertTrue(B.in_use({"tty": self.PTS, "pid": 1})); self.assertFalse(B.in_use({"tty": 0, "pid": 10 ** 9}))
        real = open
        with mock.patch.object(B, "open", lambda p, *a, **k: real(os.path.join(self.d, "maps"), *a, **k), create=True):
            Path(self.d, "maps").write_text("7f /usr/lib/libwayland-client.so.0.22\n"); self.assertTrue(B.in_use({"tty": 0, "pid": 1}))
            Path(self.d, "maps").write_text("7f /home/bo/.cache/xmrig\n7f /usr/lib/libc.so.6\n"); self.assertFalse(B.in_use({"tty": 0, "pid": 1}))
    def test_fedora_updates_are_noticed(self):
        B = self.B; p = os.path.join(self.d, "sshd"); Path(p).write_text("old"); now = [1000.0]; rows = [f"500 {p}\n500 /usr/bin/other\n"]; B.PKG.clear(); B.PKG_STAMP[:] = [None, 0]
        B.run = lambda c, timeout=0: subprocess.CompletedProcess(c, 0, rows[0], "")
        with mock.patch("glob.glob", lambda p: []), mock.patch.object(B.shutil, "which", lambda c: "/usr/bin/rpm"), mock.patch.object(B.time, "time", lambda: now[0]):
            B.load_packages(); self.assertEqual(B.PKG[p], 1000.0)
            now[0] = 9000.0; rows[0] = f"8990 {p}\n500 /usr/bin/other\n"; B.load_packages(); self.assertEqual((B.PKG[p], B.PKG["/usr/bin/other"]), (9000.0, 1000.0))
    def test_an_update_only_reads_what_changed(self):
        B = self.B; f = os.path.join(self.d, "a.list"); Path(f).write_text("/usr/bin/a\n"); B.PKG.clear(); B.PKG_STAMP[:] = [None, 0]; real = open; n = []
        def op(p, *a, **k): n.append(p); return real(p, *a, **k)
        with mock.patch("glob.glob", lambda p: [f] if p.endswith(".list") else []), mock.patch.object(B, "open", op, create=True):
            B.load_packages(); self.assertIn("/usr/bin/a", B.PKG); k = n.count(f); B.PKG_STAMP[1] = time.time() + 100
            with mock.patch.object(B.time, "time", lambda: B.PKG_STAMP[1] + 100): B.load_packages()
            self.assertEqual(n.count(f), k)
    def test_commands_can_be_pasted(self):
        self.assertIn(str(SF / "behaviour.py"), self.B.ME); body = (SF / "behaviour.py").read_text().split('"""', 2)[2]; self.assertNotIn("sudo python3 behaviour.py", body)


class LiveRepair(unittest.TestCase):
    def go(self, rc, out="x"):
        L = load("live"); said = []; ran = []; L.say = said.append
        def run(c, timeout=0, **k): ran.append(c); return subprocess.CompletedProcess(c, rc if c[0] == "e2fsck" else 0, out if c[0] == "e2fsck" else "", "")
        L.run = run
        class P: stdout = ["EXT4-fs error (device sdz9): bad\n"]
        with mock.patch.object(L.subprocess, "Popen", lambda *a, **k: P()): L.kernel()
        self.assertFalse([c for c in ran if c[0] == "e2fsck" and "-y" in c]); return said[-1]
    def test_only_repairs_that_lose_nothing(self):
        self.assertTrue(self.go(1).startswith("FIXED")); self.assertIn("left as it is", self.go(4)); self.assertIn("left as it is", self.go(1, ""))      # "" is a check that never ran
    def test_a_scanner_that_dies_is_said(self):
        L = load("live"); said = []; L.say = said.append; L.clam = lambda: ("clamscan", {}); L.enough_memory = lambda db: True; f = tempfile.NamedTemporaryFile(); self.addCleanup(f.close)
        for rc in (-9, 1): L.WARNED.clear(); said.clear(); L.run = lambda c, **k: subprocess.CompletedProcess(c, rc, "", ""); L.scan_batch([f.name]); self.assertIn("not virus-checked", said[0])


class BigRepair(Box):
    SRC = (SF / "offline-repair.sh").read_text()
    def cut(self, a, b): return self.SRC[self.SRC.index(a):self.SRC.index(b, self.SRC.index(a))]
    def go(self, dev, tail="", stamp="2026-01-02_030405"):
        code = f'''MODE=auto; STICK="{self.d}/stick"; RDIR=$STICK; STAMP={stamp}; WORK="{self.d}"; LOG="{self.d}/log"; SELF="$STICK/ScanAndFix/offline-repair.sh"; SUMMARY=""
          say(){{ echo "$*"; }}; quiet(){{ echo "REP $*"; }}; done_(){{ SUMMARY="$SUMMARY|$*"; }}; logrun(){{ "$@" >>"$LOG" 2>&1; }}; disk_failing(){{ false; }}; asleep(){{ false; }}
          ''' + self.cut("undo_last() {", 'if [ "${1:-}" = undo ]').replace("/tmp/unbrick-undo", f"{self.d}/ram") + self.cut('NOTOUCH=" "', "for dev in $LIST; do\n  t=").replace("/tmp/unbrick-undo", f"{self.d}/ram") + self.cut("next_step() {", "NEXT=")
        return self.sh(code + (tail or f'check_fs "{dev}" ext4; echo "SUM $SUMMARY"; echo "NEXT $(next_step)"; echo "KEEP $NOTOUCH"')).stdout
    @unittest.skipUnless(have("mkfs.ext4", "debugfs", "e2fsck", "e2undo", "blkid"), "needs e2fsprogs")
    def test_a_real_broken_disk_is_repaired_and_can_be_put_back(self):
        (self.d / "bin/e2fsck").unlink(); t = tempfile.mkdtemp(prefix="unbrick-r2-"); self.addCleanup(shutil.rmtree, t, True); img = Path(t, "t.img"); q = dict(capture_output=True, check=False)
        with open(img, "wb") as f: f.truncate(40 << 20)
        subprocess.run(["mkfs.ext4", "-q", "-F", "-b", "4096", img], **q); (self.d / "f").write_text("hello" * 200)
        (self.d / "cmds").write_text("".join(f"mkdir d{i}\n" + "".join(f"write {self.d}/f d{i}/f{j}\n" for j in range(9)) for i in range(9)).replace(str(self.d) + "/f ", '"' + str(self.d) + '/f" '))
        subprocess.run(["debugfs", "-w", "-f", self.d / "cmds", img], **q)
        t = subprocess.run(["dumpe2fs", img], capture_output=True, text=True).stdout; at = int(re.search(r"Inode table at (\d+)", t).group(1))
        with open(img, "r+b") as f: f.seek((at + 1) * 4096); f.write(bytes(range(1, 256)) * 32)
        out = self.go(img); self.assertIn("repaired, but", out); self.assertEqual(subprocess.run(["e2fsck", "-fn", img], **q).returncode, 0, out)
        u = list((self.d / "stick/Undo/offline-repair/2026-01-02_030405").glob("*.e2undo")); self.assertEqual(len(u), 1); fixed = img.read_bytes()
        uuid = subprocess.run(["blkid", "-p", "-o", "value", "-s", "UUID", img], capture_output=True, text=True).stdout.strip(); self.assertTrue(uuid)
        self.stub("blkid", f'case "$*" in "-o device -t UUID={uuid}") echo "{img}";; esac'); undo = 'findmnt(){ false; }; undo_last; echo "RC $?"'
        self.assertIn("RC 0", self.go(img, undo)); self.assertNotEqual(img.read_bytes(), fixed); self.assertNotEqual(subprocess.run(["e2fsck", "-fn", img], **q).returncode, 0)      # damaged again, as it was
        self.assertIn("Nothing to undo", self.go(img, undo))
    def test_a_check_that_gives_up_half_way_still_means_repair(self):
        self.stub("e2fsck", 'case "$*" in *-n*) exit ${N:-12};; *) exit 1;; esac'); self.assertIn("repaired", self.go("sdz1")); self.assertIn("e2fsck -f -p", self.calls())
        (self.d / "calls.txt").unlink(); self.stub("e2fsck", "exit 8"); self.assertIn("could not be checked", self.go("sdz1")); self.assertNotIn("-f -p", self.calls())
    def test_no_room_for_a_way_back_no_big_repair(self):
        self.stub("e2fsck", "exit 4"); self.stub("df", 'echo h; echo "x 1 1 9 1% /"'); out = self.go("sdz1"); self.assertNotIn("-y", self.calls()); self.assertIn("no room on the stick", out); self.assertIn("NEXT Copy your files off", out)
    def test_a_repair_that_ran_out_of_room_is_finished(self):
        self.stub("e2fsck", 'case "$*" in *-z*) while [ "$1" != -z ]; do shift; done; echo x >"$2"; exit 9;; *-y*) exit 1;; *) exit 4;; esac'); out = self.go("sdz1"); self.assertIn("sdz1: repaired", out); self.assertNotIn("put it back", out)
        self.assertEqual(list((self.d / "stick").rglob("*.e2undo")), [])
    def test_a_disk_that_lost_a_lot_is_left_alone(self):
        self.stub("e2fsck", '''case "$*" in *-y*) for i in $(seq 1 205); do echo "Entry 'f$i' in /d (12) has deleted/unused inode 7.  Clear? yes"; done; exit 1;; *) exit 4;; esac''')
        out = self.go("sdz1"); self.assertIn("KEEP  sdz1", out); self.assertIn("Look at your files", out); self.assertIn("undo", out.split("NEXT")[1])
    def test_one_next_step_the_most_urgent_first(self):
        ns = lambda s, m="auto": self.go("x", f"MODE={m}; SUMMARY='{s}'; next_step").strip()
        self.assertIn("failing disk before", ns("a: repair incomplete|A disk is failing: copy")); self.assertIn("internet", ns('GRUB menu still broken|Fast Startup'))
        self.assertIn("run this again and choose to repair", ns("a has file system errors", "scan")); self.assertIn("start the computer normally", ns("  - Nothing needed repairing"))
        for s in ("", "a: repair incomplete", "Fast Startup", "is locked with BitLocker"): self.assertEqual(len(ns(s).splitlines()), 1)


class Windows(A.WinRecover):
    def setUp(self): super().setUp(); self.efi = self.d / "efi"; (self.efi / "efivars").mkdir(parents=True)
    def go(self, action, code="", stdin=None):
        real = Path.read_text; efi = f'"{self.efi}"'
        with mock.patch.object(Path, "read_text", lambda p, *a, **k: real(p, *a, **k).replace("/sys/firmware/efi", efi)): return super().go(action, code, stdin)
    def test_a_half_installed_update_is_only_looked_at(self):
        out = self.go("updates", self.FAKE); self.assertEqual(self.p.read_text(), "P"); self.assertIn("ntfs-3g -o ro", self.calls()); self.assertNotIn("-o rw", self.calls())
        self.assertIn("half installed", out); self.assertIn("revertpendingactions", out); self.assertNotIn("FIXED", out)
        os.rename(self.p, str(self.p) + ".unbrick-20260101-000000"); self.assertIn("Undo the last change", self.go("updates", self.FAKE))
    def startup(self, old, ex=True, dbx=b"", bcd=b"regf"):
        for x in ("w/Windows/Boot", "e/EFI"): shutil.rmtree(self.d / x, True)
        src = self.d / "w/Windows/Boot/EFI"; src.mkdir(parents=True); (src / "bootmgfw.efi").write_bytes(b"signed 2011"); (src / "bootmgr.efi").write_bytes(b"mgr 2011")
        if ex: e = self.d / "w/Windows/Boot/EFI_EX"; e.mkdir(); (e / "bootmgfw_EX.efi").write_bytes(b"signed Windows UEFI CA 2023 fresh"); (e / "bootmgr_EX.efi").write_bytes(b"mgr 2023")
        dst = self.d / "e/EFI/Microsoft/Boot"; dst.mkdir(parents=True); (dst / "BCD").write_bytes(bcd); (self.efi / "efivars/dbx-1").write_bytes(dbx)
        if old: (dst / "bootmgfw.efi").write_bytes(old)
        self.stub("efibootmgr", "echo 'Boot0000* Windows Boot Manager'"); out = self.go("startup", self.FAKE); return (dst / "bootmgfw.efi").read_bytes(), (dst / "bootmgr.efi").read_bytes(), out
    def test_the_start_file_matches_what_the_pc_accepts(self):
        self.assertEqual(self.startup(b"broken")[:2], (b"signed 2011", b"mgr 2011")); new = b"signed Windows UEFI CA 2023"
        self.assertEqual(self.startup(new)[:2], (new + b" fresh", b"mgr 2023")); self.assertEqual(self.startup(new, ex=False)[0], new)
        self.assertEqual(self.startup(None, dbx=b"Microsoft Windows Production PCA 2011")[0], new + b" fresh")
    def test_missing_settings_are_the_last_word(self):
        self.assertIn("WARNING Windows still can't start", self.startup(b"x", bcd=b"")[2].splitlines()[-2]); self.assertIn("start the PC", self.startup(b"x")[2].splitlines()[-1])
    def test_new_drivers_go_by_when_they_were_installed(self):
        s = self.d / "w/Windows/System32"; (s / "drivers").mkdir(parents=True); (s / "config").mkdir(); (s / "config/SYSTEM").write_text("h"); r = s / "DriverStore/FileRepository/nv_disp.inf_amd64_1"; r.mkdir(parents=True)
        for f in (s / "drivers/newfw.SYS", s / "drivers/disk.sys", r / "nvlddmkm.sys"): f.write_text("x"); os.utime(f, (1.6e9, 1.6e9))       # built in 2020, installed now
        out = self.go("drivers", self.FAKE, ""); self.assertIn(") newfw ", out); self.assertIn(") nvlddmkm ", out); self.assertNotIn("disk ", out)
        os.utime(s / "config/SYSTEM", (time.time() + 9 * 86400,) * 2); self.assertIn("No drivers were added", self.go("drivers", self.FAKE, ""))


for n in dir(A.WinRecover):      # only its helpers are wanted here, its own tests run in their own file
    if n.startswith("test_"): setattr(Windows, n, None)


class Recover(Box):
    def test_finds_typos_quickly_and_ends(self):
        shutil.copy(SF / "recover.sh", self.d / "stick/ScanAndFix/"); self.stub("lsblk", 'case "$3" in /dev/null) echo "/dev/sdb disk";; *) echo "/dev/sda disk";; esac'); self.stub("sudo", '"$@"')
        self.stub("photorec", 'd="${3%/f}/f.1"; mkdir -p "$d"; echo "our holliday bugdet" >"$d/f1.txt"; echo nothing here >"$d/f2.txt"'); t = time.time()
        out = self.sh(f'bash "{self.d}/stick/ScanAndFix/recover.sh"', RS_DEV="/dev/null", RS_QUERY="holiday budget").stdout
        self.assertIn("Recovered 2 files", out); self.assertRegex(out, r"8\d\.\d%  .*f1\.txt"); self.assertNotIn("f2.txt", out); self.assertLess(time.time() - t, 20)      # the ticker doesn't keep the window waiting


class Migrate(Box):
    def go(self, label="dos", fstab="PARTUUID=aaaa-02 / ext4 defaults 0 1\n", cmdline="root=PARTUUID=aaaa-02\n", fsck=0, lose=""):
        for x in ("boot", "root", "tmp"): shutil.rmtree(self.d / x, True); (self.d / x).mkdir()
        (self.d / "root/etc").mkdir(); (self.d / "root/etc/fstab").write_text(fstab); [(self.d / f"root/f{i}").write_text("x") for i in range(60)]
        if cmdline is None: (self.d / "root/boot/grub").mkdir(parents=True); (self.d / "root/boot/grub/grub.cfg").write_text("x"); (self.d / "boot/x").write_text("x")
        else: (self.d / "boot/cmdline.txt").write_text(cmdline)
        self.stub("sfdisk", f'''case "$1" in -d) printf 'label: {label}\\nlabel-id: 0xaaaa\\n\\n/dev/src1 : start= 1, size= 5, type=c\\n/dev/src2 : start= 9, size= 5, type=5\\n/dev/src5 : start= 10, size= 5, type=83\\n';; --disk-id) echo 0xaaaa;; *) cat >/dev/null;; esac''')
        self.stub("lsblk", 'case "$*" in *TYPE*src1|*FSTYPE*dst1) echo vfat;; *FSTYPE*[52]) echo ext4;; *dno*TYPE*) echo disk;; *" SIZE "*) echo 9; echo 9;; esac')
        self.stub("findmnt", f'case "$*" in *src1) echo "{self.d}/boot";; *src5) echo "{self.d}/root";; *) echo /dev/src5;; esac'); self.stub("blockdev", "echo 99999999")
        self.stub("rsync", f'a=("$@"); s=${{a[-2]}}; d=${{a[-1]}}; cp -a "$s." "$d"; {lose}'); self.stub("e2fsck", f"exit {fsck}"); [self.stub(c) for c in ("mkfs.vfat", "mkfs.ext4", "partprobe", "sleep", "sync")]; self.stub("mktemp", f'mkdir -p "{self.d}/tmp/m"; echo "{self.d}/tmp/m"')
        t = (SF / "live-migrate.sh").read_text().replace('[ "$(id -u)" = 0 ]', "true").replace('[ -b "$DST" ]', "true"); (self.d / "lm.sh").write_text(t); (self.d / "calls.txt").write_text("")
        r = self.sh(f'printf "MIGRATE\\nn\\n" | bash "{self.d}/lm.sh" /dev/dst', SRC_DISK="/dev/src"); return r.returncode, r.stdout
    def test_a_pi_card_with_gaps_in_its_numbers(self):
        rc, out = self.go(); self.assertEqual(rc, 0, out); self.assertIn("partition 5", out); self.assertNotIn("dst2", self.calls()); last = out.strip().splitlines()[-1]; self.assertIn("Done.", last)
        new = (self.d / "tmp/m/1/cmdline.txt").read_text(); self.assertNotIn("aaaa", new); self.assertRegex(new, r"root=PARTUUID=[0-9a-f]{8}-02")
    def test_a_disk_it_cannot_copy_is_refused_before_anything(self):
        rc, out = self.go(label="gpt"); self.assertEqual(rc, 1); self.assertIn("Nothing was changed", out); self.assertNotIn("Type MIGRATE", out); self.assertNotIn("mkfs", self.calls())
    def test_labels_instead_of_ids_do_not_end_it_silently(self):
        rc, out = self.go("dos", "LABEL=writable / ext4 defaults 0 1\n", "root=LABEL=writable\n"); self.assertEqual(rc, 0, out); self.assertIn("Done.", out)
    def test_a_bad_copy_is_never_called_done(self):
        for k in (dict(fsck=4), dict(lose='rm -f "$d"f[1-9]*')): rc, out = self.go(**k); self.assertEqual(rc, 1); self.assertIn("NOT READY", out); self.assertNotIn("Done.", out)
        rc, out = self.go(cmdline=None); self.assertEqual(rc, 1); self.assertIn("won't start by itself", out); self.assertNotIn("Done.", out)


if __name__ == "__main__": unittest.main()
