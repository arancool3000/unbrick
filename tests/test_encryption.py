#!/usr/bin/env python3
"""Logic tests for ScanAndFix/encryption.py with mocked command output (no real disks touched).
   python3 tests/test_encryption.py
The real LUKS test (loop device, as root, in a Linux VM) is tests/encryption-vm.sh."""
import io, json, os, plistlib, shutil, sys, tempfile, unittest
from contextlib import redirect_stdout, redirect_stderr

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ScanAndFix"))
import encryption as E

GOOD_KEY = "-".join(f"{11 * n:06d}" for n in (1234, 5678, 9012, 3456, 7890, 1111, 2222, 3333))
LUKS_PASS = "correct horse battery staple"


class FakeRun:
    """Answers commands from a table of (prefix, rc, stdout); records every call and what went to its stdin."""

    def __init__(self, table, on=None):
        self.table, self.calls, self.on = table, [], on or {}

    def __call__(self, cmd, data=None, timeout=120, secret=None, shown=None):
        self.calls.append((list(cmd), data))
        for prefix, hook in self.on.items():
            if tuple(cmd[:len(prefix)]) == prefix:
                r = hook(cmd, data)
                if r is not None: return r
        for prefix, rc, out in self.table:
            if tuple(cmd[:len(prefix)]) == prefix:
                return rc, out, "" if rc == 0 else "some raw tool error"
        return 127, "", "not installed"

    def argv_text(self):
        return " ".join(" ".join(c) for c, _ in self.calls)


class FakeTalk:
    def __init__(self, keys=(), yes=False, mode="ask"):
        self.keys, self._yes, self.mode, self.shown, self.told, self.asked = list(keys), yes, mode, [], [], []

    def show(self, lines): self.shown += list(lines)
    def key(self, prompt): return self.keys.pop(0) if self.keys else None
    def yes(self, q): self.asked.append(q); return self._yes
    def tell(self, line): self.told.append(line)


def no_read(dev, n=65536): return None


def plist(d): return plistlib.dumps(d).decode()


class Base(unittest.TestCase):
    def setUp(self):
        self.stick = tempfile.mkdtemp(prefix="unbrick-enc-")
        self._stick, self._have = E.STICK, E.have
        E.STICK = self.stick
        E.have = lambda tool: tool in ("cryptsetup", "dislocker")
        self.err = io.StringIO(); self._stderr = sys.stderr; sys.stderr = self.err

    def tearDown(self):
        sys.stderr = self._stderr
        E.STICK, E.have = self._stick, self._have
        shutil.rmtree(self.stick, ignore_errors=True)

    def all_saved_text(self):
        """Everything Unbrick wrote to the stick plus everything it logged."""
        t = self.err.getvalue()
        for root, _, files in os.walk(self.stick):
            for f in files:
                with open(os.path.join(root, f), "rb") as fh: t += fh.read().decode("latin-1")
        return t

    def header_backup_hook(self, ok=True):
        def hook(cmd, data):
            if not ok: return 1, "", "cannot write"
            with open(cmd[cmd.index("--header-backup-file") + 1], "wb") as f: f.write(b"LUKS\xba\xbe" + b"\0" * 100)
            return 0, "", ""
        return {("cryptsetup", "luksHeaderBackup"): hook}


LSBLK_PLAIN = "sdb2 part ext4\nsdb disk \n"
LSBLK_LUKS_LOCKED = "sdb2 part crypto_LUKS\nsdb disk \n"


class LinuxLuks(Base):
    def luks(self, extra=(), open_child=False, dump="", backup_ok=True, open_rc=0):
        t = [(("lsblk", "-s"), 0, LSBLK_LUKS_LOCKED),
             (("blkid", "-p"), 0, "DEVNAME=/dev/sdb2\nUUID=1111-2222\nTYPE=crypto_LUKS\nVERSION=2\n"),
             (("lsblk", "-n", "-r", "-o", "NAME,TYPE"), 0, "sdb2 part\n" + ("luks-1111 crypt\n" if open_child else "")),
             (("cryptsetup", "luksDump"), 0, dump),
             (("cryptsetup", "open"), open_rc, "")] + list(extra)
        return FakeRun(t, self.header_backup_hook(backup_ok))

    def test_plain_disk_proceeds(self):
        r = FakeRun([(("lsblk", "-s"), 0, LSBLK_PLAIN), (("blkid", "-p"), 0, "TYPE=ext4\n")])
        g = E.encryption_gate("/dev/sdb2", "fsck", mode="auto", run=r, read=no_read, os_name="Linux", talk=FakeTalk())
        self.assertEqual((g.verdict, g.device), ("proceed", "/dev/sdb2"))

    def test_locked_luks_backup_then_unlock_with_key_on_stdin_only(self):
        r = self.luks(); t = FakeTalk(keys=[LUKS_PASS])
        g = E.encryption_gate("/dev/sdb2", "fsck", mode="ask", run=r, read=no_read, os_name="Linux", talk=t)
        self.assertEqual(g.verdict, "unlocked"); self.assertEqual(g.device, "/dev/mapper/unbrick-sdb2")
        cmds = [c for c, _ in r.calls]
        self.assertLess(cmds.index(next(c for c in cmds if c[:2] == ["cryptsetup", "luksHeaderBackup"])),
                        cmds.index(next(c for c in cmds if c[:2] == ["cryptsetup", "open"])), "header copy comes first")
        opened = [d for c, d in r.calls if c[:2] == ["cryptsetup", "open"]][0]
        self.assertEqual(opened, LUKS_PASS.encode(), "key goes to stdin exactly, no newline")
        self.assertNotIn(LUKS_PASS, r.argv_text())
        self.assertTrue(any(f.startswith("luks-header-1111-2222") for f in os.listdir(os.path.join(self.stick, "Backups", "encryption"))))
        self.assertIn("luks", " ".join(t.shown).lower())
        self.assertNotIn(LUKS_PASS, self.all_saved_text() + " ".join(g.notes) + g.reason)
        self.assertIn("cryptsetup close unbrick-sdb2", open(os.path.join(self.stick, "Backups", "encryption", "undo-log.txt")).read())

    def test_locked_luks_no_key_skips_with_help(self):
        g = E.encryption_gate("/dev/sdb2", "fs", mode="auto", run=self.luks(), read=no_read, os_name="Linux", talk=FakeTalk())
        self.assertEqual(g.verdict, "skip"); self.assertTrue(g.needs_key); self.assertTrue(g.help)
        self.assertIn("locked", g.reason); self.assertNotIn("Traceback", g.reason)

    def test_wrong_passphrase_three_tries_then_skip(self):
        r = self.luks(open_rc=2); t = FakeTalk(keys=["a", "b", "c", "d"])
        g = E.encryption_gate("/dev/sdb2", "fs", run=r, read=no_read, os_name="Linux", talk=t)
        self.assertEqual(g.verdict, "skip")
        self.assertEqual(sum(1 for c, _ in r.calls if c[:2] == ["cryptsetup", "open"]), 3)
        self.assertIn("didn't unlock", g.reason)

    def test_header_backup_failure_changes_nothing(self):
        r = self.luks(backup_ok=False)
        g = E.encryption_gate("/dev/sdb2", "fs", run=r, read=no_read, os_name="Linux", talk=FakeTalk(keys=[LUKS_PASS]))
        self.assertEqual(g.verdict, "skip"); self.assertIn("header", g.reason)
        self.assertFalse(any(c[:2] == ["cryptsetup", "open"] for c, _ in r.calls))

    def test_already_unlocked_luks_repairs_the_mapping(self):
        g = E.encryption_gate("/dev/sdb2", "fs", run=self.luks(open_child=True), read=no_read, os_name="Linux", talk=FakeTalk())
        self.assertEqual((g.verdict, g.device), ("proceed", "/dev/mapper/luks-1111"))

    def test_open_mapping_given_directly(self):
        r = FakeRun([(("lsblk", "-s"), 0, "luks-1111 crypt ext4\nsdb2 part crypto_LUKS\nsdb disk \n")], self.header_backup_hook())
        g = E.encryption_gate("/dev/mapper/luks-1111", "fs", run=r, read=no_read, os_name="Linux", talk=FakeTalk())
        self.assertEqual((g.verdict, g.device, g.scheme), ("proceed", "/dev/mapper/luks-1111", "luks"))

    def test_tpm_unlocked_luks_firmware_needs_a_person(self):
        dump = "Tokens:\n  0: systemd-tpm2\n"
        g = E.encryption_gate("/dev/sdb2", "fwupd", mode="auto", run=self.luks(dump=dump, open_child=True), read=no_read, os_name="Linux", talk=FakeTalk(mode="auto"))
        self.assertEqual(g.verdict, "skip"); self.assertIn("TPM", g.reason)
        g = E.encryption_gate("/dev/sdb2", "fwupd", mode="ask", run=self.luks(dump=dump, open_child=True), read=no_read, os_name="Linux", talk=FakeTalk(yes=True))
        self.assertEqual(g.verdict, "proceed")

    def test_scan_mode_touches_nothing(self):
        r = self.luks()
        g = E.encryption_gate("/dev/sdb2", "fs", mode="scan", run=r, read=no_read, os_name="Linux", talk=FakeTalk(keys=[LUKS_PASS]))
        self.assertEqual(g.verdict, "skip")
        self.assertFalse(any(c[1] in ("luksHeaderBackup", "open") for c, _ in r.calls if len(c) > 1))

    def test_locked_luks_partition_change_skips(self):
        g = E.encryption_gate("/dev/sdb2", "resize", mode="auto", run=self.luks(), read=no_read, os_name="Linux", talk=FakeTalk())
        self.assertEqual(g.verdict, "skip"); self.assertIn("Unlock it first", g.reason)


class LinuxBitLocker(Base):
    def bl(self, dump="Recovery passphrase", open_rc=0):
        return FakeRun([(("lsblk", "-s"), 0, "sda3 part BitLocker\nsda disk \n"),
                        (("blkid", "-p"), 0, "TYPE=BitLocker\n"),
                        (("lsblk", "-n", "-r", "-o", "NAME,TYPE"), 0, "sda3 part\n"),
                        (("cryptsetup", "bitlkDump"), 0, f"Info for BITLK device /dev/sda3.\nKeyslots:\n 0: VMK\n\tProtection: TPM\n 1: VMK\n\tProtection: {dump}\n"),
                        (("cryptsetup", "bitlkOpen"), open_rc, "")])

    def test_key_shape(self):
        self.assertEqual(E.bitlocker_key_shape(GOOD_KEY.replace("-", " "))[0], GOOD_KEY)
        bad = GOOD_KEY[:-1] + ("1" if GOOD_KEY[-1] != "1" else "2")
        k, why = E.bitlocker_key_shape(bad); self.assertIsNone(k); self.assertIn("Block 8", why)
        k, why = E.bitlocker_key_shape("123456"); self.assertIsNone(k); self.assertIn("48 digits", why)
        self.assertEqual(E.bitlocker_key_shape("my password")[0], "my password")

    def test_typo_is_caught_before_trying_then_unlocks(self):
        r = self.bl(); t = FakeTalk(keys=["123456-1", GOOD_KEY.replace("-", "")])
        g = E.encryption_gate("/dev/sda3", "ntfsfix", run=r, read=no_read, os_name="Linux", talk=t)
        self.assertEqual((g.verdict, g.device), ("unlocked", "/dev/mapper/unbrick-sda3"))
        self.assertTrue(any("48 digits" in x for x in t.told))
        sent = [d for c, d in r.calls if c[:2] == ["cryptsetup", "bitlkOpen"]]
        self.assertEqual(sent, [GOOD_KEY.encode()])
        self.assertNotIn(GOOD_KEY, r.argv_text()); self.assertNotIn(GOOD_KEY, self.all_saved_text())
        self.assertIn("aka.ms/myrecoverykey", " ".join(t.shown))

    def test_dislocker_fallback_redacts_command_line(self):
        E.have = lambda tool: tool == "dislocker"
        r = self.bl(); t = FakeTalk(keys=[GOOD_KEY])
        g = E.encryption_gate("/dev/sda3", "fs", run=r, read=no_read, os_name="Linux", talk=t)
        self.assertEqual(g.verdict, "skip")      # the fake dislocker makes no file, so it reports it couldn't unlock
        self.assertNotIn(GOOD_KEY, self.all_saved_text())

    def test_boot_change_from_outside_windows(self):
        g = E.encryption_gate("/dev/sda3", "bootrec", mode="auto", run=self.bl(), read=no_read, os_name="Linux", talk=FakeTalk(mode="auto"))
        self.assertEqual(g.verdict, "skip"); self.assertIn("aka.ms/myrecoverykey", g.reason)
        g = E.encryption_gate("/dev/sda3", "bootrec", mode="ask", run=self.bl(), read=no_read, os_name="Linux", talk=FakeTalk(yes=True))
        self.assertEqual(g.verdict, "proceed")
        g = E.encryption_gate("/dev/sda3", "firmware", mode="ask", run=self.bl(dump="TPM"), read=no_read, os_name="Linux", talk=FakeTalk(yes=True))
        self.assertEqual(g.verdict, "skip"); self.assertIn("no recovery key", g.reason)

    def test_confirmed_by_the_app(self):
        t = E.Talk("auto", confirmed=True)
        g = E.encryption_gate("/dev/sda3", "boot", mode="auto", run=self.bl(), read=no_read, os_name="Linux", talk=t)
        self.assertEqual(g.verdict, "proceed")

    def test_raw_signature_without_blkid(self):
        head = b"\xeb\x58\x90-FVE-FS-" + b"\0" * 5000
        r = FakeRun([(("lsblk", "-n", "-r", "-o", "NAME,TYPE"), 0, "sdc1 part\n")])
        v = E.detect("/dev/sdc1", r, lambda d, n=65536: head, "Linux")
        self.assertEqual((v["scheme"], v["locked"]), ("bitlocker", True))


class Mac(Base):
    def info(self, **kw):
        d = {"DeviceIdentifier": "disk5s1", "FilesystemType": "apfs", "APFSContainerReference": "disk5"}
        d.update(kw); return plist(d)

    def test_hardware_encryption_only_is_not_a_lock(self):
        r = FakeRun([(("diskutil", "info"), 0, self.info(Encryption=True, EncryptionThisVolumeProper=False, FileVault=False, Locked=False))])
        g = E.encryption_gate("/", "firstaid", run=r, read=no_read, os_name="Darwin", talk=FakeTalk())
        self.assertEqual((g.verdict, g.scheme), ("proceed", "none"))

    def test_locked_filevault_tries_each_user(self):
        users = plist({"Users": [{"APFSCryptoUserUUID": "AAAA", "APFSCryptoUserType": "LocalOpenDirectory"},
                                 {"APFSCryptoUserUUID": "BBBB", "APFSCryptoUserType": "PersonalRecovery"}]})
        tries = []

        def unlock_hook(cmd, data):
            tries.append(cmd[-1])
            return (0, "", "") if cmd[-1] == "BBBB" and data == b"ABCD-EFGH-IJKL-MNOP-QRST-UVWX" else (1, "", "wrong")
        r = FakeRun([(("diskutil", "info"), 0, self.info(FileVault=True, Locked=True, EncryptionThisVolumeProper=True)),
                     (("diskutil", "apfs", "listCryptoUsers"), 0, users)], on={("diskutil", "apfs", "unlockVolume"): unlock_hook})
        rk = "abcd efgh ijkl mnop qrst uvwx"
        g = E.encryption_gate("disk5s1", "firstaid", run=r, read=no_read, os_name="Darwin", talk=FakeTalk(keys=[rk]))
        self.assertEqual((g.verdict, g.device), ("unlocked", "/dev/disk5s1"))
        self.assertTrue(all("-stdinpassphrase" in c and "-nomount" in c for c, _ in r.calls if c[:3] == ["diskutil", "apfs", "unlockVolume"]))
        self.assertIn(b"ABCD-EFGH-IJKL-MNOP-QRST-UVWX", [d for c, d in r.calls if d])
        self.assertNotIn("ABCD-EFGH", r.argv_text())

    def test_unlocked_filevault_proceeds_and_firmware_is_fine(self):
        r = FakeRun([(("diskutil", "info"), 0, self.info(FileVault=True, Locked=False, MountPoint="/System/Volumes/Data"))])
        self.assertEqual(E.encryption_gate("/System/Volumes/Data", "fs", run=r, read=no_read, os_name="Darwin", talk=FakeTalk()).verdict, "proceed")
        g = E.encryption_gate("/System/Volumes/Data", "firmware", mode="auto", run=r, read=no_read, os_name="Darwin", talk=FakeTalk())
        self.assertEqual(g.verdict, "proceed"); self.assertTrue(any("FileVault" in n for n in g.notes))

    def test_windows_bitlocker_disk_plugged_into_a_mac(self):
        r = FakeRun([(("diskutil", "info"), 0, plist({"DeviceIdentifier": "disk6s2", "Content": "Microsoft Basic Data"}))])
        g = E.encryption_gate("disk6s2", "fs", run=r, read=lambda d, n=65536: b"\xeb\x58\x90-FVE-FS-" + b"\0" * 100, os_name="Darwin", talk=FakeTalk())
        self.assertEqual(g.verdict, "skip"); self.assertIn("Mac can't unlock", g.reason)


class Heuristics(Base):
    def test_veracrypt_like_random_partition_left_alone(self):
        r = FakeRun([(("lsblk", "-s"), 0, "sdd1 part \n"), (("blkid", "-p"), 2, "")])
        g = E.encryption_gate("/dev/sdd1", "fsck", run=r, read=lambda d, n=65536: os.urandom(n), os_name="Linux", talk=FakeTalk())
        self.assertEqual((g.verdict, g.scheme), ("skip", "veracrypt")); self.assertIn("VeraCrypt", g.reason)

    def test_blank_partition_is_not_veracrypt(self):
        r = FakeRun([(("lsblk", "-s"), 0, "sdd1 part \n"), (("blkid", "-p"), 2, "")])
        g = E.encryption_gate("/dev/sdd1", "fsck", run=r, read=lambda d, n=65536: b"\0" * n, os_name="Linux", talk=FakeTalk())
        self.assertEqual(g.verdict, "proceed")

    def test_detection_crash_is_safe(self):
        def boom(d, n=65536): raise RuntimeError("disk vanished")
        r = FakeRun([(("lsblk", "-s"), 0, "sdd1 part \n"), (("blkid", "-p"), 2, "")])
        self.assertEqual(E.encryption_gate("/dev/sdd1", "fs", run=r, read=boom, os_name="Linux", talk=FakeTalk()).verdict, "proceed")
        g = E.encryption_gate("/dev/sdd1", "bootrec", run=r, read=boom, os_name="Linux", talk=FakeTalk())
        self.assertEqual(g.verdict, "skip"); self.assertNotIn("RuntimeError", g.reason)

    def test_kinds(self):
        self.assertEqual([E.kind_of(k) for k in ("chkdsk", "bootrec", "BIOS", "ddrescue", "something-new")],
                         ["fs", "boot", "firmware", "read", "disk"])

    def test_scrub(self):
        self.assertNotIn(GOOD_KEY, E.scrub(f"manage-bde -unlock C: -RecoveryPassword {GOOD_KEY}"))
        self.assertNotIn("ABCD-EFGH-IJKL-MNOP-QRST-UVWX", E.scrub("key ABCD-EFGH-IJKL-MNOP-QRST-UVWX"))
        self.assertNotIn("hunter2", E.scrub("pw hunter2", "hunter2"))

    def test_windows_hands_over_to_powershell(self):
        out = json.dumps({"verdict": "skip", "reason": "C: is locked with BitLocker", "device": "C:", "scheme": "bitlocker", "needs_key": True})
        r = FakeRun([(("powershell",), 10, "Unlocking...\n" + out)])
        g = E.encryption_gate("C:", "chkdsk", run=r, os_name="Windows", talk=FakeTalk())
        self.assertEqual((g.verdict, g.needs_key), ("skip", True))
        self.assertIn("-RepairKind", r.calls[0][0]); self.assertIn("fs", r.calls[0][0])
        r = FakeRun([(("powershell",), 1, "garbage")])
        self.assertEqual(E.encryption_gate("C:", "boot", run=r, os_name="Windows", talk=FakeTalk()).verdict, "skip")

    def test_cli_exit_codes_and_last_line(self):
        orig = E.encryption_gate
        try:
            for verdict, code in (("proceed", 0), ("skip", 10), ("unlocked", 11)):
                E.encryption_gate = lambda *a, **k: E.Gate(verdict, "why" if verdict == "skip" else "", "/dev/mapper/x", "luks", notes=["note"])
                buf = io.StringIO()
                with redirect_stdout(buf): rc = E.main(["gate", "/dev/sdb2", "fs", "--mode", "auto"])
                lines = buf.getvalue().splitlines()
                self.assertEqual(rc, code); self.assertEqual(lines[0], "note")
                self.assertEqual(lines[-1], "why" if verdict == "skip" else "/dev/mapper/x")
            E.encryption_gate = lambda *a, **k: E.Gate("skip", "r", "d", "luks", True)
            buf = io.StringIO()
            with redirect_stdout(buf): E.main(["gate", "/dev/sdb2", "fs", "--json"])
            self.assertTrue(json.loads(buf.getvalue())["needs_key"])
        finally:
            E.encryption_gate = orig


class Adversarial(Base):
    """Things that broke (or could have) in the adversarial pass; tests/encryption-adversarial-vm.sh does them for real."""

    def test_lock_refuses_paths_that_escape(self):
        r = FakeRun([(("cryptsetup", "close"), 0, ""), (("umount",), 0, ""), (("diskutil",), 0, "")])
        for d in ("/dev/mapper/unbrick-x/../luks-root", "/dev/mapper/unbrick-", "/dev/mapper/unbrick-a b",
                  "/run/unbrick/bitlocker-x/../../../home", "/run/unbrick/bitlocker-x/other"):
            self.assertFalse(E.lock(d, r, os_name="Linux"), d)
        self.assertEqual(r.calls, [])
        self.assertTrue(E.lock("/dev/mapper/unbrick-sdb2", r, os_name="Linux"))
        self.assertIn(["cryptsetup", "close", "unbrick-sdb2"], [c for c, _ in r.calls])
        self.assertTrue(E.lock("/run/unbrick/bitlocker-sda3/dislocker-file", r, os_name="Linux"))
        self.assertIn(["umount", "/run/unbrick/bitlocker-sda3"], [c for c, _ in r.calls])

    def setUp(self):
        super().setUp(); self._saved = (E.STATE, E._remembered, E.read_stdin_line)

    def tearDown(self):
        E.STATE, E._remembered, E.read_stdin_line = self._saved; super().tearDown()

    def test_mac_lock_only_what_the_gate_unlocked(self):
        E.STATE = os.path.join(self.stick, "state")
        r = FakeRun([(("diskutil", "apfs", "lockVolume"), 0, "")])
        self.assertFalse(E.lock("/dev/disk3s5", r, os_name="Darwin")); self.assertEqual(r.calls, [])
        E._remember("/dev/disk5s1")
        E._remembered = lambda d: d in open(E.STATE).read().split()   # the real one also wants the file to be root's
        self.assertTrue(E.lock("/dev/disk5s1", r, os_name="Darwin"))
        self.assertFalse(E.lock("/dev/disk5s1", r, os_name="Darwin"), "forgotten after locking")

    def test_read_only_work_never_touches_the_disk(self):
        r = FakeRun([]); touched = []
        g = E.encryption_gate("/dev/sdb", "ddrescue", run=r, read=lambda d, n=65536: touched.append(d), os_name="Linux", talk=FakeTalk())
        self.assertEqual((g.verdict, g.device), ("proceed", "/dev/sdb")); self.assertEqual((r.calls, touched), ([], []))

    def test_unresponsive_disk_is_not_read_again(self):
        touched = []
        r = FakeRun([(("lsblk", "-s"), 0, "sdd1 part \n"), (("blkid", "-p"), 124, "")])
        g = E.encryption_gate("/dev/sdd1", "boot", run=r, read=lambda d, n=65536: touched.append(d), os_name="Linux", talk=FakeTalk())
        self.assertEqual(g.verdict, "skip"); self.assertEqual(touched, [])

    def test_whole_disk_with_encrypted_partitions(self):
        r = FakeRun([(("lsblk", "-s", "-n", "-r", "-o", "NAME,TYPE,FSTYPE", "/dev/sda"), 0, "sda disk \n"),
                     (("lsblk", "-s"), 0, "sda3 part BitLocker\nsda disk \n"),
                     (("blkid", "-p", "-o", "export", "/dev/sda"), 0, "PTTYPE=gpt\n"),
                     (("blkid", "-p"), 0, "TYPE=BitLocker\n"),
                     (("lsblk", "-n", "-r", "-o", "NAME,TYPE,FSTYPE", "/dev/sda"), 0, "sda disk \nsda1 part vfat\nsda3 part BitLocker\n"),
                     (("lsblk", "-n", "-r", "-o", "NAME,TYPE"), 0, "sda3 part\n"),
                     (("cryptsetup", "bitlkDump"), 0, "Protection: Recovery passphrase\n")])
        g = E.encryption_gate("/dev/sda", "grub", mode="auto", run=r, read=no_read, os_name="Linux", talk=FakeTalk(mode="auto"))
        self.assertEqual(g.verdict, "skip"); self.assertIn("/dev/sda3", g.reason); self.assertIn("recovery key", g.reason)
        g = E.encryption_gate("/dev/sda", "grub", mode="ask", run=r, read=no_read, os_name="Linux", talk=FakeTalk(yes=True))
        self.assertEqual((g.verdict, g.device), ("proceed", "/dev/sda"))

    def test_lvm_on_tpm_luks(self):
        r = FakeRun([(("lsblk", "-s"), 0, "vg-root lvm ext4\nluks-1 crypt LVM2_member\nsda3 part crypto_LUKS\nsda disk \n"),
                     (("cryptsetup", "luksDump"), 0, "Tokens:\n  0: systemd-tpm2\n"),
                     (("cryptsetup", "luksUUID"), 0, "1111-2222\n")], self.header_backup_hook())
        g = E.encryption_gate("/dev/mapper/vg-root", "firmware", mode="auto", run=r, read=no_read, os_name="Linux", talk=FakeTalk(mode="auto"))
        self.assertEqual(g.verdict, "skip"); self.assertIn("TPM", g.reason)
        g = E.encryption_gate("/dev/mapper/vg-root", "fsck", mode="auto", run=r, read=no_read, os_name="Linux", talk=FakeTalk())
        self.assertEqual((g.verdict, g.device), ("proceed", "/dev/mapper/vg-root"))

    def test_header_copy_of_another_disk_is_never_reused(self):
        d = os.path.join(self.stick, "Backups", "encryption"); os.makedirs(d)
        open(os.path.join(d, f"luks-header-sdb2-{E.time.strftime('%Y-%m-%d')}_0900.img"), "wb").write(b"x")
        r = FakeRun([(("cryptsetup", "luksUUID"), 1, "")], self.header_backup_hook())
        path, _ = E.luks_header_backup("/dev/sdb2", "", r)
        self.assertIn("nouuid-sdb2", path); self.assertTrue(any(c[1] == "luksHeaderBackup" for c, _ in r.calls))

    def test_log_never_shows_where_a_short_key_was(self):
        self.assertNotIn("***", E.scrub("No key available with this passphrase.", "ss"))
        self.assertNotIn("ss", E.scrub("No key available with this passphrase.", "ss").replace("message", ""))

    def test_key_bytes_pass_through_exactly(self):
        r = FakeRun([(("cryptsetup", "open"), 0, "")])
        key = b"caf\xe9".decode("utf-8", "surrogateescape")
        self.assertEqual(E.unlock(E.vol("luks", "/dev/sdb2"), key, r)[0], "/dev/mapper/unbrick-sdb2")
        self.assertEqual(r.calls[0][1], b"caf\xe9")

    def test_numeric_bitlocker_password(self):
        self.assertEqual(E.bitlocker_key_shape("20240917")[0], "20240917")
        self.assertIsNone(E.bitlocker_key_shape("123456-234567")[0])

    def test_scan_mode_never_lets_a_change_through(self):
        r = FakeRun([(("lsblk", "-s"), 0, "sda3 part BitLocker\nsda disk \n"), (("blkid", "-p"), 0, "TYPE=BitLocker\n"),
                     (("lsblk", "-n", "-r", "-o", "NAME,TYPE"), 0, "sda3 part\nbl crypt\n")])
        for k in ("boot", "firmware", "disk"):
            self.assertEqual(E.encryption_gate("/dev/sda3", k, mode="scan", run=r, read=no_read, os_name="Linux", talk=FakeTalk()).verdict, "skip")

    def test_mode_value_that_equals_an_argument(self):
        seen = {}
        orig = E.encryption_gate
        try:
            E.encryption_gate = lambda v, k, **kw: seen.update(v=v, k=k, mode=kw["mode"]) or E.Gate("proceed", "", v)
            with redirect_stdout(io.StringIO()): E.main(["gate", "/dev/sdb", "scan", "--mode", "scan"])
        finally:
            E.encryption_gate = orig
        self.assertEqual(seen, {"v": "/dev/sdb", "k": "scan", "mode": "scan"})

    def test_windows_key_goes_to_stdin_and_is_scrubbed(self):
        E.read_stdin_line = lambda: "hunter22"
        seen = []
        def r(cmd, data=None, timeout=120, secret=None, shown=None):
            seen.append((cmd, data, secret)); return 10, '{"verdict": "skip", "reason": "x"}', ""
        E.encryption_gate("C:", "chkdsk", key_stdin=True, run=r, os_name="Windows", talk=FakeTalk())
        cmd, data, secret = seen[0]
        self.assertNotIn("hunter22", " ".join(cmd)); self.assertEqual((data, secret), (b"hunter22\n", "hunter22"))

if __name__ == "__main__":
    unittest.main(verbosity=1)
