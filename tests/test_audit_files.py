#!/usr/bin/env python3
"""Broken-file repairer, "files that won't open", Deep Recovery and the system file check: false alarms, hostile files
and data safety. Made-up files in temp folders only. AUDIT_SRC=<folder> runs it against another copy of ScanAndFix."""
import binascii, importlib.util, io, json, os, random, re, shutil, sqlite3, struct, subprocess, sys, tempfile, time, unittest, zipfile, zlib
from unittest import mock

SF = os.environ.get("AUDIT_SRC") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ScanAndFix")
BF = os.path.join(SF, "fixers", "brokenfiles"); FIX = os.path.join(BF, "fixfile.py"); FO = os.path.join(SF, "fileopen.py")
sys.dont_write_bytecode = True
TMP = tempfile.mkdtemp(prefix="audit-files-"); os.environ["UNBRICK_STICK"] = os.path.join(TMP, "stick"); os.makedirs(os.environ["UNBRICK_STICK"])
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"; os.environ["UNBRICK_MARKERS"] = "1"      # (the counts for scripts)
sys.path.insert(0, BF)


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(SF, name + ".py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


def tearDownModule(): shutil.rmtree(TMP, ignore_errors=True)


def limited():
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (1200 << 20, 1200 << 20))


def py(script, *args, t=40, cwd=None, **env):
    """(output, seconds) with 1.2 GB of memory at most: a hostile file may not need more."""
    t0 = time.time()
    try:
        r = subprocess.run([sys.executable, script] + list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=t, cwd=cwd,
                           env=dict(os.environ, **env), preexec_fn=limited)
        return r.stdout.decode("utf-8", "replace"), time.time() - t0
    except subprocess.TimeoutExpired as e:
        return "TIMEOUT " + (e.stdout or b"").decode("utf-8", "replace"), time.time() - t0


def box(t, body=b""): return struct.pack(">I", 8 + len(body)) + t + body


def docx(paras=50, main="word/document.xml", extra=()):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        z.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" '
                   'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="%s"/></Relationships>' % main)
        z.writestr(main, '<w:document xmlns:w="urn:w"><w:body>%s</w:body></w:document>' %
                   "".join("<w:p><w:r><w:t>Paragraph %d here</w:t></w:r></w:p>" % i for i in range(paras)))
        for n, d in extra: z.writestr(n, d)
    return b.getvalue()


def pdf(streams=(b"BT /F1 12 Tf (Hi) Tj ET",), extra=b"", raw=False):
    out = b"%PDF-1.4\n"; off = []
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>", b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 9 9] /Contents 4 0 R >>"]
    for s in streams:
        c = s if raw else zlib.compress(s)
        objs.append(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(c) + c + b"\nendstream")
    for i, o in enumerate(objs, 1): off.append(len(out)); out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    x = len(out)
    return out + b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in off) + \
        b"trailer\n<< /Size %d /Root 1 0 R %s>>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, extra, x)


def deflate_zeros(mb):
    c = zlib.compressobj(6, zlib.DEFLATED, -15); z = bytes(1 << 20)
    return b"".join(c.compress(z) for _ in range(mb)) + c.flush()


def lfh(name, comp, usize, crc=0, flag=0, method=8):
    return struct.pack("<IHHHHHIIIHH", 0x04034b50, 20, flag, method, 0, 0x5a21, crc, len(comp) if not flag & 8 else 0, usize, len(name), 0) + name + comp


class Base(unittest.TestCase):
    def setUp(self): self.d = tempfile.mkdtemp(dir=TMP)

    def put(self, name, data):
        p = os.path.join(self.d, name)
        with open(p, "wb") as f: f.write(data)
        return p

    def status(self, p, *args, t=40):
        out, sec = py(FIX, "--json", *args, p, t=t)
        self.assertNotIn("Traceback", out)
        rows = [json.loads(l) for l in out.splitlines() if l.startswith("{")]
        self.assertTrue(rows, "no answer after %.0f s: %s" % (sec, out[-300:])); return rows[-1]

    def not_damaged(self, name, data):
        r = self.status(self.put(name, data), "--check"); self.assertIn(r["status"], ("fine", "skipped"), r["message"])


class FalseAlarms(Base):
    def test_iphone_photo_is_not_a_broken_video(self):
        for brand in (b"heic", b"avif", b"mif1"):
            self.not_damaged("IMG_1.heic", box(b"ftyp", brand + b"\0\0\0\0mif1heic") + box(b"meta", bytes(200)) + box(b"mdat", os.urandom(4000)))

    def test_icon_and_font_with_pictures_inside(self):
        import zlib as z
        ch = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", z.crc32(t + d))
        png = b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)) + ch(b"IDAT", z.compress(bytes(200))) + ch(b"IEND", b"")
        self.not_damaged("app.ico", b"\0\0\1\0\1\0\x08\x08\0\0\1\0\x20\0" + struct.pack("<II", len(png), 22) + png)
        self.not_damaged("emoji.ttf", b"\0\1\0\0\0\x0a\0\x80\0\3\0\x20" + os.urandom(300) + png)

    def test_other_db_files_are_not_broken_sqlite(self):
        self.not_damaged("Thumbs.db", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + os.urandom(5000))

    def test_office_variants(self):
        self.not_damaged("from web.docx", docx(main="word/document2.xml"))
        self.not_damaged("big.xlsb", docx(main="xl/workbook.bin"))
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z: z.writestr("word/list.txt", "apple"); z.writestr("other/a.txt", "b")
        self.not_damaged("my words.zip", b.getvalue())

    def test_encrypted_pdf(self):
        noise = [os.urandom(900) for _ in range(6)]
        self.not_damaged("statement.pdf", pdf(noise, raw=True, extra=b"/Encrypt 5 0 R /Pad (" + b"x" * 5000 + b")"))

    def test_mp3_with_big_tags_at_the_end(self):
        frames = (b"\xff\xfb\x90\x00" + bytes(413)) * 60
        items = os.urandom(3000).replace(b"\xff", b"a"); size = len(items) + 32
        ape = lambda fl: b"APETAGEX" + struct.pack("<IIII", 2000, size, 1, fl) + bytes(8)
        self.not_damaged("song.mp3", frames + ape(0xA0000000) + items + ape(0x80000000))
        ly = b"LYRICSBEGIN" + b"la " * 1000
        self.not_damaged("song2.mp3", frames + ly + b"%06dLYRICS200" % len(ly) + b"TAG" + bytes(125))

    def test_wav_variants(self):
        fmt = struct.pack("<HHIIHH", 1, 2, 48000, 384000, 8, 24)
        body = b"WAVEfmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", 8000) + bytes(8000)
        self.not_damaged("24 in 32.wav", b"RIFF" + struct.pack("<I", len(body)) + body)
        self.not_damaged("long.wav", b"RF64\xff\xff\xff\xffWAVEds64" + struct.pack("<I", 28) + bytes(28) + body[4:])

    def test_long_video_with_uncompressed_sound(self):
        n = 60 * 1000 * 1000; full = b"\0\0\0\0"     # 20 minutes of 48 kHz sound: one "sample" per tick
        stbl = box(b"stbl", box(b"stsz", full + struct.pack(">II", 4, n)) + box(b"stco", full + struct.pack(">II", 1, 40)) +
                   box(b"stsc", full + struct.pack(">IIII", 1, 1, n, 1)))
        moov = box(b"moov", box(b"trak", box(b"mdia", box(b"minf", stbl))))
        p = self.put("clip.mov", box(b"ftyp", b"qt  \0\0\0\0qt  ") + moov)
        with open(p, "ab") as f: f.write(struct.pack(">I", 1) + b"mdat" + struct.pack(">Q", 4 * n + 16)); f.truncate(4 * n + 2000)
        self.assertEqual(self.status(p, "--check")["status"], "fine")

    def test_rar_sets_and_locked_rars(self):
        import bf_archive as a
        with mock.patch.object(a, "_tool", lambda k: "x"), mock.patch.object(a, "run", lambda *k, **w: (0, b"", b"")):
            for tail in (b"\x1d\x77\x56\x51\x03\x05\x04\x00", b"\xaa\xbb\xcc\xdd\x03\x05\x04\x01", b"\xc4\x3d\x7b\x00\x40\x07\x00", b"\x01\x02\x7b\x01\x40\x07\x00"):
                self.assertEqual(a.check(self.put("a.rar", b"Rar!\x1a\x07\x01\x00" + os.urandom(500) + tail)), [])

    def test_archive_tool_that_cannot_open_rar(self):
        import bf_archive as a
        p = self.put("a.rar", b"Rar!\x1a\x07\x01\x00" + os.urandom(500) + b"\x1d\x77\x56\x51\x03\x05\x04\x00")
        with mock.patch.object(a, "_tool", lambda k: "7z"):
            for rc, out in ((2, b"Can not open the file as archive"), (None, b"")):
                with mock.patch.object(a, "run", lambda *k, **w: (rc, out, b"")):
                    self.assertRaises(a.NeedsTool, a.check, p)
            with mock.patch.object(a, "run", lambda *k, **w: (2, b"ERROR: CRC Failed : passwords.txt", b"")):
                self.assertTrue(a.check(p), "a damaged archive with 'password' in a file name was called fine")

    def test_home_check_does_not_flood(self):
        for i in range(60): self.put("e%d.jpg" % i, b""); self.put("n%d.txt" % i, b"hello")
        out, _ = py(FIX, "--check", self.d)
        self.assertLess(len(out.splitlines()), 60, out[-500:]); self.assertIn("empty=60", out); self.assertIn("50 more", out)


class Hostile(Base):
    def test_zip_bomb_document(self):
        comp = deflate_zeros(1100); crc = 0
        for flag, us in ((8, 0),):
            p = self.put("a%d.docx" % flag, docx()[:200].split(b"PK\x01\x02")[0] and lfh(b"[Content_Types].xml", deflate_zeros(1), 1 << 20) + lfh(b"word/document.xml", comp, us, 1, flag))
            r = self.status(p); self.assertNotEqual(r["status"], "repaired"); self.assertNotIn("computer's memory", r["message"])
            self.assertLess(sum(os.path.getsize(os.path.join(self.d, f)) for f in os.listdir(self.d)), 300 << 20)

    def test_zip_bomb_that_opens(self):
        p = os.path.join(self.d, "b.docx")
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", "<Types/>")
            with z.open("word/document.xml", "w", force_zip64=True) as f:
                for _ in range(1100): f.write(bytes(1 << 20))
        self.assertNotIn("computer's memory", self.status(p, "--check")["message"])

    def test_pdf_bomb_and_huge_object_number(self):
        big = zlib.compressobj(6); c = b"".join(big.compress(bytes(1 << 20)) for _ in range(1100)) + big.flush()
        r = self.status(self.put("bomb.pdf", pdf([c], raw=True))); self.assertNotIn("memory", r["message"])
        r = self.status(self.put("num.pdf", pdf()[:-30] + b"\n4000000000 0 obj\n<< /A 1 >>\nendobj\n"))
        self.assertIn(r["status"], ("repaired", "partial"), r["message"])

    def test_png_bomb(self):
        ch = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
        big = zlib.compressobj(6); c = b"".join(big.compress(bytes(1 << 20)) for _ in range(1100)) + big.flush()
        p = self.put("x.png", b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", 1 << 30, 1 << 30, 8, 6, 0, 0, 1)) + ch(b"IDAT", c))
        r = self.status(p); self.assertEqual(r["status"], "failed"); self.assertNotIn("computer's memory", r["message"])

    def test_7z_raw_bomb_and_carving(self):
        import bf_archive as a, lzma
        filt = [{"id": lzma.FILTER_LZMA2, "dict_size": 1 << 20}]
        c = lzma.LZMACompressor(format=lzma.FORMAT_RAW, filters=filt); data = b"".join(c.compress(bytes(1 << 20)) for _ in range(620)) + c.flush()
        self.assertLessEqual(len(a._unpack_lzma_raw(bytes(32) + data, 32)), 560 << 20)
        t0 = time.time(); a.carve(b"\x89PNG\r\n\x1a\n" * 20000 + b"IEND", self.d)
        self.assertLess(time.time() - t0, 10); self.assertLess(sum(os.path.getsize(os.path.join(self.d, f)) for f in os.listdir(self.d)), 200 << 20)

    @unittest.skipUnless(shutil.which("7z"), "no 7z here")
    def test_7z_does_not_unpack_more_than_fits(self):
        import bf_archive as a
        src = os.path.join(self.d, "zeros.bin")
        with open(src, "wb") as f: f.truncate(300 << 20)
        p = os.path.join(self.d, "a.7z"); subprocess.run(["7z", "a", "-mx1", p, src], stdout=subprocess.DEVNULL, check=True); os.remove(src)
        out = os.path.join(self.d, "out"); du = shutil.disk_usage(self.d)
        with mock.patch("shutil.disk_usage", lambda q: type(du)(du.total, du.used, 100 << 20)):
            self.assertRaises(a.Plain, a.repair, p, lambda e=None: out)
        self.assertFalse(os.path.exists(out) and os.listdir(out))

    @unittest.skipUnless(shutil.which("7z"), "no 7z here")
    def test_7z_link_cannot_write_outside(self):
        import bf_archive as a
        out = os.path.join(self.d, "out"); s1 = os.path.join(self.d, "s1"); s2 = os.path.join(self.d, "s2"); os.makedirs(s1); os.makedirs(s2 + "/lnk")
        vic = os.path.join(self.d, "victim"); os.makedirs(vic); os.symlink(vic, s1 + "/lnk")
        with open(s2 + "/lnk/evil.txt", "w") as f: f.write("evil")
        p = os.path.join(self.d, "l.7z")
        subprocess.run(["7z", "a", "-snl", p, "lnk"], cwd=s1, stdout=subprocess.DEVNULL, check=True)
        subprocess.run(["7z", "a", p, "lnk/evil.txt"], cwd=s2, stdout=subprocess.DEVNULL)
        try: a.repair(p, lambda e=None: out)
        except a.Plain: pass
        self.assertEqual(os.listdir(vic), [])

    def test_endless_tags_in_a_document(self):
        import bf_zip as z
        for junk in (b"<a ", b'<a "', b"<!--", b"<?"):
            t0 = time.time(); z.close_xml(b"<r><p>x</p>" + junk * 60000); self.assertLess(time.time() - t0, 5, junk)

    def test_database_cannot_touch_other_files(self):
        import bf_sqlite as s
        other = os.path.join(self.d, "other.db"); con = sqlite3.connect(other); con.execute("create table keep(x)"); con.execute("insert into keep values(1)"); con.commit(); con.close()
        rr = {"schema": [("table", "a", "a", 2, "ATTACH '%s' AS z" % other), ("table", "b", "b", 3, "DROP TABLE z.keep"), ("table", "t", "t", 4, "CREATE TABLE t(x)")],
              "tables": {"t": [(1, ["v"])]}, "lost": [], "bad_pages": 1, "missing_pages": 0, "pages": 4}
        p = self.put("evil.sqlite", b"SQLite format 3\0" + os.urandom(4000)); out = os.path.join(self.d, "o.sqlite")
        with mock.patch.object(s, "raw_recover", lambda b: rr), mock.patch.object(s, "find_tool", lambda n: None): s.repair(p, lambda e=None: out)
        self.assertEqual(sqlite3.connect(other).execute("select count(*) from keep").fetchone()[0], 1)

    def test_giant_sparse_file_does_not_hang_the_scan(self):
        p = self.put("disk.img", b"")
        with open(p, "wb") as f: f.truncate(400 << 30)
        out, sec = py(FIX, "--scan", "--check", self.d, t=20); self.assertNotIn("TIMEOUT", out)


class Repairs(Base):
    def test_damaged_database_root_page(self):
        p = os.path.join(self.d, "a.sqlite"); con = sqlite3.connect(p)
        con.execute("create table log(x)"); con.execute("create table t(id integer primary key, v text)")
        con.execute("create trigger tr after insert on t begin insert into log values(new.id); end")
        con.executemany("insert into t(v) values(?)", [("row %d " % i * 10,) for i in range(3000)]); con.commit()
        root = con.execute("select rootpage from sqlite_master where name='t'").fetchone()[0]; ps = con.execute("pragma page_size").fetchone()[0]
        n = con.execute("select count(*) from log").fetchone()[0]; con.close()
        b = bytearray(open(p, "rb").read()); b[(root - 1) * ps:(root - 1) * ps + ps] = b"\xee" * ps; open(p, "wb").write(b)
        r = self.status(p); self.assertEqual(r["status"], "partial", r["message"])
        out = [f for f in os.listdir(self.d) if "(repaired)" in f][0]; con = sqlite3.connect(os.path.join(self.d, out))
        self.assertEqual(con.execute("select count(*) from log").fetchone()[0], n, "the database's own triggers ran during the repair")
        self.assertEqual(open(p, "rb").read(), bytes(b))

    def test_big_pdf_round_trip(self):
        b = pdf([b"BT (page) Tj ET " * 50]); p = self.put("a.pdf", b[:-60]); r = self.status(p)
        self.assertEqual(r["status"], "repaired", r)
        self.assertEqual(self.status(os.path.join(self.d, "a (repaired).pdf"), "--check")["status"], "fine")


class FileOpen(Base):
    def run_fo(self, *a, **env):
        st = os.path.join(self.d, "..", "st-" + os.path.basename(self.d)); return py(FO, *(a or (self.d,)), UNBRICK_STICK=st, **env)[0]

    def test_mimetype_bomb(self):
        p = os.path.join(self.d, "x.odt")
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            with z.open("mimetype", "w", force_zip64=True) as f:
                for _ in range(900): f.write(bytes(1 << 20))
        t0 = time.time(); fo = load("fileopen"); fo.identify(p); self.assertLess(time.time() - t0, 0.7)

    def test_pipe_and_office_lock_file(self):
        os.mkfifo(os.path.join(self.d, "pipe")); self.put("~$letter.docx", b"\x05Alice" + bytes([0xe9, 0x81, 0]) * 50)
        self.assertIn("damaged=0", self.run_fo())

    def test_containers_with_their_own_name(self):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z: z.writestr("project.json", "{}")
        self.put("game.sb3", b.getvalue()); self.put("map.vsdx", b.getvalue()); self.put("tone.m4r", box(b"ftyp", b"M4A \0\0\0\0") + bytes(50))
        out = self.run_fo(MODE="auto"); self.assertIn("wrongname=0", out); self.assertEqual(len(os.listdir(self.d)), 3)

    def test_running_twice_makes_one_copy(self):
        self.put("photo.txt", b"\xff\xd8\xff\xe0\0\x10JFIF\0" + bytes(300)); self.run_fo(MODE="auto"); n = sorted(os.listdir(self.d)); self.run_fo(MODE="auto")
        self.assertEqual(sorted(os.listdir(self.d)), n)

    def test_failed_converter_leaves_nothing(self):
        bin_ = os.path.join(self.d, "bin"); os.makedirs(bin_); ff = os.path.join(bin_, "ffmpeg")
        with open(ff, "w") as f: f.write('#!/bin/sh\nfor a; do l=$a; done\necho half > "$l"\nexit 1\n')
        os.chmod(ff, 0o755); w = os.path.join(self.d, "w"); os.makedirs(w)
        with open(w + "/a.flv", "wb") as f: f.write(b"FLV\x01" + bytes(500))
        self.run_fo(w, MODE="auto", PATH=bin_ + ":/usr/bin:/bin"); self.assertEqual(os.listdir(w), ["a.flv"])

    def test_scan_writes_nothing(self):
        p = self.put("photo.txt", b"\xff\xd8\xff\xe0\0\x10JFIF\0" + bytes(300)); self.run_fo(MODE="scan"); self.assertEqual(os.listdir(self.d), ["photo.txt"])


class DeepRecover(Base):
    @classmethod
    def setUpClass(cls): cls.dr = load("deeprecover")

    def sess(self, want, top=5):
        import argparse
        st = os.path.join(self.d, "stick"); os.makedirs(st, exist_ok=True)
        s = self.dr.Session(st, want, argparse.Namespace(max_minutes=5, max_files=top)); s.place = lambda a, b: None; return s

    def test_free_space_search_refuses_when_the_drive_is_unknown(self):
        dr = self.dr; st = os.path.join(self.d, "stick"); os.makedirs(st); called = []
        for mine in ({"st_dev:99"}, set()):
            with mock.patch.object(dr, "OS", "Linux"), mock.patch.object(dr, "drives_of", lambda p: set(mine) if p == st else {"sdz9"}), mock.patch.object(dr, "homes", lambda: []), \
                    mock.patch.object(dr, "mount_source", lambda p: ("rpool/ROOT", "/")), mock.patch.object(dr, "whole_disks", lambda d: {"sda"}), \
                    mock.patch.object(dr, "free_space", lambda *a: called.append(1)), mock.patch.object(dr, "say", lambda *a: None):
                rc = dr.main(["--name", "zz", "--carve", "/dev/null", "--stick", st, "--no-memory"])
            self.assertEqual((rc, called), (1, []))

    def test_similar_files_are_capped(self):
        src = os.path.join(self.d, "home"); os.makedirs(src)
        for i in range(40):
            with open(src + "/p%d.jpg" % i, "wb") as f: f.write(b"\xff\xd8\xff" + os.urandom(50))
        s = self.sess(self.dr.Want("", "jpg", "")); self.dr.name_patterns(s, [src]); self.assertLessEqual(len(s.found), 5)

    def test_vanished_file_and_long_foreign_name(self):
        s = self.sess(self.dr.Want("x")); self.assertIsNone(s.keep(os.path.join(self.d, "gone")))
        self.assertTrue(s.keep(data=b"abc", name="写" * 120 + ".docx")); self.assertTrue(s.found[0]["file"].endswith(".docx"))

    def test_short_browser_cache_file(self):
        self.assertEqual(self.dr.cache_entry(self.put("c", self.dr.CHROME_MAGIC + b"\0")), (None, None))

    def test_photorec_failure_is_said(self):
        s = self.sess(self.dr.Want("x")); said = []; s.place = lambda a, b: said.append(b)
        with mock.patch.object(self.dr, "find_photorec", lambda p: "/x"), mock.patch.object(self.dr, "is_admin", lambda: True), mock.patch.object(self.dr, "run", lambda *a, **k: (127, "")):
            self.dr.free_space(s, "/dev/null")
        self.assertNotIn("0 file(s) rescued", " ".join(said))

    def test_hostile_files_do_not_hang(self):
        t0 = time.time(); self.dr.pdf_text(b"%PDF-1.4\n" + b"/FlateDecode stream\n" * 60000); self.dr.pdf_text(b"%PDF\nstream\nBT " + b"(" * 60000)
        self.assertLess(time.time() - t0, 10)

    def test_repair_never_touches_the_original_or_same_drive(self):
        p = self.put("a.docx", docx(400)[:-300]); b = open(p, "rb").read(); st = os.path.join(self.d, "stick"); os.makedirs(st)
        out, _ = py(os.path.join(SF, "deeprecover.py"), "repair", p, "--stick", st); self.assertIn("same drive", out); self.assertEqual(os.listdir(st), [])
        self.assertEqual(open(p, "rb").read(), b)


    def test_same_drive_only_lists(self):
        home = os.path.join(self.d, "home"); st = os.path.join(self.d, "stick"); os.makedirs(home + "/.local/share/Trash/files"); os.makedirs(home + "/.local/share/Trash/info"); os.makedirs(st)
        with open(home + "/.local/share/Trash/files/budget.docx", "wb") as f: f.write(docx())
        with open(home + "/.local/share/Trash/info/budget.docx.trashinfo", "w") as f: f.write("[Trash Info]\nPath=/home/x/budget.docx\nDeletionDate=2026-01-01T00:00:00\n")
        with open(home + "/budget copy.docx", "wb") as f: f.write(docx()[:-200])
        def files(): return sorted(os.path.relpath(os.path.join(r, f), self.d) for r, _, fs in os.walk(self.d) for f in fs)
        b = files()
        for same in (True, False):
            with mock.patch.object(self.dr, "homes", lambda: [home]), mock.patch.object(self.dr, "list_snapshots", lambda: []), mock.patch.object(self.dr, "say", lambda *a: None), \
                    mock.patch.object(self.dr, "drives_of", lambda p: {"a"} if same or p != st else {"b"}):
                self.assertEqual(self.dr.main(["--name", "budget", "--stick", st, "--no-memory"]), 0)
            new = [f for f in files() if f not in b]
            if same: self.assertEqual(sorted(os.path.basename(f) for f in new), ["report.json", "report.txt"]); b = files()
            else: self.assertTrue(any("(repaired)" in f for f in new) and any("Earlier versions" in f for f in new), new)
        self.assertTrue(os.path.exists(home + "/.local/share/Trash/files/budget.docx"))


class SystemFiles(Base):
    def setUp(self):
        super().setUp(); self.m = load("checkfiles"); self.o = []; self.m.out = self.o.append; self.m.note = lambda t: None

    def test_files_left_out_on_purpose_are_not_missing(self):
        info = os.path.join(self.d, "info"); cfg = os.path.join(self.d, "cfg"); os.makedirs(info); os.makedirs(cfg); self.m.INFO = info; self.m.DPKG_CFG = [cfg + "/*"]
        with open(info + "/a.md5sums", "w") as f: f.write("0" * 32 + "  usr/share/doc/zz/readme\n" + "0" * 32 + "  usr/share/doc/zz/copyright\n" + "0" * 32 + "  usr/bin/zz-gone\n")
        with open(cfg + "/excludes", "w") as f: f.write("path-exclude=/usr/share/doc/*\npath-include=/usr/share/doc/*/copyright\n")
        self.m.check_contents(); self.assertEqual([l.split()[3] for l in self.o], ["/usr/share/doc/zz/copyright", "/usr/bin/zz-gone"])

    def test_fixed_only_when_it_worked(self):
        p = self.put("f", b"x"); os.chmod(p, 0o666); st = os.stat(p)
        f = dict(path=p, pkg="", cur=0o666, want=0o644, uid=st.st_uid, want_uid=st.st_uid, gid=st.st_gid, want_gid=st.st_gid, why="w", sure=True)
        with mock.patch.object(self.m, "find_problems", lambda *a: [f]), mock.patch("os.geteuid", lambda: 0), mock.patch("os.chmod", lambda *a: None):
            self.m.perms(["--perms", "--fix"])
        self.assertFalse([l for l in self.o if l.startswith("FIXED")], self.o)


if __name__ == "__main__": unittest.main()
