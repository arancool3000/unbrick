#!/usr/bin/env python3
"""Fix assistant answers and the claims in README, Guide/, Guides/fix/ and docs/.  python3 tests/test_audit_claims.py"""
import contextlib, glob, io, os, re, subprocess, sys, unittest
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
    ("asdf qwerty", "Windows", ""), ("my PC won't boot", "Mac", "win-wont-boot"), ("no boot device found", "Windows", "win-wont-boot"),
    # these used to get a confident wrong guide: Wi-Fi for a wet laptop, email for ransomware, the printer for "no boot device found"
    ("I dropped water on my laptop", "Windows", "spill"), ("spilled coffee on the keyboard", "Mac", "spill"), ("my laptop got wet", "Mac", "spill"),
    ("computer is making a clicking noise", "Windows", "disk-failing"), ("hard drive failing", "Windows", "disk-failing"), ("smart warning", "Windows", "disk-failing"),
    ("my files have a strange extension and ask for money", "Windows", "hacked"), ("someone called me from microsoft and I let them in", "Windows", "hacked"),
    ("my email was hacked", "Mac", "hacked"), ("windows defender turned off", "Windows", "hacked"), ("forgot my windows password", "Windows", "which-account"),
    ("bitlocker is asking for a recovery key", "Windows", "which-account"), ("can't open pdf", "Windows", "file-wont-open"), ("word document is corrupt", "Windows", "file-wont-open"),
    ("video won't play", "Mac", "file-wont-open"), ("website won't load", "Windows", "win-no-wifi"), ("website won't load", "Mac", "mac-no-wifi"),
    ("operating system not found", "Windows", "win-wont-boot"), ("screen is upside down", "Windows", "display"), ("update failed 0x80070643", "Windows", "win-update-stuck"),
    ("make my computer faster", "Windows", "win-slow"), ("laptop shuts down when unplugged", "Windows", "battery"), ("fans spin but no display", "Windows", "laptop-dead"),
    ("ubuntu wifi not working", "Windows", ""), ("raspberry pi won't boot", "Windows", ""), ("arduino not found", "Windows", ""), ("lost word document not saved", "Windows", "files-deleted"),
    ("bios update failed and now nothing on screen", "Windows", "bios-update-failed"),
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

    def test_every_answer_is_plain_short_and_ends_with_one_next_step(self):
        for q, *_ in ASK[::4] + [("computer says low memory",), ("clean my disk",), ("gparted",), ("phone won't charge",), ("help",)]:
            b = io.StringIO()
            with contextlib.redirect_stdout(b): F.main([q])
            o = b.getvalue(); lines = o.rstrip().splitlines()
            self.assertTrue(lines[-1].startswith("Next step: "), (q, lines[-1])); self.assertEqual(o.count("Next step: "), 1, q)
            self.assertLess(len(lines), 45, q); self.assertNotRegex(o, r"(?m)^#|\*\*|\.py fetch", q)

    def test_a_wet_laptop_is_told_to_switch_off(self):
        self.assertRegex(self.ask("spilled tea on my laptop").stdout.splitlines()[-1], "switch the computer off now")

    def test_never_offers_a_disk_eraser_nobody_asked_for(self):
        for q in ("computer says low memory", "disk problem", "low level noise", "format"):
            b = io.StringIO()
            with contextlib.redirect_stdout(b): F.main([q])
            self.assertNotIn("Low Level Format", b.getvalue(), q)

    def test_a_guide_for_the_other_system_says_so(self):
        o = self.ask("no sound").stdout
        if sys.platform.startswith("linux"): self.assertIn("This guide is for Windows", o)
        self.assertNotIn("This guide is for", self.ask("no sound on my windows laptop").stdout)

    def test_ask_claude_without_a_key_still_answers(self):
        o = self.ask("--ai", "no wifi", ANTHROPIC_API_KEY="", UNBRICK_STICK=ROOT).stdout
        self.assertIn("needs your own key", o); self.assertIn("Next step: ", o)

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
            for n in re.findall(r"More tools > ([^,;:.\n(]+(?:\((?:paper|keeping your files)\))?)", t): self.assertIn(n.split(" and press ")[0].strip(), cards.values(), f)

    def test_readme_and_guides_name_tools_and_files_that_exist(self):
        cards = self.cards(); names = {n.lower() for n in cards.values()}
        for f in [os.path.join(ROOT, "README.md"), os.path.join(ROOT, "docs", "index.html")] + glob.glob(os.path.join(ROOT, "Guide", "*.md")):
            with open(f, encoding="utf-8") as h: t = h.read().replace("&gt;", ">").replace("\n", " ")
            for n in re.findall(r"More tools(?:\*\*)? > ([^,;:.*<\n]+)", t):   # "More tools > Disk health", however the sentence goes on
                self.assertTrue(any(n.strip().lower().startswith(c) for c in names), f + ": More tools > " + n)
            for n in re.findall(r"ScanAndFix/([\w./-]+\.(?:py|sh|ps1))", t): self.assertTrue(os.path.isfile(os.path.join(ROOT, "ScanAndFix", n)), f + ": " + n)

    def test_every_mac_is_sent_to_an_app_that_runs_on_it(self):
        # Unbrick-Mac.zip is built for Apple silicon only: an Intel Mac refuses it
        for f in ("README.md", "Guide/Phone.md", "docs/index.html"):
            with open(os.path.join(ROOT, f), encoding="utf-8") as h: t = h.read()
            self.assertIn("Unbrick-Mac.zip", t, f); self.assertIn("Unbrick-mac-intel.zip", t, f)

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
            for l, a in re.findall(r"\]\(([^)#\s]*)#([^)\s]+)\)", t):   # to a heading, in this page or another
                if l.startswith("http"): continue
                with open(os.path.join(os.path.dirname(f), unquote(l)) if l else f, encoding="utf-8") as h: heads = re.findall(r"^#+ (.*)$", h.read(), re.M)
                self.assertIn(a, [re.sub(r"[^\w\- ]", "", x.lower()).replace(" ", "-") for x in heads], f)
        with open(os.path.join(ROOT, "docs", "index.html"), encoding="utf-8") as h: t = h.read()
        self.assertEqual([x for x in re.findall(r'href="#([^"]+)"', t) if 'id="%s"' % x not in t], [])


if __name__ == "__main__": unittest.main()
