#!/usr/bin/env python3
"""The stick moves between computers: undo must never put one computer's settings onto another.  python3 tests/test_round2_undo_pc.py"""
import contextlib, io, json, os, sys, tempfile, shutil, unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ScanAndFix"))
import drivers, lifesupport, scamcheck, slowpc

class OtherComputer(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d, True); self.ran = []
        fake = lambda cmd, *a, **k: self.ran.append(cmd) or (0, "")
        for o, n, v in ((slowpc, "_PC", "aaaa1111"), (drivers, "REP", self.d), (drivers, "UNDO", self.d + "/drivers-undo.json"), (drivers, "OS", "Linux"), (drivers, "run", fake),
                        (lifesupport, "STATE", self.d), (lifesupport, "LOG", self.d + "/applied.json"),
                        (scamcheck, "UNDO", self.d + "/scam"), (scamcheck, "STAMP", "20260101-000000")):
            p = mock.patch.object(o, n, v); p.start(); self.addCleanup(p.stop)
    def undo(self, m):
        out = io.StringIO()
        with contextlib.redirect_stdout(out): m.undo()
        return out.getvalue()
    def on(self, pc): slowpc._PC = pc
    def test_drivers(self):
        self.assertTrue(drivers.note_undo({"os": "Linux", "done": [["apt", "firmware-x"]]}))
        self.on("bbbb2222"); self.assertIn("Nothing to undo", self.undo(drivers)); self.assertEqual(self.ran, [])
        self.on("aaaa1111"); self.assertIn("Undone", self.undo(drivers)); self.assertIn("firmware-x", self.ran[0])
    def test_drivers_record_from_another_system(self):
        Path(drivers.UNDO).write_text(json.dumps({"os": "Windows", "point": True})); self.assertIn("another computer", self.undo(drivers)); self.assertEqual(self.ran, [])
    def test_scamcheck(self):
        f = Path(self.d) / "hosts"; f.write_text("computer A"); scamcheck.backup(str(f)); f.write_text("computer B")
        self.on("bbbb2222"); self.assertIn("another computer", self.undo(scamcheck)); self.assertEqual(f.read_text(), "computer B")
        self.on("aaaa1111"); self.undo(scamcheck); self.assertEqual(f.read_text(), "computer A")
    def test_life_support(self):
        cap = Path(self.d) / "cpu0"; cap.mkdir(); speed = cap / "scaling_max_freq"; speed.write_text("1")
        lifesupport.remember("cpu-linux", {str(cap): "A"}); self.on("bbbb2222")
        self.assertIn("another computer", self.undo(lifesupport)); self.assertEqual(speed.read_text(), "1")
        lifesupport.remember("cpu-linux", {str(cap): "B"}); self.assertIn("kept", self.undo(lifesupport)); self.assertEqual(speed.read_text(), "B")
        self.on("aaaa1111"); self.undo(lifesupport); self.assertEqual(speed.read_text(), "A")

if __name__ == "__main__": unittest.main()
