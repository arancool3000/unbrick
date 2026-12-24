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
        with open(os.path.join(tempfile.gettempdir(), "unbrick-error.log"), "a+") as h: h.seek(0); out.append(h.read())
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

if __name__ == "__main__": unittest.main()
