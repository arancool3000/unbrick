#!/usr/bin/env python3
"""The one Undo: it finds what every other tool changed, a look never repairs, and it blames the right change.
Temporary folders and stand-in commands only.      python3 -m unittest tests.test_round2_undo"""
import itertools, json, os, re, shutil, stat, subprocess, sys, tempfile, time, unittest
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_audit_undo as A     # its helpers; its tests are not run again from here

SRC, load, quiet = A.SRC, A.load, A.quiet
UNDO = os.path.join(SRC, "fixers", "undo")
TOOLS = {   # card -> (file, what in it names the record)
    "Start-up cleaner": ("startupcleaner.py", lambda m: m.undo_file(m.undo_name())), "Louder speakers": ("louder.py", lambda m: m.undo_file(m.undo_name())),
    "Slow computer doctor": ("slowpc.py", lambda m: m.undo_path()), "Peripheral doctor": ("peripherals.py", lambda m: m.UNDO), "Missing drivers": ("drivers.py", lambda m: m.undo_file()),
    "Life support": ("lifesupport.py", lambda m: m.LOG), "Disk space doctor": ("diskspace.py", lambda m: m.MANIFEST), "Printer doctor (paper)": ("paperprinter.py", lambda m: os.path.join(m.SAVE, "last-readd.json")),
    "Scam and spying check": ("scamcheck.py", lambda m: os.path.join(m.UNDO, "20261224-101010", "files.json")), "Outbreak fixes": ("outbreak.py", lambda m: m.STATE),
    "Boot doctor": ("bootdoctor.py", lambda m: os.path.join(m.UNDO_ROOT, "20261224-101010", "manifest.json")), "Move to a new computer": ("migrate.py", lambda m: m.LAST),
    "Backups": ("backups.py", lambda m: m.MANIFEST), "Phone backups on the computer": ("phonebackups.py", lambda m: m.STATE), "Files that won't open": ("fileopen.py", lambda m: m.UNDO),
    "Meeting-room and video-call doctor": ("meetingroom.py", lambda m: m.undo_file("meetingroom")),
    "Audio doctor": ("audiodoctor.py", lambda m: m.undo_file(m.undo_name())),
    "Repair broken files": ("fixers/brokenfiles/fixfile.py", lambda m: m.UNDO_LOG)}
SCRIPTS = {   # card -> (file, the folder as it is written there)
    "Everyday fixes": ("fixers/apps/apps-common.sh", "$STICK/Quarantine/apps"), "Repair from the stick": ("offline-repair.sh", "$STICK/Undo/offline-repair"),
    "Windows Recover": ("winrecover.sh", "$STICK/Undo/windows-recover"), "Hardware workarounds": ("fixers/gadgets/hwfix.sh", "$STICK/Quarantine/gadgets-hw"),
    "Repair": ("Linux and Pi - Scan and Fix.sh", "/var/backups/unbrick"), "Server mode": ("servermode.sh", "/var/lib/unbrick-server"), "Card keeper": ("cardkeeper.py", "unbrick-cardkeeper.timer"),
    "Defender shield": ("defender-shield.ps1", "UnbrickShield"), "Kiosk guardian": ("kioskguard.py", "KioskGuard"), "Home server fixes": ("fixers/selfhosted/safetynet.py", "/var/lib/unbrick-selfhosted"),
    "Stretch the memory": ("morememory.py", "/etc/systemd/system/unbrick-zram.service")}


def rows():
    with open(os.path.join(UNDO, "records.tsv"), encoding="utf-8") as f:
        return [l.rstrip("\n").split("\t") for l in f if l.strip() and not l.startswith("#")]


class Records(A.Base):
    def test_the_list_is_complete_and_well_formed(self):
        for r in rows(): self.assertTrue(len(r) == 4 and all(r) and set(r[1]) <= set("LMWcr"), r)
        self.assertEqual({r[0] for r in rows()}, set(TOOLS) | set(SCRIPTS))
        with open(os.path.join(SRC, "gui.html"), encoding="utf-8") as f: page = f.read().replace("\\'", "'")
        for r in rows():
            if r[2] == "-": self.assertIn("'%s'" % r[0], page, "no such card in the app")

    def test_every_record_is_where_its_tool_writes_it(self):
        home = self.p("home"); os.makedirs(os.path.join(self.stick, "Reports"))
        with mock.patch.dict(os.environ, {"HOME": home, "UNBRICK_HOME": home}), mock.patch.object(sys, "path", [SRC] + sys.path), mock.patch.object(sys, "argv", ["x", "--stick", self.stick]):
            pc = load("slowpc.py", self.stick).this_pc()
            for name, (file, get) in sorted(TOOLS.items()):
                with self.subTest(tool=name):
                    m = load(file, self.stick); real = get(m)
                    where = [r[3] for r in rows() if r[0] == name]
                    known = [w.replace("{stick}", self.stick).replace("{reports}", os.path.join(self.stick, "Reports")).replace("{home}", home).replace("{pc}", pc) for w in where]
                    self.assertTrue(any(re.fullmatch(re.escape(k).replace(r"\*", "[^/]+"), real) for k in known), "%s writes %s, the list says %s" % (name, real, known))
        for name, (file, text) in SCRIPTS.items():
            with open(os.path.join(SRC, file), encoding="utf-8", errors="replace") as f: self.assertIn(text, f.read(), name)


class Linux(A.Base):
    def setUp(self):
        super().setUp(); self.u = load("fixers/undo/undo.py", self.stick); self.now = time.time(); self.write("root/etc/machine-id", "abc\n")
        self.c = self.u.Ctx(self.p("root"), self.stick); self.pc = self.c.id[6:14]

    def undo(self): return quiet(self.u.cmd_undo, self.c)[1]

    def test_never_says_nothing_changed_when_another_tool_did(self):
        self.assertIn("Nothing to undo", self.undo())
        self.write("stick/Reports/louder-%s-undo.json" % self.pc, '{"sink": "x"}'); out = self.undo()
        self.assertNotIn("Nothing to undo", out); self.assertIn('open More tools, "Louder speakers", and press Undo', out.splitlines()[-1])

    def test_emptied_and_undone_records_are_not_listed(self):
        self.write("stick/Reports/louder-%s-undo.json" % self.pc, "[]"); self.write("stick/Reports/outbreak-undo.json", '{"x-1": []}'); self.write("stick/Reports/migrate-last.json", '{"runs": []}')
        self.write("stick/Undo/scamcheck/undone-20261201-101010/files.json", "x"); self.write("stick/Quarantine/apps/linux-20261201-101010/restore.log", "MOVED\ta\tb\n"); self.write("stick/Quarantine/apps/linux-20261201-101010/UNDONE")
        self.write("stick/Quarantine/apps/linux-20261202-101010/restore.log", "NOTE\tnothing to undo\n"); self.write("stick/Undo/offline-repair/2026-12-24_1/sda2.e2undo.undone")
        log = [dict(run="r", id="r-1", kind="file"), dict(run="r", id="r-2", kind="note"), dict(run="r", kind="entry-undone", target="r-1")]
        self.write("root/var/lib/unbrick-selfhosted/undo.jsonl", "\n".join(map(json.dumps, log)))
        self.assertIn("Nothing to undo", self.undo())
        self.write("root/var/lib/unbrick-selfhosted/undo.jsonl", json.dumps(log[0])); self.assertIn("Home server fixes", self.undo())

    def test_copies_are_listed_but_never_offered_before_a_real_change(self):
        for n in ("migrate-last.json", "backups-last-restore.json", "details/phonebackups-last.json"): self.write("stick/Reports/" + n, '{"files": {"a": 1}}')
        out = self.undo(); self.assertEqual(out.count("only made copies"), 3); self.assertIn("nothing needs undoing", out.splitlines()[-1])
        old = self.now - 5 * 86400; self.write("stick/Undo/lifesupport/applied.json", '[{"kind": "x"}]', mtime=old)
        self.assertIn("if Life support was used on this computer", self.undo().splitlines()[-1])
        self.write("root/home/anna/Unbrick clean-up/moved.json", '[{"to": "x"}]', mtime=old); self.assertIn("to undo Disk space doctor", self.undo().splitlines()[-1])
        self.assertNotIn("Move to", quiet(self.u.cmd_list, self.c)[1])

    def test_offline_repair_is_handed_over_and_comes_first_only_on_the_rescue_system(self):
        self.write("stick/Undo/offline-repair/2026-12-24_1/sda2.e2undo", b"\0\1"); self.write("stick/Undo/lifesupport/applied.json", '[{"kind": "x"}]', mtime=self.now - 86400)
        self.assertIn("Life support", self.undo().splitlines()[-1])
        with mock.patch.dict(os.environ, {"UNBRICK_RESCUE": "1"}): self.assertIn("offline-repair.sh undo", self.undo().splitlines()[-1])
        self.assertIn("before anything else uses that disk", quiet(self.u.cmd_history, self.c)[1])

    def test_a_missing_mode_only_looks(self):          # "MODE=scan sudo bash ..." arrives without its MODE
        env = {k: v for k, v in os.environ.items() if k != "MODE"}
        for args, mode, acts in (([], None, False), ([], "scan", False), (["--days", "7"], None, False), (["auto"], None, True), ([], "auto", True)):
            self.write("fake/undo.py", "import sys; print('RAN', *sys.argv[1:])"); shutil.copy(os.path.join(UNDO, "undo-linux.sh"), self.p("fake"))
            self.write("bin/id", "#!/bin/sh\necho 0\n", 0o755)
            out = subprocess.run(["bash", self.p("fake/undo-linux.sh")] + args, stdout=subprocess.PIPE, env=dict(env, PATH=self.p("bin") + ":" + env["PATH"], **({"MODE": mode} if mode else {}))).stdout.decode()
            self.assertEqual("RAN auto" in out, acts, (args, mode, out)); self.assertIn("RAN", out)
        with mock.patch.object(self.u, "cmd_auto") as auto, mock.patch.object(self.u, "cmd_list", return_value=0), mock.patch.object(self.u.os, "geteuid", return_value=0), mock.patch.dict(os.environ):
            os.environ.pop("MODE", None); self.u.main(["--root", self.p("root")]); auto.assert_not_called()

    def test_a_crashing_program_is_not_a_crashing_system(self):
        for m in ("kernel: traps: chrome[12] general protection fault ip:55 sp:7f error:0 in chrome", "kernel: traps: chrome[12] general protection ip:55 sp:7f error:0"):
            self.assertEqual(self.u.match_problem("1.0 host " + m)[0], "core:chrome")
        self.assertEqual(self.u.match_problem("1.0 host kernel: general protection fault, probably for non-canonical address: 0000 [#1] SMP")[0], "kernel")

    @unittest.skipUnless(shutil.which("dpkg"), "dpkg")
    def test_versions_compare_as_dpkg_does(self):
        v = ["1.0~rc1-1", "1.0-1", "1.0", "1.0-0", "1:0.5-1", "1.0+dfsg-2", "2.36-9+deb12u10", "2.36-9+deb12u9", "1.0a-1", "1.18.0-2", "1.18.0-10"]
        for a, b in itertools.product(v, v):
            self.assertEqual(self.u.older(a, b), subprocess.run(["dpkg", "--compare-versions", a, "lt", b]).returncode == 0, (a, b))

    def test_old_logs_and_old_starts_are_not_read(self):
        old = self.now - 200 * 86400
        self.write("root/var/log/dpkg.log.6", "x", mtime=old); self.write("root/var/log/dpkg.log", "x"); self.assertEqual(len(self.u.rotated(self.c.p("/var/log/dpkg.log"), self.now - 7 * 86400)), 1)
        day = lambda t: time.strftime("%a %Y-%m-%d %H:%M:%S UTC", time.localtime(t)); asked = []
        boots = "\n".join("%d %032x %s %s" % (-i, i, day(self.now - i * 86400 - 3600), day(self.now - i * 86400)) for i in range(300, 0, -1))
        with mock.patch.object(self.u, "run", lambda c, **k: (0, boots, "") if "--list-boots" in c else (asked.append(c), (0, "%f h x: Stopped target" % self.now, ""))[1]):
            self.u.sudden_stops(self.c, self.now - 7 * 86400, None)
        self.assertLess(len(asked), 12)

    def test_the_spare_kernel_copy_survives_a_second_undo(self):
        self.write("root/boot/unbrick-kernel-6/x"); e = self.u.new_entry(self.c, "pi-keep", "keep a copy"); e.update(state="done", undo={"quarantine": ["/boot/unbrick-kernel-6"]}); self.u.log_write(self.c, e)
        self.undo(); self.undo(); self.assertTrue(os.path.exists(self.p("root/boot/unbrick-kernel-6/x")))

    def test_a_change_that_can_never_come_back_does_not_block_the_one_before(self):
        self.write("root/etc/f", "now")
        for i, u in enumerate(({"moved_back": [["/q/kept", "/etc/kept"]]}, {"moved_back": [["/q/gone", "/etc/gone"]]})):
            e = self.u.new_entry(self.c, "etc", "change %d" % i); e.update(state="done", undo=u, time=self.now + i); self.u.log_write(self.c, e)
        self.write("root/q/kept"); self.assertIn("WARNING", self.undo()); self.undo(); self.assertTrue(os.path.exists(self.p("root/etc/kept")))

    def test_already_rolled_back_is_only_called_useless_when_trouble_came_after(self):
        b = {"change": {"id": "c", "when": self.now - 9000, "kind": "packages", "events": []}, "problems": [{"sig": "kernel", "count": 2, "first": self.now - 8000, "last": self.now - 600, "still": True}]}
        self.assertIn("no trouble since", self.u.next_step(self.c, [b], b["problems"], [], {"c": self.now - 60})); self.assertIn("something else", self.u.next_step(self.c, [b], b["problems"], [], {"c": self.now - 5000}))

    @unittest.skipUnless(shutil.which("dpkg-deb"), "dpkg-deb")
    def test_roll_back_and_undo_with_stand_in_package_tools(self):
        state = self.p("state.json")
        tool = '''#!%s
import json, os, re, sys
n = os.path.basename(sys.argv[0]); a = sys.argv[1:]; f = %r; s = json.load(open(f))
if n == "chroot": os.execvp(a[1], a[1:])
elif n == "dpkg-query":
    if a[0] == "-W": print("ii |" + s["ver"], end="") if a[-1] == "foo" else sys.exit(1)
    elif a[0] == "-s": print("Package: foo\\nStatus: install ok installed\\nMaintainer: x\\nArchitecture: amd64\\nVersion: %%s\\nDescription: x" %% s["ver"])
    elif a[0] == "-L": print("/.\\n/usr\\n/usr/foo")
elif n == "dpkg": print("amd64")
elif n == "apt-config": print("A='/var/cache/apt/archives/'")
elif n == "apt-mark":
    if a[0] == "showhold": print("foo" if s["held"] else "")
    elif a[0] in ("hold", "unhold"): s["held"] = a[0] == "hold"
elif n == "apt-get":
    if "-s" in a: print("Inst foo")
    else: s["ver"] = re.search("foo_(.+)_amd64", a[-1]).group(1)
json.dump(s, open(f, "w"))
''' % (sys.executable, state)
        for n in ("chroot", "dpkg-query", "dpkg", "dpkg-divert", "apt-config", "apt-mark", "apt-get", "mount", "umount"): self.write("bin/" + n, tool, 0o755)
        self.write("state.json", '{"ver": "1.0-1", "held": false}'); self.write("root/usr/foo", "old"); cache = self.p("root/var/cache/apt/archives"); os.makedirs(cache); ver = lambda: json.loads(self.read("state.json"))
        with mock.patch.dict(os.environ, PATH=self.p("bin") + ":" + os.environ["PATH"]), mock.patch.object(self.u, "online", lambda: False):
            self.assertTrue(self.u.repack(self.c, "foo", cache)); self.write("state.json", '{"ver": "1.0-2", "held": false}')
            self.write("root/var/log/dpkg.log", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.now - 3600)) + " upgrade foo:amd64 1.0-1 1.0-2\n")
            rc, out = quiet(self.u.cmd_rollback, self.c, None, False); self.assertEqual((rc, ver()), (0, {"ver": "1.0-1", "held": True}), out); self.assertIn("FIXED rolled back foo", out)
            rc, out = quiet(self.u.cmd_undo, self.c); self.assertEqual((rc, ver()), (0, {"ver": "1.0-2", "held": False}), out)


class Mac(A.Base):
    def setUp(self):
        super().setUp(); self.now = time.time()
        self.write("bin/date", '#!/bin/bash\nu=; [ "$1" = -u ] && { u=-u; shift; }\ncase "$1" in -r) t=$2; shift 2; exec /bin/date $u -d "@$t" "$@";; -j) shift; [ "$1" = -u ] && { u=-u; shift; }\n'
                   '  v=$3; case "$2" in %Y%m%d%H%M%S) v="${v:0:8} ${v:8:2}:${v:10:2}";; esac; v=${v%Z}; exec /bin/date $u -d "${v/T/ }" "$4";; *) exec /bin/date $u "$@";; esac\n', 0o755)
        self.write("bin/stat", '#!/bin/bash\nf=$2; shift 2; f=${f//%t/$(printf "\\t")}; f=${f//%[Bmc]/%Y}; exec /usr/bin/stat -c "${f//%N/%n}" "$@"\n', 0o755); self.write("bin/plutil", '#!/bin/bash\ncat "${@: -1}"\n', 0o755)
        self.bad = self.write("root/Library/LaunchDaemons/com.bad.driver.plist", "x", mtime=self.now - 5400)
        for i, t in enumerate((3600, 600)): self.write("root/Library/Logs/DiagnosticReports/panic-full-%d.panic" % i, "p", mtime=self.now - t)

    def run_(self, *a, **env):
        e = {k: v for k, v in os.environ.items() if k != "MODE"}
        return subprocess.run(["bash", os.path.join(UNDO, "undo-mac.sh"), *a], env=dict(e, UNDO_ROOT=self.p("root"), UNBRICK_STICK=self.stick, PATH=self.p("bin") + ":" + os.environ["PATH"], **env), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60).stdout.decode()

    def test_a_missing_mode_only_looks(self):
        for env in ({}, {"MODE": "scan"}): out = self.run_(**env); self.assertTrue(os.path.exists(self.bad), out); self.assertIn("Next: press Fix", out)
        self.run_(MODE="auto"); self.assertFalse(os.path.exists(self.bad))

    def test_the_daily_virus_lists_are_not_blamed(self):
        item = lambda kind, ago, name, ver, by: "<dict>\n" + "".join("<key>%s</key>\n<%s>%s</%s>\n" % (k, t, v, t) for k, t, v in (("contentType", "string", kind), (
            "date", "date", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.now - ago))), ("displayName", "string", name), ("displayVersion", "string", ver), ("processName", "string", by))) + "</dict>\n"
        self.write("root/Library/Receipts/InstallHistory.plist", item("config-data", 4000, "XProtectPlistConfigData", "5287", "softwareupdated") + item("", 4100, "Gatekeeper Compatibility Data", "1", "softwareupdated") + item("", 90000, "Word &amp; Co", "", "installer"))
        out = self.run_("list"); self.assertNotIn("XProtect", out); self.assertNotIn("Gatekeeper", out); self.assertIn("the installer added Word & Co\n", out)
        self.assertRegex(out, r"SUMMARY: .*com\.bad\.driver.*kernel panic")

    def test_unbricks_own_guard_is_left_alone(self):
        own = self.write("root/Library/LaunchDaemons/com.unbrick.guardian.plist", "x", mtime=self.now - 5300); self.run_("auto"); self.assertTrue(os.path.exists(own)); self.assertFalse(os.path.exists(self.bad))

    def test_put_back_by_its_app_is_moved_again_and_never_blocks_undo(self):
        self.run_("auto"); self.assertIn("no trouble since", self.run_("auto"))
        self.write("root/Library/LaunchDaemons/com.bad.driver.plist", "again", mtime=self.now - 5400); self.assertIn("FIXED moved", self.run_("auto"))
        self.run_("undo"); self.assertIn("something new is already", self.run_("undo")); self.assertEqual(self.read(self.bad), "again"); self.assertIn("Nothing to undo", self.run_("undo"))

    def test_other_tools_are_found(self):
        import hashlib
        pc = hashlib.sha256(("test-" + self.p("root")).encode()).hexdigest()[:8]
        self.write("stick/Reports/louder-%s-undo.json" % pc, '{"device": "x"}'); self.write("stick/Reports/slowpc-%s-undo.json" % pc, "[]"); self.write("stick/Reports/outbreak-undo.json", '{"x": []}')
        self.write("root/Users/anna/Unbrick clean-up/moved.json", '[{"to": "x"}]', mtime=self.now - 9000); self.write("stick/Reports/migrate-last.json", '{"runs": [{"dests": ["x"]}]}', mtime=self.now + 5)
        out = self.run_("undo"); self.assertIn("Louder speakers", out); self.assertIn("Disk space doctor", out); self.assertRegex(out, r"Move to a new computer \(.*only made copies\)")
        self.assertNotIn("Slow computer", out); self.assertNotIn("Outbreak", out); self.assertIn('open More tools, "Louder speakers", and press Undo', out.splitlines()[-1])


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7")
class Windows(unittest.TestCase):
    def test_script(self):
        r = subprocess.run(["pwsh", "-NoProfile", "-File", os.path.join(UNDO, "tests", "test-undo.ps1")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=170); self.assertIn(b" 0 failed", r.stdout, r.stdout.decode(errors="replace"))


if __name__ == "__main__": unittest.main()
