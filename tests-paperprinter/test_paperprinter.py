#!/usr/bin/env python3
"""Tests for ScanAndFix/paperprinter.py: a fake IPP printer, the chain with faked queues, and the Windows PowerShell parsed by pwsh."""
import os, sys, io, json, struct, shutil, socket, tempfile, threading, subprocess, unittest, contextlib, http.server
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ScanAndFix"))
os.environ["UNBRICK_STICK"] = tempfile.mkdtemp()
import paperprinter as pp

def attr(tag, name, val):
    if isinstance(val, int) and not isinstance(val, bool): v = struct.pack(">i", val)
    elif isinstance(val, bool): v = bytes([val])
    else: v = val.encode()
    return bytes([tag]) + struct.pack(">H", len(name)) + name.encode() + struct.pack(">H", len(v)) + v

def multi(tag, name, vals): return b"".join(attr(tag, name if i == 0 else "", v) for i, v in enumerate(vals))

class FakePrinter(http.server.BaseHTTPRequestHandler):
    """Answers Get-Printer-Attributes like a real laser/inkjet would."""
    reasons = ["media-empty-error", "toner-low-report", "door-open-error"]
    state = 5; seen = []
    def log_message(self, *a): pass
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        maj, mi, op, rid = struct.unpack(">BBHI", body[:8]); FakePrinter.seen.append((self.path, op, body))
        if self.path != "/ipp/print": self.send_response(404); self.end_headers(); return
        out = struct.pack(">BBHI", 1, 1, 0x0000, rid) + b"\x01" + attr(0x47, "attributes-charset", "utf-8") + attr(0x48, "attributes-natural-language", "en")
        out += b"\x04" + attr(0x23, "printer-state", self.state) + multi(0x44, "printer-state-reasons", self.reasons)
        out += attr(0x41, "printer-state-message", "Load paper in Tray 1") + attr(0x41, "printer-make-and-model", "HP LaserJet M404")
        out += multi(0x42, "marker-names", ["Black Toner", "Cyan", "Magenta", "Waste"]) + multi(0x21, "marker-levels", [12, 3, 80, -2])
        out += attr(0x22, "printer-is-accepting-jobs", True) + attr(0x13, "printer-uuid", "") + b"\x03"
        self.send_response(200); self.send_header("Content-Type", "application/ipp"); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)

class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakePrinter); cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
    @classmethod
    def tearDownClass(cls): cls.srv.shutdown()

    def test_request_is_valid_ipp(self):
        b = pp.ipp_request("ipp://x/ipp/print")
        self.assertEqual(b[:4], b"\x01\x01\x00\x0b"); self.assertEqual(b[8], 1); self.assertEqual(b[-1], 3)
        st, at = pp.ipp_parse(b[:8] + b[8:])   # our own request parses with our own parser
        self.assertEqual(at["attributes-charset"], ["utf-8"]); self.assertIn("marker-levels", at["requested-attributes"])

    def test_fake_printer_attributes(self):
        at = pp.ask_printer("127.0.0.1", self.port)
        self.assertEqual(at["printer-state"], [5]); self.assertEqual(at["marker-levels"], [12, 3, 80, -2])
        self.assertEqual(at["printer-state-reasons"], FakePrinter.reasons); self.assertEqual(at["printer-is-accepting-jobs"], [True])
        lines, blocking = pp.describe_printer(at); txt = "\n".join(lines)
        self.assertTrue(blocking)
        for want in ("out of paper", "toner is low", "door or cover is open", "Black Toner: 12% (low", "Cyan: 3% (empty", "Magenta: 80%", "Waste: level unknown", "Load paper in Tray 1", "stopped"):
            self.assertIn(want, txt)
        self.assertEqual(FakePrinter.seen[-1][1], 0x000B)

    def test_ipp_tries_paths(self):
        FakePrinter.seen.clear(); self.assertIsNotNone(pp.ask_printer("127.0.0.1", self.port, "/wrong"))
        self.assertEqual([s[0] for s in FakePrinter.seen][:2], ["/wrong", "/ipp/print"])

    def test_reason_words(self):
        self.assertEqual(pp.explain_reason("media-jam-error")[1], "error")
        self.assertEqual(pp.explain_reason("marker-supply-low-warning")[0], "marker-supply-low")
        self.assertIn("offline", pp.explain_reason("offline-report")[2]); self.assertIn("frobnicate", pp.explain_reason("frobnicate")[2])

    def test_uris(self):
        self.assertEqual(pp.uri_host("ipp://192.168.1.20/ipp/print"), ("network", "192.168.1.20", 631, "/ipp/print"))
        self.assertEqual(pp.uri_host("socket://10.0.0.5")[2], 9100)
        self.assertEqual(pp.uri_host("lpd://10.0.0.5/queue")[:3], ("network", "10.0.0.5", 515))
        self.assertEqual(pp.uri_host("usb://HP/LaserJet?serial=1")[0], "usb")
        self.assertEqual(pp.uri_host("ippusb://EPSON%20WF._ipp._tcp.local./?uuid=x")[0], "usb")
        self.assertEqual(pp.uri_host("dnssd://Phaser%207100N._printer._tcp.local./")[0], "bonjour")

    def test_mdns_parsers_and_match(self):
        f = pp.parse_txt("HP LaserJet M404", "NPI1.local", "192.168.1.77", "631", '"rp=ipp/print" "ty=HP LaserJet M404dn" "UUID=ABCD-1"')
        self.assertEqual((f["rp"], f["uuid"], f["port"]), ("ipp/print", "abcd-1", 631))
        q = {"name": "HP_LaserJet_M404", "model": "HP LaserJet M404 - IPP Everywhere", "uuid": ""}
        self.assertIs(pp.match_discovered(q, [{"name": "Canon", "ty": "Canon MG", "uuid": ""}, f]), f)
        self.assertIsNone(pp.match_discovered({"name": "Brother", "model": "", "uuid": ""}, [f]))

    def test_pdf(self):
        b = pp.test_pdf(); self.assertTrue(b.startswith(b"%PDF-1.4") and b.rstrip().endswith(b"%%EOF"))
        x = int(b.split(b"startxref\n")[1].split()[0]); self.assertEqual(b[x:x + 4], b"xref")
        for i, off in enumerate(b.split(b"xref\n")[1].split(b"\n")[2:7], 1): self.assertTrue(b[int(off[:10]):].startswith(f"{i} 0 obj".encode()))

    def test_chain_ip_changed_and_printer_status(self):
        """Queue points at an old address; mDNS finds the printer at 127.0.0.1 (the fake): scan says FOUND, fix re-adds."""
        q_old = {"name": "Office", "uri": "ipp://127.0.0.9:9/ipp/print", "enabled": True, "accepting": True, "model": "HP LaserJet M404 - IPP Everywhere", "uuid": "", "default": True}
        disc = [{"name": "HP LaserJet M404", "host": "npi.local", "ip": "127.0.0.1", "port": self.port, "rp": "ipp/print", "ty": "HP LaserJet M404dn", "uuid": ""}]
        calls = []
        with mock_env(queues=[dict(q_old)], disc=disc, calls=calls):
            out = capture(lambda: pp.chain(fix=False))
        self.assertIn("changed its address, it's now at 127.0.0.1", out[1]); self.assertIs(out[0], False); self.assertEqual(calls, [])
        with mock_env(queues=[dict(q_old)], disc=disc, calls=calls):
            out = capture(lambda: pp.chain(fix=True))
        self.assertIsNone(out[0]); self.assertTrue(any(c[:3] == ["lpadmin", "-p", "Office"] and "everywhere" in c and f"ipp://127.0.0.1:{self.port}/ipp/print" in c for c in calls), calls)
        bk = json.load(open(os.path.join(pp.SAVE, "last-readd.json")))["backup"]; self.assertEqual(json.load(open(bk))["uri"], q_old["uri"])
        # undo restores the saved uri
        with mock_env(queues=[], disc=[], calls=calls): capture(pp.undo)
        self.assertTrue(any(c[:5] == ["lpadmin", "-p", "Office", "-E", "-v"] and c[5] == q_old["uri"] for c in calls))
        # reachable queue: step 3 reports the fake printer's paper/door/toner
        q_ok = dict(q_old, uri=f"ipp://127.0.0.1:{self.port}/ipp/print")
        with mock_env(queues=[q_ok], disc=[], calls=[]): out = capture(lambda: pp.chain(fix=False))
        self.assertIn("out of paper", out[1]); self.assertIn("Cyan: 3%", out[1]); self.assertIn("driverless", out[1])

    def test_chain_paused_and_stuck(self):
        q = {"name": "Home", "uri": f"ipp://127.0.0.1:{self.port}/ipp/print", "enabled": False, "why": "Paused", "accepting": True, "model": "Brother HL - CUPS driver", "uuid": "", "default": True}
        jobs = [("41", "Home", 3600, "Home-41 alice 1024 Mon"), ("42", "Home", 5, "Home-42 alice 1024 Mon")]
        calls = []
        # out of paper: the document isn't the fault, so it must not be thrown away
        with mock_env(queues=[dict(q)], disc=[], calls=calls, jobs=jobs): out = capture(lambda: pp.chain(fix=True))
        self.assertFalse([c for c in calls if c[0] == "cancel"]); self.assertIn("left alone", out[1]); calls.clear()
        old, FakePrinter.reasons = FakePrinter.reasons, ["none"]; self.addCleanup(setattr, FakePrinter, "reasons", old)
        FakePrinter.state = 3; self.addCleanup(setattr, FakePrinter, "state", 5)
        with mock_env(queues=[q], disc=[], calls=calls, jobs=jobs): out = capture(lambda: pp.chain(fix=True))
        self.assertIn(["cancel", "Home-41"], calls); self.assertNotIn(["cancel", "Home-42"], calls)
        self.assertIn(["cupsenable", "Home"], calls); self.assertIn("maker's driver", out[1])
        self.assertIn("Home-41", open(os.path.join(pp.SAVE, "cleared-jobs.txt")).read())

    def test_windows_powershell_parses(self):
        pw = shutil.which("pwsh")
        if not pw: self.skipTest("pwsh not installed")
        scripts = {"state": pp.PS_STATE, "ports": pp.PS_PORTS, **pp.PS_FIX}
        d = tempfile.mkdtemp()
        for k, s in scripts.items(): open(os.path.join(d, k + ".ps1"), "w").write(s)
        chk = ("$bad=0; Get-ChildItem '%s' -Filter *.ps1 | ForEach-Object { $t=$null; $e=$null; "
               "[void][System.Management.Automation.Language.Parser]::ParseFile($_.FullName,[ref]$t,[ref]$e); "
               "if ($e.Count) { $bad++; Write-Output ($_.Name + ': ' + ($e | ForEach-Object Message) -join '; ') } }; exit $bad") % d
        r = subprocess.run([pw, "-NoProfile", "-Command", chk], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for s in scripts.values(): self.assertNotIn("{q", s)          # names travel in env vars, never pasted into the script

    def test_windows_state_parsing(self):
        fake = {"Default": "HP", "Spooler": "Running", "SpoolFiles": 0, "OldSpoolFiles": 0, "Printers": [
            {"Name": "HP", "Driver": "HP Universal Printing PCL 6", "Port": "IP_192.168.1.30", "Status": "Paused", "Host": "192.168.1.30", "PortDesc": "Standard TCP/IP Port", "Default": True, "Type": "Local", "Jobs": {"Id": 3, "Doc": "letter.docx", "Status": "Error, Printing", "Submitted": "2020-01-01T10:00:00.0000000+00:00"}},
            {"Name": "Microsoft Print to PDF", "Driver": "Microsoft Print To PDF", "Port": "PORTPROMPT:", "Status": "Normal", "Host": "", "PortDesc": "", "Default": False, "Type": "Local", "Jobs": []},
            {"Name": "Canon", "Driver": "Microsoft IPP Class Driver", "Port": "http://192.168.1.31:631/ipp/print", "Status": "Normal", "Host": "", "PortDesc": "", "Default": False, "Type": "Local", "Jobs": []}]}
        old = pp.ps_json; pp.ps_json = lambda s, e=None: fake
        try: qs, j = pp.win_state()
        finally: pp.ps_json = old
        self.assertEqual((qs[0]["kind"], qs[0]["host"], qs[0]["enabled"]), ("network", "192.168.1.30", False)); self.assertTrue(qs[1]["virtual"])
        self.assertEqual((qs[2]["host"], qs[2]["path"]), ("192.168.1.31", "/ipp/print")); self.assertGreater(pp.age_s(qs[0]["jobs"][0]["Submitted"]), 600)

@contextlib.contextmanager
def mock_env(queues, disc, calls, jobs=()):
    saved = {k: getattr(pp, k) for k in ("cups_queues", "cups_running", "browse_mdns", "cups_jobs", "ok_run", "run", "OS", "shutil")}
    default = next((q["name"] for q in queues if q.get("default")), None)
    def fake_ok(cmd, t=30): calls.append(cmd); return True
    def fake_run(cmd, t=15, env=None):
        calls.append(cmd)
        return "request id is X-1" if cmd[0] == "lp" else ""
    class SH:
        which = staticmethod(lambda n: "/usr/bin/" + n); copyfile = staticmethod(shutil.copyfile)
    pp.cups_queues = lambda: ([dict(q) for q in queues], default); pp.cups_running = lambda: True; pp.browse_mdns = lambda secs=4: disc
    pp.cups_jobs = lambda: list(jobs); pp.ok_run = fake_ok; pp.run = fake_run; pp.OS = "Linux"; pp.shutil = SH
    try: yield
    finally:
        for k, v in saved.items(): setattr(pp, k, v)

def capture(fn):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf): r = fn()
    return r, buf.getvalue()

if __name__ == "__main__": unittest.main(verbosity=2)
