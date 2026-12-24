#!/usr/bin/env python3
"""Round two, locks: encrypted disks, unlocking files, forgotten passwords, the stick's memory and its status light.
Invented data, temp folders and stand-in system tools only.   python3 -m unittest tests.test_round2_locks"""
import io, os, plistlib, shutil, subprocess, sys, tempfile, types, unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

SF = Path(__file__).resolve().parents[1] / "ScanAndFix"
sys.path.insert(0, str(SF))
import brain as B, encryption as E, learnhw as L, passwordhelp as H, unlock as U

LINUX = sys.platform.startswith("linux")
PWSH = shutil.which("pwsh")


class Temp(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.d = Path(t.name)


class Status(Temp):
    """"Encrypted disks" in the app: never "none found" when it couldn't look, one line per disk, one clear last line."""
    def go(self, os_name, run, *args):
        out, err, real = io.StringIO(), io.StringIO(), E.status
        with mock.patch.object(E, "OS", os_name), mock.patch.object(E, "STICK", str(self.d)), mock.patch.object(E, "status", lambda v=None: real(v, run, lambda *a: None, os_name)), redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(E.main(["status", *args]), 0)
        self.assertEqual(err.getvalue(), "")            # the app shows a tool's stderr on its page
        return out.getvalue().splitlines()

    def test_windows_answers_from_the_app(self):
        seen = []
        def exe(cmd, *a): seen.append(cmd); return 0, b"C: BitLocker, unlocked, has a recovery key\r\nWorking as normal.\r\n", ""
        with mock.patch.object(E, "_exec", exe): out = self.go("Windows", None)
        self.assertEqual(out[1:], ["C: BitLocker, unlocked, has a recovery key", "Working as normal."])
        self.assertIn("-Status", seen[0])
        with mock.patch.object(E, "_exec", lambda *a: (1, b"", "x")): self.assertIn("Couldn't check", self.go("Windows", None)[-1])

    def test_no_answer_is_not_none_found(self):
        for o in ("Darwin", "Linux"):
            self.assertIn("Couldn't check", self.go(o, lambda *a, **k: (1, "", "denied"))[-1])
        self.assertIn("diskutil failed", (self.d / "Reports/details/encryption.log").read_text())

    def mac(self, vols, root=None):
        pl = lambda x: (0, plistlib.dumps(x).decode(), "")
        def run(c, **k):
            if c[1:3] == ["apfs", "list"]: return pl({"Containers": [{"Volumes": vols}]})
            v = next((x for x in vols if x["DeviceIdentifier"] == c[-1]), root)
            return pl({"FilesystemType": "apfs", **v}) if v else (1, "", "")
        return self.go("Darwin", run)

    def test_a_mac_disk_is_listed_once_by_its_own_name(self):
        v = lambda i, n, r, **k: dict(DeviceIdentifier=i, Name=n, Roles=r, FileVault=True, Locked=False, **k)
        own = [v("disk3s1", "Macintosh HD", ["System"]), v("disk3s5", "Data", ["Data"]), v("disk3s6", "VM", ["VM"]), v("disk3s2", "Preboot", ["Preboot"])]
        out = self.mac(own)
        self.assertEqual(out[1], "Macintosh HD (/dev/disk3s5): FileVault, unlocked"); self.assertEqual(len(out), 3)
        out = self.mac(own + [dict(v("disk5s1", "Backup", []), Locked=True)])
        self.assertIn("Backup (/dev/disk5s1): FileVault, locked", out); self.assertIn("files are safe", out[-1])
        self.assertEqual(self.mac([], dict(DeviceIdentifier="disk1s1", FileVault=False, Locked=False))[-1], "No encrypted disks found.")
        old = self.mac([], dict(DeviceIdentifier="disk1", FilesystemType="hfs", CoreStorageEncrypted=True, MountPoint="/"))
        self.assertIn("FileVault, unlocked", old[1])     # an older Mac

    def linux(self, c, **k):
        if c[0] == "lsblk" and "-s" in c: return 0, "sda3 part crypto_LUKS\nsda disk \n", ""
        if c[0] == "lsblk" and c[-1] == "/dev/sda3": return 0, "sda3 part\nluks-1 crypt\n", ""
        if c[0] == "lsblk": return 0, "sda disk \nsda3 part crypto_LUKS\nvg-home lvm crypto_LUKS\n", ""
        return 1, "", "permission denied"

    def test_linux_without_admin_rights_and_on_lvm(self):
        out = self.go("Linux", self.linux)
        self.assertEqual(out[1], "/dev/sda3: LUKS encryption, unlocked"); self.assertTrue(out[2].startswith("/dev/mapper/vg-home: LUKS encryption, "))

    def test_encrypted_partition_that_cannot_be_read_stops_a_boot_change(self):
        def run(c, **k):
            if c[0] == "lsblk": return 0, "sda disk \nsda3 part crypto_LUKS\n", ""
            if c[0] == "blkid" and c[-1] == "/dev/sda": return 0, "PTTYPE=gpt\n", ""
            return 1, "", "I/O error"
        with mock.patch.object(E, "STICK", str(self.d)):
            g = E.encryption_gate("/dev/sda", "boot", mode="auto", run=run, read=lambda *a: None, os_name="Linux")
        self.assertEqual(g.verdict, E.SKIP)

    def test_log_takes_any_letters(self):
        with mock.patch.object(E, "STICK", str(self.d)): E._log("caf\udce9 \ufffd")
        self.assertIn("caf", (self.d / "Reports/details/encryption.log").read_text(encoding="utf-8"))


@unittest.skipUnless(PWSH, "PowerShell")
class Windows(Temp):
    def test_status_and_gate(self):
        (self.d / "t.ps1").write_text(r"""
. '%s'
function Get-UbVeraCryptSystem { $false }
function Get-CimInstance { [pscustomobject]@{ DriveType = 3; DeviceID = 'C:' }; [pscustomobject]@{ DriveType = 2; DeviceID = 'E:' } }
function Get-UbBitLockerState($v) { if ($v -like 'E*') { return [pscustomobject]@{ Encrypted = $false; Locked = $null; Source = 'none' } }
  [pscustomobject]@{ Encrypted = $a[0]; Locked = $a[1]; Protection = $a[2]; HasRecovery = $a[3]; Source = $a[4]; OsVolume = $true; RecoveryIds = @('{ABCDEF12-1}'); HasTpm = $true } }
function Test-UbKeyBackedUp { 'unknown' }
foreach ($a in ($false,$null,'unknown',$null,'none'), ($false,$false,'off',$false,'cim'), ($true,$false,'on',$true,'cim'), ($true,$false,'on',$false,'cim'), ($true,$false,'off',$false,'cim'), ($true,$true,'unknown',$true,'cim')) {
  $r = @(Get-EncryptionStatus); "$($r.Count)|$(Get-EncryptionSummary $r)" }
$a = $true,$false,'unknown',$true,'cim'; "gate|" + (Invoke-EncryptionGate -Volume C: -RepairKind boot -Mode auto -Quiet).Verdict
""" % (SF / "encryption.ps1"))
        r = subprocess.run([PWSH, "-NoProfile", "-File", str(self.d / "t.ps1")], capture_output=True, text=True, timeout=60)
        out = r.stdout.splitlines()
        self.assertEqual(len(out), 7, r.stdout + r.stderr)
        for line, want in zip(out, ("1|Not every drive could be checked", "0|No encrypted drives", "1|Working as normal", "1|C: has no recovery key",
                                    "1|BitLocker is paused", "1|A locked drive is not a fault", "gate|skip")): self.assertTrue(line.startswith(want), line)


@unittest.skipUnless(LINUX, "Linux")
class GateWithoutPython(Temp):
    def gate(self, kind, typ, dump=""):
        b = self.d / "bin"; s = self.d / "stick/ScanAndFix"; shutil.rmtree(self.d / "stick", ignore_errors=True); shutil.rmtree(b, ignore_errors=True)
        b.mkdir(); s.mkdir(parents=True); shutil.copy(SF / "encryption-gate.sh", s)
        for t in ("bash", "dirname", "basename", "uname", "awk", "tr", "date", "mkdir", "grep", "ls", "rm", "cat", "sed", "tail"): os.symlink(shutil.which(t, path="/usr/bin:/bin"), b / t)
        for n, t in {"chmod": "exit 1",                                                 # a FAT stick refuses chmod
                     "lsblk": f'case "$*" in *-p*/dev/zz) printf "/dev/zz disk \\n/dev/zz1 part vfat\\n/dev/zz2 part {typ}\\n";; *) echo "zz2 part";; esac',
                     "blkid": f'case "$*" in *"TYPE /dev/zz2") echo "{typ}";; *"UUID /dev/zz2") echo aa-1;; esac',
                     "cryptsetup": f'case $1 in luksDump) echo "{dump}";; *) echo header > "$4";; esac'}.items():
            (b / n).write_text("#!/bin/bash\n" + t + "\n"); (b / n).chmod(0o755)
        r = subprocess.run([str(b / "bash"), str(s / "encryption-gate.sh"), "/dev/zz", kind], capture_output=True, text=True, env={"PATH": str(b), "MODE": "auto"})
        return r.returncode, r.stdout, list((self.d / "stick").glob("Backups/encryption/*.img"))

    def test_whole_disk_means_its_partitions_too(self):
        self.assertEqual(self.gate("boot", "BitLocker")[0], 10)
        self.assertEqual(self.gate("firmware", "crypto_LUKS", "systemd-tpm2")[0], 10)
        self.assertEqual(self.gate("disk", "crypto_LUKS")[0], 10)
        self.assertEqual(self.gate("boot", "ext4")[:2], (0, "/dev/zz\n"))
        rc, out, copies = self.gate("boot", "crypto_LUKS")
        self.assertEqual((rc, out.splitlines()[-1], len(copies)), (0, "/dev/zz", 1), out)


class Unlock(Temp):
    KINDS = {"a.mov": b"\0\0\0\x14ftypqt  ", "b.mp4": b"\0\0\0\x20ftypisom", "c.doc": bytes.fromhex("d0cf11e0a1b11ae1"), "d.wav": b"RIFF\x24\x10\0\0WAVE",
             "e.tif": b"II*\0\x08\0\0\0", "f.rar": b"Rar!\x1a\x07\x01\0", "g.flac": b"fLaC\0\0\0\x22"}

    def test_common_files_come_back_and_the_list_stays_short(self):
        st, h = self.d / "stick", self.d / "home"; (st / "Vault/pc").mkdir(parents=True); h.mkdir(); key = os.urandom(32)
        lock = lambda name, b, end=".locked": (h / (name + end)).write_bytes(U.xor(b, key))
        org = b"%PDF-1.4" + os.urandom(4000); (st / "Vault/pc/x.pdf").write_bytes(org); lock("x.pdf", org)
        want = {n: b + os.urandom(3000) for n, b in self.KINDS.items()}
        want["letter.txt"] = ("\u041f\u0440\u0438\u0432\u0435\u0442, \u043a\u0430\u043a \u0434\u0435\u043b\u0430? " * 400).encode()
        for n, b in want.items(): lock(n, b)
        db = b"SQLite format 3\0" + os.urandom(900); (st / "Vault/pc/books.db").write_bytes(db); lock("books.db", db, ".enc")
        for i in range(40): lock(f"n{i}.txt", b"hello there\n" * 50)
        lock("junk.xyz", os.urandom(4000)); (h / "yarn.lock").write_text("mine")
        r = subprocess.run([sys.executable, "-B", str(SF / "unlock.py"), str(st), str(h)], capture_output=True, text=True, timeout=25)
        for n, b in {**want, "books.db": db}.items(): self.assertEqual((h / n).read_bytes(), b, n)
        self.assertTrue((h / "junk.xyz.locked").exists() and not (h / "junk.xyz").exists() and (h / "yarn.lock").exists())
        out = r.stdout.splitlines(); self.assertLess(len(out), 20)
        self.assertIn("locked files found: 51", out[0]); self.assertIn("50 of 51 files unlocked", out[-1]); self.assertIn("nomoreransom.org", out[-1])

    def test_random_bytes_are_never_a_real_file(self):
        self.assertFalse(any(U.plausible(b"\x01" + os.urandom(n)) for n in (64, 200, 5000) for _ in range(300)))

    def test_repeating_key_is_found_exactly(self):
        for n in (1, 7, 33, 64):
            k = os.urandom(n - 1) + b"\x01"; ks = (k * 300)[:n * 5 + 3]
            self.assertEqual(U.xor_period(ks), next(ks[:p] for p in range(1, n + 1) if ks[:-p] == ks[p:]))
            self.assertIsNone(U.xor_period(ks[:-1] + bytes([ks[-1] ^ 1])))


class Memory(Temp):
    def test_no_secrets_are_kept(self):
        key = "-".join(["111111"] * 8)
        for c in ("nmcli dev wifi connect HomeNet password hunter22", "echo hunter22 | sudo -S reboot", f"manage-bde -unlock C: -RecoveryPassword {key}", "mount -o password=hunter22 //nas/x /mnt"):
            for blocked in ({}, {"redact": None}):
                with mock.patch.dict(sys.modules, blocked): s = L.private(c, True)
                self.assertNotIn("hunter22", s); self.assertNotIn("111111-111111", s); self.assertNotIn("HomeNet", s)
        self.assertEqual(L.private("fsck.ext4 -f -y /dev/sda2", True), "fsck.ext4 -f -y /dev/sda2")

    def test_the_persons_name_goes_when_run_as_administrator(self):
        L._me.cache_clear(); self.addCleanup(L._me.cache_clear)
        with mock.patch.dict(os.environ, {"UNBRICK_HOME": "/home/marysmith/"}): self.assertEqual(L.anon("unit for marysmith failed"), "unit for USER failed")

    def test_nothing_alike_answers_at_once(self):
        r = self.d / "r.txt"; r.write_text("WARNING: nginx service failed\n")
        with mock.patch.object(L, "load_cases", lambda: [{"fixed": "yes", "keys": ["printer"], "sig": []}]), mock.patch.object(L, "hardware", side_effect=AssertionError): self.assertEqual(L.cmd_recall(str(r)), 0)


class Light(unittest.TestCase):
    def test_no_serial_port_means_no_powershell(self):
        for ports, broken, asked in ((0, None, False), (0, FileNotFoundError(), False), (1, None, True), (0, PermissionError(), True)):
            reg = types.SimpleNamespace(HKEY_LOCAL_MACHINE=1, OpenKey=mock.Mock(return_value=mock.MagicMock(), side_effect=broken), QueryInfoKey=lambda k: (0, ports, 0))
            with mock.patch.dict(sys.modules, {"winreg": reg}), mock.patch.object(B, "_run", return_value="COM7\n") as run:
                self.assertEqual(B._windows_candidates(), ["COM7"] if asked else []); self.assertEqual(run.called, asked)


class Passwords(unittest.TestCase):
    def test_fits_on_a_screen_or_two(self):
        for o in ("Windows", "Darwin", "Linux"):
            out = io.StringIO()
            with mock.patch.object(H, "OS", o), mock.patch.object(H, "MODE", "scan"), redirect_stdout(out): self.assertEqual(H.main(), 0)
            lines = out.getvalue().splitlines()
            self.assertLess(len(lines), 50); self.assertLess(max(map(len, lines)), 160); self.assertIn("Next:", lines[-1])


if __name__ == "__main__":
    unittest.main()
