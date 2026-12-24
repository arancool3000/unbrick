"""The settings guide (ScanAndFix/settingsguide.py). The Mac's own commands are small stand-ins on PATH, so this proves the
flow, the words and the layout sums, not that macOS draws the window: that needs a real Mac."""
import contextlib, errno, io, json, os, re, shutil, signal, subprocess, sys, tempfile, time, unittest, xml.dom.minidom
from unittest import mock
sys.dont_write_bytecode = True
SF = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ScanAndFix"); sys.path.insert(0, SF)
import settingsguide as sg

def read(f):
    with open(f, encoding="utf-8") as o: return o.read()
VERSIONS = [(11, 7), (12, 6), (13, 0), (15, 2), (26, 1), (27, 0), (27, 3), (28, 0)]
APPS = ["/Applications/Unbrick.app", "/Volumes/X/Unbrick (Intel Mac).app", "/System/Applications/Utilities/Terminal.app", None]
BOTH = {"com.unbrick.guardian": "python3", "com.unbrick.autostart": "bash"}

class Words(unittest.TestCase):
    def every(self):
        for ver in VERSIONS:
            for perm in sg.NAMES:
                for app in APPS:
                    for page in (False, True):
                        with mock.patch.multiple(sg, OS="Darwin", installed_jobs=lambda: BOTH): yield ver, perm, app, page, sg.guide(perm, app, ver, page)
        with mock.patch.object(sg, "OS", "Windows"):
            for perm in sg.NAMES: yield None, perm, None, False, sg.guide(perm)

    def test_plain_and_short(self):
        for *what, g in self.every():
            for s in [g["title"], g["why"], g["note"], g["skip"], g["drag"], *g["steps"]]:
                self.assertNotRegex(s, "[\u2013\u2014!]", what); self.assertLess(len(s), 215, what)
            if not g["skip"]: self.assertTrue(1 <= len(g["steps"]) <= 4 and g["title"] and g["why"], what)

    def test_links(self):
        for ver, perm, app, page, g in self.every():
            if g["skip"]: self.assertEqual(g["url"], ""); continue
            self.assertRegex(g["url"], r"^(x-apple\.systempreferences:com\.apple\.[\w.-]+(\?[\w.=]+)?|ms-settings:\w+)$")
            if ver and perm == "full-disk": self.assertIn("PrivacySecurity.extension" if ver >= (13, 0) else "com.apple.preference.security", g["url"])

    def test_new_macs_cannot_take_a_dragged_app_and_nobody_is_sent_to_the_full_bypass(self):
        for ver, perm, app, page, g in self.every():
            words = " ".join(g["steps"] + [g["drag"]])
            if perm not in ("full-disk", "accessibility") or not ver: self.assertNotIn("rag ", words); continue
            if ver >= (27, 3):
                self.assertNotIn("onto the list", words); self.assertIn("Press +", words)
                if perm == "full-disk": self.assertIn("Don't use Bypass System Protections", words)
            elif app: self.assertIn("onto the list", words)
            else: self.assertNotIn("rag ", words)      # nothing to drag

    def test_never_asks_for_more_than_needed(self):
        with mock.patch.multiple(sg, OS="Darwin", installed_jobs=dict): self.assertIn("aren't set up", sg.guide("login-items", ver=(15, 0))["skip"])
        for ver, perm, app, page, g in self.every():
            if ver and perm == "accessibility": self.assertIn("You can skip this", g["why"])
            if app and "Terminal" in app and perm == "full-disk": self.assertIn("turn it off when you have finished", g["note"])
        with mock.patch.object(sg, "OS", "Linux"): self.assertTrue(all(sg.guide(p)["skip"] for p in sg.NAMES))

class Asking(unittest.TestCase):
    def find(self, *rows, there=()):
        table = "\n".join(f"{p} {pp} {c}" for p, pp, c in [(os.getpid(), 50, "python3"), *rows])
        with mock.patch.object(sg, "out", return_value=mock.Mock(stdout=table)), mock.patch("os.path.isdir", lambda d: d in there): return sg.asking_app()
    def test_app_or_terminal(self):
        self.assertEqual(self.find((50, 1, "/Volumes/Unbrick/Unbrick (Intel Mac).app/Contents/MacOS/Unbrick")), "/Volumes/Unbrick/Unbrick (Intel Mac).app")
        self.assertEqual(self.find((50, 40, "/Library/Frameworks/Python.framework/Versions/3.13/Resources/Python.app/Contents/MacOS/Python"), (40, 30, "sudo"),
                                   (30, 1, "/System/Applications/Utilities/Terminal.app/Contents/MacOS/Terminal")), "/System/Applications/Utilities/Terminal.app")
        self.assertIsNone(self.find((50, 1, "/usr/sbin/sshd")))
    def test_hidden_copy_of_a_fresh_download(self):
        row = (50, 1, "/private/var/folders/a/T/AppTranslocation/1-2/d/Unbrick.app/Contents/MacOS/Unbrick")
        self.assertEqual(self.find(row, there=("/Applications/Unbrick.app",)), "/Applications/Unbrick.app")

class Status(unittest.TestCase):
    def full(self, code, ver=(15, 0)):
        def opened(*a):
            if code: raise OSError(code, "x")
            return os.dup(0)
        with mock.patch.multiple(sg, OS="Darwin", mac_version=lambda: ver), mock.patch("os.open", opened): return sg.status("full-disk")
    def test_full_disk(self):
        self.assertEqual(self.full(0), "on"); self.assertEqual(self.full(errno.EPERM), "off")
        self.assertEqual(self.full(errno.EACCES), "unknown"); self.assertEqual(self.full(errno.ENOENT), "unknown")
        self.assertEqual(self.full(errno.EPERM, (27, 3)), "unknown")      # single folders may be allowed: never call that "off"
    def test_helpers_are_named_as_the_mac_lists_them(self):
        import plistlib; d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)
        with open(os.path.join(d, "com.unbrick.autostart.plist"), "wb") as f: plistlib.dump({"ProgramArguments": ["/bin/bash", "x", "run"]}, f)
        with open(os.path.join(d, "com.unbrick.guardian.plist"), "wb") as f: f.write(b"broken")
        with mock.patch.object(sg, "DAEMONS", d): self.assertEqual(sg.installed_jobs(), {"com.unbrick.autostart": "bash"})
    def test_background_helpers(self):
        for rc, want in ((113, "off"), (0, "unknown")):
            with mock.patch.multiple(sg, OS="Darwin", mac_version=lambda: (15, 0), installed_jobs=lambda: BOTH, out=lambda *a, **k: mock.Mock(returncode=rc)): self.assertEqual(sg.status("login-items"), want)

STUBS = {"sw_vers": "echo 15.2", "launchctl": '[ "$1" = asuser ] && shift 2; exec "$@"', "sudo": 'while [ "$1" != "#501" ]; do shift; done; shift; exec "$@"',
         "ps": 'echo "$PPID 1 /Applications/Unbrick.app/Contents/MacOS/Unbrick"', "open": 'echo "open $*" >> "$LOG"; [ -z "$NOSETTINGS" ]',
         "osascript": '''[ "$1" = -e ] && { echo "message" >> "$LOG"; exit 0; }
cat > "$LOG.script"; echo "window $*" >> "$LOG"; [ "$WINDOW" = broken ] && exit 1
echo ready; [ "$WINDOW" = closed ] && { sleep 1; echo done; exit 0; }
s=$(sed -n '1s/.*"state": "\\([^"]*\\)".*/\\1/p' "$LOG.script"); echo $$ > "$LOG.pid"; ls -ld "$(dirname "$s")" | cut -c1-10 >> "$LOG"
while [ -f "$s" ]; do case $(cat "$s") in "on "*) echo on; exit 0;; esac; sleep 0.2; done'''}

@unittest.skipIf(os.name == "nt", "uses small shell stand-ins")
class Flow(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d, True); self.log = os.path.join(self.d, "log"); open(self.log, "w").close()
        for n, body in STUBS.items():
            f = os.path.join(self.d, n)
            with open(f, "w") as o: o.write("#!/bin/bash\n" + body + "\n")
            os.chmod(f, 0o755)
    def start(self, perm="full-disk", states="off", *more, **env):
        code = ("import sys; sys.dont_write_bytecode = True; sys.path.insert(0, %r); import settingsguide as sg; sg.OS = 'Darwin'; sg.is_root = lambda: True\n"
                "s = iter(%r.split()); last = ['']\ndef status(p):\n    last[0] = next(s, last[0]); return last[0]\nsg.status = status\nsys.exit(sg.main(%r))") % (SF, states, ["open", perm, *more])
        return subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                env=dict(os.environ, PATH=self.d + ":" + os.environ["PATH"], LOG=self.log, UNBRICK_UID="501", UNBRICK_STICK=self.d, **env))
    def run_(self, *a, **k):
        p = self.start(*a, **k); o = p.communicate(timeout=25)[0]; self.assertNotIn("Traceback", o); return p.returncode, o, read(self.log)
    def test_switched_on_while_the_window_is_open(self):
        rc, o, log = self.run_(states="off off on")
        self.assertEqual(rc, 0); self.assertIn("window -l JavaScript -", log); self.assertIn("Privacy_AllFiles", log)
        self.assertIn("drwxr-xr-x", log)            # the window runs as the person, and has to read a file root wrote
        self.assertTrue(o.strip().splitlines()[-1].startswith("Done: Full Disk Access is on for Unbrick")); self.assertLessEqual(len(o.splitlines()), 4)
    def test_closed_without_switching_on(self):
        rc, o, log = self.run_(WINDOW="closed"); self.assertEqual(rc, 0); self.assertIn("still off. That's fine", o)
    def test_no_window_means_the_page_and_the_app_in_finder(self):
        apps = os.path.join(self.d, "Unbrick.app"); os.mkdir(apps)
        rc, o, log = self.run_(WINDOW="broken"); page = re.search(r"open (/\S+/Unbrick guide\.html)", log)[1]; self.addCleanup(shutil.rmtree, os.path.dirname(page), True)
        self.assertEqual(rc, 0); self.assertIn("open in your browser", o); self.assertIn("open -R /Applications/Unbrick.app", log)
        words = json.loads(re.search(r'<script id="guide"[^>]*>(.*?)</script>', read(page), re.S)[1]); self.assertIn("from the Finder window", words["steps"][0])
    def test_settings_does_not_open(self):
        rc, o, log = self.run_(NOSETTINGS="1"); self.assertEqual(rc, 1); self.assertIn("  1. ", o); self.assertNotIn("window", log)
    def test_already_on(self):
        rc, o, log = self.run_(states="on"); self.assertEqual((rc, log), (0, "")); self.assertIn("already on", o)
    def test_a_message_first_so_the_app_is_in_the_list(self):
        rc, o, log = self.run_("notifications", "unknown", WINDOW="closed"); self.assertEqual(log.splitlines()[0], "message"); self.assertIn("com.apple.ScriptEditor2", log); self.assertIn("If you switched it on, it is done", o)
    def test_stop_closes_the_window_and_leaves_nothing(self):
        p = self.start(); end = time.time() + 15
        while not os.path.exists(self.log + ".pid") and time.time() < end: time.sleep(0.1)
        state = json.loads(read(self.log + ".script").splitlines()[0][len("const G = "):].rstrip().rstrip(";"))["state"]; time.sleep(0.3)
        p.send_signal(signal.SIGTERM); o = p.communicate(timeout=10)[0]; self.assertIn("Nothing was changed", o); self.assertFalse(os.path.exists(os.path.dirname(state)))
        time.sleep(0.5)
        with self.assertRaises(OSError): os.kill(int(read(self.log + ".pid")), 0)
    def test_closes_by_itself(self):
        t = time.time(); rc, o, log = self.run_("full-disk", "off", "--seconds", "1"); self.assertEqual(rc, 0); self.assertLess(time.time() - t, 8)
    def test_wrong_words(self):
        for a in (["open"], ["open", "camera"], [], ["press", "full-disk"], ["open", "full-disk", "--seconds", "x"]):
            with contextlib.redirect_stdout(io.StringIO()) as o: self.assertEqual(sg.main(a), 2)
            self.assertEqual(len(o.getvalue().splitlines()), 1)

class Window(unittest.TestCase):
    def test_only_shows_the_way(self):
        for w in ("CGEvent", "System Events", "AXUIElement", "keystroke", "SendKeys", "SetCursorPos", "NSSecureTextField", "PasswordBox", "tccutil"): self.assertNotIn(w, sg.MAC + sg.WINDOWS)
    def test_pictures_and_windows_layout(self):
        for b in sg.pictures().values(): self.assertTrue(b.startswith("iVBOR"))
        xml.dom.minidom.parseString(re.search(r"\$xaml = @'\n(.*?)\n'@", sg.WINDOWS, re.S)[1]); (sg.MAC + sg.WINDOWS).encode("ascii")
    def test_nothing_run_as_administrator_waits_in_a_temporary_folder(self):
        with mock.patch.multiple(sg, OS="Windows", settings_place=lambda: None), mock.patch("subprocess.Popen", side_effect=OSError) as p: self.assertIsNone(sg.start_window(sg.guide("notifications"), "s"))
        self.assertNotIn("-File", p.call_args[0][0]); self.assertEqual(p.call_args[1]["stdin"], subprocess.PIPE)
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_layout(self):
        f = sg.MAC[sg.MAC.index("const nil"):sg.MAC.index("function list(")].replace("$()", "null")
        js = f + """
        const bad = []; let n = 0;
        for (const V of [{x:0,y:25,w:1024,h:700},{x:0,y:25,w:1280,h:700},{x:0,y:25,w:1440,h:805},{x:1440,y:0,w:2560,h:1400}]) for (const h of [230,436,470]) for (const aim of [150,200,330])
          for (let dx = 0; dx <= V.w - 668; dx += 37) for (const dy of [0,90,300]) {
            const S = {x:V.x+dx,y:V.y+dy,w:715,h:600}, p = place(S,V,h,aim); n++;
            const inside = p.card.x >= V.x && p.card.x + W <= V.x + V.w && p.stash.x >= V.x && p.stash.x + SW <= V.x + V.w && p.stash.y >= V.y && p.card.y + h <= V.y + V.h;
            const tip = p.side == 'right' ? p.stash.x + SW - TIPX : p.stash.x + TIPX, room = Math.max(V.x + V.w - S.x - 715, S.x - V.x);
            const touch = p.side == 'right' ? S.x + 715 - tip : tip - S.x, clear = p.side == 'right' ? p.card.x >= S.x + 715 : p.card.x + W <= S.x;
            const hides = p.card.x < S.x + 715 && p.card.x + W > S.x + 300;      // the switches are in the right half (seen on a real, small Mac screen)
            if (!inside || hides || (room >= W + 14 && (Math.abs(touch - 5) > 1 || !clear))) bad.push([V,S,h,p]);
          }
        console.log(n, JSON.stringify(bad.slice(0, 2)));"""
        o = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=20); self.assertRegex(o.stdout, r"^\d{3,} \[\]$", o.stderr)
        full = "const G = {};" + sg.MAC; f = os.path.join(tempfile.mkdtemp(), "w.js"); self.addCleanup(shutil.rmtree, os.path.dirname(f), True)
        with open(f, "w") as o: o.write(full)
        self.assertEqual(subprocess.run(["node", "--check", f], capture_output=True).returncode, 0)

if __name__ == "__main__": unittest.main()
