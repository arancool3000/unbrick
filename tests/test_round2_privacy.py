#!/usr/bin/env python3
"""Privacy, second look: only a cleaned report may reach an AI, the cleaner misses nothing a scan prints about a person,
and the report page never calls an unchecked thing fine. Invented data and stand-in commands; nothing uses the internet."""
import json, os, pty, re, select, shutil, signal, subprocess, sys, tempfile, time, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SF = ROOT / "ScanAndFix"
sys.path.insert(0, str(SF))
import privacy as P, redact as R, report_html as H

REPORT = """=== Scan & Fix: Zelda's MacBook Pro, Thu Dec 24 10:00:00 GMT 2026 ===
[1/2] Virus scan
  FOUND: Win.Trojan.Agent in /Users/zelda/Downloads/Quimby tax 2025.pdf
  WARNING: disk error reading sda1, network service failed, address 192.168.1.17
wifi: Quimby Family
  Mum 07700 900123
Done. x
"""
PRIVATE = ("zelda", "quimby", "tax 2025", "192.168.1.17", "900123", "hunter2")
CASE = {"date": "2026-01-01", "os": "Linux x86_64", "fixed": "yes", "keys": ["disk", "sda1", "network", "service", "failed", "reading"],
        "problems": ["disk error reading sda1"], "commands": ["nmcli dev wifi connect 'Net' --password hunter2"]}


def clean(t): return R.redact(t, system=False, stick=None)


class Cleaner(unittest.TestCase):
    def test_what_was_missed(self):
        for line, *gone in (
                ("wifi: Quimby Family", "quimby"), ("  Wi-Fi: QuimbyNet_5G (good signal, 5 GHz)", "quimby"), ("wlan0:wifi:connected:Quimby Family", "quimby"),
                ("Call 07700 900123", "900123"), ("Call 07700900123", "900123"), ("(020) 7946 0958", "7946"), ("(555) 010-1234", "010-1234"),
                ("555-010-1234 now", "010-1234"), ("06 12 34 56 78 maintenant", "34 56"), ("Zelda Quimby's MacBook Pro", "zelda", "quimby"),
                ("iPhone de Zelda", "zelda"), ("on DESKTOP-AB12CDE\\zelda", "ab12", "zelda"), ("D:\\Scans\\passport zelda.jpg", "zelda"),
                ("cron: curl -s -u zelda:hunter2 https://x", "hunter2"), ("mysqldump -u root -phunter2 shop", "hunter2"), ("sshpass -p hunter2 ssh x", "hunter2"),
                ("Passcode: 482910", "482910"), ("VK7JG-NPHTM-C97JM-9MPGT-3V66T", "nphtm")):
            out = clean(line)
            for g in gone: self.assertNotIn(g.lower(), out.lower(), line)
        self.assertEqual(clean("wifi: Quimby Family\nlost Quimby Family twice"), "wifi: [WIFI]\nlost [WIFI] twice")

    def test_car_vin(self):
        v = "WVWZZZ1JZXW000123"                                              # invented
        for l in ("  Vehicle ID (VIN): %s", "VIN %s", "vin=%s", "Chassis number: %s", "seen %s today"):
            self.assertEqual(clean(l % v), l % "[SERIAL]")
        self.assertNotIn("1hgcm", clean("VIN: 1hgcm82633a004352"))
        for l in ("ACKNOWLEDGEMENTS1", "COUNTERPRODUCTIVE", "VIN: not readable", "VIN could not be read", "no VIN in this report", "congratulations12",
                  "20261224100000123", "41205325824123456", "SHA-256 " + "ab12" * 16, "md5 " + "0A1B2C3D" * 4, "in /opt/ABCDEF1234567890.bin", "PCI\\VEN_8086&DEV_15B81234"):
            self.assertEqual(clean(l), l)

    def test_ordinary_lines_survive(self):
        for l in ("Wi-Fi: on", "Wi-Fi: not connected", "Wi-Fi: turn it off and on again", "wlan0:wifi:disconnected:", "Wi-Fi: en0",
                  "  5 Reallocated_Sector_Ct   0x0033   100   100   010    Pre-fail  Always       -       0", "05 00 12 34 56 78 9a", "01 23 45 67 89 ab",
                  "Volume Free Space: 41.2 GB (41205325824 Bytes)", "Safari-2026-12-19-101544.ips", "driver 010.123.4567", "Forgot the passcode: erase it",
                  "PIN 1234 or 0000", "ps -u root", "2026-12-19 10:15:44 kernel: x", "in /opt/bill.pdf.exe"):
            self.assertEqual(clean(l), l)
        self.assertEqual(clean("Wi-Fi: homely\nhomely words stay"), "Wi-Fi: [WIFI]\nhomely words stay")

    def test_without_python_too(self):
        with tempfile.TemporaryDirectory() as d:
            s = Path(d); (s / "ScanAndFix").mkdir(); (s / "Reports").mkdir(); (s / "bin").mkdir(); shutil.copy(SF / "ai-safe-report.sh", s / "ScanAndFix")
            sed = s / "bin/sed"; sed.write_text('#!/bin/sh\nexec %s --posix "$@"\n' % shutil.which("sed")); sed.chmod(0o755)     # no extras an old Mac lacks
            f = s / "Reports/mac-2026-12-24_1000.txt"
            f.write_bytes((REPORT + "Wi-Fi: on\nZELDA\nAnnual planner\nfe80::1c2a:5bff:fe3d:9f21 up\ncurl -u a:hunter2 x\nVehicle ID (VIN): WVWZZZ1JZXW000123\n").encode() + b"bad \xff byte\n")
            env = dict(os.environ, UNBRICK_NO_PYTHON="1", USER="ann")
            if subprocess.run([str(sed), "-E", "s/a/b/"], input="a", capture_output=True, text=True).stdout == "b": env["PATH"] = "%s:%s" % (s / "bin", env["PATH"])
            r = subprocess.run(["bash", str(s / "ScanAndFix/ai-safe-report.sh"), str(f)], capture_output=True, text=True, env=env, timeout=20)
            out = Path(r.stdout.strip()).read_text(errors="replace")
        for p in PRIVATE + ("5bff", "wvwzzz"): self.assertNotIn(p, out.lower(), out)
        for k in ("Wi-Fi: on", "Annual planner", "MacBook" if "MacBook" in out else "[PRIVATE]", "Win.Trojan.Agent"): self.assertIn(k, out)


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("jq"), "Linux with jq")
class AiHelp(unittest.TestCase):
    """ai-help.sh with a stand-in claude, curl and clipboard, in a terminal of its own."""
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.d = Path(t.name)
        for x in ("ScanAndFix", "Reports", "Learned", "bin", "sent", "home", "tmp"): (self.d / x).mkdir()
        for x in ("ai-help.sh", "ai-safe-report.sh", "redact.py", "learn.sh", "learnhw.py"): shutil.copy(SF / x, self.d / "ScanAndFix")
        (self.d / "Reports/pc-2026-12-24_1000.txt").write_text(REPORT)
        (self.d / "Learned/cases.jsonl").write_text(json.dumps(CASE) + "\n")
        for t in ("bash sh cat ls grep head tail sed awk mawk gawk tr cut sort wc mktemp rm mv mkdir basename dirname date uname hostname id jq env seq tee python3 find stat").split():
            at = shutil.which(t, path="/usr/bin:/bin:" + os.environ["PATH"])
            if at: os.symlink(at, self.d / "bin" / t)

    def stub(self, name, body): p = self.d / "bin" / name; p.write_text("#!/bin/bash\n" + body + "\n"); p.chmod(0o755)

    def run_it(self, answers, **env):
        env = dict({"PATH": str(self.d / "bin"), "HOME": str(self.d / "home"), "SENT": str(self.d / "sent"), "TERM": "dumb", "TMPDIR": str(self.d / "tmp"), "PYTHONDONTWRITEBYTECODE": "1"}, **env)
        pid, fd = pty.fork()
        if not pid: os.execve(shutil.which("bash"), ["bash", str(self.d / "ScanAndFix/ai-help.sh")], env)
        out, end, asked = b"", time.time() + 25, 0
        try:
            while time.time() < end:
                if select.select([fd], [], [], 0.2)[0]:
                    try: b = os.read(fd, 65536)
                    except OSError: break
                    if not b: break
                    out += b
                n = len(re.findall(rb"\[Y/n\] |\[y/N\] |n = no\] ", out))
                while asked < min(n, len(answers)): os.write(fd, answers[asked].encode() + b"\n"); asked += 1
            else: os.kill(pid, signal.SIGKILL)
        finally: os.waitpid(pid, 0); os.close(fd)
        return out.decode("utf-8", "replace").replace("\r\n", "\n")

    def nothing_private(self, sent):
        for p in PRIVATE: self.assertNotIn(p, sent.lower())

    def test_agent_gets_only_the_cleaned_copy(self):
        self.stub("claude", 'printf "%s" "$1" > "$SENT/task"')
        out = self.run_it(["y", "p"]); sent = (self.d / "sent/task").read_text()
        self.nothing_private(sent)
        for w in ("Win.Trojan.Agent", "learned from earlier repairs", "--password [SECRET]", "[USER]"): self.assertIn(w, sent)
        self.assertIn("Only that copy is sent", out)
        self.assertEqual(os.listdir(self.d / "tmp"), [])                 # the copy that was not cleaned is gone

    def test_nothing_is_sent_when_cleaning_fails(self):
        self.stub("claude", 'printf "%s" "$1" > "$SENT/task"')
        (self.d / "ScanAndFix/redact.py").write_text("raise SystemExit(1)\n")
        out = self.run_it(["y"])
        self.assertIn("nothing was sent", out); self.assertEqual(os.listdir(self.d / "sent"), [])

    def test_api_gets_only_the_cleaned_copy_and_runs_nothing_without_a_yes(self):
        self.stub("curl", """n=$(ls "$SENT" | wc -l); while [ $# -gt 0 ]; do [ "$1" = --data-binary ] && cat "${2#@}" > "$SENT/body$n"; shift; done
if [ "$n" = 0 ]; then echo '{"type":"message","stop_reason":"tool_use","content":[{"type":"tool_use","id":"t1","name":"run_command","input":{"command":"touch $SENT/../ran","why":"test"}}]}'
else echo '{"type":"message","stop_reason":"end_turn","content":[{"type":"text","text":"All done."}]}'; fi""")
        out = self.run_it(["n", "n"], ANTHROPIC_API_KEY="invented")
        sent = (self.d / "sent/body0").read_text(); self.nothing_private(sent); self.assertIn("Win.Trojan.Agent", sent)
        self.assertFalse((self.d / "ran").exists()); self.assertIn("declined", (self.d / "sent/body1").read_text())
        for w in ("Claude is thinking", "goes to Claude as it is", "All done."): self.assertIn(w, out)

    def test_clipboard_failure_is_not_called_a_success(self):
        self.stub("claude-desktop", "exit 0"); self.stub("xclip", "cat >/dev/null; exit 1")
        out = self.run_it(["y", "n"])
        self.assertIn("could not be copied", out); self.assertNotIn("is on the clipboard", out)
        self.stub("xclip", 'cat > "$SENT/clip"'); out = self.run_it(["y", "n"])
        self.assertIn("is on the clipboard", out); self.nothing_private((self.d / "sent/clip").read_text())


class PrivacyPage(unittest.TestCase):
    def test_ai_helper_and_phone_helper(self):
        t = P.guide()
        self.assertIn("ai-safe-report.sh", (SF / "ai-help.sh").read_text()); self.assertIn("taken out first", t)
        self.assertNotRegex((SF / "ai-help.sh").read_text(), r'(?m)^(?!IN=).*(?:cat|tail|head)[^|\n]*"\$REPORT"')
        self.assertIn("(adb)", t)


class ReportPage(unittest.TestCase):
    TOP = "=== Scan & Fix: pc, Sat ===\n  (scan only: nothing will be changed)\n"

    def status(self, body):
        c = H.parse(self.TOP + "[1/2] A check\n" + body + "\nDone. x\n")["checks"][0]; return c.title, c.status()

    def test_statuses_tell_the_truth(self):
        for body, want in (("  not checked: the service manager (systemd) isn't running here", "grey"),
                           ("  ClamAV is not on the stick (run build.sh to add it)\n  Microsoft Defender is off on this PC (another antivirus may be in charge), so it was not used.", "grey"),
                           ("  ClamAV is not on the stick (run build.sh to add it)\n  Defender: nothing found", "green"),
                           ("  /usr/bin/x is 0644, should be 0755\n  Put the correct permissions back? -> skipped (scan only)", "amber"),
                           ("  app caches: 6.1G\n  Clear app caches (safe; apps rebuild them)? -> skipped (scan only)", "green")):
            self.assertEqual(self.status(body)[1], want, body)
        c = H.parse(self.TOP + "[Scam check] (remote control, hijacked web settings)\n  none found\nDone. x\n")["checks"][0]
        self.assertEqual(c.title, "Scam check")

    def test_one_long_list_does_not_hide_the_rest(self):
        t = self.TOP + "[1/2] Files\n" + "".join("  debsums: changed file /usr/lib/f%d\n" % i for i in range(90)) + "[2/2] Web\n  WARNING: odd web setting\nDone. x\n"
        top = H.page(H.parse(t), t).split("What was fixed")[0]
        self.assertIn("odd web setting", top); self.assertIn('and 87 more under "Files" below', top.replace("&quot;", '"')); self.assertLess(top.count("<li"), 8)


class Explain(unittest.TestCase):
    def run_it(self, dmesg):
        with tempfile.TemporaryDirectory() as d:
            for n, b in (("dmesg", dmesg), ("journalctl", "exit 1")): (Path(d) / n).write_text("#!/bin/bash\n" + b + "\n"); (Path(d) / n).chmod(0o755)
            code = ("import sys,os; sys.path.insert(0, %r); import explain as X; o = os.access; "
                    "X.os.access = lambda p, m: False if str(p).startswith('/var/log') else o(p, m); X._tail = lambda p, n: ''; X.main(['--json', '--no-save', '--stick', %r])" % (str(SF), d))
            r = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, timeout=25, env=dict(os.environ, PATH=d + ":" + os.environ["PATH"]))
            return json.loads(r.stdout)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux")
    def test_healthy_and_unreadable_logs_are_told_apart(self):
        ordinary = "thermal_sys: Registered thermal governor 'user_space'\nfoo failsafe panic=1"
        r = self.run_it('case "$*" in *level*) exit 0;; esac; echo "%s"' % ordinary)
        self.assertEqual(r["action"], "none", r)                              # it used to say "errors were logged"
        r = self.run_it('case "$*" in *level*) exit 0;; esac; echo "CPU0: Core temperature above threshold, cpu clock throttled"')
        self.assertEqual(r["action"], "hardware", r)
        r = self.run_it("exit 1"); self.assertIn("couldn't be opened", r["what"])       # not "no errors found"
        r = self.run_it('case "$*" in *level*) exit 1;; esac; echo "sda: I/O error, dev sda"'); self.assertIn("disk", r["what"].lower())


if __name__ == "__main__":
    unittest.main()
