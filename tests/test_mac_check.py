#!/usr/bin/env python3
"""The Mac check must not freeze the Mac or flag ordinary life; Guardian must not punish tidying up.  python3 tests/test_mac_check.py
Runs the real scripts on Linux, with stand-ins for the Mac-only commands that write down how they were called."""
import json, os, re, shutil, signal, stat, subprocess, sys, tempfile, time, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; SF = ROOT / "ScanAndFix"

class Check(unittest.TestCase):
    def scan(self, mode="scan", gb=16, plists=(), sites=(), uid=0):
        t = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, t, True); home, b, stick = t / "home", t / "bin", t / "stick"
        for d in (home / "Library/LaunchAgents", home / "Downloads", home / "Desktop", b, stick / "Tools/clamav-db"): d.mkdir(parents=True)
        (stick / "ScanAndFix").symlink_to(SF); (stick / "Tools/clamav-db/main.cvd").write_text("x"); calls = t / "calls"
        def stub(n, body="exit 0"): f = b / n; f.write_text(f'#!/bin/bash\necho "{n} $*" >> "{calls}"\n{body}\n'); f.chmod(0o755)
        for n in ("scutil", "tmutil", "csrutil", "spctl", "fdesetup", "sfltool", "system_profiler", "networksetup", "codesign", "plutil", "ping", "sw_vers"): stub(n)
        stub("diskutil", '[ "$1" = info ] && echo "   SMART Status: Verified"; [ "$1" = verifyVolume ] && echo "appears to be OK"'); stub("taskpolicy", 'shift 2; exec "$@"')
        stub("id", f'case "$1" in -u) echo {uid};; *) echo me;; esac'); stub("codesign", 'echo "code object is not signed at all" >&2'); stub("curl", "exit 1"); stub("dscl", f'echo "NFSHomeDirectory: {home}"')
        stub("sysctl", f'case "$*" in *memsize*) echo {gb * 1073741824};; esac'); stub("clamscan"); (stick / "Tools/Mac/clamav/bin").mkdir(parents=True); shutil.move(b / "clamscan", stick / "Tools/Mac/clamav/bin/clamscan"); stub("python3", f'case "$*" in *extra-sigs*|*scamcheck*) exit 0;; esac; exec {sys.executable} "$@"')
        chrome = home / "Library/Application Support/Google/Chrome/Default"; chrome.mkdir(parents=True)
        (chrome / "Preferences").write_text(json.dumps({"profile": {"content_settings": {"exceptions": {"notifications": {f"https://{s}:443,*": {"setting": 1} for s in sites}}}}}))
        r = subprocess.run(["bash", str(stick / "ScanAndFix" / "Mac - Scan and Fix.command")], env={"PATH": f"{b}:/usr/bin:/bin", "HOME": str(home), "MODE": mode, "UNBRICK_X": "1"},
                           capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60, start_new_session=True)
        return r.stdout, calls.read_text(), home
    def test_it_never_freezes_the_disk_macos_runs_from(self):
        for mode in ("scan", "auto"):
            out, calls, _ = self.scan(mode); self.assertNotIn("verifyVolume", calls); self.assertIn("would freeze the Mac", out); self.assertIn("Done. Report saved", out)
    def test_the_check_scans_a_few_places_gently_and_never_cloud_folders(self):
        out, calls, home = self.scan(); c = next(l for l in calls.splitlines() if l.startswith("clamscan") and "--database" in l)
        self.assertIn("/Downloads", c); self.assertNotIn(" /Applications", c); self.assertNotIn(f" {home} ", c + " "); self.assertIn("Library/CloudStorage", c); self.assertIn("Library/Mobile Documents", c)
        self.assertRegex(calls, r"taskpolicy -c utility \S+/clamscan")
        self.assertIn(" /Applications", next(l for l in self.scan("auto")[1].splitlines() if l.startswith("clamscan") and "--database" in l))
    def test_a_check_never_pops_up_a_password_box(self):
        out, calls, _ = self.scan(uid=501); self.assertNotIn("sfltool", calls); self.assertIn("login items: not checked", out); self.assertNotIn("sudo", calls)
        self.assertIn("sfltool", self.scan(uid=0)[1])
    def test_a_mac_with_little_memory_is_spared_the_scanner(self):
        out, calls, _ = self.scan(gb=4); self.assertNotIn("--database", calls); self.assertIn("standstill", out)
    def test_ordinary_sites_are_neither_flagged_nor_listed(self):
        fine = ["www.bbc.co.uk", "news.google.com", "mail.google.com", "web.whatsapp.com", "security.stackexchange.com", "www.youtube.com", "gift.example.com"]
        out, _, _ = self.scan(sites=fine + ["push-allow-verify.xyz", "robot-captcha.top"]); self.assertIn("2 website(s) that look like scams", out)
        for s in fine: self.assertNotIn(s, out)

class Guardian(unittest.TestCase):
    def run_tripwire(self, act):
        t = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, t, True); home, dest = t / "home", t / "dest"
        for d in ("Documents", "Desktop", "Pictures"): (home / d).mkdir(parents=True)
        (dest / "Reports").mkdir(parents=True); (dest / "ScanAndFix").symlink_to(SF); src = (SF / "tripwire-mac.py").read_text().replace("POLL = 5 ", "POLL = 0.5 ")
        self.assertIn("POLL = 0.5", src); p = t / "tw.py"; p.write_text(src); sys.path.insert(0, str(SF)); import canary
        refs = []
        for folder, (name, maker) in canary.FILES.items(): f = home / folder / name; f.write_bytes(maker(name)); refs.append(f)
        app = subprocess.Popen([sys.executable, "-c", f"import time\nf=open({str(home / 'Documents' / 'my work.txt')!r},'a')\nwhile 1: f.write('x'*200000); f.flush(); f.truncate(0); time.sleep(.02)"]); self.addCleanup(lambda: (app.kill(), app.wait()))
        b = t / "bin"; b.mkdir()       # never let a test touch this computer's network or screen
        for n in ("networksetup", "osascript", "clamscan"): (b / n).write_text(f"#!/bin/sh\necho {n} $* >> {t}/calls\n"); (b / n).chmod(0o755)
        tw = subprocess.Popen([sys.executable, "-u", str(p), str(dest), str(home)], stdout=subprocess.PIPE, text=True, env={**os.environ, "PATH": f"{b}:{os.environ['PATH']}"}); time.sleep(1.5); act(refs); time.sleep(6)
        tw.kill(); out = tw.communicate()[0]; state = Path(f"/proc/{app.pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        return out, state, (t / "calls").read_text() if (t / "calls").exists() else "", app
    def test_deleting_the_odd_files_does_nothing_to_anyone(self):
        out, state, calls, app = self.run_tripwire(lambda refs: [f.unlink() for f in refs])
        self.assertIn("watching 3", out); self.assertIn("was removed", out); self.assertNotIn("ALERT", out); self.assertIn(state, "SR"); self.assertEqual(calls, "")
    def test_scrambling_them_still_freezes_but_never_ends_the_program(self):
        if not shutil.which("lsof"): self.skipTest("needs lsof")
        out, state, calls, app = self.run_tripwire(lambda refs: refs[0].write_bytes(os.urandom(4000)))
        self.assertIn("ALERT", out); self.assertEqual(state, "T", out); self.assertIn("stays frozen", out)
        os.kill(app.pid, signal.SIGCONT); time.sleep(.3); self.assertIsNone(app.poll())
    def test_nobody_is_told_to_open_the_whole_disk_to_python(self):
        for f in ("tripwire-mac.py", "guardian-unix.sh"): self.assertNotRegex((SF / f).read_text(), r"[Gg]ive Full Disk Access to")

if __name__ == "__main__": unittest.main()
