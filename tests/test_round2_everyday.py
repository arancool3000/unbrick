# Everyday fixes (ScanAndFix/fixers/apps), round two. Every system command is a stand-in and only temp folders are touched.
# The Mac script runs as a copy without its fixed PATH, the Windows one needs pwsh (on PATH or in UNBRICK_PWSH) and is skipped without it.
import json, os, re, shutil, subprocess, sys, tempfile, time, unittest
from email.utils import formatdate
from pathlib import Path
from unittest import mock

APPS = Path(__file__).resolve().parent.parent / "ScanAndFix/fixers/apps"
sys.path.insert(0, str(APPS)); sys.dont_write_bytecode = True
import browsers
PWSH = os.environ.get("UNBRICK_PWSH") or shutil.which("pwsh")
page = lambda off=0, age=0, body="Microsoft Connect Test success": f"HTTP/1.1 200 OK\nDate: {formatdate(time.time() + off - age, usegmt=True)}\nAge: {age}\n\n{body}"

class Base(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="unbrick everyday ")); self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = self.d / "bin"; self.stick = self.d / "stick"; self.log = self.d / "log"; self.bin.mkdir(); self.log.write_text(""); self.here = self.stick / "ScanAndFix/fixers/apps"
        shutil.copytree(APPS, self.here, ignore=shutil.ignore_patterns("tests", "__pycache__")); self.stub(sleep="")
    def stub(self, **cmds):
        for n, body in cmds.items(): p = self.bin / (n if n == "system_profiler" else n.replace("_", "-")); p.write_text("#!/bin/bash\n" + body + "\n"); p.chmod(0o755)
    def web(self, **pages):   # what each connection-test site answers: ms, apple, firefox
        for n in ("ms", "apple", "firefox"): (self.d / n).write_text(pages.get(n, ""))
        self.stub(curl=f'case "$*" in *msft*) f=ms;; *apple*) f=apple;; *firefox*) f=firefox;; esac; [ -s "{self.d}/$f" ] && cat "{self.d}/$f"')
    def go(self, *args, rc=None, **env):
        r = subprocess.run(["bash", str(self.here / self.script), *args], capture_output=True, text=True, timeout=28, stdin=subprocess.DEVNULL, start_new_session=True,
                           env={**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "STUBS": str(self.bin), "LOG": str(self.log), "D": str(self.d), "UNBRICK_STICK": str(self.stick),
                                "UNBRICK_STATE_DIR": str(self.d / "state"), "APPS_DESKTOP_UIDS": "0", "PYTHONUNBUFFERED": "1", **env})
        o = r.stdout + r.stderr
        if args[0] != "undo": self.assertTrue(o.strip().splitlines()[-1].startswith("Summary: "), o)
        if rc is not None: self.assertEqual(r.returncode, rc, o)
        return o
    def run_folder(self, name, *lines):
        d = self.stick / "Quarantine/apps" / name; d.mkdir(parents=True); (d / "restore.log").write_text("".join(l + "\n" for l in lines)); return d

class Clock:      # the same promises on Linux and Mac
    def test_answer_kept_on_the_way_does_not_make_a_right_clock_wrong(self):
        self.web(ms=page(age=195745)); self.assertIn("the clock is right", self.go("scan", "--only", "clock", rc=0))
    def test_one_odd_site_or_a_hotel_page_is_not_believed(self):
        self.web(ms=page(-90000)); self.assertNotIn("FOUND", self.go("scan", "--only", "clock", rc=0))
        self.web(ms=page(-90000), firefox=page(-90000, body="Welcome to the hotel")); self.assertNotIn("FOUND", self.go("scan", "--only", "clock", rc=0))
    def test_really_wrong_clock_is_found_without_https(self):
        self.web(ms=page(400000), apple=page(400000)); o = self.go("scan", "--only", "clock", rc=1); self.assertIn("wrong by 4 days", o); self.assertIn("Next step: press Fix.", o)

class Common:
    def test_sound_off_on_purpose_stays_off(self):
        (self.d / "muted").touch(); o = self.go("auto", "--only", "audio", rc=0)
        self.assertIn("it is muted", o); self.assertNotIn("FOUND", o); self.assertTrue((self.d / "muted").exists()); self.assertIn("Summary: nothing needed fixing.", o)
    def test_sound_on_when_asked_and_undo(self):
        (self.d / "muted").touch(); o = self.go("auto", "--only", "audio", "--force", "audio", rc=0); self.assertIn("FIXED sound", o); self.assertFalse((self.d / "muted").exists())
        self.assertIn("Undo", o); self.assertIn("Summary: fixed sound. Nothing else to do.", o); self.go("undo", "last", rc=0); self.assertTrue((self.d / "muted").exists())
    def test_network_cut_by_unbrick_is_not_switched_back_on(self):
        self.cut(); o = self.go("auto", "--only", "wifi", rc=2); self.assertIn("because a program was attacking", o); self.assertIn("Next step: Run Repair first", o); self.assertNotIn(" on", self.log.read_text())
    def test_undo_skips_a_run_that_changed_nothing(self):
        dst = self.d / "x" / "old"; d = self.run_folder(f"{self.os}-20260101-000000", f"MOVED\t{dst}\tfiles/1/old\t0:0\t600"); (d / "files/1").mkdir(parents=True); (d / "files/1/old").write_text("mine")
        self.run_folder(f"{self.os}-20260102-000000", "NOTE\trepaired search\t1\t1"); o = self.go("undo", "last", rc=0); self.assertEqual(dst.read_text(), "mine"); self.assertIn("1 change reversed", o)
    def test_undo_says_when_something_is_gone(self):
        self.run_folder(f"{self.os}-20260101-000000", f"MOVED\t{self.d}/gone\tfiles/1/gone\t0:0\t600"); self.assertNotIn("FIXED", self.go("undo", "last", rc=2))

@unittest.skipUnless(sys.platform.startswith("linux") and os.getuid() == 0, "needs Linux as root (stand-ins only)")
class Linux(Base, Clock, Common):
    script, os = "apps-linux.sh", "linux"
    def setUp(self):
        super().setUp()
        self.stub(id='case "$1" in -u) echo 0;; -nu|-un) echo root;; esac', loginctl="", systemctl='echo "systemctl $*" >>"$LOG"; case "$1" in is-active) [ ! -e "$D/dead" ];; is-enabled) exit 1;; esac', timedatectl='case "$*" in *"p NTP "*) cat "$D/ntp" 2>/dev/null || echo yes;; *Zone*) echo Europe/London;; set-ntp*) echo "$*" >>"$LOG";; *Sync*) echo no;; esac',
                  hwclock="", pactl='case "$*" in info) echo "Default Sink: a";; "list short sinks") printf "1\\ta\\tx\\n";; "list sinks") printf "\\tName: a\\n\\tMute: %s\\n\\tVolume: front-left: 1 / 40%% /\\n" $([ -e "$D/muted" ] && echo yes || echo no);; "set-sink-mute a 0") rm -f "$D/muted";; "set-sink-mute a 1") touch "$D/muted";; esac',
                  nmcli='case "$*" in networking) cat "$D/net" 2>/dev/null || echo enabled;; *check) echo none;; *DEVICE*) echo wlan0:wifi:unavailable;; "radio wifi") echo disabled;; *) echo "nmcli $*" >>"$LOG";; esac', rfkill="")
    def cut(self): (self.d / "state").mkdir(); (self.d / "state/behaviour.json").write_text(json.dumps({"lockdown": {"since": 1}}, indent=1))
    def test_right_clock_with_automatic_time_off_is_left(self):
        self.web(ms=page()); (self.d / "ntp").write_text("no"); o = self.go("auto", "--only", "clock", rc=0); self.assertIn("was left off", o); self.assertNotIn("set-ntp", self.log.read_text())
    def test_clock_is_set_and_undone(self):
        self.web(ms=page(400000), apple=page(400000)); (self.d / "ntp").write_text("no")
        self.stub(date=f'case "$*" in *-s*) echo "date $*" >>"$LOG"; {sys.executable} -c "import time;print(\'\')"; touch "$D/set";; "-u +%s") [ -e "$D/set" ] && echo $(($(/bin/date +%s)+400000)) || /bin/date +%s;; *) exec /bin/date "$@";; esac')
        o = self.go("auto", "--only", "clock", rc=0); self.assertIn("the clock is right again", o); self.assertIn("set-ntp true", self.log.read_text()); self.go("undo", rc=0); self.assertIn("set-ntp false", self.log.read_text())
    def test_printing_switched_off_on_purpose(self):
        self.stub(lpstat="echo not running"); o = self.go("auto", "--only", "printers", rc=0); self.assertIn("was left off", o); self.assertNotIn("restart", self.log.read_text())
    def test_stuck_job_seen_without_the_private_queue_folder(self):
        old = time.strftime("%a %b %d %H:%M:%S %Y", time.localtime(time.time() - 7200))
        self.stub(lpstat=f'case "$*" in *-r*) echo "scheduler is running";; *-o*) echo "Office-99123 jo 1024 {old}";; esac'); o = self.go("scan", "--only", "printers", rc=1); self.assertIn("1 print job stuck", o)
    def test_stuck_job_is_cancelled_only_once_it_is_saved(self):
        c = self.here / "apps-common.sh"; c.write_text(c.read_text().replace("SPOOL=/var/spool/cups;", 'SPOOL="$D/spool";')); sp = self.d / "spool"; sp.mkdir()
        self.stub(lpstat='case "$*" in *-r*) echo "scheduler is running";; *-o*) [ -e "$D/gone" ] || echo "Office-7 jo 1024 Thu Dec 03 10:00:00 2026";; esac', cancel='touch "$D/gone"', lp='echo "lp $*" >>"$LOG"')
        o = self.go("auto", "--only", "printers", rc=2, APPS_STUCK_MIN="0"); self.assertIn("nothing was cleared", o); self.assertFalse((self.d / "gone").exists())
        (sp / "d00007-001").write_text("my letter"); o = self.go("auto", "--only", "printers", rc=0, APPS_STUCK_MIN="0"); self.assertIn("1 stuck print job taken out of the queue and saved", o); self.go("undo", rc=0); self.assertIn("lp -d Office", self.log.read_text())
    def test_crashes_from_before_the_repair_do_not_count_again(self):
        self.stub(coredumpctl='s=$(echo "$*" | sed "s/.*@//"); [ "$s" -lt $(($(/bin/date +%s)-60)) ] && for i in 1 2 3; do echo "x /usr/bin/nautilus y"; done; true', nautilus="", gtk_update_icon_cache="")
        self.assertIn("FIXED desktop", self.go("auto", "--only", "shell", rc=0)); self.assertNotIn("FOUND", self.go("auto", "--only", "shell", rc=0))
    def test_proxy_files(self):
        etc = self.d / "etc"; (etc / "profile.d").mkdir(parents=True); (etc / "apt/apt.conf.d").mkdir(parents=True); (etc / "environment").write_text("PATH=/bin\n" * 400)
        f = self.here / self.script; f.write_text(f.read_text().replace("/etc/environment /etc/profile.d/*.sh /etc/apt/apt.conf.d/*", '"$D"/etc/environment "$D"/etc/profile.d/*.sh "$D"/etc/apt/apt.conf.d/*')); self.stub(gsettings="")
        apt = etc / "apt/apt.conf.d/9proxy"; apt.write_text('  // Acquire::http::Proxy "http://127.0.0.1:9";\n'); t = time.time(); self.assertIn("no proxy set", self.go("scan", "--only", "proxy", rc=0)); self.assertLess(time.time() - t, 4)
        apt.write_text('Acquire::http::Proxy "http://127.0.0.1:9";\n'); o = self.go("auto", "--only", "proxy", rc=0); self.assertIn("Summary: fixed proxy. Nothing else to do.", o); self.assertTrue(apt.read_text().startswith("# switched off"))
        self.go("undo", rc=0); self.assertTrue(apt.read_text().startswith("Acquire"))
    def test_every_part_is_counted_and_nothing_long_is_printed(self):
        self.web(ms=page()); o = self.go("scan", "--only", "audio,clock"); self.assertIn("[1/2] Sound", o); self.assertIn("[2/2] Clock", o); self.assertNotRegex(o, "--force|SUMMARY")
    def test_time_limit_ends_the_program_itself_without_coreutils(self):
        t = time.time(); o = subprocess.run(["bash", "-c", f'OS=mac; . "{APPS}/apps-common.sh"; have() {{ return 1; }}; x=$(tmo 1 sleep 20); echo "rc=$?"'], capture_output=True, text=True, timeout=15).stdout
        self.assertLess(time.time() - t, 6); self.assertNotIn("rc=0", o)

class Mac(Base, Clock, Common):
    script, os = "apps-mac.sh", "mac"
    def setUp(self):
        super().setUp(); f = self.here / self.script; s = f.read_text(); self.assertIn("\nPATH=/usr/bin:", s); f.write_text(re.sub(r"\nPATH=/usr/bin.*", "", s).replace("/Library/Application Support/Unbrick/behaviour", "$D/state"))
        home = self.d / "home"; (home / "Library/Preferences").mkdir(parents=True)
        self.stub(stat='case "$2" in %u) [ "$3" = /dev/console ] && echo 501 || echo 0;; %u:%g) echo 0:0;; %Lp) echo 600;; %d) echo 1;; esac', id='case "$1" in -un) echo jo;; -u) echo 0;; esac', dscl='echo "NFSHomeDirectory: /tmp"',
                  sudo='while [ $# -gt 0 ]; do case "$1" in -u) shift 2;; -*) shift;; *) break;; esac; done; exec "$@"', launchctl='[ "$1" = asuser ] && { shift 2; exec "$@"; }; true', profiles='echo "MDM enrollment: No"', ioreg='echo "\\"IOPlatformUUID\\" = \\"A\\""',
                  networksetup='case "$1" in -listallnetworkservices) echo "An asterisk"; echo "Wi-Fi";; -listallhardwareports) printf "Hardware Port: Wi-Fi\\nDevice: en0\\n";; -getairportpower) echo "Wi-Fi Power (en0): Off";; -getautoproxyurl) cat "$D/pac" 2>/dev/null;; -get*) echo "Enabled: No";; *) echo "$*" >>"$LOG";; esac',
                  ipconfig="exit 1", route="exit 1", osascript='case "$*" in *without*) rm -f "$D/muted";; *"with output muted"*) touch "$D/muted";; *get*) echo "output volume:40, output muted:$([ -e "$D/muted" ] && echo true || echo false)";; esac',
                  system_profiler='case "$*" in *-xml*Audio*) printf "<key>coreaudio_default_audio_output_device</key>\\n\\t<string>spaudio_yes</string>\\n";; esac', pgrep="exit 0", killall='echo "killall $*" >>"$LOG"', pkill="", mdutil='echo "mdutil $*" >>"$LOG"; echo "Indexing enabled."', mdfind="",
                  systemsetup='echo "Network Time: On"', sntp="", date='if [ "$1" = -j ]; then f=; for x in "$@"; do case "$x" in *GMT) [ "$x" = "%a, %d %b %Y %T GMT" ] || f=$x;; esac; done; exec /bin/date -u -d "$f" +%s; fi; exec /bin/date "$@"')
    def cut(self): (self.d / "state").mkdir(); (self.d / "state/state.json").write_text(json.dumps({"network_off": [{"kind": "wifi", "dev": "en0"}]}, indent=1))
    def test_question_without_an_answer_is_no_fault(self):
        self.stub(system_profiler=""); o = self.go("auto", "--only", "audio,bluetooth", rc=0); self.assertNotIn("FOUND", o); self.assertNotIn("killall coreaudiod", self.log.read_text())
    def test_no_output_is_still_found(self):
        self.stub(system_profiler='echo "<key>coreaudio_device_transport</key>"'); self.assertIn("no speaker or headphone output", self.go("scan", "--only", "audio", rc=1))
    def test_spotlight_is_not_rebuilt_every_time(self):
        self.assertIn("FIXED search", self.go("auto", "--only", "search", rc=0)); self.log.write_text(""); o = self.go("auto", "--only", "search", rc=0); self.assertIn("rebuilt in the last day", o); self.assertNotIn("-E", self.log.read_text())
        self.stub(ioreg='echo "\\"IOPlatformUUID\\" = \\"ANOTHER MAC\\""'); self.assertIn("FIXED search", self.go("auto", "--only", "search", rc=0))
    def test_proxy_script_from_the_internet_is_said_out_loud_and_left(self):
        (self.d / "pac").write_text("URL: http://pac.bad.example/x\nEnabled: Yes\n"); o = self.go("auto", "--only", "proxy", rc=2); self.assertIn("WARNING: proxy: all browsing goes through a proxy script from pac.bad.example", o); self.assertEqual(self.log.read_text(), "")
        self.stub(profiles='echo "MDM enrollment: Yes"'); self.assertNotIn("WARNING", self.go("auto", "--only", "proxy", rc=0))

class Browsers(unittest.TestCase):
    def setUp(self): self.d = tempfile.mkdtemp(prefix="unbrick-br-"); self.addCleanup(shutil.rmtree, self.d, True)
    def issues(self, prefs, secure, ext=None):
        for n, v in (("Preferences", prefs), ("Secure Preferences", secure)): Path(self.d, n).write_text(json.dumps(v))
        if ext: e = Path(self.d, "Extensions/abc/1.0"); e.mkdir(parents=True, exist_ok=True); (e / "manifest.json").write_text(json.dumps({"name": "X", "chrome_settings_overrides": {"search_provider": {"search_url": ext}}}))
        return browsers.check_chromium_profile("Chrome", self.d)
    BAD = "http://search.searchmarquis.example/?q="
    def test_hijack_in_the_protected_file_windows_and_mac_use(self):
        got = self.issues({}, {"default_search_provider_data": {"template_url_data": {"url": self.BAD}}, "homepage": "http://www.nationzoom.com/", "homepage_is_newtabpage": False, "session": {"restore_on_startup": 4, "startup_urls": ["http://istartsurf.com/"]}})
        self.assertEqual([k for _, k in got], ["hijack"] * 3, got)
    def test_extension_switched_off_by_the_person(self):
        self.assertEqual(len(self.issues({}, {"extensions": {"settings": {"abc": {"state": 1}}}}, self.BAD)), 1)
        for e in ({"state": 0}, {"disable_reasons": [1]}): self.assertEqual(self.issues({}, {"extensions": {"settings": {"abc": e}}}, self.BAD), [])
    def test_antivirus_search_partner_is_no_hijack(self):
        self.assertIsNone(browsers.search_problem("https://uk.search.yahoo.com/yhs/search?hspart=avast&hsimp=yhs-1&p=x")); self.assertIn("tracking", browsers.search_problem("https://search.yahoo.com/yhs/search?hspart=ddc&p=x"))
        self.assertIsNotNone(browsers.search_problem("https://search.bad.example/yhs/search?hspart=avast&p=x"))
    def policy(self, system):
        import contextlib, io
        browsers.COUNTS.clear(); browsers.COUNTS.update(found=0, fixed=0, left=0); f = os.path.join(self.d, "policies.json"); Path(f).write_text(json.dumps({"policies": {"Extensions": {"Install": ["x"]}}}))
        with mock.patch.multiple(browsers, SYSTEM=system, running_processes=lambda: set(), policy_files=lambda: [("Firefox", f, "firefox-json")], package_owned=lambda p: False), contextlib.redirect_stdout(io.StringIO()) as o: browsers.main(["scan", "--managed", "no", "--home", self.d])
        return o.getvalue()
    def test_forced_extension_is_said_out_loud_where_adware_does_it(self):
        self.assertIn("WARNING: browsers: something on this computer locks Firefox", self.policy("Windows")); self.assertNotIn("WARNING", self.policy("Linux"))

@unittest.skipUnless(PWSH, "PowerShell is not installed")
class Windows(Base):
    MOCK = r'''
$IsAdminTest = $true; $script:Did = @(); $script:Svc = @{}; $script:Ev = @(); $script:Pnp = @(); $script:AudioMuted = $false; $script:Net = 'Internet'; $script:Wifi = 'Up'
function Log($t) { [IO.File]::AppendAllText($env:LOG, "$t`n") }
function SvcOf($n) { if (-not $script:Svc[$n]) { $script:Svc[$n] = [pscustomobject]@{ Name = $n; DisplayName = $n; StartMode = 'Auto'; State = 'Running'; Status = 'Running' } }; $script:Svc[$n] }
function Get-CimInstance { param($ClassName, $Filter, $ErrorAction) if ($Filter -match "Name='(.*)'") { SvcOf $Matches[1] } elseif ($ClassName -eq 'Win32_ComputerSystem') { [pscustomobject]@{ PartOfDomain = $false } } }
function Get-Service { param($Name, $ErrorAction) SvcOf $Name }
function Set-Service { param($Name, $StartupType, $ErrorAction) Log "set $Name $StartupType"; (SvcOf $Name).StartMode = $StartupType }
function Start-Service { param($Name, $ErrorAction) foreach ($x in $Name) { Log "start $x"; (SvcOf $x).Status = 'Running' } }
function Stop-Service { param($Name, [switch]$Force, $ErrorAction) Log "stop $Name" }
function Restart-Service { param($Name, [switch]$Force, $ErrorAction) Log "restart $Name" }
function Get-WinEvent { param($FilterHashtable, $LogName, $FilterXPath, $MaxEvents, $ErrorAction) @($script:Ev | Where-Object { $FilterHashtable -and $_.Log -eq $FilterHashtable.LogName -and $FilterHashtable.Id -contains $_.Id -and $_.TimeCreated -ge $FilterHashtable.StartTime }) }
function Get-PnpDevice { param($Class, $ErrorAction) $script:Pnp }
function Get-NetAdapter { param([switch]$Physical, $Name, $ErrorAction) [pscustomobject]@{ Name = 'Wi-Fi'; NdisPhysicalMedium = 9; Status = $script:Wifi } }
function Enable-NetAdapter { Log 'enable adapter' }
function Get-NetConnectionProfile { [pscustomobject]@{ IPv4Connectivity = $script:Net } }
function Get-TimeZone { [pscustomobject]@{ Id = 'GMT Standard Time' } }
function LoadAudio { return $false }
function Start-Sleep { }
function TcpOpen { return $false }
function Get-Printer { }
function Event($log, $id, $ago, $props) { [pscustomobject]@{ Log = $log; Id = $id; TimeCreated = (Get-Date).AddMinutes(-$ago); Properties = @($props | ForEach-Object { [pscustomobject]@{ Value = $_ } }) } }
'''
    def go(self, setup, *args, rc=None):
        f = self.here / "apps-windows.ps1"; s = (APPS / f.name).read_text(encoding="utf-8"); mark = "$IsAdmin = $false\n"; self.assertEqual(s.count(mark), 1)
        s = s.replace(mark, self.MOCK + setup + "\n" + mark).replace("\nif ($Undo) {", "\n$IsAdmin = $true\nif ($Undo) {", 1); f.write_text(s, encoding="utf-8")
        for x in ("Windows", "pd", "tmp"): (self.d / x).mkdir(exist_ok=True)
        r = subprocess.run([PWSH, "-NoProfile", "-File", str(f), *args], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                           env={**os.environ, "DOTNET_SYSTEM_GLOBALIZATION_INVARIANT": "1", "POWERSHELL_TELEMETRY_OPTOUT": "1", "HOME": str(self.d / "tmp"), "TEMP": str(self.d / "tmp"), "SystemRoot": str(self.d / "Windows"), "ProgramData": str(self.d / "pd"),
                                "UNBRICK_STICK": str(self.stick), "LOG": str(self.log), "PYTHONUNBUFFERED": "1"}); o = r.stdout + r.stderr
        if rc is not None: self.assertEqual(r.returncode, rc, o)
        if "-Undo" not in args: self.assertTrue(o.strip().splitlines()[-1].startswith("Summary: "), o)
        return o
    def test_updates_and_printing_switched_off_stay_off(self):
        o = self.go("(SvcOf 'wuauserv').StartMode = 'Disabled'; (SvcOf 'Spooler').StartMode = 'Disabled'", "-Only", "update,printers", rc=2)
        self.assertIn("Windows Update is switched off", o); self.assertIn("run the virus scan too", o); self.assertIn("printing is switched off", o); self.assertEqual(self.log.read_text(), ""); self.assertIn("Next step: If you want updates", o)
    FAILS = "$script:Ev = @(1..4 | ForEach-Object { Event 'System' 20 (100 + $_) @('0x80070643', 'KB1') })"
    def test_failed_updates_are_reset_once(self):
        (self.d / "Windows/SoftwareDistribution").mkdir(parents=True); o = self.go(self.FAILS, "-Only", "update", rc=0); self.assertIn("FOUND Windows Update", o); self.assertIn("FIXED Windows Update", o); self.assertNotIn("up to an hour", o); self.assertFalse((self.d / "Windows/SoftwareDistribution").exists())
        self.assertNotIn("FOUND", self.go(self.FAILS, "-Only", "update", rc=0)); o = self.go("", "-Undo", "last", rc=0); self.assertIn("put back", o); self.assertTrue((self.d / "Windows/SoftwareDistribution").exists())
    def test_updates_that_worked_later_and_store_apps_are_no_fault(self):
        o = self.go("$script:Ev = @(Event 'System' 19 5 @('KB1')) + @(1..4 | ForEach-Object { Event 'System' 20 (100 + $_) @('0x8', 'KB1') }) + @(1..4 | ForEach-Object { Event 'System' 20 (200 + $_) @('0x8', '9NCBCSZSJRSB-SpotifyAB.SpotifyMusic') })", "-Only", "update", rc=0); self.assertNotIn("FOUND", o)
    def test_devices_switched_off_on_purpose_are_no_driver_error(self):
        dev = "$script:Pnp = @([pscustomobject]@{ Status = 'Error'; Problem = '%s'; Present = $true; InstanceId = 'X'; FriendlyName = 'B' })"
        self.assertNotIn("driver error", self.go(dev % "CM_PROB_DISABLED", "-Only", "bluetooth", rc=0)); self.assertIn("driver error", self.go(dev % "CM_PROB_FAILED_START", "-Only", "bluetooth", "-Mode", "scan", rc=1))
    def test_network_cut_by_unbrick_is_not_switched_back_on(self):
        (self.d / "pd/RepairStickGuardian").mkdir(parents=True); (self.d / "pd/RepairStickGuardian/cut-adapters.txt").write_text("Wi-Fi\n")
        o = self.go("$script:Wifi = 'Disabled'; $script:Net = 'NoTraffic'", "-Only", "wifi", rc=2); self.assertIn("because a program was attacking", o); self.assertNotIn("enable", self.log.read_text())
    def test_browser_locked_by_a_rule(self):
        x = """$script:Vals = @{ %s }
function Test-Path { param($Path, $LiteralPath) "$Path$LiteralPath" -like 'HKLM:*Google*Chrome' }
function Get-Item { param($LiteralPath, $ErrorAction) $o = [pscustomobject]@{}; $o | Add-Member ScriptMethod GetValueNames { @($script:Vals.Keys) }; $o | Add-Member ScriptMethod GetValue { param($n) $script:Vals[$n] }; $o }
function SaveRegKey { $true }
function Remove-ItemProperty { param($LiteralPath, $Name, $ErrorAction) Log "removed $Name"; $script:Vals.Remove($Name) }
"""
        o = self.go(x % "DefaultSearchProviderSearchURL = 'https://find.odd.example/?q='", "-Only", "browsers", rc=2); self.assertIn("forces searches through find.odd.example", o); self.assertNotIn("removed", self.log.read_text())
        self.assertNotIn("WARNING", self.go(x % "DefaultSearchProviderSearchURL = 'https://www.google.com/search?q='", "-Only", "browsers", rc=0))
        o = self.go(x % "HomepageLocation = 'http://www.nationzoom.com/'", "-Only", "browsers"); self.assertIn("Chrome is no longer locked", o); self.assertIn("removed HomepageLocation", self.log.read_text())
    def test_start_up_time_that_was_never_noted_is_not_called_normal(self):
        o = self.go("", "-Only", "startup", "-Mode", "scan", rc=0); self.assertNotIn("normal (0", o)

if __name__ == "__main__": unittest.main()
