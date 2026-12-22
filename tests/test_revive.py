#!/usr/bin/env python3
"""Tests for "Back from the dead", "Louder speakers" and "Stretch the memory".  python3 tests/test_revive.py"""
import contextlib, io, os, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
ROOT = Path(__file__).resolve().parent.parent
os.environ["UNBRICK_STICK"] = tempfile.mkdtemp()
sys.path.insert(0, str(ROOT / "ScanAndFix"))
import louder as L, morememory as M, revive as R

def out(f, *a):
    b = io.StringIO()
    with contextlib.redirect_stdout(b): rc = f(*a)
    return rc, b.getvalue()

class Revive(unittest.TestCase):
    def order(self, disk, mode="auto", rescue=False):
        ran = []
        def tool(name, *a, mode=None): ran.append((name, a, mode)); return disk if name == "diskguard.py" else 0
        with mock.patch.object(R, "tool", tool), mock.patch.object(R, "RESCUE", rescue), mock.patch.object(R, "wants_fix", lambda: mode == "auto"):
            rc, text = out(R.main, [])
        return rc, text, [r[0] for r in ran], ran
    def test_a_dying_disk_stops_everything(self):
        for rescue in (False, True):
            rc, text, names, _ = self.order(3, rescue=rescue)
            self.assertEqual((rc, names), (0, ["diskguard.py"])); self.assertIn("Copy my files off", text)
    def test_no_fix_when_the_disk_could_not_be_checked(self):
        self.assertEqual(self.order(2)[2], ["diskguard.py"])
    def test_disk_check_never_starts_a_copy(self):
        self.assertEqual(self.order(0)[3][0], ("diskguard.py", ("check",), "scan"))
    def test_rescue_repairs_the_start_and_nothing_of_its_own(self):
        self.assertEqual(self.order(0, rescue=True)[2], ["diskguard.py", "bootdoctor.py"])
        self.assertEqual(self.order(1)[2], ["diskguard.py", "lifesupport.py", "morememory.py", "batterydoctor.py"])
    def test_makers(self):
        self.assertEqual([R.maker(w.split()) for w in ("Dell XPS", "macbook air", "ThinkPad T14", "acer")], ["dell", "apple", "lenovo", None])
        for m in list(R.MAKERS) + ["acer"]:
            t = out(R.nopower, [m])[1]; self.assertIn("swollen", t); self.assertLess(t.index("STOP first"), t.index("  1. "))

class Louder(unittest.TestCase):
    def test_headphones_are_recognised(self):
        for s in ("Bluetooth_Headphones", "bluez_output.AA", "analog-output-headphones", "AirPods Pro", "USB Headset", "Galaxy Buds"): self.assertTrue(L.EARS.search(s), s)
        for s in ("Built-in Audio Analog Stereo", "analog-output-speaker", "MacBook Air Speakers"): self.assertFalse(L.EARS.search(s), s)
    def windows(self, cur, args=()):
        reg = {"v": cur}; calls = []
        def ps(s, t=0):
            calls.append(s)
            if s.startswith("(Get"): return reg["v"]
            if "Remove-Item" in s: reg["v"] = ""
            elif "Set-Item" in s: reg["v"] = s.split("UserDuckingPreference ")[1].split()[0]
            return ""
        with mock.patch.object(L, "OS", "Windows"), mock.patch.object(L, "ps", ps), mock.patch.object(L, "wants_fix", lambda: True):
            out(L.main, []); on = reg["v"]; out(L.main, ["undo"])
        return on, reg["v"]
    def test_windows_call_setting_goes_back(self):
        self.assertEqual(self.windows(""), ("3", "")); self.assertEqual(self.windows("1"), ("3", "1"))
    def mac(self, dev):
        calls = []
        def run(c, t=0):
            calls.append(c)
            if c[0] == "system_profiler": return f"        {dev}:\n          Default Output Device: Yes\n"
            return "output volume:40, input volume:50, alert volume:100, output muted:true" if c[-1] == "get volume settings" else ""
        with mock.patch.object(L, "OS", "Darwin"), mock.patch.object(L, "run", run), mock.patch.object(L, "wants_fix", lambda: True):
            out(L.main, []); out(L.main, ["undo"])
        return [c[-1] for c in calls if c[-1].startswith("set")]
    def test_mac_only_touches_its_own_speakers(self):
        self.assertEqual(self.mac("MacBook Air Speakers"), ["set volume output volume 100 without output muted", "set volume output volume 40 with output muted"])
        self.assertEqual(self.mac("AirPods Pro"), [])

class Memory(unittest.TestCase):
    def test_mac_numbers(self):
        a, b = M.mac_stats("Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages stored in compressor:   200000.\nPages occupied by compressor:   50000.\n")
        self.assertEqual((a, b), (200000 * 16384, 50000 * 16384)); self.assertIn("extra room", M.stretch(a, b))
    def test_no_gain_is_never_claimed_without_one(self):
        self.assertIsNone(M.stretch(0, 0)); self.assertIsNone(M.stretch(5e7, 6e7))
    def test_windows_is_left_alone_when_it_will_not_say(self):
        calls = []
        def ps(s, t=0): calls.append(s); return ""
        with mock.patch.object(M, "ps", ps), mock.patch.object(M, "ps_json", lambda s, t=0: []), mock.patch.object(M, "wants_fix", lambda: True):
            self.assertEqual(out(M.windows)[0], 2)
        self.assertFalse([c for c in calls if "Enable" in c])

if __name__ == "__main__": unittest.main()
