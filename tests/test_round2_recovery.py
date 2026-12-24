"""Deep Recovery and Card keeper, second round: one test for each thing that would lose somebody's file or mislead them.
Everything happens in a temporary folder; drives, snapshots and par2 are stand-ins."""
import argparse, contextlib, io, json, os, re, shutil, sys, tempfile, time, unittest, zipfile
from unittest import mock

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(ROOT, "ScanAndFix"))
import deeprecover as dr, cardkeeper as ck


def docx(text="budget ", n=60):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z: z.writestr("[Content_Types].xml", "x"); z.writestr("word/document.xml", "<w:p>" + text * n + "</w:p>")
    return b.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp(prefix="recovery-")); self.addCleanup(shutil.rmtree, self.d, True)
        self.home, self.stick, self.usb = (os.path.join(self.d, x) for x in ("anna", "stick", "SANDISK"))
        for x in (self.home, self.stick, self.usb): os.makedirs(x)

    def put(self, path, data=b"x", when=None):
        p = os.path.join(self.d, path); os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f: f.write(data)
        if when: os.utime(p, (when, when))
        return p

    def files(self, top):
        return sorted(os.path.relpath(os.path.join(r, f), top) for r, _, fs in os.walk(top) for f in fs)


@unittest.skipIf(os.name == "nt", "folders stand in for drives here")
class Search(Base):
    def go(self, *argv, same=False, places=(), snaps=(), memory=(), rc=0):
        """Run a search as the app does. The home is on disk a; the stick on b, or on a too when same."""
        on = lambda p: {"b"} if (p.startswith(self.stick) and not same) or p.startswith(self.usb) else {"a"}
        out = io.StringIO()
        with mock.patch.multiple(dr, homes=lambda: [self.home], drives_of=on, _snapshots=lambda: list(snaps), is_admin=lambda: True, DRIVES=(), OS="Linux",
                                 places=lambda theirs: list(places), memory_files=lambda: list(memory)), contextlib.redirect_stdout(out), mock.patch.dict(os.environ, UNBRICK_DEBUG="1"):
            self.assertEqual(dr.main([*argv, "--stick", self.stick]), rc, out.getvalue())
        self.out = out.getvalue(); return self.out

    def in_trash(self, name="budget.docx", data=None):
        self.put(f"anna/.local/share/Trash/files/{name}", data or docx())
        self.put(f"anna/.local/share/Trash/info/{name}.trashinfo", f"[Trash Info]\nPath=/home/anna/{name}\nDeletionDate=2026-12-20T10:00:00\n".encode())

    def snapshots(self, n, versions=1):
        for i in range(1, n + 1): self.put(f"snap{i:02d}{self.home}/Documents/budget.docx", docx("v%d " % (i % versions)), 1.79e9 + i % versions)
        return [(f"Timeshift snapshot 2026-12-{i:02d}_10-00-00", "dir", (os.path.join(self.d, f"snap{i:02d}"), "/")) for i in range(1, n + 1)]

    def test_the_answer_comes_last_and_is_one_line(self):
        self.in_trash(); self.go("--name", "budget", snaps=self.snapshots(5, 2)); lines = self.out.splitlines()
        self.assertIn("Found 3 copies", lines[-1]); self.assertIn("Open", lines[-1]); self.assertLess(len(lines), 30)
        self.assertTrue(re.search(r"^\[1/2\] ", self.out, re.M) or re.search(r"^\[1/3\] ", self.out, re.M), "the app shows [n/m] steps while it works")
        self.assertNotRegex(self.out, "[\u2013\u2014!]|--carve|candidate|match\\(es\\)")

    def test_the_same_version_in_many_snapshots_is_copied_once(self):
        real, reads = open, []
        with mock.patch.object(dr, "open", lambda p, *a, **k: reads.append(str(p)) or real(p, *a, **k), create=True): self.go("--name", "budget", snaps=self.snapshots(12))
        self.assertEqual(len({r for r in reads if "/snap" in r}), 1)
        got = [f for f in self.files(self.stick) if f.endswith(".docx")]; self.assertEqual(len(got), 1, got); self.assertIn("version 2026-12-12", got[0])      # the newest

    def test_old_versions_cannot_use_up_all_the_time(self):
        s = dr.Session(self.stick, dr.Want("x"), argparse.Namespace(max_minutes=10, max_files=5))
        with s.share(0.5): self.assertLess(s.time_left(), 301)
        self.assertGreater(s.time_left(), 590)

    def test_a_file_that_is_still_there_is_pointed_at_not_copied(self):
        p = self.put("anna/Documents/holiday plans.docx", docx()); self.go("--name", "holiday")
        self.assertIn("still on this computer", self.out.splitlines()[-1]); self.assertIn(p, self.out)
        self.assertEqual(sorted(os.path.basename(f) for f in self.files(self.stick)), ["report.json", "report.txt"])

    def test_photos_does_not_list_every_photo_on_the_computer(self):
        for i in range(30): self.put(f"anna/Pictures/IMG_{i}.jpg", b"\xff\xd8\xff" + bytes(99))
        self.go("--name", "photos", rc=1)

    def test_same_drive_names_the_next_step(self):
        self.go("--name", "budget", same=True, snaps=self.snapshots(1)); self.assertIn(dr.SAVE, self.out.splitlines()[-1]); self.assertIn("plug in", self.out.splitlines()[-1])
        self.go("--name", "budget", same=True, snaps=self.snapshots(1), places=[dict(path=self.usb, name="SANDISK", free=58 << 30, chosen=None)])
        self.assertIn("SANDISK (58.0 GB free)", self.out.splitlines()[-1]); self.assertEqual(self.files(self.usb), [])
        self.assertFalse([f for f in self.files(self.stick) if not f.endswith(("report.txt", "report.json"))])

    def test_same_drive_trash_needs_no_other_drive(self):
        self.in_trash(); self.go("--name", "budget", same=True); self.assertIn("Open the Trash", self.out.splitlines()[-1]); self.assertNotIn("plug in", self.out)

    def test_a_chosen_drive_gets_the_copies(self):
        self.go("--name", "budget", same=True, snaps=self.snapshots(1), places=[dict(path=self.usb, name="SANDISK", free=58 << 30, chosen=os.path.join(self.usb, dr.SAVE))])
        self.assertTrue([f for f in self.files(self.usb) if f.endswith(".docx")]); self.assertEqual(self.files(self.stick), [])

    def test_save_to_refuses_the_drive_being_searched(self):
        inside = os.path.join(self.home, "x"); os.makedirs(inside)
        self.go("--name", "budget", "--save-to", inside, rc=1); self.assertEqual(self.files(self.home), [])
        self.in_trash()
        with mock.patch.object(dr, "drive_known", lambda p, d: True): self.go("--name", "budget", "--save-to", self.usb, same=True)
        self.assertTrue(all(f.startswith(dr.SAVE) for f in self.files(self.usb)) and self.files(self.usb))

    def test_one_file_too_big_does_not_stop_the_rest(self):
        s = dr.Session(self.stick, dr.Want("x"), argparse.Namespace(max_minutes=5, max_files=5)); big, small = self.put("big.mov", bytes(5000)), self.put("small.doc", b"abc")
        with mock.patch.object(s, "_room", lambda n: n < 4000 or n == 20 << 20): self.assertIsNone(s.keep(big, name="big.mov")); self.assertTrue(s.keep(small, name="small.doc"))
        self.assertIn("big.mov", s.missed[0])

    def test_a_refused_trash_is_said(self):
        t = os.path.join(self.home, ".Trash"); os.makedirs(t); real = os.listdir
        with mock.patch.object(dr.os, "listdir", side_effect=lambda p=".": (_ for _ in ()).throw(PermissionError()) if p == t else real(p)): self.go("--name", "budget", rc=1)
        self.assertRegex(self.out, "Not searched: the Trash")

    def test_stopping_keeps_what_was_found(self):
        self.in_trash()
        with mock.patch.object(dr, "app_copies", side_effect=KeyboardInterrupt): self.go("--name", "budget", rc=130)
        with open(re.search(r"/\S.*report\.txt", self.out).group()) as f: self.assertIn("budget (deleted 2026-12-20).docx", f.read())

    def test_memory_documents_are_not_taken_apart(self):
        swap = self.put("pagefile.sys", bytes(5000) + docx("b\u00fcdget sheet ") + bytes(9000) + "Mein B\u00fcdget f\u00fcr 2024 war 500 Euro, dazu kam die Miete noch oben drauf.".encode().lower() + bytes(9000))
        self.go("--name", "B\u00fcdget", memory=[swap]); got = self.files(self.stick)
        self.assertEqual(sum(f.endswith(".docx") for f in got), 1, got); txt = next(f for f in got if "Text pieces" in f)
        with open(os.path.join(self.stick, txt), encoding="utf-8") as f: self.assertIn("mein b\u00fcdget f\u00fcr 2024", f.read())

    def test_a_folder_of_ones_own_called_library_is_searched(self):
        self.put("anna/Documents/Library/budget.docx", docx()); self.put("anna/Library/Caches/budget.docx", docx()); self.go("--name", "budget")
        self.assertIn("Documents/Library", self.out); self.assertNotIn("Caches", self.out)

    def test_rescue_system_does_not_say_nothing_was_found(self):
        with mock.patch.object(dr, "RESCUE", True): self.go("--name", "budget", rc=1)
        self.assertIn("isn't open yet", self.out); self.assertEqual(self.files(self.stick), [])

    def test_windows_recycle_bin_from_linux(self):
        import struct
        path = "C:\\Users\\anna\\budget.docx"
        self.put("disk/$Recycle.Bin/S-1/$IABC.docx", struct.pack("<QQQI", 2, 9, 133_000_000_000_000_000, len(path) + 1) + (path + "\0").encode("utf-16-le")); self.put("disk/$Recycle.Bin/S-1/$RABC.docx", docx())
        s = dr.Session(self.stick, dr.Want("budget"), argparse.Namespace(max_minutes=5, max_files=5))
        with mock.patch.multiple(dr, DRIVES=(os.path.join(self.d, "disk"),), OS="Linux"), contextlib.redirect_stdout(io.StringIO()): dr.trash(s, [])
        self.assertEqual(len(s.found), 1); self.assertTrue(os.path.basename(s.found[0]["file"]).startswith("budget (deleted 2022-"), s.found)

    def test_recovered_files_belong_to_the_person(self):
        calls = []
        with mock.patch.object(dr, "person", lambda: (501, 20)), mock.patch.object(dr.os, "lchown", lambda p, u, g: calls.append((p, u, g))): self.in_trash(); self.go("--name", "budget")
        self.assertIn((os.path.join(self.stick, "Recovered"), 501, 20), calls); self.assertTrue([c for c in calls if c[0].endswith(".docx")])


class Names(unittest.TestCase):
    def test_names(self):
        for q, name, want in (("wed", "weddingspeech.docx", True), ("budget 2024", "hue-bridge-pro-2026-06.json", False), ("budget 2024", "budget 2023.xlsx", True), ("budget 2024", "budget.xlsx", True),
                              ("img 1234", "IMG_1235.jpg", False), ("Muller", "Mu\u0308ller.docx", True), ("\u5199\u771f", "\u5bb6\u65cf\u5199\u771f.jpg", True), ("cat", "application.json", False),
                              ("buget", "budget.xlsx", True), ("the holiday photos", "holiday.jpg", True), ("holiday photos", "holiday photos.zip", True), ("holiday photos", "holiday.docx", False)):
            self.assertEqual(dr.Want(q).score(name)[0] >= dr.THRESH, want, (q, name))
        self.assertGreater(dr.Want("budget 2024").score("budget 2024.xlsx")[0], dr.Want("budget 2024").score("budget 2023.xlsx")[0])

    def test_long_documents_and_many_names_are_quick(self):
        w = dr.Want("wedding speech 2024"); t = time.process_time()
        for i in range(20000): w.score(f"holiday{i % 5000} trip.jpg", 1e9)
        self.assertLess(time.process_time() - t, 3)


class Drives(Base):
    def test_where_copies_may_go(self):
        roots = {n: os.path.join(self.d, "Volumes", n) for n in ("Mine", "Backup", "Empty", "Picked", "Odd")}
        for r in roots.values(): os.makedirs(r)
        os.makedirs(os.path.join(roots["Backup"], "Backups.backupdb")); os.makedirs(os.path.join(roots["Picked"], dr.SAVE.lower()))
        on = lambda p: {"disk0"} if p in (roots["Mine"], "/") else {"st_dev:9"} if p == roots["Odd"] else {"disk4"}
        with mock.patch.multiple(dr, OS="Darwin", drives_of=on, mac_info=lambda d: {}, drive_known=lambda p, d: d == {"disk4"}, homes=lambda: []), \
                mock.patch.object(dr.glob, "glob", lambda p: list(roots.values())), mock.patch.object(dr.os.path, "ismount", lambda p: True), mock.patch.object(dr.shutil, "disk_usage", lambda p: mock.Mock(free=9 << 30)):
            got = dr.places({"disk0"}); out = io.StringIO()
            with contextlib.redirect_stdout(out): dr.main(["places", "--json"])
        self.assertEqual([(x["name"], bool(x["chosen"])) for x in got], [("Picked", True), ("Empty", False)]); self.assertEqual({"path", "name", "free", "chosen"}, set(json.loads(out.getvalue())[0]))

    def test_windows_asks_for_disk_numbers_once(self):
        calls = []; dr.win_letters.cache_clear(); self.addCleanup(dr.win_letters.cache_clear)
        with mock.patch.object(dr, "OS", "Windows"), mock.patch.object(dr, "run", lambda c, t=0, **k: calls.append(c) or (0, "\0 0\r\nC 0\r\nE 12\r\n")):
            self.assertEqual([dr.whole_disks(x) for x in ("C:", "\\\\.\\E:", "C:\\", "Z:")], [{"C:", "disk0"}, {"E:", "disk12"}, {"C:", "disk0"}, {"Z:"}])
        self.assertEqual(len(calls), 1)


@unittest.skipUnless(sys.platform.startswith("linux"), "Card keeper is for Linux")
class Card(Base):
    def setUp(self):
        super().setUp(); st = os.path.join(self.d, "state")
        p = mock.patch.multiple(ck, STATE=st, DB=st + "/fp.json", PAR=st + "/par2", LOG=st + "/log", PROTECT=[self.home]); p.start(); self.addCleanup(p.stop)

    def say(self, fn, *a, **k):
        o = io.StringIO()
        with contextlib.redirect_stdout(o): r = fn(*a, **k)
        return r, o.getvalue()

    def test_repair_data_stays_small_and_leaves_no_litter(self):
        p = self.put("anna/a.bin", os.urandom(9000)); calls = []
        def run(c, **k):
            calls.append((c, k.get("env", {})))
            if c[1] == "repair": self.put("anna/a.bin.1", b"damaged")
            return mock.Mock(returncode=0, stdout="")
        with mock.patch.object(ck.subprocess, "run", run), mock.patch.object(ck.shutil, "which", lambda x: "/x/" + x), mock.patch.object(ck.shutil, "disk_usage", lambda p: mock.Mock(free=1 << 40, total=1 << 40)):
            self.assertTrue(ck.make_par(p)); os.makedirs(os.path.dirname(ck.par_for(p)), exist_ok=True); open(ck.par_for(p), "w").close(); self.assertTrue(ck.repair(p))
        self.assertIn("-s4096", calls[0][0]); self.assertEqual(calls[0][1]["OMP_NUM_THREADS"], "1"); self.assertEqual(os.listdir(self.home), ["a.bin"])

    def test_other_drives_and_shares_are_left_alone(self):
        for x in ("own", "nas", "usbdisk", "card2"): self.put(f"anna/{x}/f")
        m = {"/": ("/dev/mmcblk0p2", "ext4"), **{os.path.join(self.home, k): v for k, v in {"nas": ("//box/s", "cifs"), "usbdisk": ("/dev/sda1", "ext4"), "card2": ("/dev/mmcblk0p3", "ext4")}.items()}}
        with mock.patch.object(ck, "mounts", lambda: m), mock.patch.object(ck, "disk_of", lambda p: "sda" if "usbdisk" in p else "mmcblk0"):
            self.assertEqual(sorted(os.path.relpath(p, self.home) for p in ck.files()), ["card2/f", "own/f"])

    def test_only_real_card_errors_count(self):
        ok = "EXT4-fs (mmcblk0p2): re-mounted. Opts: errors=remount-ro\nmmc1: error -110 whilst initialising SDIO card\nmmc0: new high speed SDHC card\nmmcblk0: mmc0:0001 SD32G 29 GiB\nusb 1-1: device error"
        bad = "blk_update_request: I/O error, dev mmcblk0, sector 1234\nmmc0: Timeout waiting for hardware interrupt.\nmmcblk0: error -110 sending status command\nBuffer I/O error on dev mmcblk0p2, logical block 1\nEXT4-fs error (device mmcblk0p2): ext4_find_entry"
        self.assertEqual((ck.card_errors(ok, "mmcblk0"), ck.card_errors(bad, "mmcblk0")), (0, 5)); self.assertEqual(ck.card_errors("I/O error, dev sda, sector 5", "sda"), 1)

    def test_a_big_file_waits_for_its_days_share(self):
        p = self.put("anna/film.mov", os.urandom(3 << 20))
        with mock.patch.object(ck, "make_par"), mock.patch.object(ck, "REFRESH_MB_PER_DAY", 2):
            db = ck.fingerprint({}, True); i = os.stat(p).st_ino
            self.say(ck.refresh, db); self.assertEqual(os.stat(p).st_ino, i)
            o = self.say(ck.refresh, db)[1]
            if "rewrote 1" not in o: self.skipTest("this file system has no leases")
            self.assertTrue(ck.same(db[p], os.stat(p))); i = os.stat(p).st_ino; self.say(ck.refresh, db); self.assertEqual(os.stat(p).st_ino, i)

    def test_a_file_in_use_is_not_even_copied(self):
        p = self.put("anna/disk.img", bytes(9999))
        with mock.patch.object(ck, "make_par"): db = ck.fingerprint({}, True)
        with open(p), mock.patch.object(ck.shutil, "copyfileobj") as c: self.say(ck.refresh, db)
        c.assert_not_called(); self.assertEqual(os.listdir(self.home), ["disk.img"])

    def test_not_for_an_ordinary_disk(self):
        with mock.patch.object(ck, "on_card", lambda: False), mock.patch.object(ck.subprocess, "run") as r: rc, o = self.say(ck.setup)
        r.assert_not_called(); self.assertEqual(rc, 0); self.assertIn("nothing was changed", o)

    def test_the_weekly_check_does_not_need_a_sunday(self):
        self.put("anna/a", b"abc"); done = []
        with mock.patch.multiple(ck, make_par=mock.DEFAULT, card_health=mock.DEFAULT, scrub=lambda db: done.append(1) or (db, []), refresh=lambda db: db):
            self.say(ck.run); self.say(ck.run); self.assertEqual(len(done), 1)
            old = time.time() - 8 * 86400; os.utime(os.path.join(ck.STATE, "last-scrub"), (old, old)); self.say(ck.run)
        self.assertEqual(len(done), 2); self.assertEqual(os.stat(ck.DB).st_mode & 0o777, 0o600)


if __name__ == "__main__": unittest.main()
