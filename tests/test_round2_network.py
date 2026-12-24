#!/usr/bin/env python3
"""Second round on the network, scam and browser tools: real hijacks are still caught, a silent router is not called "not connected",
each fix is tried once, and every run ends with one line that says what to do.  python3 tests/test_round2_network.py"""
import contextlib, importlib.util, io, json, os, shutil, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock
sys.dont_write_bytecode = True
SF = Path(__file__).resolve().parent.parent / "ScanAndFix"; sys.path.insert(0, str(SF))
import browserreset, doctorkit, gui, netdoctor, netdrivers, netguard, scamcheck

def out_of(fn, *a):
    o = io.StringIO()
    with contextlib.redirect_stdout(o): r = fn(*a)
    return r, o.getvalue()

class Tmp(unittest.TestCase):
    def setUp(self): self.d = tempfile.mkdtemp(prefix="unbrick net2 é "); self.addCleanup(shutil.rmtree, self.d, True)
    def set(self, mod, **kw):
        for k, v in kw.items(): p = mock.patch.object(mod, k, v, create=True); p.start(); self.addCleanup(p.stop)
    def shown_as_written(self, o):
        """The app swaps lines that look like raw errors for "unexpected problem": none of ours may look like one."""
        for l in o.splitlines(): self.assertFalse(gui.TOOL_ERR.match(l.strip()) and gui.ERR_WORDS.search(l), l)

class Scam(Tmp):
    def setUp(self):
        super().setUp(); self.set(scamcheck, UNDO=os.path.join(self.d, "Undo"), STAMP="20260101-000000", found=0, unchecked=0, NEXT=[], FIXES=[])
    def hosts(self, text, osname="Linux", mode="auto"):
        h = Path(self.d, "hosts"); h.write_text(text); ro = open; self.set(scamcheck, run=lambda c, timeout=20: self.ran.append(c) or ""); self.ran = []
        with mock.patch.object(scamcheck, "open", lambda p, *a, **k: ro(h if str(p).endswith("hosts") else p, *a, **k), create=True), mock.patch.object(scamcheck, "backup"), \
             mock.patch.object(scamcheck, "MODE", mode), mock.patch.object(scamcheck, "OS", osname): o = out_of(scamcheck.hosts)[1]
        self.shown_as_written(o); return o, h.read_text()
    def test_hijack_in_ipv6_clothing_and_blocked_protection(self):
        o, left = self.hosts("::ffff:6.6.6.6 mybank.example\n64:ff9b::606:606 www.shop.example\n0.0.0.0 www.bitdefender.com\n127.0.0.1 accounts.google.com\n::ffff:192.168.1.4 nas\nfd00::5 nas6\n")
        self.assertEqual(o.count("WARNING"), 4, o); self.assertEqual(left, "::ffff:192.168.1.4 nas\nfd00::5 nas6\n"); self.assertEqual(scamcheck.found, 0)
    def test_short_lists_name_what_matters_and_ordinary_lines_stay_quiet(self):
        o, left = self.hosts("127.0.0.1 www.mybank.example\n192.168.1.9 login.otherbank.example\n"); self.assertIn("www.mybank.example, login.otherbank.example", o); self.assertNotIn("WARNING", o); self.assertIn("mybank", left)
        o, _ = self.hosts("127.0.1.1 mypc.home mypc\n127.0.0.1 kubernetes.docker.internal\n172.17.0.1 host.docker.internal\n"); self.assertIn("  normal\n", o); self.assertEqual(len(o.splitlines()), 2)
    def test_windows_unlocks_a_locked_hosts_file(self):
        self.hosts("6.6.6.6 mybank.example\n", "Windows"); self.assertEqual(self.ran[0][:2], ["attrib", "-r"])
    def test_fix_without_rights_says_so_last(self):
        ro = open
        def no(p, mode="r", **k):
            if "w" in mode: raise PermissionError
            return io.StringIO("6.6.6.6 mybank.example\n")
        self.set(scamcheck, MODE="auto", OS="Linux", backup=lambda p: None, remote_tools=lambda: None, proxy=lambda: None, certs=lambda: None, forced_extensions=lambda: None, defender=lambda: None)
        with mock.patch.object(scamcheck, "open", no, create=True), mock.patch.object(scamcheck.shutil, "copyfile"), mock.patch.object(sys, "argv", ["x"]): rc, o = out_of(scamcheck.main)
        self.assertEqual(rc, 1); self.assertIn("as administrator", o.strip().splitlines()[-1])
    def test_portable_anydesk_is_seen_on_windows(self):
        self.set(scamcheck, OS="Windows", MODE="scan", run=lambda c, timeout=20: "PROC|AnyDesk\nLateralSvc|x\n" if "Get-Process | ForEach-Object { 'PROC|" in c[-1] else "")
        o = out_of(scamcheck.remote_tools)[1]; self.assertIn("AnyDesk is on this computer", o); self.assertNotIn("Atera", o); self.shown_as_written(o)
    def mac(self, still=""):
        dirs = [os.path.join(self.d, x) for x in ("sys/LaunchDaemons", "sys/LaunchAgents", "home/Library/LaunchAgents")]
        for i, x in enumerate(dirs): os.makedirs(x); Path(x, "com.philandro.anydesk.plist").write_text(f"one {i}"); Path(x, "com.example.lateral.plist").write_text("keep")
        self.set(scamcheck, OS="Darwin", MODE="auto", LAUNCH=dirs, HOME=self.d, run=lambda c, timeout=20: still if c[0] == "ps" else "")
        self.set(scamcheck.time, sleep=lambda s: None); return dirs
    def test_mac_remote_control_off_and_back_even_with_equal_names(self):
        dirs = self.mac()
        with mock.patch.object(sys, "argv", ["x", "--remote-off"]): o = out_of(scamcheck.remote_tools)[1]
        self.assertEqual([os.listdir(x) for x in dirs], [["com.example.lateral.plist"]] * 3); self.assertEqual((o.count("FIXED"), scamcheck.found), (3, 0)); self.shown_as_written(o)
        for junk in (".DS_Store", "._20260101-000000"): Path(self.d, "Undo", junk).write_text("x")   # what a Mac leaves on a stick
        rc, o = out_of(scamcheck.undo); self.assertEqual(rc, 0, o); self.assertEqual([Path(x, "com.philandro.anydesk.plist").read_text() for x in dirs], ["one 0", "one 1", "one 2"]); self.assertIn("back as it was", o.splitlines()[-1])
        self.assertIn("nothing to put back", out_of(scamcheck.undo)[1])
    def test_still_open_is_said(self):
        self.mac("/Applications/AnyDesk.app/Contents/MacOS/AnyDesk\n")
        with mock.patch.object(sys, "argv", ["x", "--remote-off"]): o = out_of(scamcheck.remote_tools)[1]
        self.assertIn("still open", o); self.assertEqual(scamcheck.found, 1); self.assertIn("close AnyDesk", min(scamcheck.NEXT)[1])
    def test_no_place_for_undo_means_no_change(self):
        dirs = self.mac(); Path(self.d, "Undo").write_text("a file, not a folder")
        with mock.patch.object(sys, "argv", ["x", "--remote-off"]): o = out_of(scamcheck.remote_tools)[1]
        self.assertTrue(all(len(os.listdir(x)) == 2 for x in dirs)); self.assertIn("Nothing was changed", o); self.assertNotIn("FIXED", o); self.assertEqual(scamcheck.found, 1)
    def test_mac_socks_proxy_is_seen(self):
        def run(c, timeout=20): return "note\nWi-Fi\n" if c[1] == "-listallnetworkservices" else "Enabled: Yes\nServer: 6.6.6.6\nPort: 1080\n" if c[1] == "-getsocksfirewallproxy" else "Enabled: No\n"
        self.set(scamcheck, OS="Darwin", MODE="auto", run=run); o = out_of(scamcheck.proxy)[1]; self.assertIn("6.6.6.6:1080", o); self.assertNotIn("FIXED", o); self.shown_as_written(o)
    def test_last_line_gives_the_most_urgent_step(self):
        self.set(scamcheck, OS="Windows", MODE="scan", hosts=lambda: None, proxy=lambda: None, certs=lambda: None, forced_extensions=lambda: None,
                 run=lambda c, timeout=20: json.dumps({"ex": ["C:\\x"], "rt": False}) if "Get-MpPreference" in c[-1] else "APP|AnyDesk\n")
        with mock.patch.object(sys, "argv", ["x"]): rc, o = out_of(scamcheck.main)
        last = o.strip().splitlines()[-1]; self.assertEqual(rc, 1); self.assertTrue(last.startswith("Scam check: 3 things to look at. Next: if you don't know AnyDesk"), last); self.shown_as_written(o)
    def test_put_right_is_not_left_to_look_at(self):
        self.set(scamcheck, OS="Linux", **{n: (lambda: None) for n in ("remote_tools", "proxy", "certs", "forced_extensions", "defender")}); h = scamcheck.hosts
        self.set(scamcheck, hosts=lambda: print(self.hosts_with(h)))
        with mock.patch.object(sys, "argv", ["x"]): rc, o = out_of(scamcheck.main)
        self.assertEqual(rc, 0); self.assertIn("put right", o.strip().splitlines()[-1])
    def hosts_with(self, real): self.set(scamcheck, hosts=real); return self.hosts("6.6.6.6 mybank.example\n")[0]

class Doctor(Tmp):
    def go(self, tcp=False, page="", names=True, ping=True, routes=("eth0", "10.0.0.1"), link=None, ip="10.0.0.5", then=None, skew=0, mode="auto", proxies=None):
        st = {"tcp": tcp, "page": page, "names": names, "ping": ping, "routes": routes, "ip": ip}; did = []; asked = []
        def act(n):
            def f(*a): did.append(n); st.update(then or {})
            return f
        def names_(*a):
            if not st["names"]: raise OSError("no")
            return []
        netdoctor.TRIED.clear(); netdoctor.LEFT.clear()
        with mock.patch.multiple(netdoctor, OS="Linux", MODE=mode, default_iface_and_gw=lambda: st["routes"], linked=lambda: link, my_ip=lambda i: st["ip"], ping=lambda h: st["ping"], tcp=lambda *a: st["tcp"],
                                 web_page=lambda: asked.append(1) or st["page"], renew=act("renew"), restart_adapter=act("restart"), flush_dns=act("flush"), clock_skew=lambda: skew if st["page"] else None), \
             mock.patch.object(netdoctor.socket, "getaddrinfo", names_), mock.patch.object(netdoctor.urllib.request, "getproxies", lambda: proxies or {}): rc, o = out_of(netdoctor.main)
        last = o.strip().splitlines()[-1]; self.assertTrue(last.startswith("Result: "), last); self.shown_as_written(o); self.asked = len(asked); return rc, o, did, last
    def test_silent_router_is_not_called_unplugged(self):
        rc, o, did, last = self.go(routes=(None, None), link="eth0", ip="169.254.3.4"); self.assertEqual((rc, did), (1, ["renew"])); self.assertIn("didn't give this computer an address", last); self.assertNotIn("isn't connected", o)
        rc, o, did, last = self.go(routes=(None, None), link="eth0", ip="", then={"routes": ("eth0", "10.0.0.1"), "ip": "10.0.0.5", "tcp": True, "page": "Success"}); self.assertEqual((rc, did, o.count("FIXED")), (0, ["renew"], 1))
        rc, o, did, last = self.go(routes=(None, None)); self.assertEqual((rc, did), (1, [])); self.assertIn("isn't connected to any network", last)
    def test_each_fix_once_and_the_page_asked_once_a_round(self):
        rc, o, did, last = self.go(); self.assertEqual((rc, did), (1, ["restart"])); self.assertEqual(self.asked, 2); self.assertIn("router works but the internet behind it doesn't", last)
        rc, o, did, last = self.go(tcp=True, names=False); self.assertEqual((rc, did), (1, ["flush"])); self.assertIn("Restart the router", last)
    def test_every_other_ending(self):
        self.assertIn("proxy 10.1.1.1:80", self.go(tcp=True, proxies={"http": "http://bob:secret@10.1.1.1:80/"})[1]); self.assertNotIn("secret", self.go(tcp=True, proxies={"http": "http://bob:secret@10.1.1.1:80/"})[1])
        self.assertIn("login page", self.go(tcp=True, page="<html>")[3]); self.assertIn("clock is 20 minutes slow", self.go(tcp=True, page="Success", skew=-1200, mode="scan")[3])
        rc, o, did, last = self.go(tcp=True, page="Success", ping=False); self.assertEqual((rc, did), (0, [])); self.assertNotIn("BROKEN", o)
        self.assertEqual(self.go(routes=(None, None), page="Success")[0], 0)
    def test_a_hanging_look_up_does_not_hold_everything_up(self):
        t = time.time(); self.assertEqual(netdoctor.later(time.sleep, 9, limit=.2, none="x")(), "x"); self.assertLess(time.time() - t, 2)
        self.assertIsNone(netdoctor.later(lambda: 1 / 0)())   # and a failing one prints nothing
    def test_off_and_on_outlives_stop(self):
        f = os.path.join(self.d, "f"); netdoctor.off_and_on('ps -o sid= -p $$ > "$1"', f, 5); self.assertNotEqual(int(Path(f).read_text()), os.getsid(0))
    def test_mac_with_nothing_to_restart(self):
        with mock.patch.multiple(netdoctor, OS="Darwin", run=lambda *a: "en7 is not a Wi-Fi interface.\n"): self.assertIs(out_of(netdoctor.restart_adapter, "en7")[0], False)
    def test_mac_linked_skips_parts_inside_the_mac(self):
        ports = "\nHardware Port: iBridge\nDevice: en5\nEthernet Address: 1\n\nHardware Port: Ethernet Adapter (en4)\nDevice: en4\nEthernet Address: 1\n\nHardware Port: Wi-Fi\nDevice: en0\nEthernet Address: 2\n"
        with mock.patch.multiple(netdoctor, OS="Darwin", run=lambda c, t=15: ports if c[0] == "networksetup" else "\tstatus: active\n"): self.assertEqual(netdoctor.linked(), "en0")

class Browser(Tmp):
    def look(self, prefs, secure=None, manifest=None):
        root = os.path.join(self.d, "[Chrome]"); prof = Path(root, "Default"); shutil.rmtree(root, True); (prof / "Extensions/abc/1_0/_locales/en").mkdir(parents=True)
        (prof / "Preferences").write_text(json.dumps(prefs)); (prof / "Secure Preferences").write_text(json.dumps(secure or {}))
        (prof / "Extensions/abc/1_0/manifest.json").write_text(json.dumps(manifest or {})); (prof / "Extensions/abc/1_0/_locales/en/messages.json").write_text(json.dumps({"NAME": {"message": "Weknow Tabs"}}))
        browserreset.HIJACKED.clear(); doctorkit.PROBLEMS.clear(); o = out_of(browserreset.check_chromium, "Chrome", root)[1]; self.shown_as_written(o); return o
    def test_hijack_in_the_protected_file_is_seen(self):   # where Chrome on Windows and Mac keeps these
        o = self.look({"homepage": "https://www.google.com/"}, {"homepage": "http://search.searchmarquis.example/", "session": {"startup_urls": ["http://trovi.com/"]}}); self.assertEqual(o.count("PROBLEM"), 2, o)
    def test_extension_without_a_stored_name(self):
        ext = {"extensions": {"settings": {"abc": {"location": 1, "path": "abc\\1_0"}, "odd": 5}}}
        o = self.look({"a": 1}, ext, {"name": "__MSG_name__", "default_locale": "en"}); self.assertIn("Weknow Tabs", o); self.assertIn("PROBLEM", o)
    def test_ordinary_settings_are_not_a_hijack(self):
        for u in ("https://forcesafesearch.google.com/", "https://search.apple.com/", "https://intranet.school.example/"): self.assertNotIn("PROBLEM", self.look({"homepage": u}))

class Drivers(Tmp):
    INF = '[Version]\nDriverVer=01/02/2024,23.10.0.8\n[Manufacturer]\nIntel=Intel,NTamd64\n[Intel.NTamd64]\n"Wi-Fi 6 AX201"=I,PCI\\VEN_8086&DEV_A0F0\n'
    def test_pack_is_only_read_again_after_it_changes(self):
        Path(self.d, "a").mkdir(); Path(self.d, "a/x.inf").write_text(self.INF); Path(self.d, "a/._x.inf").write_bytes(b"\0\5\x16\7")
        with mock.patch.multiple(netdrivers, PACK=self.d, FAKE=None, OS="Linux"):
            self.assertIn("Reading", out_of(netdrivers.unpack_cabs)[1]); self.assertEqual(list(netdrivers.load_index()), ["PCI\\VEN_8086&DEV_A0F0"])
            self.assertEqual(out_of(netdrivers.unpack_cabs)[1], ""); Path(self.d, "a/y.inf").write_text(self.INF.replace("A0F0", "2723")); out_of(netdrivers.unpack_cabs); self.assertEqual(len(netdrivers.load_index()), 2)
    def end(self, devs, mode="scan", online=False):
        self.set(netdrivers, OS="Windows", FAKE=None, unpack_cabs=lambda: None, devices=lambda: devs, online=lambda: online, wants_fix=lambda: mode == "auto",
                 load_index=lambda: {"PCI\\VEN_8086&DEV_A0F0": [{"inf": "x.inf", "name": "AX201", "full": []}]})
        rc, o = out_of(netdrivers.main); self.shown_as_written(o); return rc, o.strip().splitlines()[-1], o
    def test_last_line(self):
        ours = {"id": "a", "cls": "Net", "code": 28, "hw": ["PCI\\VEN_8086&DEV_A0F0&SUBSYS_1"]}; other = {**ours, "id": "b", "name": "Network Controller", "hw": ["PCI\\VEN_10EC&DEV_1"]}
        self.assertIn("Press Fix", self.end([ours, other])[1]); self.assertIn("share your phone's internet", self.end([other])[1])
        rc, last, o = self.end([other], online=True); self.assertIn("Missing drivers", last); self.assertNotIn("Plan B", o); self.assertIn("are fine", self.end([{**ours, "code": 0}])[1])

class Guard(Tmp):
    def test_a_program_updated_a_moment_ago_raises_no_alarm(self):
        pk = mock.Mock(); known = [False]; pk.refresh = lambda: known.__setitem__(0, True); pk.why_unknown = lambda e: None if known[0] else "changed"
        s = {"known": [], "recent": {}, "tripped": "", "blocked": {}}; conn = [("1.1.1.1", 1, "2.2.2.2", 443, "77")]; said = []
        with mock.patch.multiple(netguard, trusted=set, exe_of=lambda p: "/usr/bin/curl", event=said.append, wall=said.append):
            netguard.look(s, pk, conn, {"77": 5}); self.assertEqual((said, s["recent"]), ([], {}))
            known[0] = False; pk.refresh = lambda: None; netguard.look(s, pk, conn, {"77": 5}); self.assertEqual(len(said), 2)

if __name__ == "__main__": unittest.main()
