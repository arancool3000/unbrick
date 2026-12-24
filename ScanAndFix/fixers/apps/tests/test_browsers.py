#!/usr/bin/env python3
"""Tests for browsers.py with real broken sample profiles. Run: python3 tests/test_browsers.py"""
import os, sys, json, shutil, tempfile, unittest, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
APPS = os.path.dirname(HERE)
sys.path.insert(0, APPS)
sys.path.insert(0, HERE)
import browsers as B          # noqa: E402
import make_samples           # noqa: E402

SCRIPT = os.path.join(APPS, "browsers.py")


def inproc(*args, procs=frozenset()):
    """Run browsers.main in this process with a fake process list (a real browser may be open on the test machine)."""
    import io, contextlib
    orig = B.running_processes
    B.running_processes = lambda: set(procs)
    B.COUNTS.update(found=0, fixed=0, left=0)
    B.QUIET = False
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rc = B.main(list(args))
    finally:
        B.running_processes = orig
    return rc, buf.getvalue(), ""


def run(*args):
    p = subprocess.run([sys.executable, "-I", SCRIPT] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return p.returncode, p.stdout.decode(), p.stderr.decode()


class Rules(unittest.TestCase):
    def test_search(self):
        self.assertIsNone(B.search_problem("{google:baseURL}search?q={searchTerms}"))
        self.assertIsNone(B.search_problem("https://duckduckgo.com/?q={searchTerms}"))
        self.assertIsNone(B.search_problem("https://www.google.co.uk/search?q=x"))
        self.assertIn("doesn't know", B.search_problem("http://search.hijack-sample.test/q?s=x"))
        self.assertIn("tracking", B.search_problem("https://search.yahoo.com/yhs/search?hspart=abc&p=x"))

    def test_pages(self):
        self.assertIsNone(B.page_problem("https://www.bbc.co.uk/"))
        self.assertIsNone(B.page_problem("chrome://newtab/"))
        self.assertIsNone(B.page_problem("about:home"))
        self.assertIsNotNone(B.page_problem("http://www.nationzoom.test/"))
        self.assertIsNotNone(B.page_problem("http://mysearchdial.test/"))

    def test_mozlz4_roundtrip_and_damage(self):
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "s.json.mozlz4")
            B.write_mozlz4(p, {"a": "b" * 300})
            self.assertEqual(B.read_mozlz4(p), ({"a": "b" * 300}, "ok"))
            with open(p, "r+b") as f:
                f.seek(14); f.write(b"\xff\xff\xff\xff")
            self.assertEqual(B.read_mozlz4(p)[1], "damaged")
            with open(p, "wb") as f:
                f.write(b"garbage")
            self.assertEqual(B.read_mozlz4(p)[1], "damaged")
        finally:
            shutil.rmtree(d)

    def test_lz4_with_match(self):
        # real LZ4 block with a back-reference: literals "abcd", then copy 8 bytes from offset 4
        block = bytes([0x44]) + b"abcd" + bytes([4, 0]) + bytes([0x10]) + b"!"
        self.assertEqual(B.lz4_block_decompress(block, 13), b"abcdabcdabcd!")

    def test_policies(self):
        self.assertTrue(B.chromium_policy_issues({"ExtensionInstallForcelist": ["aaaa;https://x.test/u.xml"]}))
        self.assertTrue(B.chromium_policy_issues({"ProxyServer": "1.2.3.4:8080", "ProxyMode": "fixed_servers"}))
        self.assertFalse(B.chromium_policy_issues({"HomepageLocation": "https://intranet.example.org/"}))
        self.assertTrue(B.firefox_policy_issues({"policies": {"Extensions": {"Install": ["https://x.test/a.xpi"]}}}))
        self.assertFalse(B.firefox_policy_issues({"policies": {"DisableTelemetry": True}}))


class Profiles(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="apps-home-")
        self.run_dir = tempfile.mkdtemp(prefix="apps-run-")
        make_samples.main(self.home)

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)
        shutil.rmtree(self.run_dir, ignore_errors=True)

    def test_scan_finds_everything_and_changes_nothing(self):
        before = sorted(os.path.relpath(os.path.join(r, f), self.home) for r, d, fs in os.walk(self.home) for f in fs)
        rc, out, err = run("scan", "--home", self.home, "--managed", "no")
        self.assertEqual(err, "")
        self.assertEqual(rc, 2, out)
        for s in ('Chrome (profile "Default"): search engine changed to a known hijacker (search.searchmarquis.test), and 2 more problems',
                  'Chrome (profile "Profile 1"): its settings file is damaged',
                  'Firefox (profile "default-release"): a user.js file forces'):
            self.assertIn(s, out)
        self.assertEqual(out.count("FOUND"), 3)                  # one line a browser
        issues = " | ".join(w for r, d, f in os.walk(self.home) for w, k in
                            (B.check_chromium_profile("Chrome", r) if "Preferences" in f else B.check_firefox_profile(r, False) if "prefs.js" in f else []))
        for s in ('extension "Super Search Tab": it changes the search engine to a known hijacker (feed.searchbaron.test)',
                  "home page changed to a known hijacker (www.nationzoom.test)", "its own proxy (127.0.0.1:3999) doesn't answer",
                  "search engine changed to a known hijacker (www.nationzoom.test)", 'add-on "Fast Find"'):
            self.assertIn(s, issues)
        self.assertNotIn("Edge", out)
        self.assertNotIn('"clean"', out)
        after = sorted(os.path.relpath(os.path.join(r, f), self.home) for r, d, fs in os.walk(self.home) for f in fs)
        self.assertEqual(before, after)
        self.assertNotIn(os.path.basename(self.home), out)       # no home-folder names in the output

    def test_fix_keeps_bookmarks_and_logs_every_move(self):
        rc, out, err = inproc("fix", "--run-dir", self.run_dir, "--home", self.home, "--managed", "no")
        self.assertEqual(rc, 1, out)
        self.assertEqual(out.count(" FIXED browsers: "), 3, out)
        chrome = [r for r, d, f in os.walk(self.home) if r.lower().endswith(os.path.join("chrome", "default"))][0]
        for keep in ("Bookmarks", "Login Data", "History", "Web Data"):
            self.assertTrue(os.path.exists(os.path.join(chrome, keep)), keep)
        self.assertFalse(os.path.exists(os.path.join(chrome, "Preferences")))
        fx = [r for r, d, f in os.walk(self.home) if r.endswith("x1y2z3.default-release")][0]
        for keep in ("places.sqlite", "logins.json", "key4.db"):
            self.assertTrue(os.path.exists(os.path.join(fx, keep)), keep)
        for gone in ("prefs.js", "user.js", "search.json.mozlz4", "extensions"):
            self.assertFalse(os.path.exists(os.path.join(fx, gone)), gone)
        with open(os.path.join(self.run_dir, "restore.log")) as f:
            log = [l.rstrip("\n").split("\t") for l in f]
        moved = [l for l in log if l[0] == "MOVED"]
        backups = [l for l in log if l[0] == "BACKUP"]
        self.assertEqual(len(backups), 3)
        for l in moved:
            self.assertEqual(len(l), 5)
            self.assertTrue(os.path.exists(os.path.join(self.run_dir, l[2])), l)
        for b in backups:   # backup has the keepers, not the cache
            bd = os.path.join(self.run_dir, b[2])
            self.assertFalse(os.path.exists(os.path.join(bd, "Cache")))
        self.assertTrue(any(os.path.exists(os.path.join(self.run_dir, b[2], "Bookmarks")) for b in backups))
        # second scan is clean (verify-after)
        rc, out, err = run("scan", "--home", self.home, "--managed", "no")
        self.assertEqual(rc, 0, out)
        # undo by hand (what the OS scripts do): move back, then scan finds the problems again
        for l in reversed(moved):
            orig = l[1]
            shutil.move(os.path.join(self.run_dir, l[2]), orig)
        rc, out, err = run("scan", "--home", self.home, "--managed", "no")
        self.assertEqual(rc, 2)
        self.assertIn("search.searchmarquis.test", out)

    def test_open_browser_is_left_alone(self):
        rc, out, _ = inproc("fix", "--run-dir", self.run_dir, "--home", self.home, "--managed", "no",
                            procs={"firefox", "chrome", "google chrome"})
        self.assertEqual(rc, 2)
        self.assertEqual(B.COUNTS["fixed"], 0)
        self.assertIn("is open, so it was not reset", out)
        chrome = [r for r, d, f in os.walk(self.home) if r.lower().endswith(os.path.join("chrome", "default"))][0]
        self.assertTrue(os.path.exists(os.path.join(chrome, "Preferences")))

    def test_bad_arguments_plain_line(self):
        rc, out, err = run("explode")
        self.assertEqual(rc, 3)
        self.assertEqual(err, "")
        self.assertIn("SKIPPED browsers", out)


if __name__ == "__main__":
    unittest.main(verbosity=1)
