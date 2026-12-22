#!/usr/bin/env python3
"""Privacy page tests: the page can't fall behind the code, and the connection check sees real connections.
Nothing here uses the internet."""
import io, os, re, socket, subprocess, sys, tempfile, time, unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SF = ROOT / "ScanAndFix"
sys.path.insert(0, str(SF))
import privacy as P

NET = re.compile(r"urlopen\(|socket\.create_connection|http\.client\.HTTP|HTTPSConnection|Invoke-WebRequest|Invoke-RestMethod|WebClient|DownloadFile|"
                 r"\bcurl\s+-|\bwget\s+-|/dev/tcp/|\bping -c|Test-Connection|apt-get (?:install|download|update)|Update-MpSignature|\bfreshclam\b.*--config")
# gui.py talks only to its own helper on this computer; safety.py only names package commands in a comment
LOCAL = {"gui.py", "safety.py"}


def source():
    for p in sorted(SF.rglob("*")):
        rel = p.relative_to(SF).as_posix()
        if p.suffix in (".py", ".sh", ".ps1", ".command") and "tests" not in rel and "ransomlab/" not in rel and p.name != "privacy.py":
            code = "\n".join(l for l in p.read_text(errors="replace").splitlines() if not l.lstrip().startswith("#"))
            yield rel, code


class Facts(unittest.TestCase):
    def test_every_script_that_uses_the_network_is_listed(self):
        listed = {f for c in P.CONTACTS for f in c[4]}
        missing = [r for r, code in source() if NET.search(code) and r not in listed | LOCAL]
        self.assertEqual(missing, [], "these scripts use the network but privacy.py doesn't say so")

    def test_listed_scripts_exist(self):
        for c in P.CONTACTS:
            for f in c[4]: self.assertTrue((SF / f).is_file(), f)

    def test_guide_matches_the_page(self):
        self.assertEqual((ROOT / "Guides" / "Privacy and trust.md").read_text(encoding="utf-8"), P.guide())

    def test_tools_that_copy_logins_are_disclosed(self):
        self.assertIn("login.keychain-db", (SF / "diskguard.py").read_text())
        self.assertIn("keychain", " ".join(P.PASSWORDS))


class Watch(unittest.TestCase):
    def test_which_programs_are_ours(self):
        procs = {1: (0, "init"), 10: (1, "/Applications/Unbrick.app/Contents/MacOS/Unbrick --serve x"), 11: (10, "curl https://x"), 12: (11, "child"),
                 20: (1, "python3 /S/ScanAndFix/live.py"), 30: (1, "/usr/bin/ssh unbrick-notes"), 40: (10, "python3 /S/ScanAndFix/privacy.py watch"), 41: (40, "lsof"),
                 50: (1, r'"C:\Program Files\Unbrick.exe"'), 60: (1, "chrome --user-data-dir=/tmp/unbrick-window")}
        self.assertEqual(set(P.ours(procs, None, "/S", 40)), {10, 11, 12, 20, 50, 60})

    def test_where(self):
        for ip, w in (("127.0.0.1", "this computer"), ("::1", "this computer"), ("::ffff:127.0.0.1", "this computer"), ("192.168.1.5", "your network"),
                      ("fe80::1%en0", "your network"), ("140.82.121.6", "internet"), ("2606:4700::1111", "internet")):
            self.assertEqual(P.where(ip), w, ip)

    def test_lsof_output(self):
        t = "p42\nf3\nn127.0.0.1:5000\nf4\nn10.0.0.2:51000->140.82.121.6:443\np43\nf5\nn[2001:db8::2]:5->[2606:4700::1111]:443\n"
        self.assertEqual(P.parse_lsof(t), {(42, "140.82.121.6", 443), (43, "2606:4700::1111", 443)})

    def test_never_says_none_when_it_cannot_look(self):
        def no(): raise P.CantLook("x")
        out = io.StringIO()
        with patch.object(P, "look", no), redirect_stdout(out): self.assertEqual(P.watch(0), 2)
        self.assertNotIn("none seen", out.getvalue())

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux")
    def test_sees_a_real_connection_of_a_script_on_the_stick(self):
        with tempfile.TemporaryDirectory() as d, socket.socket() as srv:
            srv.bind(("127.0.0.1", 0)); srv.listen(); port = srv.getsockname()[1]
            s = Path(d, "ScanAndFix"); s.mkdir(); (s / "x.py").write_text(f"import socket,time\nc=socket.create_connection(('127.0.0.1',{port}))\ntime.sleep(30)\n")
            p = subprocess.Popen([sys.executable, str(s / "x.py")])
            try:
                srv.settimeout(10); c = srv.accept()[0]; self.addCleanup(c.close)
                with patch.object(P, "ours", lambda procs, app, me=None, f=P.ours: f(procs, app, d, -1)): _, cons, _ = P.look()
                self.assertIn((p.pid, "127.0.0.1", port), cons)
            finally: p.kill(); p.wait()


if __name__ == "__main__":
    unittest.main()
