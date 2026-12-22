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
            if "EqualizerAPO" in s: return ""
            if "ARCHITECTURE" in s: return "AMD64"
            if s.startswith("(Get"): return reg["v"]
            if "Remove-Item" in s: reg["v"] = ""
            elif "Set-Item" in s: reg["v"] = s.split("UserDuckingPreference ")[1].split()[0]
            return ""
        with mock.patch.object(L, "OS", "Windows"), mock.patch.object(L, "ps", ps), mock.patch.object(L, "driver", lambda t: 0), mock.patch.object(L, "wants_fix", lambda: True):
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
        with mock.patch.object(L, "OS", "Darwin"), mock.patch.object(L, "run", run), mock.patch.object(L, "driver", lambda t: 0), mock.patch.object(L, "wants_fix", lambda: True):
            out(L.main, []); out(L.main, ["undo"])
        return [c[-1] for c in calls if c[-1].startswith("set")]
    def test_mac_only_touches_its_own_speakers(self):
        self.assertEqual(self.mac("MacBook Air Speakers"), ["set volume output volume 100 without output muted", "set volume output volume 40 with output muted"])
        self.assertEqual(self.mac("AirPods Pro"), [])

    def test_mac_boost_opens_and_undo_removes_it(self):
        d = Path(tempfile.mkdtemp()); z, app = d / "Unbrick-Boost.zip", d / "Applications" / "Unbrick Boost.app"; z.write_bytes(b"zip"); calls = []
        def run(c, t=0):
            calls.append(c[0])
            if c[0] == "system_profiler": return "        MacBook Air Speakers:\n          Default Output Device: Yes\n"
            if c[0] == "sw_vers": return self.ver
            if c[0] == "ditto": app.mkdir(parents=True)
            return "output volume:100, output muted:false" if c[-1] == "get volume settings" else ""
        done = mock.Mock(returncode=0)
        def go(*a):
            calls.clear()
            with mock.patch.multiple(L, OS="Darwin", run=run, BOOST_ZIP=str(z), BOOST_APP=str(app), driver=lambda t: calls.append(t) or 0), mock.patch.object(L.subprocess, "run", lambda *a, **k: done): return out(L.main, list(a))[1]
        self.ver = "14.2.1"; go(); self.assertNotIn("ditto", calls)                      # Check installs nothing
        with mock.patch.object(L, "wants_fix", lambda: True):
            self.assertIn("menu bar", go()); self.assertTrue(app.is_dir()); self.assertNotIn("eqmac", calls)
            self.assertIn("removed", go("undo")); self.assertFalse(app.exists()); self.assertIn("Nothing to undo", go("undo"))
            for self.ver in ("14.1", "10.15.7"): go(); self.assertIn("eqmac", calls)    # too old: eqMac instead
            self.ver = "26.1"; go(); self.assertIn("ditto", calls); go("undo")
    def test_windows_driver_settings_go_back_byte_for_byte(self):
        d = tempfile.mkdtemp(); c = Path(d, "config.txt"); old = b"Preamp: -6 dB\r\nInclude: example.txt\r\n# caf\xe9\r\n"; c.write_bytes(old)
        ps = lambda s, t=0: d if "EqualizerAPO" in s else "3"
        with mock.patch.object(L, "OS", "Windows"), mock.patch.object(L, "ps", ps):
            out(L.main, []); self.assertEqual(c.read_bytes(), old)                  # Check changes nothing
            with mock.patch.object(L, "wants_fix", lambda: True):
                text = out(L.main, [])[1]; out(L.main, []); self.assertEqual(c.read_text(), L.LOUD); self.assertIn("headphones", text)
            out(L.main, ["undo"])
        self.assertEqual(c.read_bytes(), old)
    def test_the_warning_comes_before_anything_is_boosted(self):
        for s in ("Linux", "Windows", "Darwin"):
            with mock.patch.multiple(L, OS=s, run=lambda c, t=0: "", ps=lambda s, t=0: "3", driver=lambda t: 0): text = out(L.main, [])[1]
            self.assertLess(text.index("wears small speakers out"), text.index("[2/2]")); self.assertIn("crackles or buzzes", text)
        html = (ROOT / "ScanAndFix" / "gui.html").read_text(encoding="utf-8"); self.assertIn("Boost the speakers? Playing very loud for hours", html)
    def test_a_check_never_downloads(self):
        def boom(t): raise AssertionError("downloaded")
        with mock.patch.object(L, "driver", boom), mock.patch.object(L, "OS", "Windows"), mock.patch.object(L, "ps", lambda s, t=0: "" if "Equal" in s else "3"): out(L.main, [])
    def test_boost_is_the_same_amount_everywhere(self):
        import math
        self.assertEqual(L.BOOST, 125); self.assertAlmostEqual(60 * math.log10(L.BOOST / 100), L.GAIN, 1)
    def test_a_changed_driver_download_is_refused(self):
        import thirdparty as T
        for i in ("equalizerapo", "eqmac"):
            t = next(x for x in T.load() if x["id"] == i); to = tempfile.mkdtemp()
            self.assertTrue(t["save"].endswith((".exe", ".dmg")))   # the download address ends in a random name, which wouldn't open
            with mock.patch.object(T, "get", lambda u: (b"<html>not it</html>", u)): self.assertEqual(out(T.fetch_one, t, to)[0], "bad")
            self.assertFalse([f for _, _, f in os.walk(to) if f])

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
