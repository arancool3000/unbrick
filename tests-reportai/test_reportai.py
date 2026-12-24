"""Tests for report_html.py, explain.py and learnhw.py (+ learn.sh handing over to it).
    python3 -m unittest discover -s tests-reportai -v
Everything is local: no network, no real model needed (a stand-in llama-completion script is used on Mac/Linux).
All names, serials and networks below are made up for the tests.
"""
import json, os, re, shutil, struct, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SCAN = os.path.join(REPO, "ScanAndFix")
sys.path.insert(0, SCAN)
import explain, learnhw, report_html  # noqa: E402

LINUX_REPORT = """=== Scan & Fix: alice-laptop, Sun Dec 20 10:00:00 UTC 2026 ===

[1/13] Tools this repair needs
  python3 works

[2/13] Disks and free space
  /dev/sda: SMART overall-health self-assessment test result: PASSED
  Serial Number:    WD-WCC4N1234567
  WARNING: / is almost full: 3% free (812 MB). Programs and updates fail when a disk is full.
  Delete old logs and caches? -> yes (automatic)
  FIXED: freed 420 MB on / (space restored)

[3/13] Network
  Wi-Fi: connected to HomeNet-5G
  address 192.168.1.23/24, router 192.168.1.1, MAC 3c:22:fb:12:34:56, DNS 1.1.1.1
  IPv6 fe80::1c2b:3aff:fe4d:5e6f
  FIXED: name lookups restored

[4/13] sudo settings
  FIXED: switched /etc/sudoers.d/broken off (sudo settings repaired; rename it back to undo)
  (old permissions saved; to undo run: sudo sh '/var/backups/unbrick/2026-12-20_1000/perms-undo.sh')

[5/13] Packages
  WARNING: 2 packages unpacked but not yet configured
  Finish the half-done installs? -> left for you to decide (run again in ask mode)

[6/13] Viruses
  FOUND: Eicar-Test-Signature in /home/alice/Downloads/tax return 2025.pdf
    analysis: PDF document, version 1.4
    locked in quarantine: /media/alice/Unbrick/Quarantine/alice-laptop-2026-12-20_1000/1a2b3c4d5e6f7a8b.zip

[7/13] Mail
  account alice.smith@example.com, machine serial C02XK0ABJG5J, uuid 123e4567-e89b-12d3-a456-426614174000
  This check could not finish on this PC, so it was skipped.

Done. Report saved to /media/alice/Unbrick/Reports/alice-laptop-2026-12-20_1000.txt
Copies of every system file that was changed: {bk} (and /var/backups/unbrick/2026-12-20_1000 on this computer)
"""

WIN_REPORT = """=== Scan & Fix: DESKTOP-7Q2X9LM, 12/20/2026 10:00:00 (mode: auto) ===

[1/9] Disk health
  OK
[2/9] System files
  10:01:02 FIXED 3 damaged system files repaired by SFC
  10:01:09 WARNING Windows could not tidy its component store this time
[3/9] Crashes
  10:02:00 ALERT 2 blue screens this week: stop code 0x00000116 VIDEO_TDR_FAILURE (nvlddmkm.sys)
  Reset Windows Update? -> not done automatically. Run again and choose 'ask me before each fix' to do it.
"""

PERSONAL = ["alice", "alice-laptop", "HomeNet-5G", "WD-WCC4N1234567", "C02XK0ABJG5J", "192.168.1.23", "3c:22:fb:12:34:56",
            "alice.smith@example.com", "123e4567-e89b-12d3-a456-426614174000", "tax return", "fe80::1c2b",
            "DESKTOP-7Q2X9LM"]


class ReportPage(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="unbrick-rh-")
        self.bk = os.path.join(self.d, "Backups", "alice-laptop-2026-12-20_1000")
        os.makedirs(self.bk)
        open(os.path.join(self.bk, "etc__sudoers.d__broken"), "w").close()
        os.makedirs(os.path.join(self.d, "Reports"))
        self.rep = os.path.join(self.d, "Reports", "alice-laptop-2026-12-20_1000.txt")
        with open(self.rep, "w") as f:
            f.write(LINUX_REPORT.replace("{bk}", self.bk))

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_parse_badges(self):
        rep = report_html.parse(LINUX_REPORT.replace("{bk}", self.bk))
        st = {c.title: c.status() for c in rep["checks"]}
        self.assertEqual(st["Tools this repair needs"], "green")
        self.assertEqual(st["Disks and free space"], "amber")
        self.assertEqual(st["Network"], "green")
        self.assertEqual(st["Packages"], "amber")
        self.assertEqual(st["Viruses"], "red")
        self.assertEqual(rep["host"], "alice-laptop")
        cmds = [c for _, c in rep["undo"]]
        self.assertIn('sudo mv /etc/sudoers.d/broken.unbrick-off /etc/sudoers.d/broken', cmds)
        self.assertTrue(any("perms-undo.sh" in c for c in cmds))
        self.assertEqual(len(rep["backups"]), 2)
        self.assertTrue(rep["quarantine"])

    def test_windows_format(self):
        rep = report_html.parse(WIN_REPORT)
        self.assertEqual(rep["mode"], "auto")
        st = {c.title: c.status() for c in rep["checks"]}
        self.assertEqual(st, {"Disk health": "green", "System files": "amber", "Crashes": "red"})
        kinds = [k for c in rep["checks"] for k, _ in c.items]
        self.assertIn("fixed", kinds); self.assertIn("needs", kinds)

    def test_pages_written_offline_and_redacted(self):
        p1, p2 = report_html.make(self.rep, system=False)
        self.assertTrue(p1.endswith("alice-laptop-2026-12-20_1000.html"))
        self.assertNotIn("alice", os.path.basename(p2))
        for p in (p1, p2):
            h = open(p, encoding="utf-8").read()
            self.assertNotRegex(h, r"<link|src=\"?https?:|@import|url\(")      # nothing loaded from anywhere
            self.assertIn("prefers-color-scheme:dark", h)
            self.assertIn("b-red", h); self.assertIn("b-amber", h); self.assertIn("b-green", h)
        full = open(p1, encoding="utf-8").read()
        self.assertIn("sudo cp -a", full)                                     # restore command from the backup folder
        self.assertIn("/etc/sudoers.d/broken", full)
        share = open(p2, encoding="utf-8").read()
        for w in PERSONAL:
            self.assertNotIn(w.lower(), share.lower(), w)
        self.assertIn("1.1.1.1", share)                                       # public DNS kept: useful, not personal
        self.assertIn("[home]/…/[file].pdf", share)
        self.assertIn("Personal details removed", share)

    def test_windows_share(self):
        r = report_html.Redactor(WIN_REPORT, "DESKTOP-7Q2X9LM-2026-12-20_1000.txt", system=False)
        out = r(WIN_REPORT + "\n C:\\Users\\Bob\\AppData\\Roaming\\evil.exe\n  SSID 1 : Cafe Guest\n")
        for w in ("DESKTOP-7Q2X9LM", "Bob", "Cafe Guest"):
            self.assertNotIn(w, out)
        self.assertIn("0x00000116", out)                                      # stop codes survive
        self.assertIn("10:01:02", out)                                        # clock times are not IPv6

    def test_newest_and_missing(self):
        self.assertEqual(report_html.newest_report(self.d), self.rep)
        r = subprocess.run([sys.executable, os.path.join(SCAN, "report_html.py"), os.path.join(self.d, "nope.txt")],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(r.returncode, 1)
        self.assertNotIn(b"Traceback", r.stdout)

    def test_explain_box(self):
        with open(self.rep[:-4] + "-ai-explain.json", "w") as f:
            json.dump({"what": "The disk on alice-laptop is failing.", "confidence": "high", "action": "recover",
                       "action_text": explain.ACTIONS["recover"], "source": "rules"}, f)
        p1, p2 = report_html.make(self.rep, system=False)
        self.assertIn("What probably broke", open(p1).read())
        self.assertNotIn("alice-laptop", open(p2).read())


def minidump(path, code, params, bits=64):
    with open(path, "wb") as f:
        if bits == 64:
            h = bytearray(0x2000); h[:8] = b"PAGEDU64"
            struct.pack_into("<I", h, 0x38, code); struct.pack_into("<4Q", h, 0x40, *params)
        else:
            h = bytearray(0x1000); h[:8] = b"PAGEDUMP"
            struct.pack_into("<I", h, 0x20, code); struct.pack_into("<4I", h, 0x24, *params)
        f.write(bytes(h))


class Explain(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="unbrick-ex-")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def rules_for(self, lines):
        evs = [explain.Ev("file", l) for l in lines]
        return explain.rules_explain(explain.compact(evs))

    def test_minidump(self):
        p = os.path.join(self.d, "a.dmp"); minidump(p, 0x7A, (1, 2, 3, 0xFFFFF80012345678))
        self.assertEqual(explain.parse_minidump(p), {"code": 0x7A, "params": [1, 2, 3, 0xFFFFF80012345678]})
        p2 = os.path.join(self.d, "b.dmp"); minidump(p2, 0xD1, (4, 5, 6, 7), bits=32)
        self.assertEqual(explain.parse_minidump(p2)["code"], 0xD1)
        p3 = os.path.join(self.d, "c.dmp"); open(p3, "wb").write(b"MZ" + b"\0" * 300)
        self.assertIsNone(explain.parse_minidump(p3))
        r = self.rules_for([explain.dump_text(explain.parse_minidump(p))] * 2)
        self.assertEqual((r["action"], r["confidence"]), ("drivetools", "medium"))   # 2 disk crashes: test the disk first

    def test_rules(self):
        cases = [
            (["kernel: EXT4-fs error (device mmcblk0p2): ext4_lookup:1785: inode #1234: comm ls: deleted inode"] * 3, "auto", "high"),
            (["kernel: blk_update_request: I/O error, dev sda, sector %d op 0x0:(READ)" % i for i in range(5)], "recover", "high"),
            (["kernel: hwmon hwmon1: Undervoltage detected!"] * 2, "hardware", "high"),
            (["Microsoft-Windows-WER-SystemErrorReporting 1001: The computer has rebooted from a bugcheck. "
              "The bugcheck was: 0x00000116 (0xffffe0012, 0x0, 0x0, 0x0)."] * 2, "drivers", "high"),
            (["kernel: ACPI BIOS Error (bug): Could not resolve symbol [\\_SB.PCI0], AE_NOT_FOUND"], "none", "medium"),
            ([], "none", "medium"),
            (["kernel: Out of memory: Killed process 4242 (chrome)"], "scan", "medium"),
        ]
        for lines, action, conf in cases:
            r = self.rules_for(lines)
            self.assertEqual((r["action"], r["confidence"]), (action, conf), lines[:1])

    def test_canon(self):
        self.assertIn("stop code 0x0000007A KERNEL_DATA_INPAGE_ERROR", explain.canon("BugCheck 1001: bugcheck was: 0x0000007a (0x1)"))

    def test_validate(self):
        ok, _ = explain.validate("What broke: The graphics driver keeps crashing.\nConfidence: medium\nAction: drivers\n")
        self.assertEqual(ok["action"], "drivers")
        bad = ["", "nonsense", "What broke: The disk is failing.\nConfidence: sure\nAction: recover",
               "What broke: The disk is failing.\nConfidence: high\nAction: format-disk",
               "What broke: It broke it broke it broke it broke it broke.\nConfidence: low\nAction: scan",
               "What broke: The power supply is too weak.\nConfidence: high\nAction: drivers",
               "What broke: Crash in libfoo.dylib happened today.\nConfidence: low\nAction: scan",
               "What broke: <one short plain-English sentence>\nConfidence: low\nAction: none"]
        for b in bad:
            self.assertIsNone(explain.validate(b)[0], b)
        up, _ = explain.validate("What broke: THE DISK IS FAILING TO READ DATA.\nConfidence: high\nAction: recover")
        self.assertEqual(up["what"], "The disk is failing to read data.")

    def test_combine(self):
        rules = {"what": "Disk failing.", "confidence": "high", "action": "recover", "lines": []}
        ai = {"what": "Memory is bad.", "confidence": "high", "action": "memtest"}
        self.assertEqual(explain.combine(ai, rules)["source"], "rules")
        ai2 = {"what": "The disk is wearing out.", "confidence": "medium", "action": "drivetools"}
        r = explain.combine(ai2, rules)
        self.assertEqual((r["source"], r["confidence"], r["what"]), ("both", "high", "Disk failing."))
        unsure = {"what": "Errors.", "confidence": "low", "action": "scan", "lines": []}
        r = explain.combine(ai, unsure)
        self.assertEqual((r["source"], r["action"], r["confidence"]), ("ai", "memtest", "medium"))

    def test_grammar_lists_every_action(self):
        g = explain.grammar()
        for a in explain.ACTIONS:
            self.assertIn('"%s"' % a, g)

    def test_ips_and_wer(self):
        p = os.path.join(self.d, "Safari-2026-12-19.ips")
        with open(p, "w") as f:
            f.write(json.dumps({"app_name": "Safari", "bug_type": "309"}) + "\n" + json.dumps(
                {"exception": {"type": "EXC_BAD_ACCESS", "signal": "SIGSEGV"}, "faultingThread": 0,
                 "threads": [{"frames": [{"imageIndex": 0}]}], "usedImages": [{"name": "WebCore"}]}))
        self.assertEqual(explain.parse_ips(p), "app crash: Safari crashed (EXC_BAD_ACCESS SIGSEGV) in WebCore")
        k = os.path.join(self.d, "Kernel-2026.panic")
        with open(k, "w") as f:
            f.write(json.dumps({"bug_type": "210"}) + "\n" + json.dumps({"panicString": "panic(cpu 2 caller 0x1): watchdog timeout: no checkins from watchdogd"}))
        self.assertIn("watchdog timeout", explain.parse_ips(k))
        w = os.path.join(self.d, "Report.wer")
        with open(w, "wb") as f:
            f.write("Version=1\r\nEventType=APPCRASH\r\nSig[0].Value=game.exe\r\nSig[3].Value=d3d11.dll\r\nSig[6].Value=c0000005\r\n".encode("utf-16"))
        self.assertEqual(explain.parse_wer(w), "app crash: game.exe crashed in d3d11.dll (code 0xc0000005)")

    def run_main(self, *args, env=None):
        e = dict(os.environ, **(env or {}))
        r = subprocess.run([sys.executable, os.path.join(SCAN, "explain.py")] + list(args), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env=e, timeout=120)
        self.assertNotIn(b"Traceback", r.stdout + r.stderr)
        return r

    def log(self, lines):
        p = os.path.join(self.d, "journal.txt")
        with open(p, "w") as f: f.write("\n".join(lines) + "\n")
        return p

    def test_main_without_model(self):
        stick = os.path.join(self.d, "stick"); os.makedirs(os.path.join(stick, "Reports"))
        log = self.log(["2026-12-20T10:00:00+0000 pi kernel: EXT4-fs error (device mmcblk0p2): bad inode"] * 3)
        r = self.run_main("--json", "--stick", stick, "--log", log, env={"UNBRICK_MODEL": "", "UNBRICK_LLAMA": ""})
        j = json.loads(r.stdout)
        self.assertEqual((j["source"], j["action"]), ("rules", "auto"))
        self.assertIn("isn't on this stick", j["ai_skipped"])
        self.assertTrue(os.path.isfile(j["saved"]) and j["saved"].endswith("-ai-explain.txt"))
        self.assertTrue(os.path.isfile(j["saved"][:-4] + ".json"))

    @unittest.skipIf(os.name == "nt", "stand-in runner is a shell script")
    def test_fake_runner(self):
        stick = os.path.join(self.d, "stick"); os.makedirs(os.path.join(stick, "Tools", "AI"))
        model = os.path.join(stick, "Tools", "AI", "qwen2.5-0.5b-instruct-q4_k_m.gguf")
        open(model, "wb").write(b"GGUF" + b"\0" * 1000)
        runner = os.path.join(self.d, "bin", "llama-completion"); os.makedirs(os.path.dirname(runner))
        log = self.log(["kernel: nouveau 0000:01:00.0: fifo: fault 01 [WRITE] at 0000 engine 00 [GR] client 0f"] * 2
                       + ["kernel: some unknown thing failed"])
        usb = self.log(["kernel: usb 1-1.4: device not accepting address 5, error -71"] * 3)
        usb2 = os.path.join(self.d, "usb.txt"); os.replace(usb, usb2)
        log = self.log(["kernel: nouveau 0000:01:00.0: fifo: fault 01 [WRITE] at 0000 engine 00 [GR] client 0f"] * 2
                       + ["kernel: some unknown thing failed"])
        for body, src, extra, lg in (
                ('printf "What broke: The graphics driver keeps crashing.\\nConfidence: high\\nAction: drivers\\n"', "both", "agree", log),
                ('echo "I think the computer is sad"', "rules", "required shape", log),
                ("sleep 60", "rules", "longer than", log),
                ('printf "What broke: The memory is faulty and damaged.\\nConfidence: high\\nAction: memtest\\n"', "rules", "", log),
                ('printf "What broke: A USB device keeps dropping off, likely a bad cable or port.\\nConfidence: high\\nAction: hardware\\n"', "ai", "", usb2)):
            with open(runner, "w") as f:
                f.write('#!/bin/sh\ncase "$1" in --version) echo "version: 1 (test)"; exit 0;; esac\n%s\n' % body)
            os.chmod(runner, 0o755)
            r = self.run_main("--json", "--no-save", "--stick", stick, "--log", lg, "--max-seconds", "3",
                              env={"UNBRICK_LLAMA": runner, "UNBRICK_MODEL": ""})
            j = json.loads(r.stdout)
            self.assertEqual(j["source"], src, body)
            self.assertIn(extra, j.get("ai_skipped", "") + j.get("note", ""))
            if src == "both": self.assertEqual(j["action"], "drivers")
            if src == "ai": self.assertEqual((j["action"], j["confidence"]), ("hardware", "medium"))

    def test_safe_extract(self):
        import tarfile, io
        bad = os.path.join(self.d, "llama-x-bin-ubuntu-x64.tar.gz")
        with tarfile.open(bad, "w:gz") as t:
            data = b"#!/bin/sh\n"
            ti = tarfile.TarInfo("../escape.sh"); ti.size = len(data); t.addfile(ti, io.BytesIO(data))
            ti = tarfile.TarInfo("llama/llama-completion"); ti.size = len(data); ti.mode = 0o755; t.addfile(ti, io.BytesIO(data))
        dest = os.path.join(self.d, "out"); os.makedirs(dest)
        try:
            explain._safe_extract(bad, dest)
        except Exception:
            pass
        self.assertFalse(os.path.exists(os.path.join(self.d, "escape.sh")))


class LearnHW(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="unbrick-lh-")
        self.stick = os.path.join(self.d, "stick")
        os.makedirs(os.path.join(self.stick, "ScanAndFix")); os.makedirs(os.path.join(self.stick, "Learned"))
        for f in ("learn.sh", "learnhw.py"):
            shutil.copy(os.path.join(SCAN, f), os.path.join(self.stick, "ScanAndFix", f))
        self.report = os.path.join(self.d, "r.txt")
        with open(self.report, "w") as f:
            f.write("[3/9] Crashes\n  ALERT 2 blue screens: stop code 0x00000116 VIDEO_TDR_FAILURE (nvlddmkm.sys)\n"
                    "  WARNING display driver stopped responding and has recovered\n")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_signature(self):
        s = learnhw.signature(open(self.report).read())
        self.assertIn("stop:0x116", s); self.assertIn("driver:nvlddmkm.sys", s); self.assertIn("gpu:nvidia", s)
        self.assertEqual(learnhw.signature("  OK: no file system errors\n  nothing found\n"), [])

    def test_hardware_is_private(self):
        hw = learnhw.hardware()
        for k in ("model", "cpu", "gpu", "disk", "os", "os_build", "arch"):
            self.assertIn(k, hw)
        blob = json.dumps(hw).lower()
        import socket, getpass
        host = socket.gethostname().split(".")[0].lower()
        if len(host) > 3 and host not in learnhw.GENERIC and host not in ("imac", "macbook"):
            self.assertNotIn(host, blob)
        user = getpass.getuser().lower()
        if len(user) > 3 and user not in learnhw.GENERIC:
            self.assertNotIn(user, blob)
        self.assertNotIn("serial", blob)

    def test_rank_prefers_same_hardware_and_error(self):
        hw = {"model": "Dell XPS 15 9500", "cpu": "intel", "gpu": "intel+nvidia", "disk": "nvme", "os": "Windows 11 Home", "os_build": "10.0.26100.2605"}
        other = {"model": "HP Pavilion", "cpu": "amd", "gpu": "amd", "disk": "ssd", "os": "Windows 10 Pro", "os_build": "10.0.19045.1"}
        words = ["display", "driver", "stopped", "responding", "recovered"]
        cases = [
            {"fixed": "yes", "keys": words, "sig": [], "hw": other, "problems": ["many words"], "commands": ["a"]},
            {"fixed": "yes", "keys": ["display"], "sig": ["stop:0x116", "driver:nvlddmkm.sys"], "hw": other, "problems": ["p"], "commands": ["b"]},
            {"fixed": "partly", "keys": ["display"], "sig": ["stop:0x116"], "hw": hw, "problems": ["p"], "commands": ["c"]},
            {"fixed": "yes", "keys": ["unrelated", "words"], "sig": ["disk:io-error"], "hw": hw, "problems": ["p"], "commands": ["d"]},
            {"date": "2026-01-01", "os": "Windows AMD64", "fixed": "yes", "keys": words, "problems": ["old"], "commands": ["e"]},
        ]
        got = [r[-1]["commands"][0] for r in learnhw.rank(cases, words, ["stop:0x116", "driver:nvlddmkm.sys"], hw)]
        self.assertEqual(got[:2], ["c", "b"])           # same hardware + same error first, then same error elsewhere
        self.assertIn("e", got)                          # old cases without hardware still match by words
        self.assertNotIn("d", got)

    def test_learn_sh_hands_over(self):
        ailog = os.path.join(self.d, "ai.txt")
        with open(ailog, "w") as f:
            f.write("$ pnputil /enum-drivers\nsome output\n$ C:\\Users\\Alice\\tool.exe /fix\n")
        sh = os.path.join(self.stick, "ScanAndFix", "learn.sh")
        r = subprocess.run(["bash", sh, "record", self.report, ailog, "yes"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertIn(b"Repairs learned so far: 1", r.stdout)
        case = json.loads(open(os.path.join(self.stick, "Learned", "cases.jsonl")).read().splitlines()[0])
        self.assertIn("stop:0x116", case["sig"])
        self.assertIn("hw", case)
        self.assertEqual(case["commands"][1], "C:\\Users\\USER\\tool.exe /fix")
        r = subprocess.run(["bash", sh, "recall", self.report], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertIn(b"FIXED IT", r.stdout)
        self.assertIn(b"same error", r.stdout)


if __name__ == "__main__":
    unittest.main()
