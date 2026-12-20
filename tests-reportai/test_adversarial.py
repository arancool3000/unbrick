"""Adversarial tests for the report page, the error explainer and hardware learning: planted programs and links
in shared temp folders, hostile file names in restore lines, damaged inputs, slow-regex lines, privacy gaps."""
import json, os, re, shlex, stat, subprocess, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SF = os.path.join(os.path.dirname(HERE), "ScanAndFix")
sys.path.insert(0, SF)
import explain, learnhw, report_html  # noqa: E402

POSIX = os.name != "nt"


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="rai-adv-")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.d, ignore_errors=True)

    def w(self, name, data, mode="w"):
        p = os.path.join(self.d, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, mode) as f: f.write(data)
        return p


@unittest.skipUnless(POSIX, "ownership checks are POSIX")
class PlantedFiles(Base):
    def test_shared_folder_is_not_trusted(self):
        d = os.path.join(self.d, "shared"); os.mkdir(d); os.chmod(d, 0o777)      # anyone may write, no sticky bit
        exe = self.w("shared/llama-completion", "#!/bin/sh\nexit 0\n"); os.chmod(exe, 0o755)
        self.assertFalse(explain._owned_safely(exe))
        self.assertIsNone(explain._private_dir(d))
        own = os.path.join(self.d, "mine"); self.assertEqual(explain._private_dir(own), own)
        self.assertEqual(stat.S_IMODE(os.stat(own).st_mode) & 0o077, 0)
        os.chmod(exe, 0o777)
        self.assertFalse(explain._owned_safely(exe))                          # writable by others itself

    def test_env_runner_in_shared_folder_ignored(self):
        d = os.path.join(self.d, "shared"); os.mkdir(d); os.chmod(d, 0o777)
        exe = self.w("shared/llama-completion", "#!/bin/sh\ntouch %s/RAN\nexit 0\n" % self.d); os.chmod(exe, 0o755)
        old = os.environ.get("UNBRICK_LLAMA")
        os.environ["UNBRICK_LLAMA"] = exe
        try:
            explain.find_runner(os.path.join(self.d, "nostick"))
        finally:
            if old is None: os.environ.pop("UNBRICK_LLAMA")
            else: os.environ["UNBRICK_LLAMA"] = old
        self.assertFalse(os.path.exists(os.path.join(self.d, "RAN")))

    def test_cache_name_is_per_account(self):
        src = open(os.path.join(SF, "explain.py")).read()
        self.assertNotIn('"unbrick-llama-%s-%s" % (LLAMA, plat))', src)      # the old shared name
        self.assertNotIn('"/var/tmp/unbrick-reports"', src)

    def test_writes_do_not_follow_links(self):
        target = self.w("precious.txt", "KEEP")
        link = os.path.join(self.d, "page.html"); os.symlink(target, link)
        for writer in (explain._write_new, report_html._write_new):
            if not os.path.lexists(link): os.symlink(target, link)
            writer(link, "new")
            self.assertEqual(open(target).read(), "KEEP")
            self.assertFalse(os.path.islink(link))
            os.remove(link)

    def test_reports_fallback_refuses_planted_folder(self):
        ro = os.path.join(self.d, "ro"); os.mkdir(ro); os.chmod(ro, 0o500)      # stick can't be written
        if os.access(ro, os.W_OK): self.skipTest("running as root: every folder is writable")
        d = explain.reports_dir(ro)
        self.assertTrue(d is None or d.endswith("unbrick-reports-%d" % os.geteuid()) or "unbrick-reports" in d)
        if d: self.assertTrue(explain._owned_safely(d))


class RestoreLines(Base):
    @unittest.skipUnless(POSIX, "shell quoting")
    def test_hostile_backup_names_cannot_run_anything(self):
        bk = os.path.join(self.d, "bk"); os.mkdir(bk)
        names = ['etc__$(touch PWNED)', 'etc__a"; rm -rf ~; echo "', "etc__it's", "etc__`id`", "etc__sudoers"]
        for n in names: self.w("bk/" + n, "x")
        for line in report_html.backup_cmds(bk):
            argv = shlex.split(line)
            self.assertEqual(argv[:3], ["sudo", "cp", "-a"], line)
            self.assertEqual(len(argv), 5, line)                               # nothing extra became a command
            self.assertIn(os.path.basename(argv[3]), names)
            self.assertEqual(argv[4], "/" + os.path.basename(argv[3]).replace("__", "/"))

    def test_switched_off_line_quoted(self):
        rep = report_html.parse("[1/1] X\nFIXED: switched /etc/a$(id)b off (rename it back to undo)\n")
        cmd = rep["undo"][0][1]
        if POSIX: self.assertEqual(shlex.split(cmd), ["sudo", "mv", "/etc/a$(id)b.unbrick-off", "/etc/a$(id)b"])


class DamagedInputs(Base):
    REPORT = "=== Scan & Fix: box, 2026-12-20 10:00 (mode: auto) ===\n[1/1] Disk\nWARNING: slow\nDone.\n"

    def test_damaged_explain_file_still_makes_page(self):
        rp = self.w("Reports/box-2026-12-20_1000.txt", self.REPORT)
        for bad in ('{"what": 123}', '{"what": "x", "confidence": ["a"], "action_text": null}', "[1,2]",
                    '{"what": "<b>x</b>", "note": {"a": 1}, "confidence": "certain"}', "\x00\xff", ""):
            self.w("Reports/box-2026-12-20_1000-ai-explain.json", bad)
            p1, p2 = report_html.make(rp, system=False)
            h = open(p1, encoding="utf-8").read()
            self.assertIn("Every check", h)
            self.assertNotIn("<b>x</b>", h)

    def test_binary_and_huge_report(self):
        rp = self.w("Reports/box-2026-12-20_1000.txt", os.urandom(200000), "wb")
        p1, p2 = report_html.make(rp, system=False)
        self.assertTrue(os.path.getsize(p1) > 0)
        line = ("A1-" * 100000) + " " + ("a." * 100000) + " " + ("x" * 100000)
        rp = self.w("Reports/box-2026-12-20_1001.txt", self.REPORT + line + "\n")
        t = time.time(); report_html.make(rp, system=False)
        self.assertLess(time.time() - t, 10)

    def test_damaged_crash_reports(self):
        bodies = ['{"bug_type":"309"}\n[1,2,3]', '{"bug_type":"210"}\n"text"',
                  '{"bug_type":"309","app_name":{"x":1}}\n{}', '{"bug_type":"309"}\n{"threads":"x","usedImages":5}',
                  "[]\nzzz", "", "\xff\xfe"]
        for i, b in enumerate(bodies):
            p = self.w("r%d.ips" % i, b)
            t = explain.parse_ips(p)
            self.assertTrue(t is None or isinstance(t, str))
            if t: self.assertNotIn("{", t)
        for data in (b"PAGEDU64" + b"\xff" * 0x58, b"PAGEDUMP\x01", b"", b"\xff\xfeA\x00="):
            p = self.w("x.bin", data, "wb")
            self.assertTrue(explain.parse_minidump(p) is None or isinstance(explain.parse_minidump(p), dict))
            self.assertTrue(explain.parse_wer(p) is None or isinstance(explain.parse_wer(p), str))

    def test_main_survives_damaged_logs(self):
        logs = [self.w("a.ips", '{"bug_type":"309"}\n[1]'), self.w("b.log", "\x00" * 1000 + "kernel: I/O error\n")]
        cmd = [sys.executable, os.path.join(SF, "explain.py"), "--no-ai", "--no-save", "--json"]
        for l in logs: cmd += ["--log", l]
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        self.assertNotIn(b"Traceback", r.stdout + r.stderr)
        self.assertIn("action", json.loads(r.stdout.decode()))


class Privacy(Base):
    def test_windows_user_folder_with_space(self):
        t = r"FIXED: removed C:\Users\John Smith\AppData\Local\Temp\evil.exe"
        out = report_html.share_text(t, system=False)
        for w in ("John", "Smith", "evil"): self.assertNotIn(w, out)
        a = learnhw.anon(t)
        self.assertNotIn("Smith", a)
        self.assertNotIn("Smith", explain.anon(t))

    def test_nothing_is_sent(self):
        for f in ("explain.py", "report_html.py", "learnhw.py"):
            src = open(os.path.join(SF, f), encoding="utf-8").read()
            self.assertNotRegex(src, r"urllib|http\.client|import requests|\.connect\(|create_connection|smtplib|ftplib")
            self.assertNotRegex(src, r"--model-url|-hf\b|--hf-repo")          # llama.cpp never downloads


if __name__ == "__main__":
    unittest.main()
