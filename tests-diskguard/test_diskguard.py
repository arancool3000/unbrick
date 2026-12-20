#!/usr/bin/env python3
"""Unit tests for ScanAndFix/diskguard.py (no real drives needed).   python3 tests-diskguard/test_diskguard.py
Covers the health grading (synthetic smartctl JSON, no real serial numbers), the system-log classifier, the
ddrescue-compatible map, the copy order, safe file names, and the copier helper including a read that never
answers (a named pipe), skipped files, the manifest, checksums and resuming."""
import hashlib, json, os, shutil, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "ScanAndFix"))
os.environ.setdefault("UNBRICK_STICK", tempfile.mkdtemp(prefix="dg-stick-"))
import diskguard as g


def ata(attrs, passed=True, selftest=None, errors=0):
    j = {"smart_status": {"passed": passed},
         "ata_smart_attributes": {"table": [{"id": i, "value": v, "thresh": 0, "when_failed": wf, "raw": {"value": r}}
                                            for i, v, r, wf in attrs]},
         "power_on_time": {"hours": 1234}, "temperature": {"current": 35}}
    if selftest: j["ata_smart_self_test_log"] = {"standard": {"table": [{"status": {"passed": False, "string": selftest}}]}}
    if errors: j["ata_smart_error_log"] = {"summary": {"count": errors}}
    return j

def nvme(**kw):
    log = {"critical_warning": 0, "available_spare": 100, "available_spare_threshold": 10, "percentage_used": 3, "media_errors": 0}
    log.update(kw)
    return {"smart_status": {"passed": True}, "nvme_smart_health_information_log": log}

def grade(j=None, log=None, probe=None):
    f = g.facts_from_smartctl(j) if j else {}
    return g.grade_facts(f, log, probe)


class Grading(unittest.TestCase):
    def test_healthy_hdd(self):
        gr, why, notes, cable = grade(ata([(5, 100, 0, ""), (197, 100, 0, ""), (198, 100, 0, ""), (199, 200, 0, "")]))
        self.assertEqual(gr, "healthy"); self.assertFalse(cable); self.assertEqual(why, [])

    def test_pending_sectors_fail(self):
        gr, why, _, _ = grade(ata([(197, 100, 8, "")]))
        self.assertEqual(gr, "failing"); self.assertIn("pending", why[0])

    def test_uncorrectable_fail(self):
        self.assertEqual(grade(ata([(198, 100, 2, "")]))[0], "failing")
        self.assertEqual(grade(ata([(187, 100, 3, "")]))[0], "failing")

    def test_reallocated_worn_then_failing(self):
        self.assertEqual(grade(ata([(5, 99, 10, "")]))[0], "worn")
        self.assertEqual(grade(ata([(5, 80, 120, "")]))[0], "failing")

    def test_packed_raw_value(self):            # some drives pack extra counters above the low 16 bits
        self.assertEqual(grade(ata([(5, 100, (7 << 32) | 0, "")]))[0], "healthy")

    def test_smart_failed_status(self):
        self.assertEqual(grade(ata([], passed=False))[0], "failing")

    def test_attribute_past_threshold(self):
        self.assertEqual(grade(ata([(1, 5, 0, "FAILING_NOW")]))[0], "failing")

    def test_selftest_read_failure(self):
        self.assertEqual(grade(ata([], selftest="Completed: read failure"))[0], "failing")

    def test_error_log_is_worn(self):
        self.assertEqual(grade(ata([], errors=4))[0], "worn")

    def test_crc_is_cable_note_not_failure(self):
        gr, why, notes, cable = grade(ata([(199, 200, 37, "")]))
        self.assertEqual(gr, "healthy"); self.assertTrue(any("cable" in n for n in notes)); self.assertFalse(cable)

    def test_kernel_link_errors_pause_for_cable(self):
        gr, why, notes, cable = grade(ata([]), log={"medium": 0, "io": 0, "link": 4})
        self.assertTrue(cable)
        self.assertEqual(g.overall([{"grade": gr, "cable": cable}]), ("healthy", True))

    def test_nvme(self):
        self.assertEqual(grade(nvme())[0], "healthy")
        self.assertEqual(grade(nvme(percentage_used=91))[0], "worn")
        self.assertEqual(grade(nvme(percentage_used=90))[0], "healthy")
        self.assertEqual(grade(nvme(media_errors=2))[0], "failing")
        self.assertEqual(grade(nvme(critical_warning=0x08))[0], "failing")
        self.assertEqual(grade(nvme(critical_warning=0x04))[0], "failing")
        self.assertEqual(grade(nvme(available_spare=5))[0], "failing")
        self.assertEqual(grade(nvme(critical_warning=0x02))[0], "healthy")       # was hot once: a note only

    def test_log_and_probe(self):
        self.assertEqual(grade(None, log={"medium": 1, "io": 0, "link": 0})[0], "failing")
        self.assertEqual(grade(None, log={"medium": 0, "io": 3, "link": 0})[0], "worn")
        self.assertEqual(grade(None, log={"medium": 0, "io": 12, "link": 0})[0], "failing")
        self.assertEqual(grade(None, log={"medium": 0, "io": 0, "link": 0})[0], "healthy")
        self.assertEqual(grade(None, None, {"done": 24, "errors": 2, "slow": 0, "stalled": 0})[0], "failing")
        self.assertEqual(grade(None, None, {"done": 24, "errors": 0, "slow": 4, "stalled": 0})[0], "worn")
        self.assertEqual(grade(None, None, None)[0], "unknown")

    def test_windows_counters(self):
        self.assertEqual(g.grade_facts({"source": "Windows", "passed": True, "win_uncorrected": 3}, None, None)[0], "failing")
        self.assertEqual(g.grade_facts({"source": "Windows", "passed": True, "win_warning": True}, None, None)[0], "worn")

    def test_reasons_are_plain(self):
        for j in (ata([(197, 100, 8, ""), (5, 80, 300, "")], passed=False), nvme(media_errors=9, critical_warning=12)):
            for r in grade(j)[1]:
                self.assertNotIn("Traceback", r); self.assertTrue(r[0].islower() or r[0].isdigit())


class Log(unittest.TestCase):
    LINES = [
        "ata3.00: failed command: READ FPDMA QUEUED",
        "ata3.00: error: { UNC }",
        "sd 2:0:0:0: [sda] tag#5 Sense Key : Medium Error [current]",
        "I/O error, dev sda, sector 123456 op 0x0:(READ) flags 0x0 phys_seg 1 prio class 2",
        "ata3: SError: { 10B8B BadCRC }",
        "ata3.00: ICRC ABRT",
        "Buffer I/O error on dev dm-3, logical block 1234, async page read",
        "usb 1-1: new high-speed USB device number 4",
        "EXT4-fs (sdb1): mounted filesystem",
    ]

    def test_classify(self):
        self.assertEqual([g.classify(x) for x in self.LINES],
                         ["io", "medium", "medium", "io", "link", "link", "io", "", ""])

    def test_attribution(self):
        import re
        pat = re.compile(r"(?<![\w-])(?:sda(?:p?\d+)?|\[sda\]|ata3(?:\.\d\d)?|sd 2:0:0:0)(?![\w-])")
        c = g.count_lines(self.LINES, pat)
        self.assertEqual(c, {"medium": 2, "io": 2, "link": 2})
        self.assertEqual(g.count_lines(["I/O error, dev sdab, sector 1"], pat)["io"], 0)
        self.assertEqual(g.count_lines(["I/O error, dev sda2, sector 1"], pat)["io"], 1)


class MapFile(unittest.TestCase):
    def test_set_merge_save_load(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, "x.map")
        m = g.Map(10 * g.MiB, p)
        m.set(0, g.MiB, "+"); m.set(g.MiB, g.MiB, "+"); m.set(3 * g.MiB, 4096, "*")
        self.assertEqual(m.blocks[0], [0, 2 * g.MiB, "+"])
        self.assertEqual(sum(b[1] for b in m.blocks), 10 * g.MiB)
        self.assertEqual(m.count("*"), 4096)
        m.save()
        txt = open(p).read()
        self.assertIn("0x00000000  0x00200000  +", txt)
        m2 = g.Map(10 * g.MiB, p)
        self.assertEqual(m2.blocks, m.blocks)
        shutil.rmtree(d)


class Order(unittest.TestCase):
    def test_bookmarks_then_small_new(self):
        now = time.time()
        it = [g.Item("big-new", "a", 2 * g.GiB, now, 2), g.Item("small-old", "b", 1000, now - 1e6, 2),
              g.Item("small-new", "c", 2000, now, 2), g.Item("bookmarks", "d", 50 * g.MiB, now - 1e7, 0),
              g.Item("mid", "e", 10 * g.MiB, now, 1)]
        self.assertEqual([x.src for x in g.order(it)], ["bookmarks", "small-new", "small-old", "mid", "big-new"])

    def test_safe_names(self):
        self.assertEqual(g.safe_part('a:b?c*"d<e>|f'), "a_b_c__d_e__f")
        self.assertEqual(g.safe_part("CON.txt"), "_CON.txt")
        self.assertEqual(g.safe_part("trailing. "), "trailing")
        self.assertTrue(len(g.safe_part("x" * 400 + ".jpg").encode()) < 220)
        self.assertEqual(g.safe_rel("a/../b/./c"), "a/b/c")


@unittest.skipIf(os.name == "nt", "named pipes are a Unix test")
class Copier(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="dg-")
        self.src = os.path.join(self.d, "home", "sam")
        for sub, n in (("Documents", 30), ("Pictures/2024", 20), ("Downloads", 5), (".cache/x", 5)):
            os.makedirs(os.path.join(self.src, sub), exist_ok=True)
            for i in range(n):
                with open(os.path.join(self.src, sub, f"f{i}.txt"), "wb") as fh: fh.write(os.urandom(100 + i * 37))
        prof = os.path.join(self.src, ".mozilla", "firefox", "abc.default")
        os.makedirs(prof); open(os.path.join(prof, "places.sqlite"), "wb").write(b"bookmarks")
        open(os.path.join(prof, "cookies.sqlite"), "wb").write(b"not wanted")
        os.mkfifo(os.path.join(self.src, "Documents", "hangs.txt"))
        self.dest = os.path.join(self.d, "dest"); os.makedirs(self.dest)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_stall_is_skipped_not_waited_for(self):
        fifo = os.path.join(self.src, "Documents", "hangs.txt")
        gr = g.Grab(self.dest, 2)
        t = time.time()
        r = gr.copy(g.Item(fifo, "sam/Documents/hangs.txt", 10, 0, 2), False)
        self.assertEqual(r, "stalled"); self.assertLess(time.time() - t, 6)
        ok = gr.copy(g.Item(os.path.join(self.src, "Documents", "f1.txt"), "sam/Documents/f1.txt", 137, 0, 2), False)
        self.assertEqual(ok, "ok")
        gr.close()
        man = [json.loads(l) for l in open(os.path.join(self.dest, "manifest.jsonl"))]
        self.assertEqual([m["status"] for m in man], ["skipped", "ok"])
        self.assertFalse(os.path.exists(os.path.join(self.dest, "sam", "Documents", "hangs.txt.unbrick-part")))
        # run again: the stalled file is not tried again (no hammering), the copied one is not copied again
        gr2 = g.Grab(self.dest, 2)
        self.assertEqual(gr2.copy(g.Item(fifo, "sam/Documents/hangs.txt", 10, 0, 2), False), "already")
        gr2.close()

    def test_plan_and_grab(self):
        w = g.Walker(3)
        items = g.plan_home(w, self.src, "sam"); w.close()
        rels = {i.rel for i in items}
        self.assertIn("sam/Browsers/Firefox/abc.default/places.sqlite", rels)
        self.assertNotIn("sam/Browsers/Firefox/abc.default/cookies.sqlite", rels)
        self.assertFalse(any("/.cache/" in r for r in rels))
        self.assertEqual(len([r for r in rels if "/Documents/" in r]), 30)     # the pipe is not a file: not listed
        gr = g.Grab(self.dest, 3)
        for it in g.order(items): gr.copy(it, False)
        gr.close()
        self.assertEqual(gr.copied, 56)
        # checksums match the originals
        for line in open(os.path.join(self.dest, "SHA256SUMS")):
            h, rel = line.rstrip("\n").split("  ", 1)
            self.assertEqual(hashlib.sha256(open(os.path.join(self.dest, rel), "rb").read()).hexdigest(), h)
        self.assertEqual(g.cmd_verify([self.dest], []), 0)
        # dates kept
        a = os.path.join(self.src, "Documents", "f3.txt"); b = os.path.join(self.dest, "sam", "Documents", "f3.txt")
        self.assertAlmostEqual(os.path.getmtime(a), os.path.getmtime(b), delta=1)
        # resume: nothing copied twice
        gr2 = g.Grab(self.dest, 3)
        for it in items: gr2.copy(it, False)
        gr2.close(); self.assertEqual(gr2.copied, 0)

    def test_fat_and_no_room(self):
        gr = g.Grab(self.dest, 3)
        self.assertEqual(gr.copy(g.Item("/nonexistent", "x/big.mov", 5 * g.GiB, 0, 2), True), "toobig")
        self.assertEqual(gr.copy(g.Item("/nonexistent", "x/huge.mov", 1 << 60, 0, 2), False), "nofit")
        self.assertEqual(gr.copy(g.Item("/nonexistent", "x/gone.txt", 5, 0, 2), False), "gone")
        gr.close()

    def test_grab_command_from_folder(self):
        out = os.path.join(self.d, "out")
        os.environ["MODE"] = "auto"; g.MODE = "auto"
        args = ([], [], {"from": [os.path.join(self.src, "Documents")], "to": out, "timeout": "2", "countdown": "0"})
        if g.disks_of_path(self.src):
            with self.assertRaises(g.Stop): g.cmd_grab(*args)          # same drive as the source: refused
        real = g.disks_of_path
        g.disks_of_path = lambda p: {"failing"} if os.path.abspath(p).startswith(self.src) else {"other"}
        try: rc = g.cmd_grab(*args)
        finally: g.disks_of_path = real
        self.assertEqual(rc, 0)
        root = os.path.join(out, f"Rescued-{g.HOST}")
        self.assertTrue(os.path.isfile(os.path.join(root, "README.txt")))
        n = sum(1 for _ in open(os.path.join(root, "SHA256SUMS")))
        self.assertEqual(n, 30)

    def test_dest_on_failing_drive_refused(self):
        bad = g.disks_of_path(self.d)
        if not bad: self.skipTest("can't tell which drive holds the temp folder here")
        with self.assertRaises(g.Stop): g.choose_dest(bad, 0, os.path.join(self.d, "x"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
