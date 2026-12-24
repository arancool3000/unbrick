#!/usr/bin/env python3
"""Round two, the app's own server (gui.py): the recovery key, the packaged app's own Python, whose home folder tools use, Stop,
closing, starting, and turning raw errors into plain words. Pretend stick, stand-in programs; no real tool touches this computer."""
import ast, http.client, json, os, re, shutil, subprocess, sys, tempfile, textwrap, threading, time, types, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); SF = os.path.join(ROOT, "ScanAndFix")
sys.path.insert(0, SF); sys.dont_write_bytecode = True
os.environ["UNBRICK_NO_BRAIN"] = "1"
import gui

@unittest.skipUnless(sys.platform.startswith("linux"), "uses Linux stand-ins")
class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(); self.addCleanup(self.d.cleanup); d = self.d.name
        self.stick, self.home, self.bin = d + "/my stick é", d + "/home", d + "/bin"
        self.here = self.stick + "/ScanAndFix"
        for x in (self.here, self.home, self.bin): os.makedirs(x)
        for k, v in (("STICK", self.stick), ("HERE", self.here), ("JOBS", {}), ("SETTINGS", self.stick + "/settings.json"), ("PY", sys.executable),
                     ("HEAL", {"started": True, "done": True, "damaged": False})):
            p = mock.patch.object(gui, k, v); p.start(); self.addCleanup(p.stop)
        p = mock.patch.dict(os.environ, {"UNBRICK_USER_HOME": self.home, "HOME": "/nonexistent-root", "PATH": self.bin + ":" + os.environ["PATH"]}); p.start(); self.addCleanup(p.stop)
        for k in ("UNBRICK_UID", "UNBRICK_HOME"): os.environ.pop(k, None)
        real = shutil.which
        p = mock.patch.object(gui.shutil, "which", lambda n, *a: None if n == "sudo" else real(n, *a)); p.start(); self.addCleanup(p.stop)
    def put(self, path, text, x=False):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as h: h.write(textwrap.dedent(text))
        if x: os.chmod(path, 0o755)
        return path
    def tool(self, name, text=""): return self.put(self.here + "/" + name, text)
    def stub(self, name, text): return self.put(self.bin + "/" + name, "#!/bin/bash\n" + textwrap.dedent(text), True)
    def serve(self):
        srv = gui.S(("127.0.0.1", 0), gui.H); threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close); self.addCleanup(srv.shutdown); self.port = srv.server_address[1]
    def ask(self, method, path, body=None, tok=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        c.request(method, path + ("&" if "?" in path else "?") + "t=" + (gui.TOKEN if tok is None else tok), None if body is None else json.dumps(body))
        r = c.getresponse(); b = r.read(); self.head = dict(r.getheaders()); c.close()
        return r.status, (json.loads(b) if "json" in (r.getheader("Content-Type") or "") else b)
    def lines(self, job):
        out = []
        while (x := gui.JOBS[job]["q"].get(timeout=20)) is not None: out.append(x)
        return out
    def job(self, cmd, action="tool", env=None):
        gui.JOBS["j"] = {"q": gui.queue.Queue(), "done": False}; t = time.time()
        gui.run("j", cmd, env, None, action); self.took = time.time() - t; return self.lines("j")

class RecoveryKey(Base):
    KEY = "correct horse battery staple"
    def setUp(self):
        super().setUp(); self.serve(); log = self.d.name + "/seen"; self.seen = log
        for f in ("encryption.py", "encryption.ps1"): shutil.copy(os.path.join(SF, f), self.here)
        rec = f'printf "%s " "$0" "$@" >> "{log}"; env >> "{log}"; '
        self.stub("lsblk", rec + 'case "$*" in "-d -n -o FSTYPE "*) echo "${FAKE_FS-crypto_LUKS}";; esac; exit 0')
        self.stub("blkid", rec + 'printf "TYPE=crypto_LUKS\\nUUID=abc-1\\n"')
        self.stub("cryptsetup", rec + f'''case "$*" in *luksHeaderBackup*) echo header > "${{@: -1}}";;
            open*) k=$(cat); printf "%s" "$k" > "{self.d.name}/given"; [ "$k" = "{self.KEY}" ] || exit 2;; esac; exit 0''')
    def unlock(self, key, **k):
        return self.ask("POST", "/run", {"action": "tool", "id": "encryption", "what": "unlock", "name": "/dev/zz9", "secret": key, **k})[1]
    def everywhere(self):
        """All that was left behind: commands and variables seen, the stick, the home folder, the app's own memory of the job."""
        out = [repr(gui.JOBS)]
        for top in (self.stick, self.home):
            for r, _, fs in os.walk(top):
                for f in fs:
                    with open(os.path.join(r, f), errors="replace") as h: out.append(h.read())
        with open(self.seen, errors="replace") as h: out.append(h.read())
        log = os.path.join(tempfile.gettempdir(), "unbrick-error.log")
        if os.path.exists(log):
            with open(log, errors="replace") as h: out.append(h.read())
        return "\n".join(out)
    def test_right_key_unlocks_and_is_kept_nowhere(self):
        r = self.unlock(self.KEY); out = self.lines(r["job"])
        with open(self.d.name + "/given") as h: self.assertEqual(h.read(), self.KEY)
        self.assertEqual(out[-1], gui.UNLOCKED); self.assertEqual(gui.JOBS[r["job"]]["rc"], 0); self.assertNotIn(self.KEY, "\n".join(out))
        with open(self.seen) as h: self.assertIn("cryptsetup open", h.read())
        self.assertNotIn(self.KEY, self.everywhere())
    def test_wrong_key_says_so_and_is_kept_nowhere(self):
        r = self.unlock("wrong key here"); out = self.lines(r["job"])
        self.assertIn("didn't unlock it", "\n".join(out)); self.assertEqual(out[-1], f"[[look {gui.LOCKED}]]")
        self.assertNotIn("wrong key here", self.everywhere()); self.assertNotIn("wrong key here", "\n".join(out))
    def test_key_in_the_address_is_ignored(self):
        r = self.ask("POST", "/run?secret=abc", {"action": "tool", "id": "encryption", "what": "unlock", "name": "/dev/zz9"})[1]; self.assertIn("Type the recovery key", r["error"])
    def test_bad_requests_are_plain(self):
        for bad in ("", "a\nb", "x" * 600): self.assertIn("error", self.unlock(bad))
        for name in ("", "/etc/passwd", "/dev/../etc/x", "--help", "/dev/sda;ls"): self.assertIn("Type the disk", self.unlock(self.KEY, name=name)["error"])
        with mock.patch.dict(os.environ, {"FAKE_FS": "ext4"}): self.assertIn("isn't locked", self.unlock(self.KEY)["error"])
        self.assertEqual(gui.JOBS, {})
    def test_bitlocker_waits_until_the_tool_keeps_keys_off_command_lines(self):
        for f in ("encryption.py", "encryption.ps1"): self.tool(f, "print('x')")
        for fs in ("BitLocker", ""):
            with mock.patch.dict(os.environ, {"FAKE_FS": fs}): self.assertIn("BitLocker key safely", self.unlock(self.KEY)["error"])
        with mock.patch.object(gui, "OS", "Windows"), self.assertRaises(gui.Nope): gui.tool_cmd("encryption", "unlock", {"name": "D:", "secret": "1"})
        self.tool("encryption.py", "import os\nif os.environ.get('UNBRICK_KEY_STDIN_ONLY'): pass\nraise SystemExit(11)")
        with mock.patch.dict(os.environ, {"FAKE_FS": "BitLocker"}): self.assertEqual(self.lines(self.unlock(self.KEY)["job"])[-1], gui.UNLOCKED)
    def test_no_other_tool_has_unlock(self):       # cardkeeper and others read an unknown word as "remove"
        for t in ("cardkeeper", "shield", "undo", "revive"):
            with self.assertRaises(gui.Nope): gui.build("tool", {"id": t, "what": "unlock"})

class SettingsGuide(Base):
    def setUp(self):
        super().setUp(); self.serve()
        self.tool("settingsguide.py", """
            import os, sys, time
            def guide(perm): return {"skip": "", "place": "Full Disk Access", "steps": ["Press +.", "Choose Unbrick."]}
            if __name__ == "__main__":
                print(*sys.argv[1:], os.environ["UNBRICK_HOME"], os.environ["UNBRICK_UID"], flush=True)
                if sys.argv[1] == "open": time.sleep(47)
            """)
    def go(self, **k): return self.ask("POST", "/run", {"action": "tool", "id": "settingsguide", **k})[1]
    def test_status_knows_whose_mac_it_is(self):
        out = self.lines(self.go(what="status", permission="full-disk")["job"]); self.assertEqual(out, [f"status full-disk {self.home} {os.getuid()}"])
    def test_open_is_a_job_that_stop_closes(self):
        j = self.go(what="open", permission="login-items")["job"]; self.assertIn("open login-items", gui.JOBS[j]["q"].get(timeout=10))
        self.assertEqual(self.ask("GET", "/busy")[1], {"busy": False})       # showing the way is nothing to lose
        self.assertEqual(self.ask("POST", "/stop", {"job": j})[1], {"stopped": True})
    def test_only_its_own_words(self):
        for k in ({"what": "open"}, {"what": "open", "permission": "full-disk --seconds 9"}, {"what": "open", "permission": "microphone"}, {"what": "fix", "permission": "full-disk"}, {"permission": "full-disk"}):
            self.assertIn("error", self.go(**k), k)
        self.assertEqual(gui.JOBS, {})
    def test_plain_steps_without_python(self):
        with mock.patch.object(gui, "python", side_effect=gui.Nope("no")):
            self.assertEqual(self.go(what="open", permission="full-disk")["error"], "Open System Settings yourself and go to Full Disk Access. Press +. Choose Unbrick.")
    def test_the_real_guide_still_has_what_is_used_here(self):
        with mock.patch.object(gui, "HERE", SF): m = gui.as_module(gui.need("settingsguide.py"))
        with mock.patch.object(m, "OS", "Darwin"):
            for p in gui.PERMISSIONS: g = m.guide(p, ver=(15, 0)); self.assertTrue(g["skip"] or g["steps"] and g["place"], p)
        self.assertEqual(set(m.NAMES), set(gui.PERMISSIONS))

GOOD, OLD = "import sys\ndef stick_at(p): return p\ndef main(a): print('own', *a)\nif __name__ == '__main__': sys.exit(main(sys.argv[1:]))\n", "import sys\nprint('old', *sys.argv[1:])\n"
class Mending(Base):
    """A stick whose update was cut short must be found, shown and mended."""
    def packaged(self, selfcheck=None):
        """As the packaged app: its own files in a folder of their own, the program somewhere away from any stick."""
        m = self.d.name + "/_MEI1"; os.makedirs(m, exist_ok=True)
        if selfcheck is None: shutil.copy(os.path.join(SF, "selfcheck.py"), m)
        else: self.put(m + "/selfcheck.py", selfcheck)
        for k, v in (("frozen", True), ("_MEIPASS", m)):
            p = mock.patch.object(sys, k, v, create=True); p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(sys, "executable", self.d.name + "/Applications/Unbrick"); p.start(); self.addCleanup(p.stop)
        os.environ.pop("UNBRICK_STICK", None); return m
    def test_update_button_is_the_yes(self):
        self.tool("selfcheck.py", OLD); c = gui.build("selfcheck", {"what": "update"})[0]
        self.assertEqual(c[2:], ["update", "--yes", "--stick", self.stick]); self.assertEqual(gui.build("selfcheck", {})[0][2:], ["verify", "--stick", self.stick])
        self.assertIn("the virus definitions", self.job([c[0], self.tool("selfcheck.py", "print('  WARNING: x'); raise SystemExit(1)"), *c[2:]], "selfcheck")[-1])
    def test_the_released_updater_did_nothing_without_yes(self):
        """v0.2's own words, so nobody drops the --yes again."""
        self.tool("selfcheck.py", "import sys\nprint('done' if '--yes' in sys.argv else '  Nothing was changed: run again with --yes to update.')")
        c = gui.build("selfcheck", {"what": "update"}); self.assertEqual(self.job(c[0], "selfcheck"), ["done"])
    def test_the_apps_copy_steps_in_when_the_sticks_is_no_good(self):
        m = self.packaged(GOOD)
        for text, want in ((None, m), ("", m), (OLD, m), (GOOD[:40], m), (GOOD[:-9], m), (GOOD, self.here)):
            f = self.here + "/selfcheck.py"
            if text is None:
                if os.path.exists(f): os.remove(f)
            else: self.put(f, text)
            self.assertEqual(gui.check_cmd("heal")[1], want + "/selfcheck.py", repr(text))
    def test_damaged_stick_is_found_whole_one_first(self):
        self.packaged(); media = self.d.name + "/media/me"
        import glob; real = glob.glob
        with mock.patch.object(glob, "glob", lambda p: real(self.d.name + p) if p.startswith(("/media", "/Volumes", "/run")) else real(p)):
            os.makedirs(media + "/CAMERA/DCIM"); self.assertNotIn("media", gui._find_stick())
            self.put(media + "/OLD STICK/MANIFEST.sha256", "x"); self.assertEqual(gui._find_stick(), media + "/OLD STICK")          # everything else moved away
            os.makedirs(media + "/B/System files/.unbrick-update"); os.remove(media + "/OLD STICK/MANIFEST.sha256")
            self.assertEqual(gui._find_stick(), media + "/B/System files")
            self.put(media + "/Z/ScanAndFix/gui.html", "x"); self.assertEqual(gui._find_stick(), media + "/Z")
    def test_page_offers_to_mend_and_then_opens(self):
        self.serve(); self.packaged(GOOD)
        for bad in (None, "", "<html>half a pa"):
            if bad is not None: self.put(self.here + "/gui.html", bad)
            h = self.ask("GET", "/")[1].decode(); self.assertIn("This stick needs mending", h); self.assertIn(gui.TOKEN, h); self.assertNotIn("__TOKEN__", h)
        self.assertIn("what:'update'", h)
        self.put(self.here + "/gui.html", "<html>__OS__ whole</html>"); self.assertIn(b"Linux whole", self.ask("GET", "/")[1])
        shutil.rmtree(self.here)
        with mock.patch.object(gui, "bundled", lambda n: ""): self.assertIn(b"Plug in your Unbrick stick", self.ask("GET", "/")[1])
    def test_mending_runs_with_the_tools_folder_gone(self):
        self.packaged(GOOD); shutil.rmtree(self.here); c = gui.build("selfcheck", {"what": "update"}); self.assertEqual(self.job(c[0], "selfcheck")[0], f"own update --yes --stick {self.stick}")
    def test_wrong_key_gets_no_page(self):
        self.serve(); self.assertEqual(self.ask("GET", "/", tok="no")[0], 403)

class Words(Base):
    def clean(self, text, system="Linux"):
        q = gui.queue.Queue(); out = []
        with mock.patch.object(gui, "OS", system):
            c = gui.Cleaner(q)
            for l in text.split("\n"): c.feed(l)
        while not q.empty(): out.append(q.get())
        self.last = c.last; return out
    def test_a_tools_own_sentences_are_left_alone(self):
        for l in ("ok: websites load, over a connection this check can't look into (a VPN or IPv6 only)", "note: a Mac can't block a write before it happens", "skipped: this can't be read from here",
                  "disk4: can't be read, it is locked", "wi-fi: unexpected answer from the router"):
            self.assertEqual(self.clean(l), [l]); self.assertEqual(self.last, "")
    def test_every_tool_sentence_in_the_source_is_left_alone(self):
        seen = 0
        for r, ds, fs in os.walk(SF):
            if "tests" in r or "ransomlab" in r: continue
            for f in fs:
                if not f.endswith((".py", ".sh", ".command")) or f.startswith("test"): continue
                with open(os.path.join(r, f), encoding="utf-8", errors="replace") as h: src = h.read()
                for m in re.finditer(r"""(["'])((?:ok|note|skipped|warning|tip|next|found|safe): .*?)\1""", src):
                    if "\n" not in m.group(2): seen += 1; self.assertEqual(self.clean(m.group(2)), [m.group(2)], f)
        self.assertGreater(seen, 3)
    def test_real_errors_become_plain(self):
        for l, want in (("rm: cannot remove '/x': Permission denied", "refused access"), ("bash: line 3: foo: command not found", "isn't installed"), ("/x/y.sh: line 9: syntax error near `fi'", "unexpected problem"),
                        ("mount: no such file or directory", "wasn't found")):
            out = self.clean(l); self.assertEqual(len(out), 1); self.assertIn(want, out[0])
        self.assertEqual(len(self.clean('Traceback (most recent call last):\n  File "x"\n    y\nValueError: z')), 1)
    def test_powershell_errors_become_one_line(self):
        out = self.clean("""[1/2] Checking
Get-Item : Cannot find path 'C:\\nope' because it does not
exist.
At C:\\u\\x.ps1:3 char:1
+ Get-Item C:\\nope
+ ~~~~~~~~~~~~~~~~
    + CategoryInfo          : ObjectNotFound: (C:\\nope:String) [Get-Item], ItemNotFoundExce
   ption
    + FullyQualifiedErrorId : PathNotFound,Microsoft.PowerShell.Commands.GetItemCommand

  the next line
Wi-Fi : on""", "Windows")
        self.assertEqual(out[0], "[1/2] Checking"); self.assertIn("wasn't found", out[1]); self.assertEqual(out[2:], ["  the next line", "Wi-Fi : on"])
        self.assertEqual(self.clean("Couldn't open the list.\nAt C:\\x.ps1:40 char:9\n+   throw\n+   ~~~\n    + CategoryInfo : OperationStopped\n    + FullyQualifiedErrorId : x", "Windows"), ["Couldn't open the list."])
        self.assertEqual(self.last, "Couldn't open the list.")

class Phones(Base):
    def test_phone_check_works_everywhere_and_only_looks(self):
        self.tool("phonereviver.py")
        for system in ("Windows", "Darwin", "Linux"):
            with mock.patch.object(gui, "OS", system):
                for w in ("check", "fix"): c, env, _ = gui.tool_cmd("phones", w, {}); self.assertEqual((os.path.basename(c[1]), c[2:], env["MODE"]), ("phonereviver.py", ["doctor"], "scan"))
    def test_kindle_check_is_the_real_check(self):
        self.tool("devices/kindle.py"); c, env, _ = gui.tool_cmd("kindle", "check", {}); self.assertEqual((c[2:], env["MODE"]), ([], "scan"))
        c, env, _ = gui.tool_cmd("kindle", "undo", {}); self.assertEqual((c[2:], env["MODE"]), (["onboard"], "auto"))
    def test_meeting_room_undo_undoes(self):
        self.tool("meetingroom.py"); self.assertEqual(gui.tool_cmd("meetingroom", "undo", {})[0][2:], ["undo"])
        for w, m in (("check", "scan"), ("fix", "auto")): c, env, _ = gui.tool_cmd("meetingroom", w, {}); self.assertEqual((c[2:], env["MODE"]), ([], m))
    def test_network_fix_has_admin_rights(self): self.assertIn("netdoctor.py", gui.ADMIN_PY)

class MacDrives(Base):
    LIST = [{"DeviceIdentifier": "disk0", "Size": 5 * 10**11, "Partitions": [{"DeviceIdentifier": "disk0s2", "Content": "Apple_APFS"}]},
            {"DeviceIdentifier": "disk4", "Size": 10**12, "Partitions": [{"DeviceIdentifier": "disk4s1", "Content": "EFI", "VolumeName": "EFI"}, {"DeviceIdentifier": "disk4s2", "Content": "Apple_APFS"}]},
            {"DeviceIdentifier": "disk6", "Size": 64 * 10**9, "Partitions": [{"DeviceIdentifier": "disk6s1", "Content": "Windows_NTFS", "VolumeName": "WEDDING"}]},
            {"DeviceIdentifier": "disk8", "Size": 5 * 10**11, "Partitions": [{"DeviceIdentifier": "disk8s1", "Content": "Apple_CoreStorage"}]},
            {"DeviceIdentifier": "disk9", "Size": 10**9, "Partitions": []},
            {"DeviceIdentifier": "disk3", "APFSPhysicalStores": [{"DeviceIdentifier": "disk0s2"}], "APFSVolumes": [{"DeviceIdentifier": "disk3s1", "VolumeName": "Macintosh HD", "MountPoint": "/"}]},
            {"DeviceIdentifier": "disk5", "APFSPhysicalStores": [{"DeviceIdentifier": "disk4s2"}], "APFSVolumes": [{"DeviceIdentifier": "disk5s1", "VolumeName": "Photos 2010"}, {"DeviceIdentifier": "disk5s2", "VolumeName": "Preboot", "OSInternal": True}]}]
    INFO = {"/": {"ParentWholeDisk": "disk3"}, "disk3": {"VirtualOrPhysical": "Virtual"}, "disk0": {"Internal": True, "BusProtocol": "Apple Fabric", "MediaName": "APPLE SSD"}, "disk8": {"Internal": True, "BusProtocol": "SATA"},
            "disk4": {"Internal": False, "BusProtocol": "USB", "MediaName": "Extreme SSD"}, "disk6": {"Internal": True, "BusProtocol": "Secure Digital", "MediaName": "Card Reader"}, "disk9": {"BusProtocol": "Disk Image", "Internal": False}}
    def test_names_people_know(self):
        import plistlib
        for f in ("drivetools.py",): shutil.copy(os.path.join(SF, f), self.here)
        for k, v in {"list": {"AllDisksAndPartitions": self.LIST}, **{"i" + k.replace("/", "_"): v for k, v in self.INFO.items()}}.items():
            with open(self.d.name + "/" + k, "wb") as h: h.write(plistlib.dumps(v))
        self.stub("diskutil", f"""cd "{self.d.name}"; [ "$1" = list ] && exec cat list; f="i${{3//\\//_}}"; [ -f "$f" ] && cat "$f" || exit 1""")
        with mock.patch.object(gui, "OS", "Darwin"):
            ds = {d["dev"][5:]: d for d in gui.drives()}
            self.assertEqual(sorted(ds), ["disk0", "disk4", "disk6", "disk8"], ds)          # an open disk image is not a drive
            self.assertEqual((ds["disk4"]["name"], ds["disk4"]["confirm"], ds["disk4"]["kind"], ds["disk4"]["system"]), ("Photos 2010", "Photos 2010", "USB drive", False))
            self.assertEqual((ds["disk0"]["name"], ds["disk0"]["system"]), ("Macintosh HD", True)); self.assertTrue(ds["disk8"]["system"])
            self.assertEqual((ds["disk6"]["name"], ds["disk6"]["kind"], ds["disk6"]["external"]), ("WEDDING", "SD card", True))
            for d in ("disk0", "disk8"):
                with self.assertRaises(gui.Nope): gui.check_drive("/dev/" + d, "erase")
            r = gui.build("drivetools", {"what": "wipe", "drive": "/dev/disk4", "confirm": "photos 2010"})[0]; self.assertEqual(r[2:], ["wipe", "/dev/disk4", "--yes-erase-disk4"])
            for wrong in ("EFI", "disk4", "Extreme SSD", ""):
                with self.assertRaises(gui.Nope): gui.build("drivetools", {"what": "wipe", "drive": "/dev/disk4", "confirm": wrong})
        self.stub("diskutil", "exit 1")
        with mock.patch.object(gui, "OS", "Darwin"): self.assertIn("error", gui.drives()[0])

class Routes(Base):
    def test_windows_guardian(self):
        for f in ("guardian.ps1", "behaviour-windows.ps1", "ransomware.ps1"): self.tool(f)
        with mock.patch.object(gui, "OS", "Windows"):
            b = lambda **p: gui.build("guardian", p); tail = lambda r: ([os.path.basename(r[0][5]), *r[0][6:]], r[2])
            self.assertEqual(tail(b()), (["guardian.ps1", "install"], None)); self.assertEqual(tail(b(what="uninstall")), (["guardian.ps1", "uninstall"], "n\n"))
            self.assertEqual(tail(b(what="uninstall", answer="yes"))[1], "n\n")                  # removing Guardian never wakes what it froze
            for a, want in ((None, "n\n"), ("no", "n\n"), ("y", "n\n"), (True, "n\n"), ("yes", "y\n")): self.assertEqual(tail(b(what="reconnect", answer=a)), (["guardian.ps1", "reconnect"], want))
            for w in ("status", "network-on"): self.assertEqual(tail(b(what=w)), (["behaviour-windows.ps1", w], None))
            self.assertEqual(tail(b(what="allow", name=" 4711 ")), (["behaviour-windows.ps1", "allow", "4711"], None))
            for bad in ("", "C:\\x.exe", "12 -Stick E:", "1;2", "\u0664\u0667", "-1"):
                with self.assertRaises(gui.Nope): b(what="allow", name=bad)
            with self.assertRaises(gui.Nope): b(what="freeze-test")
            self.assertEqual(gui.build("ransomware", {})[0][6:], ["-Mode", "ask"])
        with self.assertRaises(gui.Nope): gui.build("guardian", {"what": "uninstall"})
    def test_guardian_has_one_question_and_the_answer_reaches_it(self):
        with open(os.path.join(SF, "guardian.ps1"), encoding="utf-8", errors="replace") as h: self.assertEqual(h.read().count("= Read-Host"), 1)
        gui.JOBS["j"] = {"q": gui.queue.Queue(), "done": False}; gui.run("j", ["bash", self.tool("t.sh", 'read -r a; echo "got $a"')], None, "n\n", "guardian"); self.assertEqual(self.lines("j"), ["got n"])
    def test_undo_undoes(self):
        """With the real tools on an empty pretend stick: they must understand the word and find nothing."""
        for f in ("fixers/brokenfiles", "fixers/gadgets"): shutil.copytree(os.path.join(SF, f), self.here + "/" + f, ignore=shutil.ignore_patterns("tests", "__pycache__"))
        os.makedirs(self.home + "/Pics")
        for t, extra in (("brokenfiles", {"folder": self.home + "/Pics"}), ("brokenfiles", {}), ("hardware", {})):
            c, env, _ = gui.tool_cmd(t, "undo", extra); self.assertIn(c[-1], ("undo", "--undo")); self.assertIn("Nothing to undo", "\n".join(self.job(c, env=env)), t)
        with mock.patch.object(gui, "OS", "Windows"): self.assertEqual(gui.tool_cmd("hardware", "undo", {})[0][-1], "undo"); self.assertTrue(gui.tool_cmd("hardware", "check", {})[0][-1].endswith("hwfix.ps1"))
        self.assertEqual(gui.tool_cmd("hardware", "check", {})[0][-1], "scan")

def alive(pid):
    try:
        with open(f"/proc/{pid}/stat") as h: return h.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError: return False

class Jobs(Base):
    def test_windows_stop_ends_the_children_too(self):
        # taskkill stand-in: /T means the whole family, as on Windows
        self.stub("taskkill", """echo "$@" >> "%s/kills"
            for a; do p=$a; done; pkill -9 -P $p; kill -9 $p""" % self.d.name)
        f = self.tool("t.sh", "sleep 47 & echo $!; wait")
        with mock.patch.object(gui, "OS", "Windows"):
            gui.JOBS["j"] = {"q": gui.queue.Queue(), "done": False}; th = threading.Thread(target=gui.run, args=("j", ["bash", f], None, None, "tool"), daemon=True); th.start()
            pid = int(gui.JOBS["j"]["q"].get(timeout=5)); gui.stop_job(gui.JOBS["j"]); th.join(6)
        self.assertFalse(th.is_alive()); self.assertFalse(alive(pid))
        with open(self.d.name + "/kills") as h: self.assertRegex(h.read(), r"^/F /T /PID \d+")
    def test_stop_reaches_a_scan_in_a_group_of_its_own(self):
        """clamscan and photorec run under a time limit (timeout moves to its own group) and the script waits for them before it hears Stop."""
        bystander = subprocess.Popen(["bash", "-c", "exec -a clamscan sleep 47"]); self.addCleanup(bystander.wait); self.addCleanup(bystander.kill)
        for i, how in enumerate(("timeout 47", "setsid -w", "perl -e 'setpgrp; exec @ARGV'")):
            f = self.tool("t.sh", f"trap 'echo Stopped; exit 130' TERM; {how} bash -c 'echo $$; exec -a clamscan sleep 47'; echo AFTER")
            gui.JOBS["j"] = {"q": gui.queue.Queue(), "done": False}; th = threading.Thread(target=gui.run, args=("j", ["bash", f], None, None, "scan"), daemon=True); th.start()
            pid = int(gui.JOBS["j"]["q"].get(timeout=10)); t = time.time(); gui.stop_job(gui.JOBS["j"]); th.join(6)
            self.assertFalse(th.is_alive(), how); self.assertLess(time.time() - t, 5); self.assertFalse(alive(pid), how); self.assertNotIn("AFTER", self.lines("j"))
        self.assertIsNone(bystander.poll(), "somebody else's scan was ended")
    def test_opened_program_does_not_hold_the_job(self):
        out = self.job(["bash", self.tool("t.sh", "echo Starting it; (sleep 4; echo LATE; echo survived > '%s/alive') & exit 0" % self.d.name)])
        self.assertEqual(out, ["Starting it"]); self.assertLess(self.took, 3.9)
        for _ in range(60):
            if os.path.exists(self.d.name + "/alive"): break
            time.sleep(.1)
        self.assertTrue(os.path.exists(self.d.name + "/alive"), "the opened program was cut off")      # it can still print: somebody reads it
    def test_quiet_tool_is_waited_for(self): self.assertEqual(self.job(["bash", self.tool("t.sh", "echo a; sleep 2.5; echo b")]), ["a", "b"])
    def test_tools_are_told_whose_home_and_who(self):
        f = self.tool("t.py", "import os; print(os.environ['UNBRICK_HOME'], os.environ['UNBRICK_UID'], os.environ['HOME'])")
        self.assertEqual(self.job([sys.executable, f]), [f"{self.home} {os.getuid()} /nonexistent-root"])
        with mock.patch.dict(os.environ, {"UNBRICK_UID": "501"}): self.assertIn(" 501 ", self.job([sys.executable, f])[0])
        with mock.patch.dict(os.environ, {"SUDO_USER": "nobody", "SUDO_UID": "65534"}), mock.patch.object(gui.os, "geteuid", lambda: 0):
            os.environ.pop("UNBRICK_USER_HOME"); self.assertNotIn("root", gui.user_home()); self.assertEqual(gui.user_id(), "65534")
    def test_unprintable_file_name_does_not_crash_a_tool(self):
        self.assertEqual(len(self.job([sys.executable, self.tool("t.py", "print('a\\udc80b'); print('next')")])), 2)
    def test_closing_ends_the_sticks_own_check(self):
        self.tool("selfcheck.py", "import time; time.sleep(47)"); th = threading.Thread(target=gui.heal_stick, daemon=True); th.start()
        for _ in range(50):
            if gui.HEAL.get("proc"): break
            time.sleep(.1)
        gui.stop_all(); th.join(5); self.assertFalse(th.is_alive())
    def test_windows_tools_find_their_helpers(self):
        """The stick's Windows Python doesn't look next to the tool for its helper files (python -I behaves the same)."""
        self.tool("helper.py", "W = 'helped'"); f = self.tool("t.py", "import helper, sys, os; print(helper.W, sys.argv[1:], os.path.basename(__file__), __name__)")
        self.assertNotEqual(subprocess.run([sys.executable, "-I", f], capture_output=True).returncode, 0)
        r = subprocess.run([sys.executable, "-I", "-c", gui.RUN, f, "a b"], capture_output=True, text=True); self.assertEqual(r.stdout.strip(), "helped ['a b'] t.py __main__", r.stderr)
        with mock.patch.object(gui, "OS", "Windows"): self.assertEqual(self.job([sys.executable, f, "x"]), ["helped ['x'] t.py __main__"])

class Stash(Base):
    def test_only_stash_is_public(self):
        self.serve(); self.tool("stash.js", "window.Stash={}"); self.tool("stash/face.png", "PNG"); self.put(self.stick + "/settings.json", "{}"); self.tool("stash/notes.txt", "x"); self.tool("secret.js", "x")
        self.assertEqual(self.ask("GET", "/stash.js", tok="none")[:2], (200, b"window.Stash={}")); self.assertIn("javascript", self.head["Content-Type"])
        self.assertEqual(self.head["Cross-Origin-Resource-Policy"], "same-origin"); self.assertEqual(self.head["X-Content-Type-Options"], "nosniff")
        self.assertEqual(self.ask("GET", "/stash/face.png")[:2], (200, b"PNG")); self.assertEqual(self.head["Content-Type"], "image/png")
        for bad in ("/stash/../secret.js", "/stash/%2e%2e/secret.js", "/stash/..%2fsecret.js", "/stash/notes.txt", "/secret.js", "/stash/a/b.png", "/stash/"):
            self.assertIn(self.ask("GET", bad, tok="none")[0], (403, 404), bad)
        self.assertEqual(self.ask("GET", "/stash/none.png")[0], 404)

class Packaged(Base):
    def test_app_runs_a_tool_by_itself(self):
        """as_python, as the packaged app calls it (it was also run inside real packaged Linux and Windows builds)."""
        f = self.tool("t.py", "import helper, sys; print(helper.W, sys.argv[1:], __name__); sys.exit('plain words' if len(sys.argv) > 2 else 3)"); self.tool("helper.py", "W = '\u65e5'")
        go = lambda *a: subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {SF!r}); import gui; gui.as_python({list(a)!r})"], capture_output=True, text=True, encoding="utf-8", env=dict(os.environ, PYTHONIOENCODING="ascii"))
        r = go(f, "a"); self.assertEqual((r.stdout.strip(), r.returncode), ("\u65e5 ['a'] __main__", 3), r.stderr)
        r = go(f, "a", "b"); self.assertEqual((r.stderr.strip(), r.returncode), ("plain words", 1))
        self.assertEqual(go("-I", "-c", "import sys; print(sys.argv)", "x").stdout.strip(), "['-c', 'x']"); self.assertIn("ValueError", go("-c", "raise ValueError").stderr)
        self.assertEqual(go("-m", "json.tool", "--help").returncode, 0)
    def test_app_carries_every_part_of_python_the_tools_use(self):
        have = {n for f in ast.walk(ast.parse(open(gui.__file__, encoding="utf-8").read())) if isinstance(f, (ast.Import, ast.ImportFrom)) for n in ([a.name for a in f.names] if isinstance(f, ast.Import) else [f.module])}
        have |= {m.split(".")[0] for m in have}
        for r, ds, fs in os.walk(SF):
            if "tests" in r or "ransomlab" in r: continue
            for f in fs:
                if not f.endswith(".py") or f.startswith("test"): continue
                with open(os.path.join(r, f), encoding="utf-8") as h: tree = ast.parse(h.read())
                for n in ast.walk(tree):
                    for m in ([a.name for a in n.names] if isinstance(n, ast.Import) else [n.module] if isinstance(n, ast.ImportFrom) and not n.level else []):
                        if m.split(".")[0] in sys.stdlib_module_names and m != "__future__": self.assertIn(m, have | {"xml.parsers"}, f"{f} uses {m}: add it to _for_the_tools in gui.py")
    def test_never_a_python_that_does_not_answer(self):
        with mock.patch.object(gui, "PY", ""), mock.patch.object(gui, "OS", "Windows"): self.assertEqual(gui.python(), sys.executable)      # none on this stick
        bad = self.stub("notpython", "exit 1")
        with mock.patch.object(gui, "PY", ""), mock.patch.object(sys, "executable", bad), mock.patch.object(gui, "OS", "Darwin"), self.assertRaises(gui.Nope): gui.python()

class AdminPython(Base):
    """With admin rights only a Python that nobody but an administrator can change."""
    def lay(self, **odd):
        """A pretend disk: root owns everything (folders 755), except what odd names: path -> (owner, group, mode)."""
        real, link = os.lstat, {"/opt/homebrew/bin/python3": "../Cellar/python3", "/usr/local/bin/python3": "/Library/py/python3"}
        def lstat(p): u, g, m = odd.get(p, (0, 0, 0o120777 if p in link else 0o40755)); return types.SimpleNamespace(st_uid=u, st_gid=g, st_mode=m)
        def deep(p):
            while p in link: p = os.path.normpath(os.path.join(os.path.dirname(p), link[p]))
            return p
        for k, v in (("lstat", lstat), ("readlink", lambda p: link[p])): x = mock.patch.object(gui.os, k, v); x.start(); self.addCleanup(x.stop)
        for k, v in (("islink", lambda p: p in link), ("realpath", deep)): x = mock.patch.object(gui.os.path, k, v); x.start(); self.addCleanup(x.stop)
    def test_what_counts_as_safe(self):
        self.lay(**{"/opt/homebrew/Cellar/python3": (501, 80, 0o100755), "/Library/Framework": (0, 80, 0o40775), "/open": (0, 0, 0o40777), "/mine/bin": (501, 20, 0o40755), "/wheel": (0, 0, 0o40775)})
        for p, want in (("/usr/bin/python3", True), ("/usr/local/bin/python3", True), ("/opt/homebrew/bin/python3", False), ("/Library/Framework/python3", False), ("/open/python3", False), ("/mine/bin/python3", False), ("/wheel/python3", True)):
            self.assertEqual(gui.only_admin_changes(p), want, p)
    def test_a_link_somebody_else_can_replace_is_not_safe(self):
        self.lay(**{"/usr/local/bin": (501, 80, 0o40775)}); self.assertFalse(gui.only_admin_changes("/usr/local/bin/python3"))
    def test_the_choice(self):
        brew = "/opt/homebrew/bin/python3"
        with mock.patch.object(sys, "executable", brew), mock.patch.object(gui, "OS", "Darwin"), mock.patch.object(gui, "answers", lambda c: True):
            with mock.patch.object(gui, "only_admin_changes", lambda p: p == gui.MACS[0]): self.assertEqual(gui.admin_python(), gui.MACS[0])
            with mock.patch.object(gui, "only_admin_changes", lambda p: False), self.assertRaisesRegex(gui.Nope, "Open the Unbrick app on the stick"): gui.admin_python()
            with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(gui, "PY", ""), mock.patch.object(gui, "answers", lambda c: c != brew), mock.patch.object(gui.os, "geteuid", lambda: 0), \
                 mock.patch.object(gui, "only_admin_changes", lambda p: False), self.assertRaises(gui.Nope): gui.python()
        with open(gui.__file__, encoding="utf-8") as h: self.assertNotIn("homebrew/bin/python", h.read())
    def test_admin_tools_do_not_run_on_the_persons_python(self):
        f = self.tool("netdoctor.py", "print('ran')"); self.stub("sudo", 'shift; exec "$@"')
        with mock.patch.object(gui.shutil, "which", lambda n, *a: self.bin + "/sudo"), mock.patch.object(gui.os, "geteuid", lambda: 501):
            with mock.patch.object(gui, "only_admin_changes", lambda p: False): out = self.job([sys.executable, f]); self.assertNotIn("ran", out); self.assertIn("won't give it admin rights", out[0])
            with mock.patch.object(gui, "only_admin_changes", lambda p: True): self.assertIn("ran", self.job([sys.executable, f]))

class NoFakePopUps(Base):
    def test_a_scan_never_plays_the_fake_popups(self):
        with mock.patch.object(gui, "OS", "Darwin"), mock.patch.object(gui, "play_scene") as play:
            gui.JOBS["j"] = {"q": gui.queue.Queue(), "done": False}
            for l in ("locked in quarantine: x", "12 website(s) may send notifications", "FIXED 3 sites switched off: notifications", "quarantined"): gui.scene_watch("j", l)
            gui.scenes_after("j", "auto"); time.sleep(.2); play.assert_not_called()
        for w in ("_POPS", "_QUAR"): self.assertFalse(hasattr(gui, w))

@unittest.skipUnless(shutil.which("pgrep"), "needs pgrep")
class Opening(Base):
    """The whole start: window program, password box (stand-in that forgets the environment, as the real one does), helper, browser window."""
    def setUp(self):
        super().setUp(); d = self.d.name
        for f in ("gui.py", "gui.html"): shutil.copy(os.path.join(SF, f), self.here)
        self.stub("pkexec", f"""[ -e "{d}/cancel" ] && exit 126
            exec /usr/bin/env -i PATH="$PATH" HOME=/root "$@" """)
        self.stub("chromium", f"""for a; do case $a in --app=*) echo "${{a#--app=}}" > "{d}/opened";; esac; done; exec sleep ${{STAY:-0}}""")
        self.stub("zenity", f"""echo "$@" >> "{d}/said" """); os.makedirs(d + "/tmp"); self.user = {}
        if os.geteuid() == 0:
            self.user = {"user": 65534, "group": 65534, "extra_groups": []}
            for r, ds, fs in os.walk(d):
                for x in [r] + [os.path.join(r, f) for f in fs]: os.chown(x, 65534, 65534)
    def open(self, **env):
        e = {"PATH": self.bin + ":" + os.path.dirname(sys.executable) + ":/usr/bin:/bin", "HOME": self.home, "TMPDIR": self.d.name + "/tmp", "DISPLAY": ":77", "PYTHONDONTWRITEBYTECODE": "1", "UNBRICK_NO_BRAIN": "1", **env}
        p = subprocess.Popen([sys.executable, self.here + "/gui.py"], env=e, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True, **self.user)
        def end():
            subprocess.run(["pkill", "-9", "-s", str(p.pid)]); p.wait(); p.stdout.close()      # this test's own window, browser and helper
        self.addCleanup(end); return p
    def said(self):
        try:
            with open(self.d.name + "/said") as h: return h.read()
        except OSError: return ""
    def helpers(self): return subprocess.run(["pgrep", "-f", "--", self.d.name + ".*gui.py --serve"], capture_output=True, text=True).stdout.split()
    def wait_for(self, f, secs=15):
        for _ in range(secs * 10):
            if f(): return True
            time.sleep(.1)
    def opened(self): return self.wait_for(lambda: os.path.exists(self.d.name + "/opened"))
    def test_opens_and_leaves_nothing_behind(self):
        p = self.open(); p.wait(20); self.assertEqual(p.returncode, 0, p.stdout.read()); self.assertTrue(self.opened()); self.assertTrue(self.wait_for(lambda: not self.helpers()))
    def test_cancelled_password_is_quiet(self):
        self.put(self.d.name + "/cancel", ""); p = self.open(); p.wait(20); self.assertEqual((p.returncode, self.said()), (0, "")); self.assertFalse(os.path.exists(self.d.name + "/opened"))
    def test_second_copy_says_so_and_a_killed_window_takes_its_helper_along(self):
        a = self.open(STAY="30"); self.assertTrue(self.opened()); b = self.open(); b.wait(20); self.assertIn("already open", self.said()); self.assertTrue(self.helpers())
        a.kill(); a.wait(); self.assertTrue(self.wait_for(lambda: not self.helpers()), "the admin helper outlived its window")
        os.remove(self.d.name + "/said"); c = self.open(); c.wait(20); self.assertEqual(self.said(), "")
    def test_helper_that_dies_is_explained_on_screen(self):
        self.stub("pkexec", "exit 127"); p = self.open(); p.wait(20); self.assertEqual(p.returncode, 1); self.assertIn("nothing was checked or changed", self.said())

if __name__ == "__main__": unittest.main()
