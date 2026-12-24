#!/usr/bin/env python3
"""Stash's fake pop-up cartoon must never appear by itself: it looks like the scam it makes fun of.  python3 tests/test_round2_scenes.py"""
import sys, unittest
from pathlib import Path
from unittest import mock
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT / "ScanAndFix"))
import gui

class Scenes(unittest.TestCase):
    def test_no_tool_output_plays_the_fake_pop_ups(self):
        lines = ["    locked in quarantine: /x/y.7z", "0 files quarantined", "Removed 3 website(s) that sent scam notifications", "2 site(s) may send notifications"]
        with mock.patch.object(gui, "OS", "Darwin"), mock.patch.dict(gui.JOBS, {"j": {}}), mock.patch.object(gui, "play_scene") as play, mock.patch.object(gui, "scenes_on", return_value=True):
            for l in lines: gui.scene_watch("j", l)
            for a in ("scan", "auto", "tool"): gui.scenes_after("j", a)
            self.assertEqual([c for c in play.call_args_list if c.args[0] == "popups"], [])
    def test_the_cartoon_says_it_is_one(self):
        src = (ROOT / "pet/scenes.py").read_text(encoding="utf-8")
        for bad in ("SECURITY ALERT", "CLEAN NOW\"", "Call support"): self.assertNotIn(bad, src)
        self.assertIn("Not real. Nothing is wrong", src)

if __name__ == "__main__": unittest.main()
