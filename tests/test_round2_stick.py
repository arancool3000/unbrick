"""The stick itself, second round: updating a damaged or oddly named stick over a stand-in for GitHub, the app at the top of
the beginner layout, tools of the full edition, the quick look at start-up, the tidy-up script. Temp folders only.
   python3 -m unittest tests/test_round2_stick.py"""
import contextlib, hashlib, http.server, importlib.util, io, json, os, random, re, shutil, subprocess, sys, tempfile, threading, time, unittest, zipfile
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); SRC = os.path.join(REPO, "ScanAndFix")
sys.dont_write_bytecode = True


def load(path, name):
    sp = importlib.util.spec_from_file_location("round2_" + name, path); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m

SIGN = load(os.path.join(REPO, "tests-community", "ed25519_sign_testonly.py"), "sign"); KEY = b"\7" * 32


def out_of(fn, *a, **k):
    b = io.StringIO()
    with contextlib.redirect_stdout(b): rc = fn(*a, **k)
    return rc, b.getvalue()

def write(p, d):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f: f.write(d if isinstance(d, bytes) else d.encode())

def read(p):
    with open(p, "rb") as f: return f.read()


class GitHub:
    """Serves a release. ranges: does it send parts of files? cut(n): drop the n-th download half-way."""
    def __init__(self, files, tag="v2.0"):
        me = self; self.files, self.sent, self.ranges, self.cut, self.n, self.asked = files, 0, True, lambda n: False, 0, []
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                name = self.path.lstrip("/")
                if name == "api": body = json.dumps({"tag_name": tag, "assets": [{"name": k, "size": len(v), "browser_download_url": me.url + "go/" + k} for k, v in me.files.items()]}).encode()
                elif name.startswith("go/"): self.send_response(302); self.send_header("Location", me.url + name[3:]); self.end_headers(); return      # GitHub sends you on too
                else: body = me.files.get(name)
                if body is None: self.send_error(404); return
                m = re.match(r"bytes=(\d+)-(\d*)$", self.headers.get("Range") or "") if me.ranges and name != "api" else None; whole = len(body)
                if m: body = body[int(m[1]):int(m[2]) + 1 if m[2] else None]
                if name != "api": me.n += 1; me.asked.append(name)
                self.send_response(206 if m else 200); self.send_header("Content-Length", str(len(body)))
                if m: self.send_header("Content-Range", f"bytes {m[1]}-{int(m[1]) + len(body) - 1}/{whole}")
                self.end_headers()
                if name != "api" and me.cut(me.n): body = body[:len(body) // 2]
                me.sent += len(body)
                try: self.wfile.write(body)
                except OSError: pass
        self.s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); self.url = f"http://127.0.0.1:{self.s.server_port}/"
        threading.Thread(target=self.s.serve_forever, args=(.02,), daemon=True).start()


OLD = {"ScanAndFix/gui.py": "old gui", "ScanAndFix/gui.html": "same page", "ScanAndFix/selfcheck.py": "old self", "ScanAndFix/ed25519verify.py": "same", "ScanAndFix/dropped.sh": "gone later",
       "Unbrick.exe": "old app", "Tools/Windows/clamav/clamscan.exe": "scanner", "Tools/Windows/clamav/clamscan.pdb": "debug", "brand/logo.png": "same"}
NEW = {"ScanAndFix/gui.py": "new gui", "ScanAndFix/gui.html": "same page", "ScanAndFix/selfcheck.py": "new self", "ScanAndFix/ed25519verify.py": "same", "ScanAndFix/added.py": "brand new",
       "Unbrick.exe": "new app", "Tools/Windows/clamav/clamscan.exe": "scanner", "brand/logo.png": "same"}
START = "Start Unbrick (Windows).exe"


class Stick(unittest.TestCase):
    big = os.urandom(24 << 20)     # the rescue system: most of the zip, and never needed
    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="round2 stick "); self.addCleanup(shutil.rmtree, self.t, True)
        self.sc = sc = load(os.path.join(SRC, "selfcheck.py"), "selfcheck"); sc.UPDATE_PUBLIC_KEYS = [SIGN.public_key(KEY).hex()]
        p = mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"}); p.start(); self.addCleanup(p.stop)
        for k in ("UNBRICK_STICK", "UNBRICK_RELEASE_API", "MODE"): os.environ.pop(k, None)
        p = mock.patch.object(sc.time, "sleep", lambda n: None); p.start(); self.addCleanup(p.stop)
        self.top = os.path.join(self.t, "ZOË'S 16GB"); self.stick = os.path.join(self.top, "System files")    # not called Unbrick, and in the beginner layout
        for r, d in OLD.items(): write(os.path.join(self.stick, r), d)
        out_of(sc.cmd_manifest, self.stick, {}); write(os.path.join(self.stick, "VERSION"), "v1.0\n"); write(os.path.join(self.top, START), "old app")
        self.gh = self.release(NEW)
        p = mock.patch.object(sc, "drive_roots", lambda: [self.top, self.t]); p.start(); self.addCleanup(p.stop)

    def release(self, files):
        text = self.sc.manifest_text({r: hashlib.sha256(d.encode()).hexdigest() for r, d in files.items()}); b = io.BytesIO()
        with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(zipfile.ZipInfo("Unbrick-USB/unbrick/live/filesystem.squashfs"), self.big)
            for r, d in files.items(): z.writestr("Unbrick-USB/" + r, d)
            z.writestr("Unbrick-USB/MANIFEST.sha256", text)
        g = GitHub({"Unbrick-USB.zip": b.getvalue(), "MANIFEST.sha256": text.encode(), "MANIFEST.sha256.sig": SIGN.sign(KEY, text.encode()).hex().encode()})
        self.addCleanup(g.s.shutdown); return g

    def go(self, *cmd, stick=None, api=None):
        return out_of(self.sc.main, [*(cmd or ("update", "--yes")), "--no-definitions", "--api", api or self.gh.url + "api", *(["--stick", stick or self.top] if stick != "" else [])])

    def now(self, r):
        p = os.path.join(self.stick, r); return read(p).decode() if os.path.isfile(p) else None

    def assertNew(self, o=""):
        for r, d in NEW.items(): self.assertEqual(self.now(r), d, f"{r}\n{o}")
        self.assertIsNone(self.now("ScanAndFix/dropped.sh")); rc, v = self.go("verify"); self.assertEqual(rc, 0, v)

    def old_updater_cut_short(self, placed=1):
        """What the updater up to v0.2.72 left when the stick was pulled out: every changed file moved away first."""
        b = os.path.join(self.stick, "Backups", "update-20261201-120000"); changed = [r for r in OLD if NEW.get(r) != OLD[r]]
        for r in changed: write(os.path.join(b, r), OLD[r]); os.remove(os.path.join(self.stick, r))
        for i, r in enumerate(r for r in NEW if OLD.get(r) != NEW[r]): write(os.path.join(self.stick, *(() if i < placed else (".unbrick-update", "files")), r), NEW[r])


class Updating(Stick):
    def test_only_what_changed_is_downloaded(self):
        rc, o = self.go(); self.assertEqual(rc, 0, o); self.assertNew(o); self.assertLess(self.gh.sent, 9 << 20)                # of 24 MB (the real one: about 30 MB of 1.3 GB)
        self.assertTrue(o.strip().splitlines()[-1].startswith("  Done: this stick is now v2.0. Close Unbrick"), o); self.assertLess(len(o.splitlines()), 25)

    def test_a_server_that_only_sends_whole_files(self):
        self.gh.ranges = False; rc, o = self.go(); self.assertEqual(rc, 0, o); self.assertNew(o)

    def test_a_shaky_connection(self):
        self.gh.cut = lambda n: n % 3 == 0; rc, o = self.go(); self.assertEqual(rc, 0, o); self.assertNew(o)

    def test_the_internet_goes_and_comes_back(self):
        with mock.patch.object(self.sc.RemoteZip, "STEP", 64):                                       # small enough that each file is a download of its own
            part = os.path.join(self.stick, ".unbrick-update", "files"); self.gh.cut = lambda n: sum(len(f) for _, _, f in os.walk(part)) > 1; rc, o = self.go(); self.assertEqual(rc, 2, o); self.assertIn("internet connection", o); self.assertNotIn("damaged", o)
            self.assertEqual({r: self.now(r) for r in OLD}, OLD); done = [f for _, _, f in os.walk(os.path.join(self.stick, ".unbrick-update", "files")) if f]
            self.assertTrue(done, "nothing was kept"); self.assertEqual(self.go("verify")[0], 0)
            write(os.path.join(self.stick, "ScanAndFix/gui.py"), "evil"); rc, o = self.go("verify"); self.assertEqual(rc, 3); self.assertIn("security problem", o)   # kept downloads don't explain a changed script
            self.gh.cut = lambda n: False; rc, o = self.go(); self.assertEqual(rc, 0, o); self.assertNew(o)
        self.assertFalse(os.path.exists(os.path.join(self.stick, ".unbrick-update")))

    def test_a_stick_the_old_updater_left_half_done(self):
        for placed in (0, 2, 4):
            with self.subTest(placed=placed):
                shutil.rmtree(self.top); self.setUp(); self.old_updater_cut_short(placed)
                rc, o = self.go(); self.assertEqual(rc, 0, o); self.assertNew(o)

    def test_nearly_everything_is_gone(self):
        shutil.rmtree(os.path.join(self.stick, "ScanAndFix")); write(os.path.join(self.stick, "MANIFEST.sha256"), b"\0" * 300); write(os.path.join(self.stick, "VERSION"), b"\0" * 6)
        rc, o = self.go(); self.assertEqual(rc, 0, o); self.assertNew(o)

    def test_a_copy_elsewhere_finds_the_damaged_stick_by_itself(self):
        self.old_updater_cut_short(0); f = os.path.join(self.t, "Downloads", "selfcheck.py"); write(f, "")
        with mock.patch.object(self.sc, "default_stick", lambda: self.t): rc, o = self.go(stick="")
        self.assertEqual(rc, 0, o); self.assertIn("Using the Unbrick stick at " + self.stick, o); self.assertNew(o)
        with mock.patch.object(self.sc, "default_stick", lambda: self.t), mock.patch.object(self.sc, "drive_roots", lambda: [self.top, self.stick]): rc, o = self.go(stick="")
        self.assertEqual(rc, 2); self.assertIn("more than one", o)

    def test_a_forged_list_is_refused(self):
        self.gh.files["MANIFEST.sha256"] = self.gh.files["MANIFEST.sha256"].replace(hashlib.sha256(b"new gui").hexdigest().encode(), hashlib.sha256(b"evil").hexdigest().encode()); rc, o = self.go(); self.assertEqual(rc, 2); self.assertIn("signature", o); self.assertEqual({r: self.now(r) for r in OLD}, OLD)

    def test_the_full_edition_keeps_its_own_tools(self):
        """Built with Python for Windows and TestDisk, which the download doesn't carry: an update must not take them away."""
        mine = {"Tools/Windows/python/python.exe": "py", "Tools/Windows/testdisk/testdisk.exe": "td"}
        for r, d in mine.items(): write(os.path.join(self.stick, r), d)
        out_of(self.sc.cmd_manifest, self.stick, {})
        for _ in range(2):
            rc, o = self.go(); self.assertEqual(rc, 0, o); self.assertNew(o); self.assertEqual({r: self.now(r) for r in mine}, mine)
        self.assertIsNone(self.now("Tools/Windows/clamav/clamscan.pdb"))                                    # a leftover of a tool the release does carry goes
        write(os.path.join(self.stick, "Tools/Windows/python/python.exe"), "changed"); rc, o = self.go("verify"); self.assertEqual(rc, 1); self.assertIn("python.exe", o)

    def test_a_check_changes_nothing(self):
        before = {os.path.join(d, f): read(os.path.join(d, f)) for d, _, fs in os.walk(self.top) for f in fs}
        with mock.patch.dict(os.environ, {"MODE": "scan"}): self.go("update"); self.go("update", "--check"); self.go("verify")
        self.assertEqual({os.path.join(d, f): read(os.path.join(d, f)) for d, _, fs in os.walk(self.top) for f in fs}, before)


class TopApp(Stick):
    def test_update_renews_it(self):
        rc, o = self.go(); self.assertEqual(rc, 0, o); self.assertEqual(read(os.path.join(self.top, START)), b"new app")

    def test_an_old_copy_is_noticed_and_mended(self):
        """An updater from before this only renewed the app inside "System files"."""
        write(os.path.join(self.stick, "Unbrick.exe"), "newer app"); out_of(self.sc.cmd_manifest, self.stick, {})
        rc, o = self.go("verify"); self.assertEqual(rc, 1); self.assertIn(START, o)
        rc, o = self.go("heal", "--quiet"); self.assertEqual(rc, 0, o); self.assertEqual(read(os.path.join(self.top, START)), b"newer app"); self.assertEqual(self.go("verify")[0], 0)

    def test_while_that_app_is_running(self):
        real = os.replace; p = os.path.join(self.top, START)
        def windows(a, b):
            if b == p and os.path.exists(p): raise PermissionError(13, "in use")
            return real(a, b)
        with mock.patch.object(self.sc.os, "replace", windows): rc, o = self.go()
        self.assertEqual(rc, 0, o); self.assertEqual(read(p), b"new app")

    def test_never_left_without_it_and_never_said_done(self):
        real = os.replace; p = os.path.join(self.top, START)
        def locked(a, b):
            if a == p + ".new": raise PermissionError(13, "locked")
            return real(a, b)
        with mock.patch.object(self.sc.os, "replace", locked): rc, o = self.go()
        self.assertNotEqual(rc, 0); self.assertIn("still the old app", o); self.assertEqual(read(p), b"old app"); self.assertEqual(sorted(os.listdir(self.top)), [START, "System files"])

    def test_only_a_genuine_app_is_copied(self):
        write(os.path.join(self.stick, "Unbrick.exe"), "evil"); write(os.path.join(self.top, START), "something"); self.go("heal")
        self.assertEqual(read(os.path.join(self.top, START)), b"something")

    def test_other_layouts_are_left_alone(self):
        flat = os.path.join(self.t, "flat"); shutil.copytree(self.stick, flat); rc, o = self.go(stick=flat); self.assertEqual(rc, 0, o); self.assertNotIn(START, os.listdir(self.t))


class Mending(Stick):
    def test_offline_from_the_updates_own_backup(self):
        self.old_updater_cut_short(2); rc, o = self.go("heal", "--quiet", api="http://127.0.0.1:9/api")
        self.assertIn("cut short", o); self.assertEqual({r: self.now(r) for r in OLD}, OLD, o)

    def test_online_it_finishes_the_update_instead(self):
        self.old_updater_cut_short(2); rc, o = self.go("heal", "--quiet"); self.assertEqual(rc, 0, o); self.assertNew(o)

    def test_the_app_hears_about_a_damaged_list(self):
        write(os.path.join(self.stick, "MANIFEST.sha256"), "\0\0"); rc, o = self.go("heal", "--quiet"); self.assertEqual(rc, 1); self.assertIn("still damaged", o)

    def test_a_cancelled_download_gives_its_space_back(self):
        z = os.path.join(self.stick, ".unbrick-update", "stick.zip"); write(z, "x"); self.go("heal", "--quiet"); self.assertTrue(os.path.exists(z)); os.utime(z, (1, 1)); self.go("heal", "--quiet"); self.assertFalse(os.path.exists(z))

    def test_the_look_at_startup_is_quick_but_not_blind(self):
        scan = os.path.join(self.stick, "Tools/Windows/clamav/clamscan.exe"); real = self.sc.sha256; read_ = []
        look = lambda: (read_.clear(), self.go("heal", "--quiet"))[1]
        with mock.patch.object(self.sc, "sha256", lambda p: (read_.append(p), real(p))[1]):
            self.assertEqual(look()[0], 0); self.assertIn(scan, read_)
            self.assertEqual(look()[0], 0); self.assertNotIn(scan, read_); self.assertIn(os.path.join(self.stick, "ScanAndFix/gui.py"), read_)      # the scripts: every time
            t = time.time()
            with mock.patch.object(self.sc.time, "time", lambda: t + 8 * 86400): look(); self.assertIn(scan, read_)
        st = os.stat(scan); write(scan, "SCANNER"); os.utime(scan, (st.st_atime, st.st_mtime))
        self.assertEqual(self.go("verify")[0], 1, "a full check must read everything")
        write(scan, ""); rc, o = self.go("heal", "--quiet"); self.assertEqual(rc, 1); self.assertIn("still damaged", o)


class Signature(unittest.TestCase):
    def test_same_answers_as_the_full_checker(self):
        sc = load(os.path.join(SRC, "selfcheck.py"), "selfcheck_sig"); ev = SIGN.ev; r = random.Random(5); pub = SIGN.public_key(KEY)
        for i in range(5):
            m = os.urandom(i * 9); s = SIGN.sign(KEY, m); bad = bytearray(s); bad[r.randrange(64)] ^= 1 << r.randrange(8); big = s[:32] + (int.from_bytes(s[32:], "little") + ev.L).to_bytes(32, "little")
            for msg, sig in ((m, s), (m, bytes(bad)), (m + b"x", s), (m, big), (m, s[:63]), (m, b"\xff" * 64)):
                self.assertEqual(sc.ed25519_ok(pub, msg, sig), ev.verify(pub, msg, sig))
            self.assertTrue(sc.ed25519_ok(pub, m, s)); self.assertFalse(sc.ed25519_ok(pub, m, bytes(bad)))
        # RFC 8032, 7.1, test 2
        self.assertTrue(sc.ed25519_ok(bytes.fromhex("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c"), b"\x72", bytes.fromhex(
            "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00")))

    def test_older_updaters_can_still_read_a_new_list(self):
        """Up to v0.2.72 a list that names any other file at the top is "damaged", and those sticks could never update again."""
        sc = load(os.path.join(SRC, "selfcheck.py"), "selfcheck_roots"); self.assertEqual(sc.ROOT_FILES, ("Unbrick.exe", "Unbrick.desktop", "Unbrick-Mac.zip"))
        self.assertTrue(sc.safe_rel("Unbrick-mac-intel.zip")); self.assertFalse(sc.safe_rel("autorun.inf"))


class Layout(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="round2 layout "); self.addCleanup(shutil.rmtree, self.t, True); self.top = os.path.join(self.t, "MY STICK"); self.sf = os.path.join(self.top, "System files")

    def put(self, at, files):
        for r, d in files.items(): write(os.path.join(at, r), d)

    def run_(self, *a): return subprocess.run(["bash", *a], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))

    def test_a_second_run_loses_nothing(self):
        base = {"ScanAndFix/selfcheck.py": read(os.path.join(SRC, "selfcheck.py")), "ScanAndFix/Start Here (Linux and Pi).sh": "echo started one", "Unbrick.exe": "one", "Reports/.keep": "", "Tools/Windows/clamav/a.exe": "one"}
        self.put(self.top, base); self.run_(os.path.join(REPO, "beginner-layout.sh"), self.top)
        mine = {"Reports/mine.txt": "report", "Backups/photos/a.jpg": "photo", "Quarantine/x": "q", "Tools/3rdparty/t/t.exe": "tool"}; self.put(self.sf, mine)
        self.put(self.top, {**base, "ScanAndFix/Start Here (Linux and Pi).sh": "echo started two", "Unbrick.exe": "two", "Tools/Windows/clamav/a.exe": "two", "Backups/.keep": "", "Quarantine/.keep": ""})
        self.run_(os.path.join(REPO, "beginner-layout.sh"), self.top)
        for r, d in mine.items(): self.assertEqual(read(os.path.join(self.sf, r)), d.encode(), r)
        self.assertEqual(read(os.path.join(self.sf, "Tools/Windows/clamav/a.exe")), b"two"); self.assertEqual(read(os.path.join(self.top, START)), b"two")
        self.assertEqual(self.run_(os.path.join(self.top, "Start Unbrick (Linux).sh")).stdout, "started two\n"); self.assertEqual(sorted(os.listdir(self.top)), ["Start Unbrick (Linux).sh", "Start Unbrick (Mac).command", START, "System files"])

    def test_a_damaged_file_is_not_blessed(self):
        sc = load(os.path.join(SRC, "selfcheck.py"), "selfcheck_layout"); self.put(self.top, {"ScanAndFix/selfcheck.py": read(os.path.join(SRC, "selfcheck.py")), "ScanAndFix/a.sh": "good"})
        out_of(sc.cmd_manifest, self.top, {}); write(os.path.join(self.top, "ScanAndFix/a.sh"), "bad"); self.run_(os.path.join(REPO, "beginner-layout.sh"), self.top)
        self.assertEqual(out_of(sc.main, ["verify", "--stick", self.top])[0], 3)

    def test_the_start_file_mends_a_stick_without_scripts(self):
        self.put(self.top, {"ScanAndFix/selfcheck.py": read(os.path.join(SRC, "selfcheck.py")), "ScanAndFix/Start Here (Linux and Pi).sh": "echo started"})
        self.run_(os.path.join(REPO, "beginner-layout.sh"), self.top); self.run_("-c", f'python3 "{self.sf}/ScanAndFix/selfcheck.py" spare'); shutil.rmtree(os.path.join(self.sf, "ScanAndFix"))
        o = self.run_(os.path.join(self.top, "Start Unbrick (Linux).sh")).stdout; self.assertTrue(o.endswith("started\n"), o)
        shutil.rmtree(self.sf); p = self.run_(os.path.join(self.top, "Start Unbrick (Linux).sh")); self.assertIn("couldn't be mended", p.stdout); self.assertEqual(p.stderr, "")

    def test_not_on_someone_elses_drive(self):
        self.put(self.top, {"Photos/a.jpg": "x"}); p = self.run_(os.path.join(REPO, "beginner-layout.sh"), self.top); self.assertEqual(p.returncode, 1); self.assertEqual(os.listdir(self.top), ["Photos"])


class CanItStart(unittest.TestCase):
    def test_the_full_edition_is_not_told_to_erase_itself(self):
        c = load(os.path.join(SRC, "stickcheck.py"), "stickcheck"); t = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, t, True); t = os.path.realpath(t)
        write(t + "/ventoy/ventoy.json", "{}"); write(t + "/System files/a.iso", "x"); write(t + "/System files/ScanAndFix/gui.py", "x")
        for seen, rc, word in (("yes", 0, "Ready"), ("unknown", 2, "Probably"), ("no", 1, "stick builder")):
            real = c.ventoy
            with mock.patch.object(c, "drive_root", lambda p: t), mock.patch.object(c, "fs_type", lambda r: "exfat"), mock.patch.object(c, "internal_disk", lambda r: False), \
                 mock.patch.object(c, "ventoy", lambda *a: real(*a) and seen): got, o = out_of(c.main, ["check", "--stick", t + "/System files"])
            self.assertEqual(got, rc, o); self.assertIn(word, o); self.assertNotIn("erase", o)


class ToolShop(unittest.TestCase):
    def test_short_and_plain(self):
        tp = load(os.path.join(SRC, "thirdparty.py"), "thirdparty"); to = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, to, True)
        rc, o = out_of(tp.main, ["list", "--os", "windows", "--to", to]); self.assertEqual(rc, 0); self.assertLess(len(o.splitlines()), 25); self.assertIn("Recuva", o)
        rc, o = out_of(tp.main, ["list", "battery", "--to", to]); self.assertIn("not on the stick yet", o); self.assertIn("fetch coconutbattery", o)
        t = {"id": "x", "name": "X", "os": "windows", "url": "https://example.invalid/x.exe", "run": "x.exe", "page": "https://example.invalid"}
        for e, w in ((tp.urllib.error.URLError("x"), "internet"), (tp.urllib.error.HTTPError("u", 503, "x", {}, None), "503"), (ConnectionResetError(104, "x"), "internet")):
            with mock.patch.object(tp, "get", mock.Mock(side_effect=e)): rc, o = out_of(tp.fetch_one, t, to)
            self.assertEqual(rc, "bad"); self.assertIn(w, o); self.assertNotIn("Errno", o)


class SaysIfItStarts(unittest.TestCase):
    """'Check the stick' said every file matched on a stick that could never start a dead computer."""
    def said(self, res):
        import contextlib, io, types
        from unittest import mock
        out = io.StringIO(); fake = types.SimpleNamespace(check=lambda stick: res)
        with mock.patch.dict(sys.modules, {"stickcheck": fake}), contextlib.redirect_stdout(out): __import__("selfcheck").say_starts("/nowhere")
        return out.getvalue()
    def test_missing_start_files_are_named(self):
        o = self.said({"ready": False, "reasons": ["the EFI folder (the start-up files) isn't on the stick"], "fixable": False})
        self.assertIn("can NOT start", o); self.assertIn("EFI folder", o); self.assertIn("An update can't add", o)
    def test_ready_and_own_disk(self):
        self.assertIn("can also start", self.said({"ready": True, "reasons": []})); self.assertEqual(self.said({"own_disk": True, "reasons": ["x"]}), "")


if __name__ == "__main__": unittest.main()
