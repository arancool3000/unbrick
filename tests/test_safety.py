#!/usr/bin/env python3
"""Tests for ScanAndFix/safety.py.   python3 -m unittest discover -s tests -v
Everything happens in temporary folders. Nothing on the computer is changed, and no undo points are made
(the Mac and Windows undo commands are only checked as text). The ClamAV test runs only if a virus
database is found (set UNBRICK_CLAMAV_DB, or keep Tools/clamav-db on the stick)."""
import io, os, sys, json, stat, time, shutil, tarfile, zipfile, tempfile, unittest, subprocess

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "ScanAndFix"))
import safety  # noqa: E402

SCRIPT = os.path.join(REPO, "ScanAndFix", "safety.py")
POSIX = os.name == "posix"


def make_zip_bomb(path, depth=5, fanout=10, leaf_mb=10):
    """A real nested zip bomb: a zip of zeros, zipped `fanout` times, `depth` levels deep.
    Unpacked completely it would be leaf_mb * fanout**(depth-1) MB, but the file is only ~20 KB."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("zeros.bin", b"\0" * (leaf_mb * 1024 * 1024))
    blob = buf.getvalue()
    for level in range(1, depth):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for i in range(fanout):
                z.writestr("level%d-%d.zip" % (level, i), blob)
        blob = buf.getvalue()
    with open(path, "wb") as f:
        f.write(blob)
    return leaf_mb * 1024 * 1024 * fanout ** (depth - 1)


def make_overlap_bomb(path, copies=250):
    """A non-nested bomb: many directory entries all pointing at the same compressed data."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("a.bin", b"\0" * (20 * 1024 * 1024))
    data = bytearray(buf.getvalue())
    cd = data.index(b"PK\x01\x02")
    eocd = data.index(b"PK\x05\x06")
    entry = bytes(data[cd:eocd])
    import struct
    out = bytes(data[:cd]) + entry * copies
    end = bytearray(data[eocd:])
    struct.pack_into("<HHII", end, 8, copies, copies, len(entry) * copies, cd)
    with open(path, "wb") as f:
        f.write(out + bytes(end))


class Tmp(unittest.TestCase):
    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp(prefix="unbrick-safety-"))

    def tearDown(self):
        for root, dirs, files in os.walk(self.d):          # undo chmods so cleanup works
            for n in dirs:
                p = os.path.join(root, n)
                if not os.path.islink(p):
                    os.chmod(p, 0o755)
        shutil.rmtree(self.d, ignore_errors=True)

    def p(self, *parts):
        return os.path.join(self.d, *parts)

    def write(self, rel, data=b"x", mode=None):
        path = self.p(rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        if mode is not None:
            os.chmod(path, mode)
        return path


class Limits(unittest.TestCase):
    def test_required_options(self):
        opts = safety.clamav_limits()
        for name in ("--max-filesize", "--max-scansize", "--max-recursion", "--max-files", "--max-scantime"):
            self.assertTrue(any(o.startswith(name + "=") for o in opts), name)
        self.assertIn("--alert-exceeds-max=yes", opts)
        self.assertIn("--heuristic-alerts=yes", opts)

    def test_checked_against_real_clamscan(self):
        clam = os.path.join(REPO, "Tools", "Mac", "clamav", "bin", "clamscan")
        if sys.platform != "darwin" or not os.path.exists(clam):
            clam = shutil.which("clamscan")
        if not clam:
            self.skipTest("no clamscan here")
        opts = safety.clamav_limits(clam)
        rc, out, err = safety._run([clam, "--help"])
        for o in opts:
            self.assertIn(o.split("=")[0], out + err)
        self.assertEqual(len(opts), len(safety.CLAMAV_LIMITS) + len(safety.CLAMAV_OPTIONAL))

    def test_unknown_options_dropped_for_old_clamscan(self):
        old = safety._run
        safety._run = lambda cmd, **kw: (0, "  --max-filesize=#n\n  --max-scansize=#n\n", "")
        try:
            self.assertEqual(safety.clamav_limits("clamscan"), ["--max-filesize=200M", "--max-scansize=400M"])
        finally:
            safety._run = old

    def test_hit_kinds(self):
        self.assertEqual(safety.clam_hit_kind("Heuristics.Limits.Exceeded.MaxFileSize"), "too_big")
        self.assertEqual(safety.clam_hit_kind("Heuristics.Limits.Exceeded.MaxRecursion"), "limit")
        self.assertEqual(safety.clam_hit_kind("Win.Test.EICAR_HDB-1"), "virus")


class ZipBomb(Tmp):
    def test_nested_bomb_detected_without_unpacking(self):
        bomb = self.p("bomb.zip")
        full = make_zip_bomb(bomb)
        self.assertLess(os.path.getsize(bomb), 200 * 1024)
        self.assertGreaterEqual(full, 100 * 1000 * 1024 ** 2)   # ~100 GB if unpacked
        t = time.monotonic()
        codes = [r.code for r in safety.zip_risks(bomb)]
        self.assertLess(time.monotonic() - t, 30)
        self.assertIn("nested", codes)
        allway = [r.code for r in safety.zip_risks(bomb, max_depth=10)]   # look all the way down
        self.assertTrue(set(allway) & set(["too_many", "expands"]), allway)

    def test_deep_and_high_ratio(self):
        deep = self.p("deep.zip")
        make_zip_bomb(deep, depth=16, fanout=2, leaf_mb=1)
        self.assertIn("nested", [r.code for r in safety.zip_risks(deep)])
        single = self.p("zeros.zip")
        make_zip_bomb(single, depth=1, leaf_mb=50)
        self.assertIn("ratio", [r.code for r in safety.zip_risks(single)])

    def test_overlap_bomb_detected(self):
        bomb = self.p("overlap.zip")
        make_overlap_bomb(bomb)
        codes = [r.code for r in safety.zip_risks(bomb)]
        self.assertIn("overlap", codes)
        self.assertIn("expands", codes)

    def test_ordinary_zip_is_fine(self):
        z = self.p("ok.zip")
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as f:
            f.writestr("notes.txt", "hello " * 1000)
            f.writestr("photo.jpg", os.urandom(50000))
        self.assertEqual(safety.zip_risks(z), [])

    def test_traversal_member(self):
        z = self.p("evil.zip")
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("../../escape.txt", "x")
        self.assertIn("bad_name", [r.code for r in safety.zip_risks(z)])

    def test_not_a_zip(self):
        self.write("fake.zip", b"not a zip at all")
        self.assertEqual([r.code for r in safety.zip_risks(self.p("fake.zip"))], ["damaged"])

    def test_clamscan_with_limits_survives_bomb(self):
        clam = os.environ.get("UNBRICK_CLAMSCAN") or (
            os.path.join(REPO, "Tools", "Mac", "clamav", "bin", "clamscan") if sys.platform == "darwin" else shutil.which("clamscan"))
        db = os.environ.get("UNBRICK_CLAMAV_DB") or os.path.join(REPO, "Tools", "clamav-db")
        has_db = os.path.isdir(db) and any(n.endswith((".cvd", ".cld", ".cud")) for n in os.listdir(db))
        if not clam or not os.path.exists(clam) or not has_db:
            self.skipTest("no clamscan or no virus database here")
        wide, deep = self.p("wide.zip"), self.p("deep.zip")
        make_zip_bomb(wide)                                  # ~100 GB of zeros, 10 copies per level
        make_zip_bomb(deep, depth=16, fanout=2, leaf_mb=1)   # zips 16 deep: past --max-recursion
        cmd = [clam, "--database=" + db, "--no-summary"] + safety.clamav_limits(clam) + [wide, deep]
        t = time.monotonic()
        env = dict(os.environ)
        certs = os.path.join(os.path.dirname(os.path.dirname(clam)), "etc", "certs")
        if os.path.isdir(certs):                             # the portable scanner needs its certificates
            env["CVD_CERTS_DIR"] = certs
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600, env=env)
        out = p.stdout.decode("utf-8", "replace")
        self.assertLess(time.monotonic() - t, 600)
        lines = dict(l.rsplit(": ", 1) for l in out.strip().splitlines() if ": " in l)
        self.assertEqual(set(lines), set([wide, deep]), out + p.stderr.decode("utf-8", "replace")[-500:])
        sig = lines[deep].replace(" FOUND", "").strip()
        self.assertIn("MaxRecursion", sig)
        self.assertEqual(safety.clam_hit_kind(sig), "limit", sig)
        self.assertIn(lines[wide], ("OK", "Heuristics.Limits.Exceeded.MaxScanSize FOUND"))  # finished, didn't hang


@unittest.skipUnless(POSIX, "symlink fixtures need a POSIX system")
class Walk(Tmp):
    def test_symlink_loops_not_followed(self):
        os.makedirs(self.p("a", "b"))
        self.write("a/b/file.txt")
        os.symlink("..", self.p("a", "b", "up"))          # loop back to the parent
        os.symlink(self.d, self.p("a", "root"))           # loop back to the top
        os.symlink("y", self.p("x"))                       # x -> y -> x
        os.symlink("x", self.p("y"))
        os.symlink("/", self.p("everything"))             # would walk the whole computer
        w = safety.safe_walk(self.d, seconds=10)
        items = list(w)
        self.assertIsNone(w.stopped)
        self.assertEqual(w.links, 5)
        self.assertEqual(sorted(os.path.relpath(i.path, self.d) for i in items if i.kind == "file"), ["a/b/file.txt"])
        self.assertLessEqual(len(items), 9)

    def test_root_symlink_not_followed(self):
        os.mkdir(self.p("real"))
        self.write("real/secret.txt")
        os.symlink(self.p("real"), self.p("link"))
        self.assertEqual([i.kind for i in safety.safe_walk(self.p("link"))], ["link"])

    def test_depth_limit(self):
        deep = self.p(*["d%d" % i for i in range(30)])
        os.makedirs(deep)
        self.write(os.path.join(deep, "bottom.txt"))
        w = safety.safe_walk(self.d, max_depth=10)
        files = list(w.files())
        self.assertEqual(files, [])
        self.assertEqual(w.too_deep, 1)
        self.assertEqual(max(i.depth for i in safety.safe_walk(self.d, max_depth=10)), 10)

    def test_entry_limit(self):
        for i in range(50):
            self.write("many/f%d" % i)
        w = safety.safe_walk(self.d, max_entries=20)
        self.assertEqual(len(list(w)), 20)
        self.assertEqual(w.stopped, "entries")

    def test_time_budget(self):
        for i in range(50):
            self.write("many/f%d" % i)
        w = safety.safe_walk(self.d, seconds=0)
        list(w)
        self.assertEqual(w.stopped, "time")

    def test_unreadable_folder_skipped(self):
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root can read everything")
        os.makedirs(self.p("locked"))
        self.write("locked/x")
        os.chmod(self.p("locked"), 0)
        w = safety.safe_walk(self.d)
        list(w)
        self.assertEqual(w.unreadable, 1)


class Names(Tmp):
    def codes(self, name, **kw):
        return set(r.code for r in safety.name_risks(name, **kw))

    def test_right_to_left_override(self):
        self.assertIn("bidi", self.codes("holiday\u202egpj.exe"))
        self.assertIn("bidi", self.codes("x\u2067y.txt"))

    def test_double_extension(self):
        self.assertIn("double_ext", self.codes("Invoice.pdf.exe"))
        self.assertIn("double_ext", self.codes("photo.JPG .scr"))
        self.assertEqual(self.codes("backup.tar.gz"), set())
        self.assertEqual(self.codes("setup.x86.exe"), set())

    def test_padding(self):
        self.assertIn("padding", self.codes("invoice                    .exe"))

    def test_traversal(self):
        self.assertIn("traversal", self.codes("../../etc/passwd", member=True))
        self.assertIn("traversal", self.codes("..\\..\\Windows\\evil.dll", member=True))
        self.assertIn("traversal", self.codes("/etc/passwd", member=True))
        self.assertIn("traversal", self.codes("C:\\Windows\\evil.dll", member=True))
        self.assertNotIn("traversal", self.codes("/home/x/file.txt"))

    def test_long(self):
        self.assertIn("long_name", self.codes("a" * 240 + ".txt"))
        self.assertIn("long_path", self.codes("x.txt", full_path="/" + "d/" * 600 + "x.txt"))

    def test_mixed_script_lookalikes(self):
        self.assertIn("mixed_script", self.codes("p\u0430ypal-login.html"))      # Cyrillic a
        self.assertEqual(self.codes("\u0414\u043e\u043a\u0443\u043c\u0435\u043d\u0442.pdf"), set())  # all Cyrillic is fine
        self.assertEqual(self.codes("\u03a3\u03b7\u03bc\u03b5\u03b9\u03ce\u03c3\u03b5\u03b9\u03c2.txt"), set())  # all Greek
        self.assertIn("lookalike_ext", self.codes("setup.\u0435x\u0435"))
        self.assertIn("lookalike", self.codes("\uff50\uff41\uff59\uff50\uff41\uff4c.txt"))

    def test_other_tricks(self):
        self.assertIn("invisible", self.codes("re\u200bport.txt"))
        self.assertIn("control", self.codes("a\nb.txt"))
        self.assertIn("reserved", self.codes("CON.txt"))
        self.assertIn("trailing", self.codes("file.txt "))
        self.assertIn("dash", self.codes("-rf"))

    def test_ordinary_names_pass(self):
        for n in ("Holiday photos 2024.jpg", "CV - final (2).docx", "caf\u00e9 menu.pdf", "\u65e5\u672c\u8a9e.txt",
                  "report.v2.final.pdf", ".bashrc", "Makefile"):
            self.assertEqual(self.codes(n), set(), n)

    def test_printable_hides_nothing(self):
        self.assertEqual(safety.printable("a\u202eb\nc"), "a<U+202E>b<U+000A>c")

    @unittest.skipUnless(POSIX, "these names can't be created on Windows")
    def test_scan_folder_and_cli(self):
        self.write("ok.txt")
        self.write("sub/Invoice.pdf.exe")
        self.write("sub/holiday\u202egpj.exe")
        found, w = safety.scan_names(self.d)
        self.assertEqual(len(found), 2)
        p = subprocess.run([sys.executable, SCRIPT, "names", self.d], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out = p.stdout.decode("utf-8")
        self.assertEqual(p.returncode, 1)
        self.assertIn("<U+202E>", out)
        self.assertNotIn("\u202e", out)
        self.assertEqual(p.stderr, b"")
        j = json.loads(subprocess.run([sys.executable, SCRIPT, "names", self.d, "--json"],
                                      stdout=subprocess.PIPE).stdout.decode())
        self.assertEqual(len(j["found"]), 2)


class Read(Tmp):
    def test_normal(self):
        self.assertEqual(safety.safe_read(self.write("a.txt", b"hello")), b"hello")

    def test_too_big(self):
        with self.assertRaises(safety.SafetyError):
            safety.safe_read(self.write("b.bin", b"x" * 2000), max_bytes=1000)

    def test_sparse_fake_huge(self):
        path = self.p("sparse.img")
        with open(path, "wb") as f:
            f.truncate(64 * 1024 * 1024)                    # 64 MB that takes no space
        st = os.stat(path)
        if getattr(st, "st_blocks", 1) * 512 >= st.st_size:
            self.skipTest("this filesystem doesn't make sparse files")
        with self.assertRaises(safety.SafetyError) as e:
            safety.safe_read(path, max_bytes=128 * 1024 * 1024)
        self.assertIn("mostly empty space", str(e.exception))

    def test_real_zeros_are_not_sparse(self):
        path = self.write("zeros.bin", b"\0" * (2 * 1024 * 1024))
        self.assertEqual(len(safety.safe_read(path)), 2 * 1024 * 1024)

    @unittest.skipUnless(POSIX, "needs symlinks and pipes")
    def test_refuses_links_pipes_devices_folders(self):
        target = self.write("t.txt", b"secret")
        os.symlink(target, self.p("link"))
        os.mkfifo(self.p("pipe"))                            # reading a pipe would hang forever
        for bad in (self.p("link"), self.p("pipe"), "/dev/zero", self.d):
            with self.assertRaises(safety.SafetyError, msg=bad):
                safety.safe_read(bad)

    def test_missing(self):
        with self.assertRaises(safety.SafetyError):
            safety.safe_read(self.p("nope"))


class MoveDelete(Tmp):
    def setUp(self):
        Tmp.setUp(self)
        self.root = self.p("allowed")
        self.outside = self.p("outside")
        os.makedirs(self.root)
        os.makedirs(self.outside)

    def test_move_and_delete_inside(self):
        f = self.write("allowed/a.txt", b"1")
        os.makedirs(self.p("allowed", "q"))
        new = safety.safe_move(f, self.p("allowed", "q", "a.txt"), self.root)
        self.assertTrue(os.path.exists(new) and not os.path.exists(f))
        safety.safe_delete(new, self.root, confirmed=True)
        self.assertFalse(os.path.exists(new))

    def test_delete_needs_yes(self):
        f = self.write("allowed/a.txt")
        with self.assertRaises(safety.SafetyError):
            safety.safe_delete(f, self.root)
        self.assertTrue(os.path.exists(f))

    def test_delete_to_trash(self):
        f = self.write("allowed/a.txt", b"keep me")
        trash = self.p("allowed", ".trash")
        dest = safety.safe_delete(f, self.root, confirmed=True, trash=trash)
        with open(dest, "rb") as fh:
            self.assertEqual(fh.read(), b"keep me")

    def test_outside_refused(self):
        f = self.write("outside/a.txt")
        with self.assertRaises(safety.SafetyError):
            safety.safe_delete(f, self.root, confirmed=True)
        with self.assertRaises(safety.SafetyError):
            safety.safe_move(f, self.p("allowed", "a.txt"), self.root)
        g = self.write("allowed/b.txt")
        with self.assertRaises(safety.SafetyError):
            safety.safe_move(g, self.p("outside", "b.txt"), self.root)
        self.assertTrue(os.path.exists(f) and os.path.exists(g))

    def test_dotdot_refused(self):
        f = self.write("outside/a.txt")
        with self.assertRaises(safety.SafetyError):
            safety.safe_delete(os.path.join(self.root, "..", "outside", "a.txt"), self.root, confirmed=True)
        self.assertTrue(os.path.exists(f))

    def test_root_itself_refused(self):
        with self.assertRaises(safety.SafetyError):
            safety.safe_delete(self.root, self.root, confirmed=True)
        self.assertTrue(os.path.isdir(self.root))

    def test_no_overwrite(self):
        a = self.write("allowed/a.txt", b"a")
        b = self.write("allowed/b.txt", b"b")
        with self.assertRaises(safety.SafetyError):
            safety.safe_move(a, b, self.root)
        with open(b, "rb") as fh:
            self.assertEqual(fh.read(), b"b")

    @unittest.skipUnless(POSIX, "needs symlinks")
    def test_symlinks_refused(self):
        secret = self.write("outside/secret.txt", b"precious")
        os.symlink(secret, self.p("allowed", "link.txt"))
        os.symlink(self.outside, self.p("allowed", "dirlink"))
        for victim in (self.p("allowed", "link.txt"), self.p("allowed", "dirlink"),
                       self.p("allowed", "dirlink", "secret.txt")):
            with self.assertRaises(safety.SafetyError, msg=victim):
                safety.safe_delete(victim, self.root, confirmed=True)
            with self.assertRaises(safety.SafetyError, msg=victim):
                safety.safe_move(victim, self.p("allowed", "moved"), self.root)
        with open(secret, "rb") as fh:
            self.assertEqual(fh.read(), b"precious")
        self.assertTrue(os.path.islink(self.p("allowed", "link.txt")))

    @unittest.skipUnless(POSIX, "needs symlinks")
    def test_folder_delete_does_not_follow_links_inside(self):
        secret = self.write("outside/secret.txt", b"precious")
        self.write("allowed/junk/a.tmp")
        os.symlink(self.outside, self.p("allowed", "junk", "out"))
        safety.safe_delete(self.p("allowed", "junk"), self.root, confirmed=True)
        self.assertFalse(os.path.exists(self.p("allowed", "junk")))
        self.assertTrue(os.path.exists(secret))

    def test_cross_drive_copy_path(self):
        f = self.write("allowed/a.txt", b"data" * 1000)
        os.makedirs(self.p("allowed", "q"))
        real = os.rename

        def fake_rename(a, b):
            raise OSError(18, "Invalid cross-device link")
        os.rename = fake_rename
        try:
            new = safety.safe_move(f, self.p("allowed", "q", "a.txt"), self.root)
        finally:
            os.rename = real
        self.assertFalse(os.path.exists(f))
        with open(new, "rb") as fh:
            self.assertEqual(fh.read(), b"data" * 1000)


class Precheck(Tmp):
    def test_pmset(self):
        out = "Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t14%; discharging; 0:40 remaining present: true"
        self.assertEqual(safety.parse_pmset(out), (14, False))
        self.assertEqual(safety.battery_finding(*safety.parse_pmset(out)).level, "warn")
        out = "Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t9%; charging; 2:00 remaining present: true"
        self.assertEqual(safety.battery_finding(*safety.parse_pmset(out)).level, "ok")
        self.assertEqual(safety.parse_pmset("Now drawing from 'AC Power'\n"), (None, True))

    def test_linux_battery(self):
        def dev(name, **files):
            os.makedirs(self.p("ps", name))
            for k, v in files.items():
                with open(self.p("ps", name, k), "w") as f:
                    f.write(v + "\n")
        dev("BAT0", type="Battery", capacity="12", status="Discharging")
        dev("hid-mouse", type="Battery", capacity="3", scope="Device", status="Discharging")
        dev("AC", type="Mains", online="0")
        self.assertEqual(safety.linux_battery(self.p("ps")), (12, False))
        self.assertEqual(safety.battery_finding(12, False).level, "warn")
        with open(self.p("ps", "AC", "online"), "w") as f:
            f.write("1\n")
        self.assertEqual(safety.linux_battery(self.p("ps")), (12, True))
        self.assertEqual(safety.linux_battery(self.p("none")), (None, False))

    def test_windows_probe(self):
        d = safety.parse_win_precheck("BATT=15|1\nPROC=TiWorker,TrustedInstaller\nREBOOT=1\nDISK=Healthy|3|0\n")
        f = safety.windows_findings(d)
        levels = dict((x.check + x.message[:12], x.level) for x in f)
        self.assertEqual(safety.worst(f), "stop")
        self.assertIn("warn", [x.level for x in f if x.check == "battery"])
        self.assertTrue(any("copy your important files" in x.message.lower() for x in f))
        ok = safety.windows_findings(safety.parse_win_precheck("BATT=80|2\nPROC=\nDISK=Healthy|0|0\n"))
        self.assertEqual(safety.worst(ok), "ok", levels)

    @unittest.skipUnless(hasattr(os, "major"), "needs os.major")
    def test_linux_update_locks(self):
        lock = self.write("dpkg-lock")
        st = os.stat(lock)
        os.makedirs(self.p("proc", "1"))
        with open(self.p("proc", "1", "comm"), "w") as f:
            f.write("unattended-upgr\n")
        with open(self.p("proc", "1", "cmdline"), "wb") as f:
            f.write(b"/usr/bin/python3\0/usr/share/unattended-upgrades/unattended-upgrade-shutdown\0--wait-for-signal\0")
        with open(self.p("proc", "locks"), "w") as f:
            f.write("1: POSIX  ADVISORY  WRITE 99 %02x:%02x:%d 0 EOF\n" % (os.major(st.st_dev), os.minor(st.st_dev), st.st_ino))
        self.assertEqual(safety.linux_updates(self.p("proc"), {lock: "dpkg"}), ["dpkg"])
        with open(self.p("proc", "locks"), "w") as f:
            f.write("")
        self.assertEqual(safety.linux_updates(self.p("proc"), {lock: "dpkg"}), [])   # idle helper is not an update
        with open(self.p("proc", "1", "comm"), "w") as f:
            f.write("apt-get\n")
        with open(self.p("proc", "1", "cmdline"), "wb") as f:
            f.write(b"/usr/bin/apt-get\0download\0-qq\0sudo\0")
        self.assertEqual(safety.linux_updates(self.p("proc"), {}), [])          # only downloading
        with open(self.p("proc", "1", "cmdline"), "wb") as f:
            f.write(b"/usr/bin/apt-get\0-y\0install\0vim\0")
        self.assertEqual(safety.linux_updates(self.p("proc"), {}), ["apt-get"])
        with open(self.p("proc", "1", "comm"), "w") as f:
            f.write("dpkg\n")
        with open(self.p("proc", "1", "cmdline"), "wb") as f:
            f.write(b"dpkg\0--print-architecture\0")
        self.assertEqual(safety.linux_updates(self.p("proc"), {}), [])
        with open(self.p("proc", "1", "comm"), "w") as f:
            f.write("pacman\n")
        with open(self.p("proc", "1", "cmdline"), "wb") as f:
            f.write(b"pacman\0-Syu\0")
        self.assertEqual(safety.linux_updates(self.p("proc"), {}), ["pacman"])

    def test_mac_updates(self):
        ps = ("COMMAND\n/System/Library/PrivateFrameworks/MobileSoftwareUpdate.framework/Support/softwareupdated\n"
              "/System/Library/PrivateFrameworks/IASUtilities.framework/Resources/installerauthagent\n")
        self.assertEqual(safety.mac_updates(ps), [])
        self.assertEqual(safety.mac_updates(ps + "/usr/sbin/softwareupdate -i -a\n/usr/sbin/installer -pkg x\n"),
                         ["installer", "softwareupdate"])

    def test_disk_health(self):
        self.assertEqual(safety.smart_level(0), "ok")
        self.assertEqual(safety.smart_level(8), "stop")
        self.assertEqual(safety.smart_level(16), "stop")
        self.assertEqual(safety.smart_level(64), "warn")
        self.assertIsNone(safety.smart_level(2))
        log = ("[  1.0] blk_update_request: I/O error, dev sda, sector 1234 op 0x0:(READ)\n"
               "[  2.0] Buffer I/O error on dev loop3, logical block 9\n"
               "[  3.0] blk_update_request: I/O error, dev sdb, sector 1 op 0x0:(READ)\n"
               "[  4.0] ata1.00: failed command: READ FPDMA QUEUED\n"
               "[  5.0] usb 1-1: new high-speed USB device\n")
        self.assertEqual(safety.count_io_errors(log, "sda"), 2)
        self.assertEqual(safety.count_io_errors(log, "mmcblk0"), 0)
        self.assertEqual(safety.count_io_errors(log), 3)

    def test_precheck_runs_and_never_raises(self):
        found = safety.precheck()
        self.assertTrue(found)
        for f in found:
            self.assertIn(f.level, ("ok", "warn", "stop"))
            self.assertNotIn("Traceback", f.message)
        p = subprocess.run([sys.executable, SCRIPT, "precheck", "--json"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertIn(json.loads(p.stdout.decode())["level"], ("ok", "warn", "stop"))
        self.assertEqual(p.stderr, b"")


class Undo(Tmp):
    def test_linux_undo_leaves_out_secrets(self):
        etc = self.p("etc")
        self.write("etc/fstab", b"/dev/sda1 / ext4 defaults 0 1\n")
        self.write("etc/apt/sources.list", b"deb http://example.invalid stable main\n")
        self.write("etc/shadow", b"root:$6$hash:19000::::::\n")
        self.write("etc/ssh/ssh_host_ed25519_key", b"PRIVATE")
        self.write("etc/ssh/ssh_host_ed25519_key.pub", b"PUBLIC")
        self.write("etc/NetworkManager/system-connections/Home.nmconnection", b"psk=secret")
        self.write("etc/ssl/private/server.key", b"PRIVATE")
        if POSIX:
            os.symlink("/", self.p("etc", "loop"))
        stick = self.p("stick")
        os.makedirs(stick)
        calls = []

        def fake_run(cmd, timeout=30, env=None):
            calls.append(cmd[0])
            return (0, "bash\tinstall\ncoreutils\tinstall\n", "") if cmd[0] == "dpkg" else (1, "", "")
        r = safety.linux_undo(stick, etc=etc, run=fake_run)
        self.assertTrue(r.ok, r.message)
        self.assertTrue(r.path.startswith(os.path.join(stick, "Undo")))
        with tarfile.open(os.path.join(r.path, "etc.tar.gz")) as t:
            names = set(t.getnames())
            if POSIX:
                self.assertTrue(t.getmember("etc/loop").issym())
        self.assertIn("etc/fstab", names)
        self.assertIn("etc/apt/sources.list", names)
        self.assertIn("etc/ssh/ssh_host_ed25519_key.pub", names)
        for secret in ("etc/shadow", "etc/ssh/ssh_host_ed25519_key", "etc/ssl/private/server.key",
                       "etc/NetworkManager/system-connections/Home.nmconnection"):
            self.assertNotIn(secret, names)
        self.assertTrue(os.path.exists(os.path.join(r.path, "dpkg-selections.txt")))
        self.assertTrue(os.path.exists(os.path.join(r.path, "RESTORE.txt")))
        self.assertIn("dpkg", calls)

    def test_mac_and_windows_commands(self):
        seen = []
        old_run, old_ps, old_sys = safety._run, safety._ps, safety.SYSTEM
        safety._run = lambda cmd, **kw: (seen.append(cmd), (0, "Created local snapshot with date: 2026-12-20-101500", ""))[1]
        safety._ps = lambda script, **kw: (seen.append(script), (0, "OK\n"))[1]
        try:
            safety.SYSTEM = "Darwin"
            r = safety.undo_point()
            self.assertTrue(r.ok)
            self.assertEqual(seen[-1], ["/usr/bin/tmutil", "localsnapshot"])
            self.assertEqual(r.path, "2026-12-20-101500")
            safety.SYSTEM = "Windows"
            r = safety.undo_point()
            self.assertTrue(r.ok)
            self.assertIn("Checkpoint-Computer", seen[-1])
            safety._ps = lambda script, **kw: (0, "FAIL\n")
            r = safety.undo_point()
            self.assertFalse(r.ok)
            self.assertIn("System Restore", r.message)
        finally:
            safety._run, safety._ps, safety.SYSTEM = old_run, old_ps, old_sys


class Lock(Tmp):
    @unittest.skipUnless(POSIX, "file modes")
    def test_lock_removes_execute_but_not_outside(self):
        q = self.p("Quarantine")
        a = self.write("Quarantine/evil.sh", b"#!/bin/sh\necho hi\n", 0o755)
        b = self.write("Quarantine/sub/evil2", b"x", 0o711)
        outside = self.write("tool.sh", b"#!/bin/sh\n", 0o755)
        os.symlink(outside, self.p("Quarantine", "link-out"))
        r = safety.lock_quarantine(q)
        self.assertTrue(r.ok, r.message)
        self.assertEqual(os.stat(a).st_mode & 0o111, 0)
        self.assertEqual(os.stat(b).st_mode & 0o111, 0)
        self.assertEqual(os.stat(outside).st_mode & 0o777, 0o755)        # the symlink was not followed
        self.assertTrue(os.stat(self.p("Quarantine", "sub")).st_mode & 0o100)   # folders stay openable

    def test_lock_refuses_link_or_missing(self):
        self.assertFalse(safety.lock_quarantine(self.p("missing")).ok)
        if POSIX:
            os.makedirs(self.p("real"))
            os.symlink(self.p("real"), self.p("q"))
            self.assertFalse(safety.lock_quarantine(self.p("q")).ok)

    def test_windows_icacls_commands(self):
        q = self.p("Q")
        self.write("Q/evil.exe")
        seen = []
        old = safety.SYSTEM
        safety.SYSTEM = "Windows"
        try:
            r = safety.lock_quarantine(q, run=lambda cmd, **kw: (seen.append(cmd), (0, "", ""))[1])
            self.assertTrue(r.ok)
            self.assertEqual(seen[0][:4], ["icacls", q, "/deny", "*S-1-1-0:(OI)(CI)(X)"])
            self.assertEqual(seen[1][2:4], ["/deny", "*S-1-1-0:(X)"])
            r = safety.lock_quarantine(q, run=lambda cmd, **kw: (5, "", ""))
            self.assertFalse(r.ok)
        finally:
            safety.SYSTEM = old


class Cli(Tmp):
    def run_cli(self, *args):
        p = subprocess.run([sys.executable, SCRIPT] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")

    def test_no_tracebacks_ever(self):
        bomb = self.p("bomb.zip")
        make_zip_bomb(bomb, depth=4)
        for args in ([], ["bogus"], ["names"], ["names", self.p("missing")], ["lock"], ["zip"],
                     ["zip", self.p("missing.zip")], ["zip", bomb], ["limits"], ["limits", "/no/such/clamscan"]):
            rc, out, err = self.run_cli(*args)
            self.assertNotIn("Traceback", out + err, args)
            self.assertEqual(err, "", args)
            self.assertEqual(len(out.strip().splitlines()) >= 1, True, args)
        rc, out, err = self.run_cli("zip", bomb)
        self.assertEqual(rc, 1)
        self.assertIn("zip bomb", out)

    def test_limits_one_line(self):
        rc, out, err = self.run_cli("limits")
        self.assertEqual(rc, 0)
        self.assertEqual(len(out.strip().splitlines()), 1)
        self.assertIn("--max-recursion=", out)


class Review(Tmp):
    """Regression tests from the independent review."""

    def test_old_windows_zip_names_are_not_called_overlap(self):
        # Windows' own zip tool stores non-English names in the old DOS code page, with no extra fields.
        import struct, binascii
        data, out, entries = b"hello", io.BytesIO(), []
        crc = binascii.crc32(data) & 0xffffffff
        for name in (b"\x9abersicht.txt", b"\x81ber.txt"):
            entries.append((name, out.tell()))
            out.write(struct.pack("<4s5H3I2H", b"PK\x03\x04", 20, 0, 0, 0, 0, crc, 5, 5, len(name), 0) + name + data)
        cd = b"".join(struct.pack("<4s6H3I5H2I", b"PK\x01\x02", 20, 20, 0, 0, 0, 0, crc, 5, 5, len(n), 0, 0, 0, 0, 0, o)
                      + n for n, o in entries)
        start = out.tell()
        out.write(cd + struct.pack("<4s4H2IH", b"PK\x05\x06", 0, 0, 2, 2, len(cd), start, 0))
        path = self.write("windows.zip", out.getvalue())
        self.assertEqual(safety.zip_risks(path), [])
        make_overlap_bomb(self.p("bomb.zip"))                         # the real trick is still caught
        self.assertIn("overlap", [r.code for r in safety.zip_risks(self.p("bomb.zip"))])

    def test_delete_needs_a_real_yes(self):
        path = self.write("keep.txt")
        for not_yes in ("no", "false", 1, [1], "yes"):
            with self.assertRaises(safety.SafetyError):
                safety.safe_delete(path, self.d, confirmed=not_yes)
        self.assertTrue(os.path.exists(path))
        with self.assertRaises(safety.SafetyError):
            safety.safe_delete(path, None, confirmed=True)
        self.assertTrue(os.path.exists(path))

    def test_odd_names_never_crash(self):
        for name in ("a\ud800b.txt", "a\udcffb.exe", b"abc.txt.exe", None, ""):
            safety.name_risks(name)
        self.assertEqual(safety.name_risks(b"report.pdf.exe")[0].code, "double_ext")
        self.assertEqual(safety.printable("x\udcff"), "x<U+DCFF>")

    @unittest.skipUnless(POSIX, "POSIX devices")
    def test_devices_are_never_opened(self):
        opened = []
        real_open = os.open
        os.open = lambda *a, **k: (opened.append(a[0]), real_open(*a, **k))[1]
        try:
            with self.assertRaises(safety.SafetyError):
                safety.safe_read("/dev/null")
        finally:
            os.open = real_open
        self.assertEqual(opened, [])

    @unittest.skipUnless(POSIX, "POSIX permissions")
    def test_lock_says_so_when_it_could_not_reach_everything(self):
        deep = self.p("q", *["d"] * 45)
        os.makedirs(deep)
        self.write(os.path.join(deep, "evil.sh"), mode=0o755)
        r = safety.lock_quarantine(self.p("q"))
        self.assertFalse(r.ok)

    def test_undo_twice_in_one_second_and_more_secrets_left_out(self):
        etc = self.p("etc")
        for rel in ("hostname", "netplan/50-cloud-init.yaml", "wireguard/wg0.conf", "mysql/debian.cnf"):
            self.write(os.path.join("etc", rel), b"x")
        run = lambda cmd, **kw: (1, "", "")
        a = safety.linux_undo(self.d, etc=etc, run=run)
        b = safety.linux_undo(self.d, etc=etc, run=run)
        self.assertTrue(a.ok and b.ok, (a, b))
        self.assertNotEqual(a.path, b.path)
        with tarfile.open(os.path.join(a.path, "etc.tar.gz")) as t:
            names = t.getnames()
        self.assertIn("etc/hostname", names)
        for secret in ("etc/netplan/", "etc/wireguard/", "debian.cnf"):     # empty folders may stay, files may not
            self.assertFalse([n for n in names if secret in n], secret)

    def test_cli_bad_arguments_exit_3(self):
        for args in (["bogus"], [], ["zip", "--json"]):
            p = subprocess.run([sys.executable, SCRIPT] + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual(p.returncode, 3, args)
            self.assertNotIn(b"Traceback", p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
