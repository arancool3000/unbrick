#!/usr/bin/env python3
"""A blocklist in the hosts file must stay quiet and untouched; a real hijack must still show.  python3 tests/test_scamcheck.py"""
import contextlib, io, sys, unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ScanAndFix"))
import scamcheck

class Hosts(unittest.TestCase):
    def check(self, text):
        out, saved = io.StringIO(), io.StringIO(); saved.close = lambda: None
        def fake(path, mode="r", **kw): return saved if "w" in mode else io.StringIO(text)
        with mock.patch.object(scamcheck, "open", fake, create=True), mock.patch.object(scamcheck, "backup"), mock.patch.object(scamcheck, "MODE", "auto"), contextlib.redirect_stdout(out):
            scamcheck.hosts()
        return out.getvalue(), saved.getvalue()
    def test_a_huge_blocklist_is_neither_reported_nor_removed(self):
        text = "127.0.0.1 localhost\n" + "".join(f"{ip} ads{i}.example.shop apple-login{i}.top\n" for i in range(5000) for ip in ("0.0.0.0", "::", "::1"))
        out, saved = self.check(text); self.assertNotIn("WARNING", out); self.assertEqual(saved, ""); self.assertIn("15000 addresses are blocked", out)
        self.assertLess(len(out.splitlines()), 5)
    def test_hijacks_and_blocked_updates_still_show_and_only_they_are_removed(self):
        out, saved = self.check(":: ads.example.shop\n6.6.6.6 www.mybank.com\n0.0.0.0 swscan.apple.com\n:: www.google.com\n")
        self.assertEqual(out.count("WARNING"), 3); self.assertEqual(saved.strip(), ":: ads.example.shop")
    def test_many_hijacks_are_summarised(self):
        out, _ = self.check("".join(f"6.6.6.6 site{i}.com\n" for i in range(500)))
        self.assertEqual(out.count("WARNING"), 10); self.assertIn("490 more", out)

if __name__ == "__main__": unittest.main()
