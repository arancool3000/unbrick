#!/usr/bin/env python3
"""Network, scam check and browser repairs must leave deliberate settings alone and never claim a fix that didn't happen.
python3 tests/test_audit_network.py"""
import contextlib, importlib.util, io, json, os, shutil, stat, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent; SF = ROOT / "ScanAndFix"; APPS = SF / "fixers/apps"
sys.path[:0] = [str(SF), str(APPS)]
import browsers, netdoctor, netdrivers, netguard, scamcheck

def out_of(fn, *a):
    o = io.StringIO()
    with contextlib.redirect_stdout(o): r = fn(*a)
    return r, o.getvalue()

class Tmp(unittest.TestCase):
    def setUp(self): self.d = tempfile.mkdtemp(prefix="unbrick net é "); self.addCleanup(shutil.rmtree, self.d, True)

class Scam(Tmp):
    def setUp(self):
        super().setUp(); scamcheck.found = scamcheck.unchecked = 0
        for k, v in (("UNDO", self.d), ("STAMP", "20260101-000000")): p = mock.patch.object(scamcheck, k, v); p.start(); self.addCleanup(p.stop)
    def hosts(self, text):
        saved = io.StringIO(); saved.close = lambda: None
        def fake(p, mode="r", **kw): return saved if "w" in mode else io.StringIO(saved.getvalue() or text)
        with mock.patch.object(scamcheck, "open", fake, create=True), mock.patch.object(scamcheck, "backup"), mock.patch.object(scamcheck, "MODE", "auto"): return out_of(scamcheck.hosts)[1], saved.getvalue()
    def test_deliberate_hosts_lines_stay(self):
        o, saved = self.hosts("fe00::0 ip6-localnet\nff02::1 ip6-allnodes\n192.168.1.5 nas\n172.17.0.1 host.docker.internal\n216.239.38.120 www.google.com\n0.0.0.0 analytics.ff.avast.com\n")
        self.assertNotIn("WARNING", o); self.assertEqual(saved, "")
    def test_hijack_still_removed_and_checked(self):
        o, saved = self.hosts("# café\n6.6.6.6 mybank.com\n0.0.0.0 update.avast.com\n192.168.1.9 www.paypal.com\n10.0.0.2 nas\n")
        self.assertEqual(o.count("WARNING"), 3); self.assertEqual(saved, "# café\n10.0.0.2 nas\n"); self.assertIn("FIXED", o)
    def test_real_file_round_trip_with_undo(self):
        h = os.path.join(self.d, "hosts"); raw = b"# caf\xe9\n6.6.6.6 bank.com\n"; Path(h).write_bytes(raw); ro = open
        with mock.patch.object(scamcheck, "open", lambda p, *a, **k: ro(h if p == "/etc/hosts" else p, *a, **k), create=True), mock.patch.object(scamcheck, "backup", lambda p: None), \
             mock.patch.object(scamcheck, "MODE", "auto"), mock.patch.object(scamcheck, "OS", "Linux"): out_of(scamcheck.hosts)
        self.assertEqual(Path(h).read_bytes(), b"# caf\xe9\n")
    def test_remote_tools_only_reported(self):
        calls = []
        def run(cmd, timeout=20): calls.append(cmd); return "teamviewerd.service enabled enabled\nlateral.service enabled\n"
        with mock.patch.object(scamcheck, "run", run), mock.patch.object(scamcheck, "OS", "Linux"), mock.patch.object(scamcheck, "MODE", "auto"): _, o = out_of(scamcheck.remote_tools)
        self.assertIn("TeamViewer", o); self.assertNotIn("Atera", o); self.assertFalse([c for c in calls if "disable" in c])
    def test_mac_company_proxy_kept_dead_local_proxy_off_and_undone(self):
        on = {"Office": True, "Wi-Fi": True}; host = {"Office": "proxy.work.example", "Wi-Fi": "127.0.0.1"}
        def run(cmd, timeout=20):
            if cmd[1] == "-listallnetworkservices": return "note\nOffice\nWi-Fi\n"
            if cmd[1] == "-setwebproxystate": on[cmd[2]] = cmd[3] == "on"; return ""
            return f"Enabled: {'Yes' if on[cmd[2]] else 'No'}\nServer: {host[cmd[2]]}\nPort: 1\n" if cmd[1] == "-getwebproxy" else "Enabled: No\n"
        with mock.patch.object(scamcheck, "run", run), mock.patch.object(scamcheck, "OS", "Darwin"), mock.patch.object(scamcheck, "MODE", "auto"):
            _, o = out_of(scamcheck.proxy); self.assertEqual(on, {"Office": True, "Wi-Fi": False}); self.assertEqual(o.count("FIXED"), 1)
            out_of(scamcheck.undo); self.assertTrue(on["Wi-Fi"])
    def test_undo_twice_reaches_the_newest_run_not_an_undone_one(self):
        for n, t in (("undone-20260101-000000", "old"), ("20260102-000000", "new")):
            os.makedirs(os.path.join(self.d, n)); p = os.path.join(self.d, "target")
            Path(self.d, n, p.replace("/", "__")).write_text(t); Path(self.d, n, "files.json").write_text(json.dumps(p) + "\n")
        out_of(scamcheck.undo); self.assertEqual(Path(self.d, "target").read_text(), "new")
    def test_undo_keeps_service_names_with_spaces(self):
        os.makedirs(os.path.join(self.d, "20260102-000000")); Path(self.d, "20260102-000000", "services.txt").write_text("ScreenConnect Client (ab)|Manual|Stopped\n"); calls = []
        with mock.patch.object(scamcheck, "run", lambda c, timeout=20: calls.append(c[-1]) or "Manual\n"): _, o = out_of(scamcheck.undo)
        self.assertEqual(len(calls), 1); self.assertIn("'ScreenConnect Client (ab)' -StartupType Manual", calls[0]); self.assertNotIn("Start-Service", calls[0]); self.assertIn("FIXED", o)
    def test_defender_not_admin_other_antivirus_and_failure(self):
        for reply, bad in (({"ex": ["N/A: Must be an administrator to view exclusions"], "rt": True, "av": []}, 0), ({"ex": [], "rt": False, "av": ["Norton 360"]}, 0), ({"ex": [], "rt": False, "av": []}, 1)):
            scamcheck.found = 0
            with mock.patch.object(scamcheck, "run", lambda *a, r=reply: json.dumps(r)), mock.patch.object(scamcheck, "OS", "Windows"): _, o = out_of(scamcheck.defender)
            self.assertEqual(scamcheck.found, bad, o)
        with mock.patch.object(scamcheck, "run", lambda *a: ""), mock.patch.object(scamcheck, "OS", "Windows"): _, o = out_of(scamcheck.defender)
        self.assertNotIn("is on", o); self.assertNotIn("normal", o)
    def test_long_lists_are_cut(self):
        with mock.patch.object(scamcheck, "run", lambda *a: json.dumps({"ex": [f"C:\\dev{i}" for i in range(500)], "rt": True})), mock.patch.object(scamcheck, "OS", "Windows"): _, o = out_of(scamcheck.defender)
        self.assertLess(len(o.splitlines()), 14); self.assertIn("490 more", o)

class Doctor(unittest.TestCase):
    def go(self, web="", direct=False, route=("eth0", "10.0.0.1"), ip="10.0.0.5", ping=False, mode="auto", then=None):
        did = []; state = {"web": web, "direct": direct}
        def act(name):
            def f(*a): did.append(name); state.update(then or {})
            return f
        class R:
            def read(self, n): return state["web"].encode()
        def urlopen(*a, **k):
            if not state["web"]: raise OSError("no")
            return R()
        netdoctor.TRIED.clear()
        with mock.patch.multiple(netdoctor, OS="Linux", MODE=mode, default_iface_and_gw=lambda: route, my_ip=lambda i: ip, ping=lambda h: ping, tcp=lambda *a: state["direct"], renew=act("renew"),
                                 restart_adapter=act("restart"), flush_dns=act("flush"), clock_skew=lambda: 0 if state["web"] else None), \
             mock.patch.object(netdoctor.urllib.request, "urlopen", urlopen), mock.patch.object(netdoctor.socket, "getaddrinfo", lambda *a: []):
            rc, o = out_of(netdoctor.main)
        return rc, o, did
    def test_vpn_and_company_proxy_are_not_broken_or_touched(self):
        for kw in ({"route": ("tun0", None), "ip": ""}, {}, {"route": (None, None)}):
            rc, o, did = self.go(web="Success", **kw); self.assertEqual((rc, did), (0, []), o); self.assertNotIn("BROKEN", o)
    def test_dead_vpn_is_named_not_restarted(self):
        rc, o, did = self.go(route=("tun0", None)); self.assertEqual((rc, did), (1, [])); self.assertIn("VPN", o)
    def test_login_page_does_not_restart_the_adapter(self):
        rc, o, did = self.go(web="<html>Welcome to the hotel"); self.assertEqual((rc, did), (1, [])); self.assertIn("login page", o)
    def test_fixed_only_when_it_works_again(self):
        rc, o, did = self.go(ping=True); self.assertEqual(rc, 1); self.assertNotIn("FIXED", o)
        rc, o, did = self.go(ping=True, then={"web": "Success", "direct": True}); self.assertEqual((rc, did), (0, ["restart"])); self.assertEqual(o.count("FIXED"), 1)
    def test_no_website_is_not_all_good(self):
        rc, o, _ = self.go(direct=True, ping=True, mode="scan"); self.assertEqual(rc, 1); self.assertNotIn("The internet works from", o)
    def test_missing_ping_does_not_crash(self):
        with mock.patch.object(netdoctor.subprocess, "run", side_effect=FileNotFoundError): self.assertFalse(netdoctor.ping("10.0.0.1"))

class Drivers(unittest.TestCase):
    def go(self, found, online=False):
        with mock.patch.multiple(netdrivers, OS="Windows", FAKE=None, unpack_cabs=lambda: None, load_index=lambda: {"x": []}, devices=lambda: found, online=lambda: online): return out_of(netdrivers.main)
    def test_failed_question_is_not_no_chip(self):
        rc, o = self.go(None); self.assertEqual(rc, 1); self.assertNotIn("can't see any", o)
    def test_adapter_switched_off_on_purpose(self):
        rc, o = self.go([{"id": "a", "name": "Realtek Wireless", "cls": "Net", "code": 22, "hw": []}]); self.assertEqual(rc, 0); self.assertIn("switched off in Device Manager", o); self.assertNotIn("PROBLEM", o)
    def test_devices_without_ids(self):
        with mock.patch.multiple(netdrivers, FAKE=None, ps=lambda *a: '{"id":"PCI\\\\x","name":null,"cls":"","code":28,"hw":[null]}\r\nDONE\r\n'): d = netdrivers.devices()
        self.assertEqual(d[0]["hw"], []); netdrivers.match(d[0], {}); netdrivers.describe(d[0])
        with mock.patch.multiple(netdrivers, FAKE=None, ps=lambda *a: ""): self.assertIsNone(netdrivers.devices())

class Guard(Tmp):
    def pk(self, files):
        p = netguard.Packages.__new__(netguard.Packages); p.files, p.sums, p.rpm, p.cache = set(files), {}, None, {}; return p
    def test_program_updated_while_running_is_known(self):
        exe = os.path.realpath(sys.executable)
        with mock.patch.object(netguard, "TEMP_DIRS", ("/nowhere/",)):
            self.assertIsNone(self.pk([exe]).why_unknown(exe + " (deleted)")); self.assertIsNotNone(self.pk(["/x"]).why_unknown(exe + " (deleted)")); self.assertIsNotNone(self.pk([exe]).why_unknown("/usr/bin/gone-x (deleted)"))
    def test_no_package_list(self): self.assertIsNone(self.pk([]).why_unknown(os.path.realpath("/bin/sh")))
    def test_odd_name(self): netguard.scrub("bad \udcff name").encode()

class Browsers(Tmp):
    def profile(self, prefs):
        p = os.path.join(self.d, "home", {"Darwin": "Library/Application Support/Google/Chrome"}.get(browsers.SYSTEM, ".config/google-chrome"), "Default"); os.makedirs(p)
        Path(p, "Preferences").write_text(json.dumps(prefs)); Path(p, "Bookmarks").write_text("{}"); return p
    def fix(self, procs):
        browsers.COUNTS.update(found=0, fixed=0, left=0); it = iter(procs)
        with mock.patch.object(browsers, "running_processes", lambda: next(it)), mock.patch.object(browsers, "policy_files", lambda: []):
            return out_of(browsers.main, ["fix", "--run-dir", os.path.join(self.d, "run"), "--home", os.path.join(self.d, "home"), "--managed", "no"])[1]
    def engine(self, url): return {"default_search_provider_data": {"template_url_data": {"url": url}}}
    def test_own_search_engine_and_home_page_never_reset(self):
        p = self.profile({**self.engine("https://search.myschool.example/?q={searchTerms}"), "homepage": "https://www.researchgate.net/", "homepage_is_newtabpage": False}); o = self.fix([set()] * 3)
        self.assertTrue(os.path.exists(p + "/Preferences")); self.assertNotIn("FOUND", o); self.assertIn("If you didn't choose it", o)      # said, never reset
    BAD = "http://search.searchmarquis.example/?q="
    def test_known_hijacker_is_reset(self):
        p = self.profile(self.engine(self.BAD)); o = self.fix([set()] * 3); self.assertFalse(os.path.exists(p + "/Preferences")); self.assertTrue(os.path.exists(p + "/Bookmarks")); self.assertIn("FIXED", o)
    def test_unknown_process_list_or_opened_during_backup(self):
        p = self.profile(self.engine(self.BAD))
        for procs in ([None] * 3, [set(), {"chrome"}, {"chrome"}]): self.fix(procs); self.assertTrue(os.path.exists(p + "/Preferences"))
    def test_firefox_esr_counts_as_open(self):
        src = (APPS / "browsers.py").read_text(); self.assertIn('"firefox-esr"', src); self.assertTrue(browsers.is_running({"chromium-browse"}, ("chromium-browser",)))
    def test_commented_user_js_is_not_damage(self):
        f = os.path.join(self.d, "user.js"); Path(f).write_text('/* my own\n line two\n line three\n line four\n line five\n***/\nuser_pref("a.b", true); // why\n/** one **/\nuser_pref("c", 1);\n')
        self.assertEqual(browsers.parse_prefs(f), ({"a.b": True, "c": 1}, "ok", 0))

@unittest.skipUnless(sys.platform.startswith("linux"), "Linux script")
class AppsLinux(Tmp):
    def sh(self, *args, **stubs):
        b = Path(self.d, "bin"); b.mkdir(exist_ok=True)
        for n, body in stubs.items(): (b / n).write_text("#!/bin/bash\n" + body + "\n"); (b / n).chmod(0o755)
        return subprocess.run(["bash", str(APPS / "apps-linux.sh"), *args], capture_output=True, text=True, timeout=25,
                              env={**os.environ, "PATH": f"{b}:{os.environ['PATH']}", "UNBRICK_STICK": self.d, "APPS_DESKTOP_UIDS": str(os.getuid())}).stdout
    def proxy(self, host): return f'case "$*" in *mode*) echo "\'manual\'";; *host*) echo "\'{host}\'";; *port*) echo 9;; esac'
    def test_far_proxy_left_alone_and_never_run_as_a_command(self):
        o = self.sh("scan", "--only", "proxy", "--no-report", gsettings=self.proxy(f"x;touch {self.d.split(' ')[0]}-pwned;")); self.assertFalse(os.path.exists(self.d.split(" ")[0] + "-pwned"))
        o = self.sh("scan", "--only", "proxy", "--no-report", gsettings=self.proxy("proxy.work.invalid")); self.assertIn("left alone", o); self.assertNotIn("FOUND", o)
        o = self.sh("scan", "--only", "proxy", "--no-report", gsettings=self.proxy("127.0.0.1")); self.assertIn("FOUND proxy", o)
    @unittest.skipUnless(os.getuid() == 0, "undo needs root")
    def test_undo_waits_for_the_browser_to_close(self):
        run = Path(self.d, "Quarantine/apps/linux-20260101-000000"); (run / "files/1").mkdir(parents=True); (run / "files/1/Preferences").write_text("old")
        dst = Path(self.d, ".config/google-chrome/Default/Preferences"); (run / "restore.log").write_text(f"MOVED\t{dst}\tfiles/1/Preferences\t0:0\t600\n")
        o = self.sh("undo", "last", ps="echo chrome"); self.assertIn("close this browser first", o); self.assertFalse(dst.exists())
        o = self.sh("undo", "last", ps="echo bash"); self.assertIn("put back", o); self.assertEqual(dst.read_text(), "old")

if __name__ == "__main__": unittest.main()
