#!/usr/bin/env python3
"""Round two: catching ransomware in the act, outbreak undo, Apple's rules in ClamAV, quarantine, protect & heal, USB list.
Only harmless stand-ins: they write random bytes into files they made themselves in a temp folder. Run: python3 tests/test_round2_virus.py"""
import contextlib, importlib.util, io, json, os, re, shutil, signal, subprocess, sys, tempfile, unittest
from unittest import mock

sys.dont_write_bytecode = True
SF = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ScanAndFix")
sys.path.insert(0, SF)
import badusb_guard as bg, canary, outbreak as ob  # noqa: E402

STANDIN = r'''
import os, sys, time
kind, d = sys.argv[1:]; os.makedirs(d); R = os.urandom(1 << 16); N = 1200
def make(ext="jpg"):
    for i in range(N):
        with open(f"{d}/f{i}.{ext}", "wb") as f: f.write(b"plain text " * 1500)
def lock(p):
    with open(p, "r+b") as f: n = len(f.read()); f.seek(0); f.write(R[:n])
def go(): os.write(1, b".")
if kind == "in_place":                      # scrambled first, renamed after it was closed
    make(); go()
    for i in range(N): lock(f"{d}/f{i}.jpg"); os.rename(f"{d}/f{i}.jpg", f"{d}/f{i}.jpg.locked"); time.sleep(.002)
elif kind == "new_ending":                  # a new file with an ending nobody has heard of, the original removed
    make(); go()
    for i in range(N):
        with open(f"{d}/f{i}.jpg.a8f3k", "wb") as f: f.write(R[:20000])
        os.remove(f"{d}/f{i}.jpg"); time.sleep(.002)
elif kind == "called_systemd":
    import ctypes; ctypes.CDLL(None).prctl(15, b"systemd", 0, 0, 0); make(); go()
    for i in range(N): lock(f"{d}/f{i}.jpg"); time.sleep(.002)
elif kind == "helpers":                     # several copies of itself share the work
    make(); go()
    for w in range(4):
        if not os.fork():
            for i in range(w, N, 4): lock(f"{d}/f{i}.jpg"); time.sleep(.01)
            os._exit(0)
    os.wait()
elif kind == "script":                      # a new program for each file
    make(); go(); os.execv("/bin/sh", ["sh", "-c", 'cd "$0"; for f in f*.jpg; do head -c 20000 /dev/urandom > "$f.locked"; rm "$f"; done; sleep 9', d])
elif kind == "photo_import":
    go()
    for i in range(N):
        with open(f"{d}/n{i}.jpg", "wb") as f: f.write(b"\xff\xd8\xff\xe0" + R[:50000])
        time.sleep(.002)
elif kind == "backup":                      # locked copies, but the originals stay
    make(); go()
    for i in range(N):
        with open(f"{d}/f{i}.jpg.vault", "wb") as f: f.write(R[:20000])
        time.sleep(.002)
elif kind == "documents":
    go()
    for i in range(N):
        for e, b in (("txt", "\u043f\u0440\u0438\u0432\u0435\u0442 ".encode("cp1251") * 200), ("txt", "hello ".encode("utf-16") * 200), ("docx", b"PK\3\4" + R[:9000]), ("mp3", b"\xff\xfb" + R[:9000])):
            with open(f"{d}/n{i}.{e}", "wb") as f: f.write(b)
        time.sleep(.002)
time.sleep(9)
'''


def load(name, argv=("x",)):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(SF, name + ".py")); m = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "argv", list(argv)): spec.loader.exec_module(m)
    return m


def quiet(fn, *a, **k):
    o = io.StringIO()
    with contextlib.redirect_stdout(o): r = fn(*a, **k)
    return r, o.getvalue()


def put(path, data=b""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f: f.write(data)
    return path


class Tmp(unittest.TestCase):
    def setUp(self): self.t = tempfile.mkdtemp(prefix="ub r2 "); self.addCleanup(shutil.rmtree, self.t, True)


class CatchInTheAct(Tmp):
    def setUp(self):
        super().setUp(); self.mc = load("memcatch", ["x", self.t, self.t])
        fan = self.mc.listen()
        if fan is None: self.skipTest("Linux won't say here which program wrote a file (needs root)")
        os.close(fan)

    def picked(self, kind):
        p = subprocess.Popen([sys.executable, "-c", STANDIN, kind, self.t + "/" + kind], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        def family():
            out, kids = [p.pid], {}
            for q in filter(str.isdigit, os.listdir("/proc")): kids.setdefault(self.mc.parent(q), []).append(int(q))
            for q in out: out += kids.get(q, [])
            return out
        try:
            p.stdout.read(1)
            with mock.patch.object(self.mc, "procs", family): return p.pid, self.mc.culprits()
        finally: os.killpg(p.pid, signal.SIGKILL); p.wait(); p.stdout.close()

    def test_file_lockers_are_caught(self):
        for kind in ("in_place", "new_ending", "called_systemd", "script"):
            pid, got = self.picked(kind); self.assertEqual(got, [pid], kind)
        pid, got = self.picked("helpers"); self.assertGreaterEqual(len(got), 4, "every copy has to be stopped")

    def test_innocent_programs_are_left_alone(self):
        for kind in ("photo_import", "backup", "documents"): self.assertEqual(self.picked(kind)[1], [], kind)


class Memory(Tmp):
    def test_behaviour_guard_can_still_use_it(self):
        """behaviour.py sets OUT and calls dump(pid, limit=...): both were gone, so it never saved a key."""
        with open(SF + "/behaviour.py", encoding="utf-8") as f: code = re.search(r"MEMCODE = r'''(.*?)'''", f.read(), re.S).group(1)
        v = subprocess.Popen(["sleep", "20"]); self.addCleanup(v.wait); self.addCleanup(v.kill); os.makedirs(self.t + "/out")
        r = subprocess.run([sys.executable, "-I", "-B", "-c", code, SF, self.t + "/out", str(v.pid), str(64 << 20)], capture_output=True, text=True, timeout=25)
        if "PermissionError" in r.stderr: self.skipTest("this system doesn't let us read another program's memory")
        self.assertEqual(r.returncode, 0, r.stderr); self.assertGreater(json.loads(r.stdout)["bytes"], 0)

    def test_search_skips_repeats_but_misses_nothing(self):
        mc = load("memcatch", ["x", self.t, self.t]); b = bytearray(os.urandom(1 << 17)) + bytearray(1 << 17); keys = [bytes(range(1, 17)), bytes(range(40, 72))]
        for at, k in ((4096 * 3 - 88, keys[0]), ((1 << 17) + 9000, keys[1])): e = mc.expand(k); b[at:at + len(e)] = e
        f = put(self.t + "/m", bytes(b)); want = sorted(k.hex() for k in keys); done = set()
        for chunk in (4096 * 3, 64 << 20): self.assertEqual(mc.find_keys(f, chunk=chunk), want)
        mc.find_keys(f, done=done); n = len(done); mc.find_keys(f, done=done); self.assertEqual(len(done), n)

    def test_no_keys_is_not_called_keys_saved(self):
        mc = load("memcatch", ["x", self.t, self.t]); self.assertNotIn("keys saved", quiet(mc.save_report, {"a-1": []}, self.t)[1])
        self.assertIn("keys saved", quiet(mc.save_report, {"a-1": ["11"]}, self.t)[1])


class Outbreak(Tmp):
    def setUp(self):
        super().setUp(); self.home = self.t + "/Reports"; self.root = self.t + "/C"
        for k, v in dict(HOME=self.home, CACHE=self.home + "/c.json", STATE=self.home + "/u.json", LAST=self.home + "/l.json", LOG=self.home + "/o.log").items():
            p = mock.patch.object(ob, k, v); p.start(); self.addCleanup(p.stop)
        self.bad = put(self.root + "/Windows/System32/drivers/CrowdStrike/C-00000291-00000000-00000032.sys", b"bad")
        t = ob._utc("2024-07-19T04:09:30Z"); os.utime(self.bad, (t, t)); self.recipes = ob.load(); self.ctx = ob.Ctx(self.root, True)

    def matches(self):
        with open(ob.LAST) as f: return [m["id"] for m in json.load(f)["matches"]]

    def test_the_apps_undo_button_with_no_id(self):
        quiet(ob.scan, self.recipes, self.ctx); self.assertEqual(self.matches(), ["crowdstrike-2024-07"])
        _, o = quiet(ob.fix, self.recipes, "matched", self.ctx, "FIX"); self.assertFalse(os.path.exists(self.bad))
        self.assertLess(len(o.splitlines()), 8, o); self.assertEqual(self.matches(), [], "the main screen kept saying it matches")
        quiet(ob.undo, self.recipes, "matched", self.ctx); self.assertTrue(os.path.exists(self.bad)); self.assertEqual(self.matches(), ["crowdstrike-2024-07"])
        self.assertRaises(ob.Nope, quiet, ob.undo, self.recipes, "matched", self.ctx)


class AppleRules(unittest.TestCase):
    RULES = '''import "hash"
private rule Macho
{
    condition:
        uint32(0) == 0xfeedface or uint32(0) == 0xcffaedfe
}
rule A
{
    condition:
        Macho and (hash.sha1(0, filesize) == "%s" or hash.sha1(0, filesize) == "%s")
}
rule B
{
    strings:
        $a = "text"
    condition:
        Macho and $a
}
rule C
{
    condition:
        hash.sha1(0, 100) == "%s"
}
''' % ("AB" * 20, "cd" * 20, "ef" * 20)

    def test_rules_become_ones_clamav_can_use(self):
        rules, prints, used, every = load("extra-sigs").for_clamav(self.RULES)
        self.assertEqual((used, every), (2, 3)); self.assertEqual(prints.splitlines(), ["ab" * 20 + ":*:Unbrick.A:73", "cd" * 20 + ":*:Unbrick.A:73"])
        self.assertNotIn("hash", rules); self.assertNotIn("Macho", rules); self.assertEqual(rules.count("rule "), 1)
        self.assertIn("(uint16(0) == 0xedfe and uint16(2) == 0xcffa)", rules)

    def test_unknown_layout_is_left_as_it_is(self): self.assertIsNone(load("extra-sigs").for_clamav("rule X { condition: true }"))


class Small(Tmp):
    def test_reference_file_locked_with_any_ending_is_reported(self):
        home = self.t + "/home"; d = home + "/Documents"; name = canary.FILES["Documents"][0]; os.makedirs(d)
        with mock.patch.object(canary, "homes", lambda: [home]):
            quiet(canary.main, self.t); os.rename(f"{d}/{name}", f"{d}/{name}.a8f3k"); _, o = quiet(canary.main, self.t)
        self.assertIn("WARNING a reference file has been locked", o); self.assertFalse(os.path.exists(f"{d}/{name}"))

    @unittest.skipUnless(shutil.which("zip"), "needs zip")
    def test_small_disk_image_is_quarantined_and_screen_stays_short(self):
        f = put(self.t + "/invoice.vhd", b"harmless" * 50)
        r = subprocess.run(["bash", SF + "/quarantine.sh", f, "Win.Trojan.X", self.t + "/q", self.t + "/rep"], env=dict(os.environ, MODE="auto"), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=25)
        self.assertFalse(os.path.exists(f), r.stdout + r.stderr); self.assertLess(len(r.stdout.splitlines()), 5, r.stdout)
        with open(self.t + "/rep") as fh: self.assertIn("SHA256", fh.read())

    def test_mass_change_never_advises_protecting_again(self):
        s = self.t + "/stick"; os.makedirs(s + "/ScanAndFix"); shutil.copy(SF + "/protect-heal.sh", s + "/ScanAndFix/"); d = self.t + "/docs"
        for i in range(12): put(f"{d}/{i}.txt", b"mine"); os.utime(f"{d}/{i}.txt", (1e9, 1e9))
        p = put(self.t + "/bin/par2", b'#!/bin/sh\nfor a; do case "$a" in *.par2) : > "$a"; exit 0;; esac; done\n'); os.chmod(p, 0o755)
        go = lambda what: subprocess.run(["bash", s + "/ScanAndFix/protect-heal.sh", what, d], env=dict(os.environ, PATH=self.t + "/bin:" + os.environ["PATH"]), capture_output=True, text=True, timeout=25)
        r = go("heal"); self.assertIn("never protected", r.stdout); self.assertFalse(os.path.exists(s + "/Protected"))
        r = go("protect"); self.assertIn("Protected.", r.stdout, r.stdout + r.stderr); os.utime(next(os.path.join(x, "fingerprints.sha256") for x, _, fs in os.walk(s + "/Protected") if fs), (1.1e9, 1.1e9))
        put(d + "/0.txt", b"my edit"); self.assertIn("Run protect again", go("heal").stdout)
        for i in range(12): put(f"{d}/{i}.txt", os.urandom(50))
        o = go("heal").stdout; self.assertIn("12 of 12 files have changed", o); self.assertNotIn("Run protect again", o)

    def test_usb_list_ends_with_a_verdict(self):
        def dev(name, vid, classes): return {"port": name, "vid": vid, "pid": 1, "devnum": "5", "product": name, "fixed": False, "intfs": [{"name": "1", "cls": c, "sub": 0, "proto": 0, "driver": "", "authorized": "1"} for c in classes]}
        def last(*devs):
            with mock.patch.object(bg, "usb_devices", lambda: {d["port"]: d for d in devs}), mock.patch.object(bg, "intf_is_keyboard", lambda p: True), \
                    mock.patch.object(bg, "input_devices", dict), mock.patch.object(bg, "load", lambda n, d: d): return quiet(bg.cmd_list_linux)[1]
        self.assertIn("OK Nothing plugged in looks like", last(dev("Logi", 0x46D, (3,))))
        o = last(dev("Cheap", 0xABCD, (3,))); self.assertNotIn("SUSPICIOUS", o); self.assertIn("doesn't know who made 'Cheap'", o)
        self.assertIn("WARNING: 'Stick' behaves like a fake keyboard", last(dev("Stick", 0xABCD, (8, 3)), dev("Logi", 0x46D, (3,))))


if __name__ == "__main__": unittest.main()
