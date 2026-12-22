#!/usr/bin/env python3
"""Fix assistant answers and the claims in README, Guide/, Guides/fix/ and docs/.  python3 tests/test_audit_claims.py"""
import glob, os, re, subprocess, sys, unittest
from urllib.parse import unquote

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(ROOT, "ScanAndFix"))
import fixhelper as F

ASK = [  # question, computer asked from, guides that would be a good first answer ("" = says it has no guide)
    ("my mac is slow", None, "mac-slow"), ("phone won't charge", None, ""), ("wifi keeps dropping", "Windows", "win-no-wifi"),
    ("wifi keeps dropping", "Mac", "mac-no-wifi"), ("my iphone won't turn on", None, ""), ("iphone stuck on apple logo", "Mac", ""),
    ("ipad is disabled", "Windows", ""), ("samsung phone keeps restarting", "Mac", "phone-bootloop"), ("android stuck on logo", "Windows", "phone-bootloop"),
    ("laptop won't turn on", "Windows", "laptop-dead"), ("laptop won't charge", "Windows", "battery"), ("battery dies really fast", "Mac", "battery"),
    ("computer is really slow", "Windows", "win-slow"), ("no sound", "Windows", "win-no-sound"), ("no sound on my macbook", "Windows", "mac-no-sound"),
    ("printer won't print", "Windows", "printer"), ("printer says offline", "Mac", "printer"), ("blue screen of death", "Windows", "win-bsod"),
    ("my pc keeps restarting", "Windows", "win-wont-boot random-shutdown"), ("mac stuck on apple logo", None, "mac-apple-logo"),
    ("question mark folder on my mac", None, "mac-question-folder"), ("I deleted my photos by accident", "Windows", "files-deleted"),
    ("usb stick not showing up", "Windows", "external-drive"), ("c drive is full", "Windows", "win-disk-full"),
    ("mac says disk almost full", None, "mac-disk-full"), ("windows update stuck", None, "win-update-stuck"),
    ("I think I've been hacked", "Windows", "hacked"), ("pop ups everywhere", "Windows", "adware"), ("google search goes to yahoo", "Windows", "browser-hijack"),
    ("airpods won't connect to my laptop", "Mac", "bluetooth"), ("keyboard types wrong letters", "Windows", "keyboard-trackpad"),
    ("webcam doesn't work on zoom", "Windows", "camera-mic"), ("external monitor not detected", "Windows", "display"),
    ("my laptop gets really hot", "Windows", "overheating"), ("fan is so loud", "Windows", "overheating"), ("word keeps crashing", "Windows", "frozen-app"),
    ("program not responding", "Windows", "frozen-app"), ("outlook won't send email", "Windows", "email"), ("clock is wrong", "Windows", "time-clock"),
    ("access denied when I open a folder", "Windows", "permissions"), ("tv keeps restarting", "Mac", "tv-bootloop"), ("ps5 won't start", "Mac", "console-wont-start"),
    ("projector says no signal", "Windows", "projector"), ("start menu not working", "Windows", "win-start-search"),
    ("black screen after I log in", "Windows", "win-black-after-login"), ("usb stick needs formatting", "Windows", "format-drive"),
    ("time machine failed", "Mac", "time-machine"), ("app can't be opened because it is damaged", "Mac", "mac-app-wont-open"),
    ("wifi works on my phone but not on my laptop", "Windows", "win-no-wifi"), ("can't get past the login screen on my mac", None, "mac-login-loop"),
    ("onedrive won't sync", "Windows", "cloud-sync"), ("touchpad stopped working", "Windows", "keyboard-trackpad"),
    ("pc turns off by itself", "Windows", "random-shutdown overheating"), ("kindle frozen", "Windows", ""), ("car engine light is on", "Windows", ""),
    ("no internet", "Mac", "mac-no-wifi"), ("computer won't start", "Windows", "win-wont-boot laptop-dead"), ("activate windows message", None, "activation"),
    ("asdf qwerty", "Windows", ""), ("bios update failed and now nothing on screen", "Windows", "bios-update-failed"),
]


class Search(unittest.TestCase):
    def test_ordinary_questions(self):
        docs = F.load(); bad = []
        for q, hint, want in ASK:
            r = [(s, d["id"]) for s, d in F.rank(q, docs, hint) if s >= F.SURE]
            top = r[0][1] if r else ""
            if top not in (want.split() or [""]): bad.append((q, hint, want, [(round(s, 1), i) for s, i in r[:3]]))
        self.assertEqual(bad, [], "\n" + "\n".join(map(str, bad)))

    def ask(self, *a, **env):
        r = subprocess.run([sys.executable, os.path.join(ROOT, "ScanAndFix", "fixhelper.py"), *a], capture_output=True, text=True, encoding="utf-8",
                           env={**os.environ, "PYTHONIOENCODING": "utf-8", "UNBRICK_STICK": ROOT, **env}, timeout=30)
        self.assertNotIn("Traceback", r.stderr); return r

    def test_iphone_gets_iphone_tools_and_no_laptop_guide(self):
        o = self.ask("my iphone won't turn on").stdout
        self.assertIn("iPhone and iPad restore", o); self.assertNotIn("Best match", o); self.assertNotIn("Laptop", o)

    def test_nonsense_shows_no_guide(self):
        o = self.ask("asdf qwerty").stdout
        self.assertIn("Not sure", o); self.assertNotIn("Best match", o)

    def test_odd_arguments_and_screens(self):
        self.assertEqual(self.ask("--top", "x", "no wifi").returncode, 2)
        self.assertEqual(self.ask("car won't start", PYTHONIOENCODING="ascii").returncode, 0)


class Claims(unittest.TestCase):
    def cards(self):
        with open(os.path.join(ROOT, "ScanAndFix", "gui.html"), encoding="utf-8") as f:
            return {i: n.replace("\\'", "'") for i, n in re.findall(r"^\s*\['([a-z0-9_]+)','((?:[^'\\]|\\.)*)','", f.read(), re.M)}

    def test_guides_name_tools_that_exist(self):
        cards = self.cards(); self.assertGreater(len(cards), 50)
        for f in glob.glob(os.path.join(ROOT, "Guides", "fix", "*.md")):
            with open(f, encoding="utf-8") as h: t = h.read()
            for i in re.search(r"^tool: (.*)$", t, re.M).group(1).split(", "): self.assertIn(i, cards, f)
            for n in re.findall(r"More tools > ([^,;:.\n(]+(?:\((?:paper|keeping your files)\))?)", t): self.assertIn(n.strip(), cards.values(), f)

    def test_generated_guides_are_current(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            subprocess.run([sys.executable, os.path.join(ROOT, "Guides", "fix", "_make_guides.py"), d], check=True, capture_output=True)
            for n in os.listdir(d):
                with open(os.path.join(d, n), encoding="utf-8") as a, open(os.path.join(ROOT, "Guides", "fix", n), encoding="utf-8") as b: self.assertEqual(a.read(), b.read(), n)

    def test_links_go_somewhere(self):
        for f in [os.path.join(ROOT, "README.md")] + glob.glob(os.path.join(ROOT, "Guide", "*.md")) + glob.glob(os.path.join(ROOT, "Guides", "fix", "*.md")):
            with open(f, encoding="utf-8") as h: t = h.read()
            for l in re.findall(r"\]\(([^)#\s]+)[^)]*\)", t):
                if not l.startswith("http"): self.assertTrue(os.path.exists(os.path.join(os.path.dirname(f), unquote(l))), f + " -> " + l)
        with open(os.path.join(ROOT, "docs", "index.html"), encoding="utf-8") as h: t = h.read()
        self.assertEqual([x for x in re.findall(r'href="#([^"]+)"', t) if 'id="%s"' % x not in t], [])


if __name__ == "__main__": unittest.main()
