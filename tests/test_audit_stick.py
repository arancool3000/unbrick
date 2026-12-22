"""Audit of the stick's own files: updating, self-mending, extras and boot repair. Temp folders and stand-ins only.
   python3 -m unittest tests/test_audit_stick.py      (AUDIT_SRC=folder tests another copy of ScanAndFix)"""
import contextlib, http.server, importlib.util, io, json, os, re, shutil, subprocess, sys, tempfile, threading, unittest, zipfile
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.environ.get("AUDIT_SRC") or os.path.join(REPO, "ScanAndFix")
sys.dont_write_bytecode = True


def load(name, **env):
    with mock.patch.dict(os.environ, env):
        sp = importlib.util.spec_from_file_location("audit_" + name.replace("-", "_"), os.path.join(SRC, name + ".py"))
        m = importlib.util.module_from_spec(sp); sys.path.insert(0, SRC); sp.loader.exec_module(m); sys.path.remove(SRC)
    return m


def out_of(fn, *a, **k):
    b = io.StringIO()
    with contextlib.redirect_stdout(b): rc = fn(*a, **k)
    return rc, b.getvalue()


def write(p, data):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f: f.write(data if isinstance(data, bytes) else data.encode())


def read(p):
    with open(p, "rb") as f: return f.read()


class Temp(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="audit stick "); self.addCleanup(shutil.rmtree, self.t, True)


OLD = {"ScanAndFix/gui.py": "old gui", "ScanAndFix/selfcheck.py": "old self", "ScanAndFix/zz.sh": "old zz", "ScanAndFix/dropped.sh": "gone later",
       "Unbrick.exe": "old app", "brand/logo.png": "same"}
NEW = {"ScanAndFix/gui.py": "new gui", "ScanAndFix/selfcheck.py": "new self", "ScanAndFix/zz.sh": "new zz", "ScanAndFix/added.py": "brand new",
       "Unbrick.exe": "new app", "brand/logo.png": "same"}


class Update(Temp):
    def setUp(self):
        super().setUp()
        self.sc = sc = load("selfcheck"); sc.UPDATE_PUBLIC_KEYS = []
        self.stick = os.path.join(self.t, "KÉVIN's stick", "System files")          # not called Unbrick, with an accent and a space
        for r, d in OLD.items(): write(os.path.join(self.stick, r), d)
        out_of(sc.cmd_manifest, self.stick, {}); write(os.path.join(self.stick, "VERSION"), "v1.0\n")
        rel = os.path.join(self.t, "rel"); top = os.path.join(rel, "Unbrick-USB")
        for r, d in NEW.items(): write(os.path.join(top, r), d)
        out_of(sc.cmd_manifest, top, {})
        self.zip = os.path.join(rel, "Unbrick-USB.zip")
        with zipfile.ZipFile(self.zip, "w") as z:
            for r in list(NEW) + ["MANIFEST.sha256"]: z.write(os.path.join(top, r), "Unbrick-USB/" + r)
        self.api = os.path.join(rel, "api.json"); mf = os.path.join(rel, "MANIFEST.sha256"); shutil.copy(os.path.join(top, "MANIFEST.sha256"), mf)
        write(mf + ".sig", "00" * 64)
        self.release([self.zip, mf, mf + ".sig"])
        self.now = lambda r: read(os.path.join(self.stick, r)).decode() if os.path.isfile(os.path.join(self.stick, r)) else None

    def release(self, files, url=None):
        write(self.api, json.dumps({"tag_name": "v2.0", "assets": [{"name": os.path.basename(f), "size": os.path.getsize(f),
              "browser_download_url": (url or "file://") + (os.path.basename(f) if url else f.replace(" ", "%20"))} for f in files]}))

    def go(self, *cmd):
        return out_of(self.sc.main, [*(cmd or ("update", "--yes")), "--no-definitions", "--api", self.api, "--stick", self.stick])

    def assertVersion(self, files, gone=()):
        for r, d in files.items(): self.assertEqual(self.now(r), d, r)
        for r in gone: self.assertIsNone(self.now(r), r)

    def test_update_then_healthy(self):
        rc, o = self.go(); self.assertEqual(rc, 0, o); self.assertVersion(NEW, ["ScanAndFix/dropped.sh"])
        rc, o = self.go("verify"); self.assertEqual(rc, 0, o)
        b = os.path.join(self.stick, "Backups"); b = os.path.join(b, os.listdir(b)[0])
        self.assertEqual(read(os.path.join(b, "ScanAndFix", "gui.py")), b"old gui")
        os.remove(os.path.join(self.stick, "ScanAndFix/zz.sh"))                     # and it can mend itself with no internet
        rc, o = self.go("heal"); self.assertEqual(rc, 0, o); self.assertEqual(self.now("ScanAndFix/zz.sh"), "new zz")

    def test_app_button_updates(self):
        """The app runs 'selfcheck.py update' with no terminal and no --yes: the button must really update."""
        with mock.patch.object(sys, "stdin", open(os.devnull)): rc, o = self.go("update")
        self.assertEqual(rc, 0, o); self.assertVersion(NEW)

    def test_unplugged_at_every_step(self):
        """Power goes at the n-th rename/copy: the start files are always there, old or new, and the next run finishes."""
        keep = os.path.join(self.t, "keep"); shutil.copytree(self.stick, keep)
        class Gone(BaseException): pass
        n = cut = 0
        while True:
            n += 1; shutil.rmtree(self.stick); shutil.copytree(keep, self.stick); left = [n]
            real = os.replace
            def flaky(a, b):
                left[0] -= 1
                if left[0] < 0: raise Gone()
                return real(a, b)
            killed = False
            rm = shutil.rmtree
            with mock.patch.object(self.sc.os, "replace", flaky), mock.patch.object(self.sc.shutil, "rmtree", lambda p, *a, **k: None if left[0] < 0 else rm(p, *a, **k)):
                try: self.go()
                except Gone: killed = True
            if not killed: break
            cut += 1
            for r in ("ScanAndFix/gui.py", "ScanAndFix/selfcheck.py"): self.assertIn(self.now(r), (OLD[r], NEW[r]), f"{r} missing after cut {n}")
            started = os.path.isfile(os.path.join(self.stick, ".unbrick-update", "ready.json"))
            rc, o = self.go("heal") if started else self.go()                        # heal needs no internet
            self.assertEqual(rc, 0, f"cut {n}: {o}"); self.assertVersion(NEW, ["ScanAndFix/dropped.sh"])
            rc, o = self.go("verify"); self.assertEqual(rc, 0, f"cut {n}: {o}")
            self.assertFalse(os.path.exists(os.path.join(self.stick, ".unbrick-update")))
        self.assertGreater(cut, 6)

    def test_cut_short_is_not_called_tampering(self):
        write(os.path.join(self.stick, "ScanAndFix/gui.py"), "new gui"); os.makedirs(os.path.join(self.stick, ".unbrick-update/files"))
        rc, o = self.go("verify"); self.assertEqual(rc, 3); self.assertIn("cut short", o); self.assertNotIn("security problem", o)

    def test_leftovers_of_an_old_cut_update(self):
        """An older updater left new files next to the old list: updating must end with a stick that passes its own check."""
        write(os.path.join(self.stick, "ScanAndFix/half.py"), "from a version in between"); write(os.path.join(self.stick, "ScanAndFix/gui.py"), "")
        rc, o = self.go(); self.assertEqual(rc, 0, o)
        rc, o = self.go("verify"); self.assertEqual(rc, 0, o)

    def test_failed_swap_puts_everything_back(self):
        real = os.replace
        def full(a, b):
            if b.endswith("zz.sh") and ".unbrick-update" in a: raise PermissionError(13, "in use")
            return real(a, b)
        with mock.patch.object(self.sc.os, "replace", full): rc, o = self.go()
        self.assertEqual(rc, 2); self.assertIn("put back as it was", o); self.assertVersion(OLD, ["ScanAndFix/added.py"])
        self.assertEqual(self.go("verify")[0], 0)

    def test_full_stick(self):
        real = shutil.copyfileobj
        def full(a, b, *k): raise OSError(28, "No space left on device")
        with mock.patch.object(self.sc.shutil, "copyfileobj", full): rc, o = self.go()
        self.assertEqual(rc, 2); self.assertIn("stick is full", o); self.assertNotIn("damaged", o); self.assertVersion(OLD)
        self.assertFalse(os.path.exists(os.path.join(self.stick, ".unbrick-update")))

    def test_bad_downloads_change_nothing(self):
        d = read(self.zip); write(self.zip, d.replace(b"new gui", b"bad gui")); rc, o = self.go(); self.assertEqual(rc, 2, o); self.assertVersion(OLD)
        write(self.zip, d[:len(d) // 2]); rc, o = self.go(); self.assertEqual(rc, 2, o); self.assertVersion(OLD)
        self.sc.UPDATE_PUBLIC_KEYS = ["ab" * 32]; write(self.zip, d); rc, o = self.go(); self.assertEqual(rc, 2); self.assertIn("signature", o); self.assertVersion(OLD)

    def test_unsigned_leftover_is_not_installed(self):
        """A planted 'finish me' folder must carry a list signed by Unbrick."""
        w = os.path.join(self.stick, ".unbrick-update"); write(w + "/files/ScanAndFix/gui.py", "evil")
        write(w + "/MANIFEST.sha256", self.sc.manifest_text({"ScanAndFix/gui.py": self.sc.sha256(w + "/files/ScanAndFix/gui.py")}))
        write(w + "/MANIFEST.sha256.sig", "00" * 64); write(w + "/ready.json", '{"tag": "v9"}')
        self.sc.UPDATE_PUBLIC_KEYS = ["ab" * 32]; self.go("heal"); self.assertVersion(OLD)

    def test_dropped_connection_carries_on(self):
        body = read(self.zip); seen = []
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                m = re.match(r"bytes=(\d+)-", self.headers.get("Range") or ""); at = int(m.group(1)) if m else 0; seen.append(at)
                self.send_response(206 if m else 200); self.send_header("Content-Length", str(len(body) - at)); self.end_headers()
                self.wfile.write(body[at:at + len(body) // 3 + 1])                    # then the line drops
        s = http.server.HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start(); self.addCleanup(s.shutdown)
        dst = os.path.join(self.t, "got.zip")
        with mock.patch.object(self.sc.time, "sleep", lambda n: None): out_of(self.sc.fetch, f"http://127.0.0.1:{s.server_port}/x.zip", dest=dst)
        self.assertEqual(read(dst), body); self.assertGreater(len(seen), 1)

    def test_own_downloads_are_left_alone(self):
        """Tools the person fetched aren't 'added' files, and an update doesn't sweep them into Backups, even when the
        beginner layout had put them on the stick's list."""
        tool = "Tools/3rdparty/autoruns/autoruns.exe"; write(os.path.join(self.stick, tool), "tool")
        rc, o = self.go("verify"); self.assertEqual(rc, 0, o)
        out_of(self.sc.cmd_manifest, self.stick, {}); rc, o = self.go(); self.assertEqual(rc, 0, o); self.assertEqual(self.now(tool), "tool")

    def test_heal_does_not_claim_success(self):
        """Nothing nearby and nothing newer online: a damaged file must not be reported as mended."""
        write(os.path.join(self.stick, "VERSION"), "v3.0\n"); write(os.path.join(self.stick, "ScanAndFix/gui.py"), "broken")
        rc, o = self.go("heal", "--yes"); self.assertEqual(rc, 1, o); self.assertIn("still damaged", o)


class Extras(Temp):
    """finish-stick.sh on a stick with spaces in its name (the beginner layout's folder is 'System files')."""
    def setUp(self):
        super().setUp()
        import hashlib
        self.stick = os.path.join(self.t, "MY STICK", "System files"); self.body = os.urandom(2_500_000); self.hook = lambda path: None; me = self
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_HEAD(self): self.send_response(200); self.end_headers()
            def do_GET(self):
                m = re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or ""); a = int(m.group(1)) if m else 0
                b = int(m.group(2)) + 1 if m and m.group(2) else len(me.body); d = me.body[a:b]
                self.send_response(206 if m else 200); self.send_header("Content-Length", str(len(d))); self.end_headers()
                try: self.wfile.write(d[:len(d) // 2]); me.hook(self.path); self.wfile.write(d[len(d) // 2:])
                except OSError: pass
        s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start(); self.addCleanup(s.shutdown)
        self.url = f"http://127.0.0.1:{s.server_port}/"; h = hashlib.sha256(self.body).hexdigest()
        one = lambda i, n: {"id": f"x{i}", "name": f"Extra {i}", "priority": i, "files": [{"url": self.url + n, "save_as": f"Tools/T/{n}", "size": len(self.body), "sha256": h, "over_4gb": "split"}]}
        write(os.path.join(self.stick, "ScanAndFix", "components.json"), json.dumps({"schema": 1, "reserve_mb": 1, "online_check": self.url, "components": [one(1, "big.bin"), one(2, "two.bin")]}))
        shutil.copy(os.path.join(SRC, "finish-stick.sh"), os.path.join(self.stick, "ScanAndFix"))

    def fetch(self, **env):
        p = subprocess.run(["bash", os.path.join(self.stick, "ScanAndFix", "finish-stick.sh"), "fetch"], capture_output=True, text=True, timeout=60, cwd=self.t,
                           env=dict({k: v for k, v in os.environ.items() if k != "UNBRICK_STICK"}, UNBRICK_RETRY_WAIT="0", no_proxy="127.0.0.1", **env))
        return p.stdout

    def test_big_file_in_pieces(self):
        o = self.fetch(UNBRICK_FS="vfat", UNBRICK_FAT_LIMIT="1048577"); d = os.path.join(self.stick, "Tools", "T")
        self.assertIn("2 added", o); self.assertEqual(b"".join(read(os.path.join(d, f"big.bin.00{i}")) for i in (1, 2, 3)), self.body)

    def test_unplugged(self):
        gone = os.path.join(self.t, "MY STICK"); self.hook = lambda path: os.path.isdir(gone) and os.rename(gone, gone + " (in a pocket)")
        o = self.fetch(); self.assertIn("unplugged", o); self.assertNotIn("filled up", o)
        self.assertFalse(os.path.exists(gone), "made folders where the stick used to be")


class CanItStart(Temp):
    """stickcheck.py: 'ready' must mean that rescue/grub.cfg finds what it starts, not just that EFI is at the top."""
    def setUp(self):
        super().setUp(); self.c = load("stickcheck"); self.root = os.path.realpath(self.t)
        for n, v in (("drive_root", self.root), ("fs_type", "fat32"), ("internal_disk", False)):
            p = mock.patch.object(self.c, n, lambda *a, v=v: v); p.start(); self.addCleanup(p.stop)

    def put(self, folder, top=()):
        for f in ("EFI/BOOT/BOOTX64.EFI", "EFI/debian/grub.cfg", "unbrick/unbrick-stick.txt", "unbrick/live/vmlinuz", "unbrick/live/initrd.img",
                  "unbrick/live/filesystem.squashfs", "ScanAndFix/gui.py", "Tools/x", "UNBRICK-USB.txt"):
            write(os.path.join(self.root, "" if f.split("/")[0] in top else folder, f), "x")
        return os.path.join(self.root, folder)

    def grub_starts(self):
        """What the real start menu tests and loads, read from rescue/grub.cfg itself."""
        cfg = read(os.path.join(REPO, "rescue", "grub.cfg")).decode(); mark = re.search(r"^set marker=(\S+)", cfg, re.M).group(1); live = re.search(r"else set live=(\S+);", cfg).group(1)
        at = lambda p: os.path.isfile(self.root + p)
        return at("/EFI/BOOT/BOOTX64.EFI") and at(mark) and at(live + "/vmlinuz") and at(live + "/initrd.img") and \
            any(at(d + "/ScanAndFix/gui.py") for d in ("", "/System files"))

    def test_whole_folder_copied(self):
        for top in ((), ("EFI",), ("EFI", "unbrick")):
            with self.subTest(top=top):
                for n in os.listdir(self.root): p = os.path.join(self.root, n); shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
                d = self.put("Unbrick-USB", top); res = self.c.check(d)
                self.assertFalse(self.grub_starts()); self.assertFalse(res["ready"], res); self.assertTrue(res["fixable"], res)
                rc, o = out_of(self.c.fix, res, True); self.assertEqual(rc, 0, o); self.assertIn("can now start", o)
                self.assertTrue(self.grub_starts(), sorted(os.listdir(self.root))); self.assertTrue(self.c.check(self.root)["ready"])

    def test_beginner_layout_stays(self):
        d = self.put("System files", ("EFI", "unbrick")); self.assertTrue(self.c.check(d)["ready"])
        shutil.move(os.path.join(self.root, "unbrick"), d); res = self.c.check(d); self.assertFalse(res["ready"])
        rc, o = out_of(self.c.fix, res, True); self.assertEqual(rc, 0, o); self.assertTrue(self.grub_starts()); self.assertTrue(os.path.isdir(os.path.join(d, "Tools")))

    def test_rescue_system_missing(self):
        d = self.put(""); os.remove(os.path.join(self.root, "unbrick/live/filesystem.squashfs")); res = self.c.check(self.root)
        self.assertFalse(res["ready"]); self.assertFalse(res["fixable"]); self.assertIn("copy all", res["reasons"][0])

    def test_never_overwrites(self):
        d = self.put("Unbrick-USB", ("EFI",)); write(os.path.join(self.root, "Tools/mine"), "my own"); rc, o = out_of(self.c.fix, self.c.check(d), True)
        self.assertEqual(rc, 1); self.assertIn("nothing was moved", o); self.assertTrue(os.path.isdir(os.path.join(d, "unbrick"))); self.assertEqual(os.listdir(os.path.join(self.root, "Tools")), ["mine"])

    def test_failed_move_goes_back(self):
        d = self.put("Unbrick-USB"); before = sorted(os.listdir(d)); real = os.rename
        def locked(a, b):
            if os.path.basename(a) == "unbrick" and a.startswith(d): raise PermissionError(13, "in use")
            real(a, b)
        with mock.patch.object(self.c.os, "rename", locked): rc, o = out_of(self.c.fix, self.c.check(d), True)
        self.assertEqual(rc, 1); self.assertEqual(sorted(os.listdir(d)), before)


U1, U2 = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
def dev(name, parent=None, **k):
    return dict({"name": name, "pkname": parent, "type": "part" if parent else "disk", "fstype": None, "uuid": None, "uuid_raw": k.get("uuid"), "partuuid": None, "label": None}, **k)


class Boot(Temp):
    """bootdoctor.py on pretend disks: every partition is a temp folder, no real device is opened."""
    def setUp(self):
        super().setUp(); self.b = load("bootdoctor", UNBRICK_STICK=os.path.join(self.t, "stick"), MODE="auto"); self.devs = []; b = self.b; self.cmds = []
        def run(cmd, *a, **k): self.cmds.append(cmd); return 0, ""
        for o, n, v in ((b, "lsblk", lambda: self.devs), (b, "run", run), (b.M, "get", lambda d, *a, **k: self.mp(d)), (b.M, "rw", self.mp)):
            p = mock.patch.object(o, n, v); p.start(); self.addCleanup(p.stop)
    def mp(self, d): p = os.path.join(self.t, "mnt", os.path.basename(d)); os.makedirs(p, exist_ok=True); return p
    def linux(self, d, fstab, ident="debian"):
        m = self.mp(d); write(m + "/etc/fstab", fstab); write(m + "/etc/os-release", f"ID={ident}\n"); os.makedirs(m + "/usr", exist_ok=True)
    def system(self): return next(x for x in self.b.discover()[1] if x["kind"] == "linux")

    def test_never_guesses_another_disks_efi(self):
        """Linux lost its start-up partition; the only one left belongs to another disk: it must not be written to."""
        self.devs = [dev("/dev/sda"), dev("/dev/sda1", "/dev/sda", fstype="ext4", uuid=U1), dev("/dev/sdb"), dev("/dev/sdb1", "/dev/sdb", fstype="vfat", uuid="aaaa-bbbb")]
        self.linux("/dev/sda1", f"UUID={U1} / ext4 defaults 0 1\n"); write(self.mp("/dev/sdb1") + "/EFI/Microsoft/Boot/bootmgfw.efi", "MZ")
        self.assertIsNone(self.system()["esp"])
        write(self.mp("/dev/sdb1") + "/EFI/debian/shimx64.efi", "MZ"); self.assertEqual(self.system()["esp"]["name"], "/dev/sdb1")   # its own loader: that one is right

    def test_cloned_disk_attached(self):
        self.devs = [d for n in "ab" for d in (dev(f"/dev/sd{n}"), dev(f"/dev/sd{n}1", f"/dev/sd{n}", fstype="vfat", uuid="aaaa-bbbb"), dev(f"/dev/sd{n}2", f"/dev/sd{n}", fstype="ext4", uuid=U1))]
        for n in "ab": self.linux(f"/dev/sd{n}2", f"UUID={U1} / ext4 defaults 0 1\nUUID=AAAA-BBBB /boot/efi vfat defaults 0 1\n"); os.makedirs(self.mp(f"/dev/sd{n}1") + "/EFI/debian", exist_ok=True)
        for s in self.b.discover()[1]: self.assertEqual(s["esp"]["disk"], s["disk"])
        d = os.path.join(self.b.UNDO_ROOT, "20260101-000000"); write(d + "/files/0", "old fstab")
        write(d + "/manifest.json", json.dumps([{"kind": "file", "uuid": U1, "partuuid": None, "rel": "etc/fstab", "saved": "files/0", "existed": True}]))
        rc, o = out_of(self.b.undo); self.assertEqual(rc, 1); self.assertIn("two disks look the same", o); self.assertNotEqual(read(self.mp("/dev/sda2") + "/etc/fstab"), b"old fstab"); self.assertTrue(os.path.isdir(d))

    def test_another_unbrick_stick_is_protected(self):
        self.devs = [dev("/dev/sdb", tran="usb"), dev("/dev/sdb1", "/dev/sdb", fstype="vfat"), dev("/dev/sda"), dev("/dev/sda1", "/dev/sda", fstype="vfat", parttype="ef")]
        for d in ("sda1", "sdb1"): write(self.mp("/dev/" + d) + "/EFI/debian/grub.cfg", "x")
        write(self.mp("/dev/sdb1") + "/unbrick/unbrick-stick.txt", "x"); self.assertEqual([e["name"] for e in self.b.discover()[2]], ["/dev/sda1"])

    def test_running_system_on_two_disks(self):
        self.devs = [dev("/dev/sda"), dev("/dev/sda1", "/dev/sda"), dev("/dev/mapper/r", "/dev/sda1", type="lvm"), dev("/dev/sdb"), dev("/dev/sdb1", "/dev/sdb"), dev("/dev/mapper/r", "/dev/sdb1", type="lvm")]
        with mock.patch.object(self.b, "run", lambda *a, **k: (0, "/dev/mapper/r\n")): self.assertEqual(set(self.b.protected(self.devs)), {"/dev/sda", "/dev/sdb"})

    def test_fstab_line_still_reads(self):
        """A short line plus Unbrick's note made mount ignore the whole line, and a FAT disk's ID was written in small letters."""
        self.devs = [dev("/dev/sda"), dev("/dev/sda1", "/dev/sda", fstype="vfat", uuid="aaaa-bbbb", uuid_raw="AAAA-BBBB"), dev("/dev/sda2", "/dev/sda", fstype="ext4", uuid=U1)]
        self.linux("/dev/sda2", b"# caf\xe9\n".decode("latin1").encode("latin1") + f"UUID={U1} / ext4 defaults 0 1\nUUID=CCCC-DDDD /boot/efi vfat defaults\nUUID={U2} /data ext4 defaults\n".encode())
        write(self.mp("/dev/sda1") + "/EFI/debian/shimx64.efi", "MZ"); s = self.system(); s["esp_mp_in_root"] = "/boot/efi"
        _, o = out_of(lambda: [p.fix() for p in self.b.stage_root(s, self.devs) if p.fix]); f = self.mp("/dev/sda2") + "/etc/fstab"; t = read(f)
        self.assertIn(b"caf\xe9", t); self.assertIn(b"UUID=AAAA-BBBB", t); self.assertIn(b"nofail", t)
        for l in t.decode("latin1").splitlines()[1:]: self.assertRegex(l, r"^\S+\s+\S+\s+\S+\s+\S+\s+\d\s+\d")

    def test_locked_and_noauto_disks_are_not_broken(self):
        self.devs = [dev("/dev/sda"), dev("/dev/sda2", "/dev/sda", fstype="ext4", uuid=U1)]
        self.linux("/dev/sda2", f"UUID={U1} / ext4 defaults 0 1\nUUID={U2} /backup ext4 noauto 0 0\n"); self.assertEqual([p.msg for p in out_of(self.b.stage_root, self.system(), self.devs)[0] if "fstab opens" in p.msg], [])
        self.linux("/dev/sda2", f"UUID={U1} / ext4 defaults 0 1\nUUID={U2} /home ext4 defaults 0 2\n"); self.devs.append(dev("/dev/sda3", "/dev/sda", fstype="crypto_LUKS"))
        self.assertEqual([p.msg for p in out_of(self.b.stage_root, self.system(), self.devs)[0] if "fstab opens" in p.msg], [])

    def test_new_efibootmgr_format(self):
        o = "BootOrder: 0001,0002\nBoot0001* debian\tHD(1,GPT,aaaaaaaa-0000-0000-0000-000000000001,0x800,0x100000)/\\EFI\\debian\\shimx64.efi\nBoot0002* Windows Boot Manager\tHD(1,GPT,aaaaaaaa-0000-0000-0000-000000000001,0x800,0x1000)/File(\\EFI\\Microsoft\\Boot\\bootmgfw.efi)W.I.N\n"
        with mock.patch.object(self.b, "run", lambda *a, **k: (0, o)), mock.patch.object(self.b, "have", lambda t: True), mock.patch.object(self.b.os.path, "isdir", lambda p: True):
            self.assertEqual([e["file"] for e in self.b.efi_entries()["entries"]], ["\\EFI\\debian\\shimx64.efi", "\\EFI\\Microsoft\\Boot\\bootmgfw.efi"])


class Others(Temp):
    def fmt(self, os_, mounts):
        """format_drive with stand-in disk tools; mounts(cmd) answers for them."""
        rk = load("rescuekit"); d = {"name": "KEY", "size": 8 << 30, "whole": "/dev/zz9", "mount": os.path.join(self.t, "KEY")}
        with mock.patch.object(rk, "OS", os_), mock.patch.object(rk, "run", mounts), mock.patch.object(rk.shutil, "which", lambda x: x), \
             mock.patch.object(rk.os, "geteuid", lambda: 0), mock.patch.object(rk.time, "sleep", lambda n: None):
            try: return out_of(rk.format_drive, d, "vfat", rk.drive_tag(d))[0]
            except rk.Stop as e: return "Stop: " + str(e)

    def test_mac_format_uses_the_drive_it_formatted(self):
        import plistlib; asked = []
        for n in ("UNBRICK", "UNBRICK 1"): os.makedirs(os.path.join(self.t, n))
        def run(c, t=0): asked.append(c); return 0, plistlib.dumps({"MountPoint": os.path.join(self.t, "UNBRICK 1")}).decode() if "info" in c else ""
        real = os.path.isdir   # another stick is already /Volumes/UNBRICK
        with mock.patch("os.path.isdir", lambda p: True if p == "/Volumes/UNBRICK" else real(p)): got = self.fmt("Darwin", run)
        self.assertEqual(got, os.path.join(self.t, "UNBRICK 1")); self.assertIn(["diskutil", "info", "-plist", "/dev/zz9s1"], asked)

    def test_linux_format_checks_the_mount(self):
        tool = lambda src: lambda c, t=0: (1, "") if c[0] == "mount" and not src else (0, src) if c[0] == "findmnt" else (0, "")
        for src in ("", "/dev/zz8p1"): self.assertIn("nothing was copied", self.fmt("Linux", tool(src)))   # not mounted; something else there
        self.assertEqual(self.fmt("Linux", tool("/dev/zz9p1\n")), os.path.join(self.t, "KEY"))
        ran = []
        def busy(c, t=0): ran.append(c[0]); return (1, "") if c[0] == "parted" else (0, "/dev/zz9p1")
        self.assertIn("Stop", self.fmt("Linux", busy)); self.assertNotIn("mkfs.vfat", ran)

    def test_format_never_offers_the_stick_or_system(self):
        rk = load("rescuekit"); mnt = lambda n: os.path.join(self.t, n)
        for n in "abcd": os.makedirs(mnt(n))
        write(mnt("c") + "/ScanAndFix/selfcheck.py", "x")
        part = lambda n, m: {"name": n, "type": "part", "mountpoint": m, "size": 1, "fstype": "vfat"}
        tree = {"blockdevices": [{"name": "sdb", "type": "disk", "tran": "usb", "children": [part("sdb1", mnt("a")), part("sdb2", mnt("b"))]},   # the stick and its second partition
                                 {"name": "sdc", "type": "disk", "tran": "usb", "children": [part("sdc1", mnt("c"))]},                          # another Unbrick stick
                                 {"name": "sdd", "type": "disk", "tran": "usb", "children": [part("sdd1", "/boot/firmware"), {"name": "sdd2", "type": "part", "mountpoint": "/"}]},
                                 {"name": "sde", "type": "disk", "tran": "usb", "children": [part("sde1", mnt("d"))]}]}
        with mock.patch.object(rk, "OS", "Linux"), mock.patch.object(rk, "_stick_mount", lambda: os.path.realpath(mnt("a"))), mock.patch.object(rk, "run", lambda *a: (0, json.dumps(tree))):
            self.assertEqual([d["whole"] for d in rk._list_drives()], ["/dev/sde"])

    def test_tool_shop_half_download(self):
        tp = load("thirdparty"); t = {"id": "x", "name": "X", "os": "windows", "url": "https://example.invalid/x.exe", "run": "x.exe"}
        real = open
        def full(p, *a, **k):
            if str(p).endswith("x.exe"): real(p, "wb").write(b"MZ"); raise OSError(28, "No space left on device")
            return real(p, *a, **k)
        with mock.patch.object(tp, "get", lambda u: (b"MZ data", u)), mock.patch.object(tp, "open", full, create=True): rc, o = out_of(tp.fetch_one, t, self.t)
        self.assertEqual(rc, "bad"); self.assertIn("stick is full", o); self.assertNotEqual(tp.on_stick(self.t, t), "on stick")
        with mock.patch.object(tp, "get", lambda u: (b"<!DOCTYPE html>sign in to the hotel wifi", u)): self.assertEqual(out_of(tp.fetch_one, t, self.t)[0], "bad")
        with mock.patch.object(tp, "get", lambda u: (b"MZ data", u)): self.assertEqual(out_of(tp.fetch_one, t, self.t)[0], "ok")
        self.assertEqual(tp.on_stick(self.t, t), "on stick")

    def test_tiny_menu(self):
        stick = os.path.join(self.t, "System files"); ty = load("tinyos", UNBRICK_STICK=stick, MODE="auto"); a = ty.arch(); d = os.path.join(self.t, "unbrick", "tiny")   # beginner layout
        write(f"{d}/vmlinuz-{a}", b"MZ" + bytes(80)); write(f"{d}/initrd-{a}.img", b"\x1f\x8b"); write(f"{d}/tools-{a}.squashfs", b"hsqs"); g = os.path.join(self.t, "EFI/debian/grub.cfg"); write(g, "menu\n"); os.makedirs(stick)
        with mock.patch.object(sys, "argv", ["tinyos.py"]): rc, o = out_of(ty.main)
        self.assertIn("FIXED", o); self.assertTrue(read(g).startswith(b"menu\n")); out_of(ty.undo); self.assertEqual(read(g), b"menu\n")

    def test_secure_boot_never_checked_is_not_ok(self):
        sb = load("secureboot2026")
        with mock.patch.object(sb, "ps", lambda s: "unknown"): self.assertEqual(out_of(sb.windows)[0], 2)
        with mock.patch.object(sb, "ps", lambda s: "True" if "Confirm" in s else ""): self.assertEqual(out_of(sb.windows)[0], 2)
        with mock.patch.object(sb.shutil, "which", lambda x: x), mock.patch.object(sb, "run", lambda c, t=0: subprocess.CompletedProcess(c, 1, "", "")): self.assertEqual(out_of(sb.linux)[0], 2)

    def test_mac_installer_never_on_an_unbrick_stick(self):
        r = load("reinstall"); vol = os.path.join(self.t, "MY STICK"); os.makedirs(vol + "/System files/ScanAndFix")
        class V(str):
            def startswith(self, *a): return a[0] == "/Volumes/" or str.startswith(self, *a)
        with mock.patch.object(r.glob, "glob", lambda p: ["/Applications/Install macOS X.app"]): rc, o = out_of(r.mac_stick, "15.1", V(vol))
        self.assertEqual(rc, 1); self.assertNotIn("sudo", o)


class EncryptionFirst(Boot):
    """Start-up and firmware changes go through the stick's own encryption gate (the real encryption.py; only its look at the disk is a stand-in)."""
    for _n in [n for n in dir(Boot) if n.startswith("test_")]: locals()[_n] = None   # only the set-up is shared
    del _n

    def setUp(self):
        super().setUp(); sys.path.insert(0, SRC); self.addCleanup(sys.path.remove, SRC); import encryption; self.e = encryption
        self.devs = [dev("/dev/sda"), dev("/dev/sda1", "/dev/sda", fstype="vfat", uuid="aaaa-bbbb", parttype="ef"), dev("/dev/sda2", "/dev/sda", fstype="ext4", uuid=U1), dev("/dev/sda3", "/dev/sda", fstype="BitLocker")]
        self.linux("/dev/sda2", f"UUID={U1} / ext4 defaults 0 1\n"); write(self.mp("/dev/sda1") + "/EFI/debian/shimx64.efi", "MZ")
        self.scheme = "bitlocker"; self.asked = []; real = encryption.encryption_gate
        def det(v, *a): return encryption.vol("none", v, children=["/dev/sda3"]) if v == "/dev/sda" else encryption.vol(self.scheme, v, locked=True, recovery_key=True)
        def gate(v, kind, **k): self.asked.append((v, kind)); return real(v, kind, os_name="Linux", **k)
        for n, v in (("detect", det), ("encryption_gate", gate)): p = mock.patch.object(encryption, n, v); p.start(); self.addCleanup(p.stop)

    def fix(self, stage):
        done = []; b = self.b; getattr(b, "GATES", {}).clear(); s = self.system(); prob = b.P(stage, "m", "w", fix=lambda: done.append(1) or True, fixmsg="x")
        with mock.patch.object(b, "STAGES_LINUX", [("t", lambda *a: [prob])]), open(os.devnull) as nul, mock.patch.object(sys, "stdin", nul): _, o = out_of(b.check, s, self.devs, True)
        return bool(done), o

    def test_boot_doctor_asks_the_gate(self):
        for st in (1, 2, 3, 4):
            did, o = self.fix(st); self.assertFalse(did, st); self.assertIn("recovery key", o); self.assertNotIn("FIXED", o); self.assertIn(("/dev/sda", "boot"), self.asked)
        self.assertTrue(self.fix(5)[0])                                     # /etc/fstab isn't measured by the security chip
        self.scheme = "none"; self.assertTrue(self.fix(3)[0])               # nothing encrypted: carry on
        with mock.patch.object(self.e, "encryption_gate", side_effect=RuntimeError): self.assertFalse(self.fix(3)[0])   # couldn't check: stop

    def test_undo_asks_the_gate(self):
        d = os.path.join(self.b.UNDO_ROOT, "20260101-000000"); write(d + "/manifest.json", json.dumps([{"kind": "bootorder", "old": "0001"}]))
        with open(os.devnull) as nul, mock.patch.object(sys, "stdin", nul): rc, o = out_of(self.b.undo)
        self.assertEqual(rc, 1); self.assertIn("recovery key", o); self.assertFalse([c for c in self.cmds if c[0] == "efibootmgr"]); self.assertTrue(os.path.isdir(d))

    def test_secure_boot_asks_the_gate(self):
        sb = load("secureboot2026", MODE="auto"); ran = []; nul = open(os.devnull); self.addCleanup(nul.close)
        def run(c, t=0):
            ran.append(c[0]); out = {"lsblk": "/dev/sda disk 0 100 sata\n/dev/sdb disk 1 100 usb\n"}.get(c[0], "SecureBoot enabled" if "--sb-state" in c else "Microsoft Corporation UEFI CA 2011")
            return subprocess.CompletedProcess(c, 0, out, "")
        with mock.patch.object(sb, "run", run), mock.patch.object(sb.shutil, "which", lambda x: x), mock.patch.object(sys, "stdin", nul):
            rc, o = out_of(sb.linux); self.assertEqual(rc, 1); self.assertIn("recovery key", o); self.assertNotIn("fwupdmgr", ran); self.assertEqual(self.asked, [("/dev/sda", "firmware")])
            self.scheme = "none"; rc, o = out_of(sb.linux); self.assertEqual(rc, 0, o); self.assertIn("fwupdmgr", ran)
        sent = []
        def ps(x): sent.append(x); return "True" if "Confirm" in x else "started" if "AvailableUpdates" in x else "Microsoft Corporation UEFI CA 2011"
        no = self.e.Gate(self.e.SKIP, "BitLocker is on, and the recovery key isn't confirmed.", "C:", "bitlocker")
        with mock.patch.object(sb, "ps", ps), mock.patch.object(sb, "OS", "Windows"), mock.patch.object(self.e, "encryption_gate", lambda *a, **k: no), mock.patch.object(sys, "stdin", nul):
            rc, o = out_of(sb.windows); self.assertEqual(rc, 1); self.assertFalse([x for x in sent if "AvailableUpdates" in x])

    def test_windows_menu_asks_the_gate(self):
        t = read(os.path.join(SRC, "winpe-menu.ps1")).decode()
        for n, change in (("1", "bcdboot"), ("3", "chkdsk"), ("6", "bcdedit")):
            line = t[t.index(f"    '{n}' {{"):]; self.assertIn("MayChange $w", line[:line.index(change)], n)
        pw = os.environ.get("PWSH") or shutil.which("pwsh")
        if not pw: return
        f = os.path.join(self.t, "m.ps1"); a = t.index("function MayChange"); write(f, "function Say($t) { $t | Out-Host }\n" + t[a:t.index("function NetDriversDir")] + """
          function Confirm-UbYes($q, $m, $c) { $script:yes }
          function Invoke-EncryptionGate { param($Volume, $RepairKind, $Mode) $script:g }
          foreach ($c in @('skip','bitlocker',$false), @('proceed','bitlocker',$false), @('proceed','bitlocker',$true), @('unlocked','bitlocker',$false), @('proceed','none',$false)) {
            $script:yes = $c[2]; $script:g = [pscustomobject]@{ Verdict = $c[0]; Scheme = $c[1]; Reason = 'why'; Notes = @() }
            "R:$(MayChange 'C:' 'boot')" }""")
        o = subprocess.run([pw, "-NoProfile", "-File", f], capture_output=True, text=True, timeout=60, env=dict(os.environ, DOTNET_SYSTEM_GLOBALIZATION_INVARIANT="1")).stdout
        self.assertEqual(re.findall(r"R:(\w+)", o), ["False", "False", "True", "True", "True"], o)


if __name__ == "__main__": unittest.main()
