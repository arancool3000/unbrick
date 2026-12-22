#!/usr/bin/env python3
"""Bugs found in the privacy, encryption and unlock tools, so they stay fixed. Invented data, temp folders and
stand-in commands only; nothing uses the internet."""
import os, re, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SF = ROOT / "ScanAndFix"
sys.path.insert(0, str(SF))
import encryption as E, privacy as P, redact as R, report_html as H, unlock as U

BL = "123456-234567-345678-456789-567890-678901-789012-890123"
FV = "ABCD-EFGH-1JKL-MN2P-QRST-UV3X"


class Redaction(unittest.TestCase):
    def gone(self, line, *secrets):
        out = R.redact(line, system=False, stick=None)
        for s in secrets: self.assertNotIn(s.lower(), out.lower(), line)
        return out

    def test_leaks(self):
        for line, *s in (
                ("Key: " + BL, "234567"), ("FileVault " + FV, "MN2P"), ("tool --password hunter2 -x", "hunter2"),
                ("password is hunter2", "hunter2"), ("Passwort: hunter2", "hunter2"), ("xapp-1-A0123456789-abcdefghij", "a0123"),
                ("https://hooks.slack.com/services/T0AAAAAAA/B0BBBBBBB/abcdefghijklmnop", "abcdefgh"),
                ("uid=1000(zelda) gid=1000(zelda)", "zelda"), ("sshd[1]: Accepted publickey for zelda from 10.1.1.1 port 1", "zelda"),
                ("session opened for user zelda(uid=1000)", "zelda"), ("Benutzername: zelda", "zelda"),
                ("Zelda Quimby <zq@example.org>", "zelda", "quimby"), ("zelda.quimby@ex\u00e4mple.de", "quimby"), ("Zelda\u2019s iPhone", "zelda"),
                ("\\\\QUIMBY-NAS\\family", "quimby"), ("/Volumes/Zelda Backup/x", "zelda"), ("ssh-ed25519 AAAAC3NzaC1lZDI1 zelda@quimbypc", "zelda", "quimby"),
                ("wlan0: Trying to associate with SSID 'Quimby Family'", "quimby"), ("device (wlan0): Activation: starting connection 'Quimby Family' (1234)", "quimby"),
                ("system-connections/Quimby Family.nmconnection", "quimby"), ("    Profil f\u00fcr alle Benutzer : Quimby Family", "quimby"),
                ("Wi-Fi: connected to Quimby Family", "quimby"), ('    SSID name              : "Quimby Family"', "quimby"),
                ("S/N: S3Z9NB0K123456X", "s3z9"), ("ID_SERIAL=Samsung_SSD_860_S3Z9NB0K123456X", "s3z9"),
                ("by-id/ata-Samsung_SSD_860_EVO_S3Z9NB0K123456X-part1", "s3z9"), ("USB\\VID_0781&PID_5581\\4C530001230415118234", "4c53"),
                ("LU WWN Device Id: 5 002538 e4094d1f2", "e4094"), ("S-1-5-21-3623811015-3361044348-30300820-1013", "3623811015"),
                ("wlx3c22fb9a417e: up", "3c22fb")):
            self.gone(line, *s)
        self.assertIn("Samsung_SSD_860", self.gone("ID_SERIAL=Samsung_SSD_860_S3Z9NB0K123456X", "s3z9"))

    def test_ordinary_lines_survive(self):
        for l in ("The password is typed into the computer's own prompt.", "/Volumes/Macintosh HD/Library/x.log", "Apple's Mac support page",
                  "auto-activating connection 'Wired connection 1'", "user root logged in", "by-id/usb-Generic_Flash-part1"):
            self.assertEqual(R.redact(l, system=False, stick=None), l)

    @unittest.skipUnless(shutil.which("bash"), "bash")
    def test_clean_without_python_hides_keys(self):
        with tempfile.TemporaryDirectory() as d:
            s = Path(d, "st ick"); (s / "ScanAndFix").mkdir(parents=True); (s / "Reports").mkdir()
            shutil.copy(SF / "ai-safe-report.sh", s / "ScanAndFix")
            (s / "Reports/pc-2026-12-22_1000.txt").write_text("=== Scan & Fix: pc, x ===\n%s\n%s\nS/N: S3Z9NB0K123456X\n\"password\": \"hunter2\"\n" % (BL, FV))
            os.utime(s / "Reports/pc-2026-12-22_1000.txt", (1, 1)); (s / "Reports/migrate-log.txt").write_text("other tool\n")
            r = subprocess.run(["bash", str(s / "ScanAndFix/ai-safe-report.sh")], capture_output=True, text=True, env=dict(os.environ, UNBRICK_NO_PYTHON="1"))
            out = Path(r.stdout.strip()).read_text()
            for x in ("234567", "MN2P", "S3Z9", "hunter2"): self.assertNotIn(x, out)
            self.assertIn("[SERIAL]", out)


class Unlock(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.st, self.h = Path(t.name, "stick"), Path(t.name, "home/zo\u00e9 q")
        (self.st / "Vault/pc").mkdir(parents=True); self.h.mkdir(parents=True)

    def run_it(self):
        r = subprocess.run([sys.executable, "-B", str(SF / "unlock.py"), str(self.st), str(self.h)], capture_output=True, text=True, timeout=25)
        return r.returncode, r.stdout

    def test_ordinary_lock_files_are_no_alarm(self):
        for n in ("yarn.lock", "Cargo.lock", "backup.enc", "index.lock"): (self.h / n).write_text("text\n" * 50)
        rc, out = self.run_it()
        self.assertEqual((rc, out.strip()), (0, "no locked files"))

    def test_unlocks_and_keeps_own_notes(self):
        key = os.urandom(4096); x = lambda b: bytes(a ^ key[i % 4096] for i, a in enumerate(b))
        org = b"%PDF-1.4" + os.urandom(3000000); (self.st / "Vault/pc/a.pdf").write_bytes(org)       # took hours at 50 MB
        (self.h / "a.pdf.locked").write_bytes(x(org)); (self.h / "b.txt.enc").write_bytes(x(b"hello text\n" * 2000))
        (self.h / "How to cook.txt").write_text("boil an egg"); (self.h / "HOW_TO_RESTORE.txt").write_text("Send 1 BTC")
        rc, out = self.run_it()
        self.assertEqual(rc, 0, out); self.assertEqual((self.h / "b.txt").read_bytes(), b"hello text\n" * 2000)
        self.assertEqual(sorted(os.listdir(self.h)), ["How to cook.txt", "a.pdf", "b.txt"])

    def test_copy_that_is_not_locked_gives_no_key(self):
        self.assertIsNone(U.xor_period(bytes(1000)))

    def test_full_disk_leaves_no_half_file(self):
        p = self.h / "a.txt.locked"; p.write_bytes(b"x" * 50); real = open
        class Full:
            def __init__(s, f): s.f = f
            def __enter__(s): return s
            def __exit__(s, *a): s.f.close()
            def write(s, b): s.f.write(b[:3]); raise OSError(28, "full")
        with patch("builtins.open", lambda f, m="r", *a, **k: Full(real(f, m)) if "x" in m else real(f, m, *a, **k)), patch("builtins.print"):
            self.assertFalse(U.put_back(str(p), b"hello", str(self.st), ""))
        self.assertEqual(os.listdir(self.h), ["a.txt.locked"])


class Encryption(unittest.TestCase):
    def test_half_a_header_copy_is_never_reused(self):
        with tempfile.TemporaryDirectory() as d, patch.object(E, "STICK", d):
            def run(cmd, **k):
                Path(cmd[-1]).write_bytes(b"half"); return 1, "", "No space left"
            for _ in range(2): self.assertIsNone(E.luks_header_backup("/dev/zz1", "abcd-1234", run)[0])

    def gate(self, kind, typ, child="", dump="", mode="ask", full=False):
        """encryption-gate.sh on a computer without Python, with stand-in disk tools."""
        with tempfile.TemporaryDirectory() as d:
            b = Path(d, "bin"); b.mkdir(); (Path(d) / "ScanAndFix").mkdir(); shutil.copy(SF / "encryption-gate.sh", Path(d) / "ScanAndFix")
            for t in ("bash", "dirname", "basename", "uname", "awk", "tr", "date", "mkdir", "chmod", "grep", "ls", "rm", "cat", "sed", "tail"): os.symlink(shutil.which(t, path="/usr/bin:/bin"), b / t)
            def tool(n, s): (b / n).write_text("#!/bin/bash\n" + s + "\n"); (b / n).chmod(0o755)
            tool("blkid", f'case "$*" in *TYPE*) echo "{typ}";; *) echo u-1;; esac')
            tool("lsblk", f'echo "zz1 part"; [ -n "{child}" ] && echo "{child} crypt"')
            tool("cryptsetup", f'case $1 in luksDump) echo "{dump}";; *) echo x > "$4"; {"exit 1" if full else "exit 0"};; esac')
            for _ in range(2): r = subprocess.run([str(b / "bash"), str(Path(d) / "ScanAndFix/encryption-gate.sh"), "/dev/zz1", kind], capture_output=True, text=True, env={"PATH": str(b), "MODE": mode})
            return r.returncode, r.stdout, (Path(d) / "Backups").exists()

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux")
    def test_gate_without_python(self):
        self.assertEqual(self.gate("boot", "BitLocker", "win")[0], 10)            # open, but Windows would still ask for the key
        self.assertEqual(self.gate("firmware", "crypto_LUKS", "root", "systemd-tpm2")[0], 10)
        self.assertEqual(self.gate("fs", "crypto_LUKS", "root")[0], 0)
        self.assertEqual(self.gate("fs", "crypto_LUKS", "root", full=True)[0], 10)   # twice: half a copy isn't taken for a good one
        self.assertEqual(self.gate("fs", "crypto_LUKS", "root", mode="scan")[2], False)
        self.assertEqual(self.gate("boot", "ext4")[0], 0)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell")
    def test_windows_never_guesses(self):
        ps = r"""
. '%s'
function Get-WinEvent { [pscustomobject]@{ Id = $script:id; Message = 'x {AAAA-1} y' } }
$st = @{ RecoveryIds = @('{AAAA-1}') }
foreach ($i in 775, 846, 845) { $script:id = $i; Test-UbKeyBackedUp $st }
$env:SystemRoot = '%s'
function Get-CimInstance { throw 'Zugriff verweigert' }
function Invoke-UbNative { [pscustomobject]@{ Code = 0; Out = @('Volume C: [Betriebssystemvolume]', 'Konvertierungsstatus: Vollverschluesselt') } }
(Invoke-EncryptionGate -Volume C: -RepairKind boot -Mode auto -Quiet).Verdict
"""
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "System32").mkdir(); (Path(d) / "System32/manage-bde.exe").touch(); (Path(d) / "System32\\manage-bde.exe").touch()
            f = Path(d, "t.ps1"); f.write_text(ps % (SF / "encryption.ps1", d))
            r = subprocess.run(["pwsh", "-NoProfile", "-File", str(f)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.stdout.split(), ["unknown", "unknown", "yes", "skip"], r.stderr)


class Report(unittest.TestCase):
    def verdict(self, t): return re.search(r'verdict (\w+)">', H.page(H.parse(t), t)).group(1)

    def test_a_scan_that_stopped_is_not_all_good(self):
        top = "=== Scan & Fix: pc, Sat (mode: auto) ===\n[1/2] Disk\n  ok\n"
        self.assertEqual(self.verdict(""), "amber"); self.assertEqual(self.verdict(top), "amber")
        self.assertEqual(self.verdict(top + "Stopped before the end. x"), "amber"); self.assertEqual(self.verdict(top + "Done. x"), "green")

    def test_other_logs_are_not_scan_reports(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "Reports").mkdir(); a = Path(d, "Reports/pc.txt"); a.write_text("\n=== Scan & Fix: pc, x ===\n"); os.utime(a, (1, 1))
            Path(d, "Reports/migrate-log.txt").write_text("x"); self.assertEqual(H.newest_report(d), str(a))


class Page(unittest.TestCase):
    def test_what_the_code_sends_or_keeps_is_said(self):
        t = P.guide()
        self.assertIn("SubmitSamplesConsent SendSafeSamples", (SF / "guardian.ps1").read_text(errors="replace"))
        for w in ("samples of suspicious files", "pypi.org", "in the background", "documents and photos", "that program's memory", "encryption header", "time server"): self.assertIn(w, t)


if __name__ == "__main__":
    unittest.main()
