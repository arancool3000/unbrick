#!/usr/bin/env python3
"""Bug-hunt tests: quarantine, protect & heal, outbreak fixes, BadUSB guard, memory catcher, self-hosted server fixer.
Temp folders and stand-in commands only; nothing here touches the real system. Run: python3 tests/test_audit_servers.py"""
import base64, contextlib, hashlib, importlib.util, io, json, os, shutil, sqlite3, struct, subprocess, sys, tempfile, time, unittest
from unittest import mock

sys.dont_write_bytecode = True
SF = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ScanAndFix")
sys.path[:0] = [SF, os.path.join(SF, "fixers", "selfhosted")]
import badusb_guard as bg, canary, outbreak as ob, safetynet as sn, selfhosted as sh  # noqa: E402


def load(name, argv=("x",)):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(SF, name + ".py"))
    m = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "argv", list(argv)): spec.loader.exec_module(m)
    return m


def put(path, data=b""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f: f.write(data)
    return path


def get(path):
    with open(path, "rb") as f: return f.read()


def quiet(fn, *a, **k):
    o = io.StringIO()
    with contextlib.redirect_stdout(o): r = fn(*a, **k)
    return r, o.getvalue()


class Tmp(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="ub é "); self.addCleanup(shutil.rmtree, self.t, True)

    def stub(self, name, body):
        p = put(os.path.join(self.t, "bin", name), ("#!/bin/sh\n" + body + "\n").encode()); os.chmod(p, 0o755)


class Quarantine(Tmp):
    def go(self, path=None, mode="auto", name="my file.txt", sig="Test.Sig"):
        self.f = put(os.path.join(self.t, name), b"thesis\r\n\0 \xff" * 50)
        self.q = os.path.join(self.t, "Q"); self.rep = os.path.join(self.t, "rep.txt")
        env = dict(os.environ, MODE=mode, PATH=path or os.path.join(self.t, "bin") + ":" + os.environ["PATH"])
        return subprocess.run([shutil.which("bash"), os.path.join(SF, "quarantine.sh"), self.f, sig, self.q, self.rep], env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)

    def kept(self, r):
        self.assertTrue(os.path.exists(self.f)); self.assertIn("left in place", r.stdout); self.assertNotIn("removed", r.stdout)

    def test_zip_fails(self):
        self.stub("zip", "exit 15"); self.kept(self.go())

    def test_zip_lies(self):          # says it worked but wrote rubbish
        self.stub("zip", 'for a; do case "$a" in *.zip) echo junk > "$a";; esac; done; exit 0'); self.kept(self.go())

    def test_no_zip_program(self):
        for n in ("cat", "tee", "cut", "tr", "wc", "date", "mkdir", "rm", "sha256sum", "stat", "grep", "head"):
            os.makedirs(self.t + "/only", exist_ok=True); os.symlink(shutil.which(n), self.t + "/only/" + n)
        self.kept(self.go(path=self.t + "/only"))

    @unittest.skipUnless(shutil.which("zip") and shutil.which("unzip"), "needs zip and unzip")
    def test_exact_copy_and_same_virus_twice(self):
        want = None
        for n in (1, 2):
            r = self.go(); self.assertFalse(os.path.exists(self.f), r.stdout + r.stderr)
        zips = sorted(x for x in os.listdir(self.q) if x.endswith(".zip")); self.assertEqual(len(zips), 2)
        for z in zips:
            back = subprocess.run(["unzip", "-p", "-P", "infected", os.path.join(self.q, z)], capture_output=True).stdout
            self.assertEqual(back, b"thesis\r\n\0 \xff" * 50)
        self.assertEqual(get(self.q + "/RESTORE.txt").decode().count(self.f), 2)

    def test_mailbox_and_guesses_left_alone(self):
        self.kept(self.go(name=".thunderbird/x.default/Mail/Local Folders/Inbox")); self.kept(self.go(sig="PUA.Win.Tool-1"))

    def test_scan_changes_nothing(self):
        r = self.go(mode="scan"); self.assertTrue(os.path.exists(self.f)); self.assertFalse(os.path.exists(self.q), r.stdout)


class ProtectHeal(Tmp):
    """A stand-in par2: "create" stores copies, "repair" moves a changed file to <name>.1 and puts the copy back, as par2 does."""
    def setUp(self):
        super().setUp(); self.stick = self.t + "/stick"; os.makedirs(self.stick + "/ScanAndFix")
        shutil.copy(SF + "/protect-heal.sh", self.stick + "/ScanAndFix/"); self.d = self.t + "/my photos"
        for i in range(3): put(f"{self.d}/p{i}.jpg", b"photo%d" % i)
        put(self.d + "/essay.txt", b"draft"); old = time.time() - 100
        for f in os.listdir(self.d): os.utime(self.d + "/" + f, (old, old))
        self.stub("par2", r'''[ -n "$PAR2_FAIL" ] && [ "$1" = create ] && exit 1
if [ "$1" = create ]; then shift; while [ "${1#-}" != "$1" ]; do [ "$1" = -B ] && shift; shift; done
  out=$1; shift; : > "$out"; mkdir -p "$out.vol"; for f; do cp -p "$f" "$out.vol/"; done
else for l; do set=$l; done; cd "$4"; for c in "$(readlink -f "$set")".vol/*; do b=$(basename "$c")
  cmp -s "$c" "$b" || { [ -e "$b" ] && mv "$b" "$b.1"; cp -p "$c" "$b"; }; done; fi''')

    def run_(self, cmd, **env):
        return subprocess.run(["bash", self.stick + "/ScanAndFix/protect-heal.sh", cmd, self.d], capture_output=True, text=True, timeout=30,
                              env=dict(os.environ, PATH=self.t + "/bin:" + os.environ["PATH"], **env))

    def test_failed_protect_keeps_old_protection(self):
        r = self.run_("protect"); self.assertIn("Protected.", r.stdout, r.stderr)
        r = self.run_("protect", PAR2_FAIL="1"); self.assertNotEqual(r.returncode, 0); self.assertIn("NOT newly protected", r.stdout)
        v = self.stick + "/Protected/" + os.listdir(self.stick + "/Protected")[0]
        self.assertIn("repair-1.par2", os.listdir(v)); self.assertNotIn("new", os.listdir(v))

    def test_heal_keeps_own_edits(self):
        self.run_("protect")
        v = self.stick + "/Protected/" + os.listdir(self.stick + "/Protected")[0]
        os.utime(v + "/fingerprints.sha256", (time.time() - 50,) * 2)
        put(self.d + "/essay.txt", b"final version")
        r = self.run_("heal"); self.assertEqual(r.returncode, 0); self.assertIn("Nothing is damaged", r.stdout)
        st = os.stat(self.d + "/p1.jpg"); put(self.d + "/p1.jpg", b"phXXo1"); os.utime(self.d + "/p1.jpg", (st.st_atime, st.st_mtime))
        r = self.run_("heal"); self.assertIn("Healed", r.stdout, r.stdout + r.stderr)
        self.assertEqual(get(self.d + "/p1.jpg"), b"photo1"); self.assertEqual(get(self.d + "/essay.txt"), b"final version")


class Outbreak(Tmp):
    def setUp(self):
        super().setUp(); self.home = self.t + "/Reports"; self.root = self.t + "/[Disk] C"
        for k, v in dict(HOME=self.home, CACHE=self.home + "/c.json", STATE=self.home + "/u.json", LAST=self.home + "/l.json", LOG=self.home + "/o.log").items():
            p = mock.patch.object(ob, k, v); p.start(); self.addCleanup(p.stop)
        self.bad = put(self.root + "/Windows/System32/drivers/CrowdStrike/C-00000291-00000000-00000032.sys", b"bad")
        t = ob._utc("2024-07-19T04:09:30Z"); os.utime(self.bad, (t, t)); self.recipes = ob.load()

    def test_tampered_or_unsigned_lists_are_refused(self):
        with open(os.path.join(SF, "..", "backend", "outbreaks.signed.json")) as f: doc = json.load(f)
        self.assertTrue(ob.verify_bundle(doc))
        raw = bytearray(base64.b64decode(doc["payload"])); raw[50] ^= 1
        for d in (dict(doc, payload=base64.b64encode(bytes(raw)).decode()), dict(doc, signature=base64.b64encode(b"\0" * 64).decode()),
                  dict(doc, signature=""), dict(doc, signature=None), {k: v for k, v in doc.items() if k != "signature"}, [], None, "x"):
            self.assertIsNone(ob.verify_bundle(d))
        self.assertIsNone(ob.verify_bundle(doc, keys=[]))

    def test_older_list_is_not_accepted(self):
        def doc(n): return {"format": ob.FORMAT, "payload": base64.b64encode(json.dumps({"serial": n, "recipes": []}).encode()).decode(), "signature": ""}
        put(ob.CACHE, json.dumps(doc(200)).encode())
        for n, good in ((100, False), (300, True)):
            with mock.patch.object(ob, "verify_bundle", lambda d, keys=None: []), \
                    mock.patch.object(ob.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(json.dumps(doc(n)).encode())):
                if good: quiet(ob.update, "http://x")
                else: self.assertRaises(ob.Nope, quiet, ob.update, "http://x")
            self.assertEqual(ob.bundle_serial(json.loads(get(ob.CACHE))), 300 if good else 200)

    def test_found_fixed_undone_with_brackets_and_capitals(self):
        os.rename(self.root + "/Windows/System32", self.root + "/Windows/system32"); self.bad = self.bad.replace("System32", "system32")
        ctx = ob.Ctx(self.root, True); hits, _ = quiet(ob.scan, self.recipes, ctx)
        self.assertEqual([r["id"] for r in hits], ["crowdstrike-2024-07"])
        quiet(ob.fix, self.recipes, "crowdstrike-2024-07", ctx, "FIX"); self.assertFalse(os.path.exists(self.bad))
        put(self.bad, b"new one"); _, o = quiet(ob.undo, self.recipes, "crowdstrike-2024-07", ctx)      # in the way: undo must not be forgotten
        self.assertIn("couldn't put back", o); self.assertEqual(get(self.bad), b"new one"); os.remove(self.bad)
        quiet(ob.undo, self.recipes, "crowdstrike-2024-07", ctx); self.assertEqual(get(self.bad), b"bad")

    def test_no_change_when_undo_cannot_be_written(self):
        put(self.t + "/file"); ctx = ob.Ctx(self.root, True)
        with mock.patch.object(ob, "HOME", self.t + "/file/x"), mock.patch.object(ob, "STATE", self.t + "/file/x/u"):
            self.assertRaises(ob.Nope, quiet, ob.fix, self.recipes, "crowdstrike-2024-07", ctx, "FIX")
        self.assertTrue(os.path.exists(self.bad))

    def test_no_false_all_clear(self):
        ctx = ob.Ctx(self.root, True)
        self.assertNotIn("OK No known", quiet(ob.scan, {}, ctx)[1])
        os.makedirs(self.root + "/Windows/Minidump"); real = os.listdir
        def deny(p=".", *a):
            if "Minidump" in str(p): raise PermissionError(13, "no", p)
            return real(p, *a)
        with mock.patch.object(ob.os, "listdir", deny): self.assertIsNone(ob.check({"type": "bugcheck", "codes": ["0x50"]}, ctx))
        self.assertRaises(ob.Nope, ob.find_windows_root, self.t + "/nothing here")

    def test_32_bit_crash_file(self):
        h = bytearray(0x40); h[:8] = b"PAGEDUMP"; struct.pack_into("<I", h, 0x20, 0x14C); struct.pack_into("<I", h, 0x28, 0xC000021A)
        self.assertEqual(ob.read_bugcheck(put(self.t + "/a.dmp", bytes(h))), 0xC000021A)

    def test_kb_is_never_removed_by_itself(self):
        self.assertEqual({s["action"] for s in self.recipes["win10-kb5021233-2022-12"]["fix"]}, {"guide"})


class BadUSB(unittest.TestCase):
    def dev(self, vid=0xABCD, port="1-2", classes=(3,), kb=True, num="5"):
        return {"port": port, "vid": vid, "pid": 1, "devnum": num, "product": "Thing", "fixed": False, "kb": kb,
                "intfs": [{"name": f"{port}:1.{i}", "cls": c, "sub": 0, "proto": 0, "driver": "", "authorized": "1"} for i, c in enumerate(classes)]}

    def plug(self, dev, before=(), other=True, strict=False):
        inputs = {"input1": {"letters": True, "where": "builtin", "port": ""}} if other else {}
        with mock.patch.object(bg, "usb_devices", lambda: {d["port"]: d for d in before}), mock.patch.object(bg, "input_devices", lambda: inputs): g = bg.Guard(strict)
        blocked = []
        with mock.patch.object(bg, "usb_devices", lambda: {dev["port"]: dev}), mock.patch.object(bg, "input_devices", lambda: inputs), \
                mock.patch.object(bg, "intf_is_keyboard", lambda p: dev["kb"]), mock.patch.object(bg.Guard, "block_usb", lambda s, d, r, o: blocked.append(r)), \
                mock.patch.object(bg, "switch_on", lambda i: True):
            quiet(g.check_usb)
        return blocked

    def test_attacks_still_blocked(self):
        self.assertTrue(self.plug(self.dev(classes=(8, 3)))); self.assertTrue(self.plug(self.dev(classes=(8, 3)), other=False))
        self.assertTrue(self.plug(self.dev(0x2341))); self.assertTrue(self.plug(self.dev())); self.assertTrue(self.plug(self.dev(), strict=True))

    def test_ordinary_things_left_alone(self):
        self.assertFalse(self.plug(self.dev(), other=False), "the only keyboard")
        self.assertFalse(self.plug(self.dev(port="1-3"), before=[self.dev()]), "same keyboard, other socket")
        self.assertFalse(self.plug(self.dev(0x1050)), "YubiKey")
        self.assertFalse(self.plug(self.dev(0x0D28, classes=(8, 3), kb=False)), "storage with a control part that isn't a keyboard")


class MemCatch(Tmp):
    def victim(self, code):
        p = subprocess.Popen([sys.executable, "-c", code, self.t], stdout=subprocess.PIPE); self.addCleanup(p.stdout.close); self.addCleanup(p.wait); self.addCleanup(p.kill)
        p.stdout.read(1); return p.pid

    def test_only_file_lockers_are_picked(self):
        mc = load("memcatch", ["x", self.t, self.t])
        busy = "import sys,os,time\nf=open(sys.argv[1]+'/%s','wb');os.write(1,b'.')\nwhile 1:\n f.seek(0);f.write(b'x'*50000);f.flush();time.sleep(.005)"
        download, sink = self.victim(busy % "film.part"), self.victim(busy.replace("sys.argv[1]+'/%s'", "'/dev/null'"))
        with mock.patch.object(mc, "procs", lambda: [download, sink]): self.assertEqual(mc.culprits(), [])
        lock = self.victim(busy % "film.mp4.locked")
        many = self.victim("import sys,os,time\ni=0;os.write(1,b'.')\nwhile 1:\n i+=1;f=open(sys.argv[1]+'/p%d'%(i%50),'wb');f.write(os.urandom(50000));f.flush();time.sleep(.004);f.close()")
        with mock.patch.object(mc, "procs", lambda: [download, many]): self.assertEqual(mc.culprits(), [many])
        with mock.patch.object(mc, "procs", lambda: [download, lock]): self.assertEqual(mc.culprits(), [lock])
        with mock.patch.object(mc, "listen", lambda: None):        # a system that can't say who wrote a file
            for bad in (many, lock):
                with mock.patch.object(mc, "procs", lambda: [download, bad]): self.assertEqual(mc.culprits(), [bad])

    def test_keys_kept_and_found(self):
        mc = load("memcatch", ["x", self.t, self.t])
        quiet(mc.save_report, {"a-1": ["11"]}, self.t); quiet(mc.save_report, {"b-2": []}, self.t)
        self.assertEqual(json.loads(get(self.t + "/keys.json")), {"a-1": ["11"], "b-2": []})
        k = bytes(range(32)); f = put(self.t + "/m", b"\0" * 4000 + mc.expand(k) + b"\0" * 4000)
        self.assertIn(k.hex(), mc.find_keys(f, chunk=1024))


class SmallTools(Tmp):
    def test_canary_full_disk_and_other_zlib(self):
        class Full(io.BytesIO):
            def write(self, b): raise OSError(28, "full")
        p = self.t + "/ref"
        def fake(path, mode): put(path, b"half"); return Full()
        with mock.patch.object(canary, "open", fake, create=True): self.assertFalse(canary.write(p, b"whole"))
        self.assertFalse(os.path.exists(p))
        a = canary.png("x"); i = a.index(b"IDAT"); raw = canary.zlib.decompress(a[i + 4:-16]); z = canary.zlib.compress(raw, 1)
        b = a[:i - 4] + struct.pack(">I", len(z)) + b"IDAT" + z + a[-16:]
        self.assertTrue(canary.same(put(p, b), a)); self.assertFalse(canary.same(put(p, b"other"), a))

    def test_unlocked_files_keep_their_folders(self):
        key = b"k3y!"; org = b"%PDF-1.4 hello " * 40; x = lambda d: bytes(c ^ key[i % 4] for i, c in enumerate(d))
        put(self.t + "/o", org); put(self.t + "/e", x(org)); put(self.t + "/D/2023/a.pdf", x(b"%PDF one " * 90)); put(self.t + "/D/2024/a.pdf", x(b"%PDF two " * 90))
        go = lambda *a: subprocess.run([sys.executable, SF + "/analyze-ransomware.py", *a], cwd=self.t, capture_output=True, text=True, timeout=30)
        r = go("--encrypted", "e", "--original", "o", "--decrypt-dir", self.t + "/D"); self.assertIn("decrypted 2", r.stdout, r.stderr)
        self.assertEqual(get(self.t + "/D-decrypted/2023/a.pdf")[:9] + get(self.t + "/D-decrypted/2024/a.pdf")[:9], b"%PDF one %PDF two ")
        r = go("--encrypted", "o", "--original", "o"); self.assertNotIn("BROKEN", r.stdout); self.assertIn("not locked", r.stdout)
        r = go("--encrypted", "gone"); self.assertEqual((r.returncode, r.stderr), (1, ""))


class Server(Tmp):
    def setUp(self):
        super().setUp(); self.old = sn.STATE; sn.set_state(self.t + "/state"); os.makedirs(sn.STATE); self.addCleanup(sn.set_state, self.old)
        self.net = sn.Net(None)
        for k, v in dict(NET=self.net, MODE="auto", STICK=None).items():
            p = mock.patch.object(sh, k, v); p.start(); self.addCleanup(p.stop)

    def db(self, n=2000):
        p = self.t + "/app data.db"; c = sqlite3.connect(p); c.execute("create table t(id integer primary key, b text)")
        c.executemany("insert into t(b) values(?)", [("café %d " % i * 9,) for i in range(n)]); c.commit(); c.close(); return p

    @unittest.skipUnless(os.geteuid() == 0, "needs root to change owners")
    def test_undo_restores_owner_and_mode(self):
        p = put(self.t + "/x.db", b"data"); os.chown(p, 1234, 1235); os.chmod(p, 0o640); q = self.net.quarantine(p, "test")
        os.chown(q, 0, 0); os.chmod(q, 0o755)                 # what a USB stick does to it
        sn.undo(); st = os.stat(p); self.assertEqual((st.st_uid, st.st_gid, st.st_mode & 0o777, get(p)), (1234, 1235, 0o640, b"data"))

    def test_undo_that_fails_leaves_the_current_file(self):
        p = put(self.t + "/x", b"old"); self.net.quarantine(p, "test"); put(p, b"current"); real = shutil.move
        def full(a, b):
            if "/Quarantine/" in a and get(a) == b"old": put(b, b"ha"); raise OSError(28, "full")
            return real(a, b)
        with mock.patch.object(sn.shutil, "move", full): sn.undo()
        self.assertEqual(get(p), b"current"); sn.undo(); self.assertEqual(get(p), b"old")

    def test_full_disk_never_empties_a_config(self):
        p = put(self.t + "/site.conf", b"server {}"); real = open
        def full(path, mode="r", *a, **k):
            if str(path).endswith(".unbrick-new"): raise OSError(28, "full")
            return real(path, mode, *a, **k)
        with mock.patch.object(sn, "open", full, create=True): self.assertRaises(OSError, sn.write_over, p, b"new")
        self.assertEqual(get(p), b"server {}")

    def test_healthy_database_with_app_addons_is_not_damaged(self):
        p = self.t + "/plex.db"; c = sqlite3.connect(p); c.create_collation("icu_root", lambda a, b: (a > b) - (a < b))
        c.execute("create table m(a text collate icu_root)"); c.execute("create index i on m(a)"); c.execute("insert into m values('x')"); c.commit(); c.close()
        self.assertEqual(sh.sqlite_check_copy(p)[0], "skipped")
        self.assertEqual(sh.sqlite_check_copy(self.db())[0], "ok")
        with mock.patch.object(sh, "sqlite_files", lambda: [p]): o = quiet(sh.check_sqlite)[1]
        self.assertNotIn("all intact", o); self.assertNotIn("damaged", o)

    def test_damaged_database_rescued_swapped_undone(self):
        p = self.db(); n = os.path.getsize(p)
        with open(p, "r+b") as f: f.seek(n // 2); f.write(b"\xde\xad" * 4096)
        before = get(p); self.assertEqual(sh.sqlite_check_copy(p)[0], "damaged"); new, rows = sh.sqlite_recover(p)
        self.assertTrue(new and rows > 500, rows); self.assertEqual(get(p), before)
        c = sqlite3.connect(new); self.assertIn("café", c.execute("select b from t limit 1").fetchone()[0]); c.close()
        put(p + "-wal", b"newest data")
        with mock.patch.object(sh.shutil, "copy2", side_effect=OSError(28, "full")): sh.sqlite_swap(p)
        self.assertEqual((get(p), get(p + "-wal")), (before, b"newest data"))
        sh.sqlite_swap(p); self.assertEqual(sh.sqlite_check_copy(p)[0], "ok"); sn.undo(); self.assertEqual((get(p), get(p + "-wal")), (before, b"newest data"))

    def test_empty_rescue_is_not_offered(self):
        p = put(self.t + "/dead.db", b"SQLite format 3\0" + b"\xff" * 20000); self.assertIsNone(sh.sqlite_recover(p)[0])

    def test_stopped_container_stays_stopped(self):
        c = lambda **s: {"Id": "1", "RestartCount": 5, "State": dict(dict(Status="exited", Running=False), **s)}
        self.assertFalse(sh.looping(c(ExitCode=137))); self.assertFalse(sh.container_failing(c(ExitCode=0)))
        self.assertTrue(sh.looping(c(ExitCode=1))); self.assertTrue(sh.looping(c(ExitCode=137, OOMKilled=True)))

    def test_compose_starts_only_crashed_parts(self):
        def c(name, status, code): return {"Id": name, "Name": name, "RestartCount": 0, "State": {"Status": status, "Running": status == "running", "ExitCode": code, "StartedAt": ""},
                                           "Config": {"Labels": {"com.docker.compose.project": "p", "com.docker.compose.service": name}}}
        cs = [c("db", "running", 0), c("web", "exited", 3), c("init", "exited", 0)]; ran = []
        with mock.patch.object(sh, "containers", lambda e: cs), mock.patch.object(sh, "compose_cmd", lambda e: ["C"]), mock.patch.object(sh, "compose_args", lambda c: ["-p", "p"]), \
                mock.patch.object(sh, "run", lambda a, **k: (ran.append(a), (0, ""))[1]), mock.patch.object(sh, "sleep", lambda s: None): quiet(sh.check_compose, "docker", set(), [])
        self.assertEqual(ran[0], ["C", "-p", "p", "up", "-d", "--no-build", "--no-recreate", "web"])

    def test_live_postgres_leftovers_keep_the_lock(self):
        put(self.t + "/pg/postmaster.pid", b"999999\n"); c = dict(ver="16", name="main", port="5432", status="down", owner="root", datadir=self.t + "/pg", log=None, unit="u")
        with mock.patch.object(sh, "pg_leftovers", lambda d: ["42"]), mock.patch.object(sh, "stopped_cleanly", lambda u: False), mock.patch.object(sh, "unit_wanted", lambda u: True), \
                mock.patch.object(sh, "journal", lambda *a: ""), mock.patch.object(sh, "restart_backoff", side_effect=AssertionError): o = quiet(sh.fix_postgres, c)[1]
        self.assertIn("left in place", o); self.assertTrue(os.path.exists(self.t + "/pg/postmaster.pid"))

    def test_option_after_command_never_runs_fixes(self):
        with mock.patch.object(sh, "CHECKS", [("x", mock.Mock(side_effect=AssertionError))]), mock.patch.object(sh.os, "geteuid", lambda: 0):
            r, o = quiet(sh.main, ["check", "--mode", "scan"])
        self.assertEqual(r, 1); self.assertIn("Nothing was changed", o)

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_git_only_after_a_pull_and_undo_respects_newer_versions(self):
        r = self.t + "/app"; env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@x", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@x", GIT_CONFIG_GLOBAL="/dev/null")
        g = lambda *a: subprocess.run(["git", "-C", r, *a], env=env, capture_output=True, text=True, check=True).stdout.strip()
        os.makedirs(r); g("init", "-q", "-b", "main"); put(r + "/f", b"1"); g("add", "f"); g("commit", "-qm", "1"); one = g("rev-parse", "HEAD")
        g("checkout", "-qb", "dev"); put(r + "/f", b"2"); g("commit", "-qam", "2"); two = g("rev-parse", "HEAD"); g("checkout", "-q", "main"); g("checkout", "-q", "dev")
        with mock.patch.object(sh, "git_repos", lambda: [r]), mock.patch.object(sh, "apps_for", lambda *a, **k: [("unit", "x.service")]), \
                mock.patch.object(sh, "restart_backoff", lambda *a, **k: True): quiet(sh.check_git)
        self.assertEqual(g("rev-parse", "HEAD"), two)
        e = dict(kind="git", repo=r, user=None, run="r", **{"from": one, "to": "0" * 40}); self.assertIn("alone", sn.undo_entry(e)); self.assertEqual(g("rev-parse", "HEAD"), two)

    def test_binary_cron_program_is_not_converted(self):
        p = put(self.t + "/tool.run", b"#!/bin/sh\necho hi\r\nexit\n" + b"\0\r\n\x01" * 100); os.chmod(p, 0o755); before = get(p)
        with mock.patch.object(sh, "crontab_files", lambda: []), mock.patch.object(sh, "cron_jobs", lambda: [dict(file="c", user="root", cmd="'%s'" % p, path="/bin")]), \
                mock.patch.object(sh, "cron_failures", dict): quiet(sh.check_cron)
        self.assertEqual(get(p), before)


if __name__ == "__main__": unittest.main(warnings="ignore")
