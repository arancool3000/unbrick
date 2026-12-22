"""community.py against a local fake server (127.0.0.1 only; nothing leaves this computer).
    python3 -m unittest discover -s tests-community -v
Uses the real ScanAndFix/redact.py when it is next to community.py, otherwise tests-community/stub/redact.py.
"""
import base64
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
SCAN = os.path.join(os.path.dirname(HERE), "ScanAndFix")
sys.path.insert(0, SCAN)
sys.path.insert(0, HERE)
if not os.path.exists(os.path.join(SCAN, "redact.py")):
    sys.path.append(os.path.join(HERE, "stub"))
import community  # noqa: E402
import ed25519_sign_testonly as signer  # noqa: E402

SECRET = hashlib.sha256(b"unbrick community test key - not a real key").digest()
PUB = signer.public_key(SECRET).hex()
OTHER = hashlib.sha256(b"someone else").digest()
LAB = b"harmless lab sample: not malware\n"        # what the "quarantined" file contained
LAB_SHA = hashlib.sha256(LAB).hexdigest()
LINE = re.compile(r"^\d\d:\d\d:\d\d ")


def signed_doc(entries, serial, key=SECRET, tamper=False):
    hsb = "".join("%s:%d:Unbrick.Community.%d\n" % (e["sha256"], e["size"], e["id"]) for e in entries)
    payload = json.dumps({"format": community.FORMAT, "serial": serial, "generated": "2026-12-20T06:17:00.000Z",
                          "count": len(entries), "entries": entries, "hsb": hsb}).encode()
    sig = signer.sign(key, payload)
    if tamper:
        payload = payload.replace(b'"size": 33', b'"size": 34').replace(b":33:", b":34:")
    return json.dumps({"format": community.FORMAT, "payload": base64.b64encode(payload).decode(),
                       "signature": base64.b64encode(sig).decode()}).encode()


class Fake(BaseHTTPRequestHandler):
    routes = {}       # path -> (status, body bytes)
    posted = []
    gets = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        Fake.gets.append(self.path)
        status, body = Fake.routes.get(self.path.split("?")[0], (404, b'{"error":"no such endpoint"}'))
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        Fake.posted.append((self.path, self.rfile.read(n), self.headers.get("Content-Type")))
        status, body = Fake.routes.get("POST " + self.path, (200, b'{"ok":true}'))
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body)


REPORT = """Unbrick Scan & Fix report for lab-laptop
WARNING systemd-resolved.service failed to start (crash loop)
dpkg: error processing package coreutils (--configure): segfault in /usr/bin/ls
Signed in as alice, files in /home/alice/Documents checked
  FOUND: Unix.Test.LabSample-1 in /home/alice/Downloads/alice-tax-return-2025.pdf.exe
    analysis: ASCII text
    size 33 bytes, SHA256 {sha}
    locked in quarantine: Quarantine/{short}.zip
  FOUND: Unbrick.Community.12 in /home/alice/Downloads/other.bin
    size 99 bytes, SHA256 {sha2}
    locked in quarantine: Quarantine/{short2}.zip
  FOUND: Unix.Test.NotQuarantined in /tmp/x
    size 5 bytes, SHA256 {sha3}
    (scan only: left in place)
FIXED coreutils reinstalled
"""


class ClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % cls.srv.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        Fake.routes, Fake.posted, Fake.gets = {}, [], []
        self.stick = tempfile.mkdtemp(prefix="unbrick-stick-")
        for d in ("Quarantine", "Reports", "Learned", "Tools/clamav-db"):
            os.makedirs(os.path.join(self.stick, d))
        sha2, sha3 = hashlib.sha256(b"two").hexdigest(), hashlib.sha256(b"three").hexdigest()
        for h, data in ((LAB_SHA, LAB), (sha2, b"two")):
            with zipfile.ZipFile(os.path.join(self.stick, "Quarantine", h[:16] + ".zip"), "w") as z:
                z.writestr("sample.bin", data)
        self.report = os.path.join(self.stick, "Reports", "scan.txt")
        with open(self.report, "w") as f:
            f.write(REPORT.format(sha=LAB_SHA.upper(), short=LAB_SHA[:16], sha2=sha2, short2=sha2[:16], sha3=sha3))
        with open(os.path.join(self.stick, "Learned", "cases.jsonl"), "w") as f:
            f.write(json.dumps({"date": "2026-12-01", "os": "Linux x86_64", "problems": [], "fixed": "yes",
                                "commands": ["sudo apt-get install --reinstall coreutils", "ls /home/alice"],
                                "keys": ["coreutils", "segfault", "configure"]}) + "\n")
            f.write(json.dumps({"fixed": "yes", "commands": ["sudo apt-get install --reinstall coreutils"],
                                "keys": ["coreutils", "segfault", "dpkg"]}) + "\n")
        self.settings(share=True)
        os.environ["UNBRICK_STICK"] = self.stick
        community.PUBLIC_KEYS[:] = [PUB]
        community.DEFAULT_MIRRORS[:] = []
        community.DEFAULT_SERVER = ""   # a test must never reach the live community server

    def tearDown(self):
        shutil.rmtree(self.stick, ignore_errors=True)
        os.environ.pop("UNBRICK_STICK", None)

    def settings(self, **kw):
        d = {"community_url": self.base}
        d.update(kw)
        with open(os.path.join(self.stick, "settings.json"), "w") as f:
            json.dump(d, f)

    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = community.run(list(argv))
        text = out.getvalue()
        self.assertNotIn("Traceback", text)
        return code, text

    # ---------------------------------------------------------- share
    def test_share_off_sends_nothing(self):
        self.settings(share=False)
        code, out = self.run_cli("share", self.report)
        self.assertEqual(code, 0)
        self.assertIn("nothing was sent", out)
        self.assertEqual(Fake.posted, [])

    def test_share_sends_only_redacted_summary_and_fingerprints(self):
        code, out = self.run_cli("share", self.report)
        self.assertEqual(code, 0, out)
        self.assertTrue(LINE.match(out) and " FIXED shared with the community" in out, out)
        self.assertEqual(len(Fake.posted), 1)
        path, raw, ctype = Fake.posted[0]
        self.assertEqual((path, ctype), ("/v1/report", "application/json"))
        self.assertLessEqual(len(raw), 64 * 1024)
        text = raw.decode()
        for private in ("alice", "lab-laptop", "/home", "tax", "Downloads", "Documents", ".pdf"):
            self.assertNotIn(private.lower(), text.lower(), private)
        p = json.loads(text)
        self.assertEqual(sorted(p), ["files", "fixes", "platform", "stick_id", "summary", "v"])
        self.assertRegex(p["stick_id"], r"^[0-9a-f]{32}$")
        # only the really-quarantined file, never the community list's own detection
        self.assertEqual(p["files"], [{"sha256": LAB_SHA, "size": 33, "signature_or_reason": "Unix.Test.LabSample-1"}])
        self.assertIn("coreutils", p["summary"]["keys"])
        self.assertEqual(p["summary"]["found"], 3)
        # the case whose steps mention a home folder is left out; the clean one is sent
        self.assertEqual([f["steps"] for f in p["fixes"]], ["sudo apt-get install --reinstall coreutils"])
        # same anonymous number next time
        self.run_cli("share", self.report)
        self.assertEqual(json.loads(Fake.posted[1][1])["stick_id"], p["stick_id"])

    def test_payload_passes_the_server_rules(self):
        """Run the Worker's own validator (backend/core.js) on what the client builds, if Node is here."""
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        payload, raw = community.build_report(self.stick, self.report)
        core = os.path.join(os.path.dirname(HERE), "backend", "core.js")
        js = ("import(process.argv[1]).then(m => { let s='';process.stdin.on('data',d=>s+=d);"
              "process.stdin.on('end',()=>console.log(m.validateReport(JSON.parse(s)) || 'valid')); })")
        import subprocess
        out = subprocess.run([node, "--input-type=module", "-e", js, core], input=raw, capture_output=True)
        self.assertEqual(out.stdout.decode().strip(), "valid", out.stderr.decode()[-300:])

    def test_show_prints_and_sends_nothing(self):
        self.settings(share=False)
        code, out = self.run_cli("share", self.report, "--show")
        self.assertEqual(code, 0)
        self.assertIn('"stick_id"', out)
        self.assertIn("Nothing was sent", out)
        self.assertEqual(Fake.posted, [])

    def test_missing_privacy_filter_blocks_sharing(self):
        saved = sys.modules.get("redact")
        sys.modules["redact"] = None          # import redact -> ImportError
        try:
            code, out = self.run_cli("share", self.report)
        finally:
            if saved is not None:
                sys.modules["redact"] = saved
            else:
                sys.modules.pop("redact", None)
        self.assertEqual(code, 1)
        self.assertIn("WARNING", out)
        self.assertIn("redact.py", out)
        self.assertEqual(Fake.posted, [])

    def test_server_refusal_is_one_plain_line(self):
        Fake.routes["POST /v1/report"] = (422, b'{"error":"refused: it seems to contain an email address"}')
        code, out = self.run_cli("share", self.report)
        self.assertEqual(code, 1)
        self.assertEqual(len(out.strip().splitlines()), 1)
        self.assertIn("WARNING Not shared: refused", out)

    def test_no_server_configured(self):
        with open(os.path.join(self.stick, "settings.json"), "w") as f:
            json.dump({"share": True}, f)
        code, out = self.run_cli("share", self.report)
        self.assertEqual(code, 1)
        self.assertIn("No community server", out)

    def test_insecure_server_address_refused(self):
        self.settings(share=True, community_url="http://example.com")
        code, out = self.run_cli("share", self.report)
        self.assertEqual(code, 1)
        self.assertEqual(Fake.posted, [])

    # ---------------------------------------------------------- pull
    def hsb(self):
        p = os.path.join(self.stick, "Tools", "community-db", "unbrick-community.hsb")
        if not os.path.exists(p):
            return None
        with open(p) as f:
            return f.read()

    def test_pull_bad_signature_then_good_mirror(self):
        e = [{"id": 1, "sha256": LAB_SHA, "size": 33}, {"id": 2, "sha256": "b" * 64, "size": 7}]
        Fake.routes["/v1/blocklist"] = (200, signed_doc(e, 100, tamper=True))
        Fake.routes["/mirror.json"] = (200, signed_doc(e, 100))
        self.settings(community_mirrors=[self.base + "/mirror.json"])
        code, out = self.run_cli("pull")
        self.assertEqual(code, 0, out)
        self.assertIn("FIXED community blocklist up to date: 2 known-bad", out)
        self.assertEqual(self.hsb(), "%s:33:Unbrick.Community.1\n%s:7:Unbrick.Community.2\n" % (LAB_SHA, "b" * 64))
        with open(os.path.join(self.stick, "Learned", "community.json")) as f:
            self.assertEqual(json.load(f)["serial"], 100)

    def test_pull_picks_newest_valid_copy(self):
        Fake.routes["/v1/blocklist"] = (200, signed_doc([{"id": 1, "sha256": LAB_SHA, "size": 33}], 100))
        Fake.routes["/mirror.json"] = (200, signed_doc([], 200))
        self.settings(community_mirrors=[self.base + "/mirror.json"])
        code, out = self.run_cli("pull")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.hsb(), "")

    def test_pull_only_forged_lists(self):
        Fake.routes["/v1/blocklist"] = (200, signed_doc([{"id": 1, "sha256": LAB_SHA, "size": 33}], 100, key=OTHER))
        code, out = self.run_cli("pull")
        self.assertEqual(code, 1)
        self.assertIn("ALERT", out)
        self.assertIsNone(self.hsb())

    def test_pull_refuses_rollback(self):
        Fake.routes["/v1/blocklist"] = (200, signed_doc([{"id": 1, "sha256": LAB_SHA, "size": 33}], 500))
        self.assertEqual(self.run_cli("pull")[0], 0)
        before = self.hsb()
        Fake.routes["/v1/blocklist"] = (200, signed_doc([], 400))
        code, out = self.run_cli("pull")
        self.assertEqual(code, 1)
        self.assertIn("older than the one this stick already has", out)
        self.assertEqual(self.hsb(), before)

    def test_pull_rejects_hsb_that_differs_from_entries(self):
        entries = [{"id": 1, "sha256": LAB_SHA, "size": 33}]
        payload = json.dumps({"format": community.FORMAT, "serial": 1, "entries": entries,
                              "hsb": "%s:33:Unbrick.Community.1\nffff:1:Evil\n" % LAB_SHA}).encode()
        doc = {"format": community.FORMAT, "payload": base64.b64encode(payload).decode(),
               "signature": base64.b64encode(signer.sign(SECRET, payload)).decode()}
        self.assertIsNone(community.check_blocklist(json.dumps(doc).encode(), [bytes.fromhex(PUB)]))

    def test_pull_offline(self):
        self.settings(community_url="https://127.0.0.1:1")     # nothing listens there
        code, out = self.run_cli("pull")
        self.assertEqual(code, 1)
        self.assertEqual(len(out.strip().splitlines()), 1)
        self.assertIn("Couldn't reach", out)

    def test_pull_without_key(self):
        community.PUBLIC_KEYS[:] = []
        code, out = self.run_cli("pull")
        self.assertEqual(code, 1)
        self.assertIn("signing key", out)
        self.assertEqual(Fake.gets, [])

    # ---------------------------------------------------------- fixes
    def test_fixes(self):
        Fake.routes["/v1/fixes"] = (200, json.dumps({"fixes": [
            {"steps": "sudo apt-get install --reinstall coreutils", "sticks": 14, "fixed": 12, "partly": 1, "matched": 2},
            {"steps": "bad\x1b[31m escape", "sticks": "x", "fixed": 1}]}).encode())
        code, out = self.run_cli("fixes", self.report)
        self.assertEqual(code, 0, out)
        self.assertIn("tried on 14 stick(s), fixed it on 12", out)
        self.assertNotIn("escape", out)
        q = [g for g in Fake.gets if g.startswith("/v1/fixes")][0]
        self.assertIn("coreutils", q)
        self.assertNotIn("alice", q)

    def test_fixes_needs_sharing_on(self):
        self.settings(share=False)
        code, out = self.run_cli("fixes", self.report)
        self.assertEqual(code, 0)
        self.assertEqual(Fake.gets, [])

    def test_every_status_line_is_timestamped(self):
        self.settings(share=False)
        for argv in (["share", self.report], ["pull"], ["bogus"], ["share", "/no/such/report"]):
            _, out = self.run_cli(*argv)
            for line in out.strip().splitlines():
                self.assertRegex(line, LINE, argv)


if __name__ == "__main__":
    unittest.main()
