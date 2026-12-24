#!/usr/bin/env python3
"""Broken-file repairer and "files that won't open", second round: nothing incomplete may be called fixed, healthy files
stay out of the list, and every run ends in one clear line. Made-up files in a temp folder only."""
import json, os, re, shutil, struct, subprocess, sys, tempfile, unittest, wave, zipfile, zlib
from unittest import mock

SF = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ScanAndFix")
BF = os.path.join(SF, "fixers", "brokenfiles"); FIX = os.path.join(BF, "fixfile.py"); FO = os.path.join(SF, "fileopen.py")
sys.dont_write_bytecode = True
TMP = tempfile.mkdtemp(prefix="round2-files-"); os.environ["UNBRICK_STICK"] = os.path.join(TMP, "stick"); os.makedirs(os.environ["UNBRICK_STICK"])
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"; os.environ.pop("UNBRICK_MARKERS", None); os.environ.pop("UNBRICK_HOME", None)
sys.path.insert(0, BF)
import bf_audio, bf_common, bf_image, bf_text, bf_video, fixfile

def tearDownModule(): shutil.rmtree(TMP, ignore_errors=True)
def box(t, body=b""): return struct.pack(">I", 8 + len(body)) + t + body
def full(*n): return bytes(4) + b"".join(struct.pack(">I", x) for x in n)

def video(frames=1000, size=50, kind=b"vide", brand=b"isom", pieces=False):
    """A tiny video whose index is in front: 25 frames a second, one chunk per frame."""
    head = box(b"ftyp", brand + bytes(4))
    def moov(first):
        n = 0 if pieces else frames
        stbl = box(b"stbl", box(b"stsd", full(1) + box(b"avc1", bytes(8))) + box(b"stts", full(1, n, 1) if n else full(0)) + box(b"stsz", full(0, n, *[size] * n)) +
                   box(b"stsc", full(1, 1, 1, 1)) + box(b"stco", full(n, *[first + size * i for i in range(n)])))
        mdia = box(b"mdia", box(b"mdhd", full(0, 0, 25, n, 0)) + box(b"hdlr", bytes(8) + kind + bytes(12)) + box(b"minf", stbl))
        return box(b"moov", box(b"mvhd", full(0, 0, 25, n) + bytes(80)) + box(b"trak", box(b"tkhd", full(0, 0, 1, 0, n) + bytes(60)) + mdia))
    m = moov(0); body = os.urandom(size * frames)
    if pieces: return head + m + b"".join(box(b"moof", bytes(40)) + box(b"mdat", body[:5000]) for _ in range(10))
    return head + moov(len(head) + len(m) + 8) + box(b"mdat", body)

def mp3(frames=400, xing=True):
    f = b"\xff\xfb\x90\x00" + bytes(413)
    tag = b"\xff\xfb\x90\x00" + bytes(32) + b"Info" + struct.pack(">II", 1, frames) + bytes(417 - 48)
    return (tag if xing else b"") + f * frames

def png(w=40, h=40, spoil=False):
    raw = b"".join(b"\0" + os.urandom(3 * w) for _ in range(h)); ch = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    idat = zlib.compress(raw, 0)
    if spoil: idat = idat[:900] + bytes([idat[900] ^ 255]) + idat[901:]          # one dot changed: only the sums can tell
    good = b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
    return good + (ch(b"IDAT", idat) if not spoil else ch(b"IDAT", idat)[:-4] + b"\1\2\3\4") + ch(b"IEND", b"")


class Base(unittest.TestCase):
    def setUp(self): self.d = tempfile.mkdtemp(dir=TMP); self.st = tempfile.mkdtemp(dir=TMP)
    def put(self, name, data):
        p = os.path.join(self.d, name); os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f: f.write(data)
        return p
    def tool(self, script, *args, **env):
        r = subprocess.run([sys.executable, script] + list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60, env=dict(os.environ, UNBRICK_STICK=self.st, **env))
        out = r.stdout.decode("utf-8", "replace"); self.assertNotIn("Traceback", out); return out
    def one(self, p, *args):
        return json.loads([l for l in self.tool(FIX, "--json", *args, p).splitlines() if l.startswith("{")][-1])
    def ls(self): return sorted(os.path.relpath(os.path.join(r, f), self.d) for r, _, fs in os.walk(self.d) for f in fs)


class Honest(Base):
    """"Fixed" is only said when all of it is there."""
    def test_cut_off_video(self):
        v = video(20000, 30)                          # over 13 minutes; the last 10 seconds are 1.2% of the picture data
        r = self.one(self.put("a.mp4", v[:-250 * 30])); self.assertEqual(r["status"], "partial", r); self.assertIn("of 13 min 20 s", r["message"])
        r = self.one(self.put("b.mp4", v[:-15 * 30])); self.assertEqual(r["status"], "partial", "0.6 s of 13 min missing was called fixed")
        self.assertEqual(self.one(self.put("c.mp4", v[:-10]))["status"], "repaired")          # one frame: nobody can see that
        self.assertEqual(self.one(self.put("d.mp4", v), "--check")["status"], "fine")

    def test_cut_off_video_saved_in_pieces(self):
        v = video(pieces=True); self.assertEqual(self.one(self.put("ok.mp4", v), "--check")["status"], "fine")
        p = self.put("cut.mp4", v[:-2000]); self.assertEqual(self.one(p, "--check")["status"], "damaged")
        self.assertEqual(self.one(p)["status"], "partial")
        self.assertEqual(self.one(os.path.join(self.d, "cut (repaired).mp4"), "--check")["status"], "fine")

    def test_long_recording_missing_its_end(self):
        p = os.path.join(self.d, "a.wav")
        with wave.open(p, "wb") as w: w.setnchannels(1); w.setsampwidth(2); w.setframerate(1000); w.writeframes(bytes(2 * 1000 * 4000))
        with open(p, "r+b") as f: f.truncate(44 + 2 * 1000 * 3997)                          # 3 seconds of 4000: under 0.1%
        self.assertEqual(self.one(p)["status"], "partial")

    def test_untrunc_that_lost_its_way(self):
        whole = video(1000); short = self.put("made.mp4", video(300)); out = os.path.join(self.d, "o.mp4"); src = self.put("src.mp4", whole)
        def fake(cmd, **k): shutil.copy(short, out); return 0, b"", b""
        info = {"mdat": (0, 8, 0, False), "size": 8 + 1000 * 50, "moov": None, "tops": []}
        for used, want in ((300, "partial"), (1000, "repaired")):
            shutil.copy(self.put("x.mp4", video(used)), short)
            with mock.patch.object(bf_video, "run", fake), mock.patch.object(bf_video, "find_tool", lambda n: "untrunc"), mock.patch.object(bf_video, "analyse", lambda p, real=bf_video.analyse: info if p == src else real(p)):
                self.assertEqual(bf_video.repair(src, lambda e=None: out, ref=short).status, want)

    def test_spreadsheet_and_text_that_lost_something(self):
        row = lambda i: '<row r="%d"><c r="A%d"><v>%d</v></c></row>' % (i, i, i * 7919)
        sheet = '<worksheet xmlns="x"><sheetData>%s</sheetData></worksheet>' % "".join(map(row, range(1, 3000))); p = os.path.join(self.d, "a.xlsx")
        with zipfile.ZipFile(p, "w", zipfile.ZIP_STORED) as z:
            z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
            z.writestr("_rels/.rels", '<Relationships xmlns="r"><Relationship Id="rId1" Type="http://x/officeDocument" Target="xl/workbook.xml"/></Relationships>')
            z.writestr("xl/workbook.xml", '<workbook xmlns="x"><sheets><sheet name="A" sheetId="1"/></sheets></workbook>'); z.writestr("xl/worksheets/sheet1.xml", sheet)
        b = open(p, "rb").read(); k = b.index(b'<row r="2950">'); b = b[:k] + b"\0" * 40 + b[k + 40:]
        r = self.one(self.put("a.xlsx", b)); self.assertEqual(r["status"], "partial", "49 lost rows were called fixed: %s" % r["message"]); self.assertNotIn("all of", r["message"])
        r = self.one(self.put("log.txt", b"first line\n" * 50 + bytes(4096) + b"last line\n")); self.assertEqual(r["status"], "partial")

    def test_picture_with_changed_dots(self):
        self.assertEqual(self.one(self.put("a.png", png()), "--check")["status"], "fine")
        self.assertEqual(self.one(self.put("b.png", png(spoil=True)))["status"], "partial")

    def test_photo_with_a_blank_stretch_from_a_bad_card(self):
        sof = bf_image._seg(0xC0, struct.pack(">BHHB", 8, 640, 640, 3) + bytes([1, 0x22, 0, 2, 0x11, 1, 3, 0x11, 1])); sos = bf_image._seg(0xDA, bytes([3, 1, 0, 2, 0x11, 3, 0x11, 0, 63, 0]))
        body = os.urandom(20000).replace(b"\xff", b"a"); photo = lambda b: b"\xff\xd8" + bf_image.std_dqt() + sof + bf_image.std_dht() + sos + b + b"\xff\xd9"
        self.assertEqual(self.one(self.put("a.jpg", photo(body)), "--check")["status"], "fine")
        self.assertEqual(self.one(self.put("b.jpg", photo(body[:8000] + bytes(4096) + body[12096:])), "--check")["status"], "damaged")

    @unittest.skipIf(os.name == "nt", "shell stub")
    def test_converted_copy_of_a_cut_off_film(self):
        b = os.path.join(self.st, "bin"); os.makedirs(b)
        with open(b + "/ffmpeg", "w") as f:
            f.write('#!/bin/sh\nfor a; do l=$a; done\necho "  Duration: 00:00:20.00, start" >&2\necho "  Stream #0: Video: h264 (High), yuv420p, 320x240" >&2\n'
                    'case "$l" in *converted*) echo x > "$l"; echo "$*" >> "$0.log"; echo "size=1 time=$T bitrate=1" >&2;; *) exit 1;; esac\n')
        os.chmod(b + "/ffmpeg", 0o755); env = dict(MODE="auto", PATH=b + ":/usr/bin:/bin")
        out = self.tool(FO, self.put("film.mkv", b"\x1a\x45\xdf\xa3" + bytes(500)), T="00:00:11.90", **env)
        self.assertNotIn("FIXED", out); self.assertRegex(out, r"WARNING .*stops after 12 s of 20 s"); self.assertIn("-c:v copy", open(b + "/ffmpeg.log").read())
        self.assertIn("FIXED", self.tool(FO, self.put("whole.mkv", b"\x1a\x45\xdf\xa3" + bytes(500)), T="00:00:19.96", **env))


class Healthy(Base):
    """Files with nothing wrong are never called damaged or renamed."""
    def damaged(self, name, data): return self.one(self.put(name, data), "--check")["status"] not in ("fine", "skipped")

    def test_song_with_part_of_its_last_frame(self):
        for x in (True, False):
            for n in (1, 30, 400): self.assertFalse(self.damaged("a.mp3", mp3(xing=x)[:-n]), (x, n))
        self.assertIn("stops too early", self.one(self.put("b.mp3", mp3(xing=False)[:-9]), "--check")["message"])
        r = self.one(self.put("c.mp3", mp3()[:-417 * 100 - 9]), "--check"); self.assertEqual(r["status"], "damaged"); self.assertIn("8 s of 10 s", r["message"])

    def test_programs_own_files(self):
        tar = b"notes/a.txt" + bytes(89) + b"0000644\0" + bytes(149) + b"ustar\x0000" + bytes(247) + b"hello\n" + bytes(2000)
        for name, data in (("backup.tar", tar), ("table.dbf", b"\x03abc" + bytes(28) + b"NAME" + bytes(300)), ("film.mpg", b"\0\0\1\xba" + os.urandom(3000) + b"\xff\xdb\0..\xff\xda\0" + os.urandom(3000)),
                           ("disc.iso", bytes(32768) + b"\1CD001" + b"PK\3\4" + os.urandom(900)), ("script.py", "x = 'CafÃ©'\n".encode()), ("menu.vim", b"\xb2\xe2\xca\xd4\n" * 50 + "é\n".encode())):
            self.assertFalse(self.damaged(name, data), name)

    def test_old_russian_or_chinese_text_is_not_garbled(self):
        t = ("Привет, как дела сегодня\n" * 40).encode("cp1251") + "и\n".encode(); p = self.put("a.txt", t)
        self.assertEqual(self.one(p, "--check")["status"], "fine"); self.assertEqual(self.one(p, "--force")["status"], "failed"); self.assertEqual(self.ls(), ["a.txt"])
        self.assertTrue(self.damaged("b.txt", "café crème\n".encode("cp1252") * 5 + "déjà vu, voilà\n".encode() * 5))

    def test_names(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("fileopen", FO); fo = importlib.util.module_from_spec(spec); spec.loader.exec_module(fo)
        iso = bytearray(60 * 2048); iso[0x8000:0x8006] = b"\1CD001"
        for name, data, kind in (("notes.txt", "\ufeffHello there\r\n".encode("utf-16-le") * 9, "txt"), ("coffee.txt", b"caffeine is nice\n" * 9, "txt"), ("t.txt", b"true or false\n" * 9, "txt"),
                                 ("o.txt", b"OTTO went home\n" * 9, "txt"), ("prices.csv", "tea;£3\n".encode("cp1252") * 9, "txt"), ("Win11.iso", bytes(iso), "iso"), ("s.mp3", mp3(), "mp3"),
                                 ("old.mov", box(b"wide", bytes(8)) + video()[16:], "mov"), ("long.wav", b"RF64\xff\xff\xff\xffWAVEds64" + bytes(99), "wav"),
                                 ("tagged.flac", b"ID3\4\0\0\0\0\0\x14" + bytes(20) + b"fLaC" + bytes(99), "flac"), ("payslip.xlsx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(900) + "EncryptedPackage".encode("utf-16-le") + bytes(900), "locked"),
                                 ("z.bin", bytes(5000), "zeros"), ("d.bin", bytes(5000) + b"x" + bytes(5000), "unknown")):
            self.assertEqual(fo.identify(self.put(name, data)), kind, name)
        for kind, ext in (("txt", "ts"), ("txt", "key"), ("rtf", "doc"), ("odp", "otp"), ("zip", "jar")): self.assertTrue(fo.name_ok(kind, ext), (kind, ext))
        self.assertTrue(fo.name_ok("locked", "xlsx")); os.remove(os.path.join(self.d, "z.bin")); self.assertIn("nothing wrong found", self.tool(FO, self.d))
        self.assertFalse(fo.name_ok("jpg", "txt")); self.assertFalse(fo.name_ok("jpg", ""))


class Output(Base):
    def test_folder_ends_in_one_clear_line(self):
        self.put("ok.mp3", mp3()); self.put("cut.mp4", video()[:-9000]); self.put("page.pdf", b"<!DOCTYPE html><html>404</html>"); self.put("x.xyz", os.urandom(999))
        out = self.tool(FIX, "--check", self.d).splitlines(); self.assertEqual(len(out), 4, out)
        self.assertIn("3 files checked, 2 damaged. Press Fix", out[-1]); self.assertEqual(sum(bool(re.match(r"\d\d:\d\d:\d\d WARNING ", l)) for l in out), 2)
        out = self.tool(FO, self.d).splitlines(); self.assertEqual(len(out), 4, out); self.assertIn("4 files checked: 2 damaged.", out[-1])

    def test_folder_that_may_not_be_opened_is_said(self):
        run = fixfile.Run(); real = os.scandir
        def scandir(p):
            if str(p).endswith("Documents"): raise PermissionError(1, "Operation not permitted", p)
            return real(p)
        self.put("Documents/a.txt", b"x"); self.put("b.txt", b"x")
        with mock.patch("os.scandir", scandir): self.assertEqual(len(list(fixfile.walk(self.d, run=run))), 1)
        said = []
        with mock.patch.object(fixfile, "say", said.append): fixfile.summary(run, True)
        self.assertIn("didn't let Unbrick look inside", said[0]); self.assertIn("Documents", said[0])

    def test_undo_after_a_run_in_which_nothing_could_be_repaired(self):
        self.put("a.mp4", video()[:-9000]); before = self.ls(); self.tool(FIX, self.d); self.assertEqual(len(self.ls()), 2)
        self.put("b.mp4", box(b"ftyp", b"isom" + bytes(4)) + box(b"mdat", bytes(4000))); env = {}
        with open(os.path.join(self.st, "Reports", "brokenfiles-undo.jsonl")) as f: rows = f.read().replace(json.loads(f.seek(0) or f.readline())["run"], "20200101-000000")
        with open(os.path.join(self.st, "Reports", "brokenfiles-undo.jsonl"), "w") as f: f.write(rows)
        self.assertIn("could not be repaired", self.tool(FIX, self.d, **env)); self.assertIn("moved 1 repaired copy", self.tool(FIX, "--undo"))
        self.assertEqual(self.ls(), before + ["b.mp4"])

    def test_undo_of_files_that_wont_open_takes_everything_away(self):
        self.put("photo.txt", png()); self.put("cut.mp4", video()[:-9000]); before = self.ls()
        out = self.tool(FO, self.d, MODE="auto"); self.assertIn("Saved 1 renamed and 1 repaired copies", out); self.assertEqual(len(self.ls()), 4)
        self.assertIn("Moved 2 copies", self.tool(FO, "undo")); self.assertEqual(self.ls(), before)

    def test_undo_keeps_what_was_made_on_another_computer(self):
        self.put("photo.txt", png()); self.put("cut.mp4", video()[:-9000]); self.tool(FO, self.d, MODE="auto"); away = self.d + "-other"; os.rename(self.d, away)
        for a in ((FO, "undo"), (FIX, "--undo")): self.assertIn("Nothing to undo on this computer", self.tool(*a))
        os.rename(away, self.d); self.assertIn("Moved 2 copies", self.tool(FO, "undo")); self.assertEqual(self.ls(), ["cut.mp4", "photo.txt"])

    def test_a_folder_is_not_flooded_with_converted_copies(self):
        b = os.path.join(self.st, "bin"); os.makedirs(b)
        with open(b + "/ffmpeg", "w") as f: f.write('#!/bin/sh\nfor a; do l=$a; done\necho x > "$l"\n')
        os.chmod(b + "/ffmpeg", 0o755); self.put("page.html", b"<html>hi</html>"); self.put("film.mov", video(brand=b"qt  ")); self.put("web.webp", b"RIFF\0\0\0\0WEBP" + bytes(99))
        self.tool(FO, self.d, MODE="auto", PATH=b + ":/usr/bin:/bin"); self.assertEqual(self.ls(), ["film.mov", "page.html", "web.webp"])

    def test_photo_library_is_never_written_in(self):
        self.put("Photos Library.photoslibrary/originals/a.mp4", video()[:-9000]); before = self.ls(); self.tool(FIX, self.d); self.tool(FO, self.d, MODE="auto"); self.assertEqual(self.ls(), before)
        self.assertEqual(os.listdir(os.path.join(self.st, "Recovered", "Repaired")), ["a (repaired).mp4"])

    @unittest.skipUnless(hasattr(os, "geteuid") and os.geteuid() == 0, "needs root")
    def test_copies_made_as_administrator_belong_to_the_person(self):
        for n, d in (("cut.mp4", video()[:-9000]), ("photo.txt", png())): p = self.put(n, d); os.chown(p, 1234, 1234); os.chmod(p, 0o600)
        self.tool(FO, self.d, MODE="auto")
        for n in self.ls(): s = os.stat(os.path.join(self.d, n)); self.assertEqual((s.st_uid, s.st_gid, s.st_mode & 0o777), (1234, 1234, 0o600), n)

    def test_scan_tries_again_what_failed(self):
        self.put("a.m4a", box(b"ftyp", b"M4A " + bytes(4)) + box(b"mdat", bytes(4000)))
        for _ in range(2): self.assertIn("could not be repaired", self.tool(FIX, "--scan", self.d))


if __name__ == "__main__": unittest.main()
