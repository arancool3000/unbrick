# Round two tests for the Windows check: the whole scan is run from start to finish with stand-ins for every Windows command.
# Needs pwsh (on PATH or in UNBRICK_PWSH); skipped without it. Only temp folders are touched.
import os, random, re, shutil, subprocess, sys, tempfile, unittest

SAF = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ScanAndFix")
PWSH = os.environ.get("UNBRICK_PWSH") or shutil.which("pwsh")
# the words the app repeats a whole repair for (gui.py PROBLEM), read from there so the two can't drift apart
with open(os.path.join(SAF, "gui.py"), encoding="utf-8") as f: PROBLEM = re.compile(re.search(r'^PROBLEM = re\.compile\(r"(.+)", re\.I\)', f.read(), re.M).group(1), re.I)
def src(n):
    with open(os.path.join(SAF, n), encoding="utf-8") as f: return f.read()
def noise(seed, n): return random.Random(seed).randbytes(n)

# PhotoRec's own rule (menu_photorec): it stops at the first file type it doesn't know, saves nothing and still ends with code 0
PHOTOREC = r'''#!%s
import os, sys, time
a = sys.argv[1:]; out = a[a.index("/d") + 1]; dev, opts = a[a.index("/cmd") + 1:]; log = open("photorec.log", "w")
known = "doc pdf jpg png zip mov tif gif bmp riff mkv mp3 txt".split(); w = opts.split(","); i = 0
while i < len(w):
    if w[i] in ("options", "paranoid", "fileopt", "freespace"): i += 1
    elif w[i] == "everything" or w[i] in known: i += 2
    elif w[i] == "search": break
    else: log.write("Syntax error in command line: " + ",".join(w[i:]) + "\nPhotoRec exited normally.\n"); sys.exit(0)
if "freespace" not in w: log.write("whole disk\n")
os.makedirs(out + ".1"); [open(out + ".1/f%d.jpg" % n, "w").write("x") for n in range(3)]
log.flush(); time.sleep(float(os.environ.get("PHOTOREC_SECONDS", "0")))
log.write("Total: 3 files found\nPhotoRec exited normally.\n")
'''.replace("%s", sys.executable, 1)
STUBS = r'''
$ProgressPreference = 'SilentlyContinue'
function Get-PhysicalDisk { [pscustomobject]@{ FriendlyName = 'Disk A'; HealthStatus = $t_health; OperationalStatus = 'OK'; DeviceId = '0' } }
function Get-StorageReliabilityCounter { process { [pscustomobject]@{ Wear = 3; Temperature = 30; ReadErrorsUncorrected = 0 } } }
function Get-Partition { [pscustomobject]@{ DiskNumber = 0 } }
function Get-Volume { [pscustomobject]@{ HealthStatus = $t_volume } }
function Get-CimInstance($ClassName, $Namespace, $Filter) {
  if ($ClassName -eq 'Win32_LogicalDisk') { return [pscustomobject]@{ DeviceID = 'C:'; FreeSpace = 200GB; Size = 500GB } }
  if ($ClassName -eq 'AntiVirusProduct') { return $t_av }
  if ($ClassName -eq 'Win32_OperatingSystem') { return [pscustomobject]@{ FreePhysicalMemory = $t_mem } }
  if ($ClassName -like 'Battery*') { throw 'none' }
}
function chkdsk.exe { $global:LASTEXITCODE = $t_chkdsk }
function dism.exe { [Console]::WriteLine('DISM RAN'); $global:LASTEXITCODE = 0; 'No component store corruption detected.' }
function sfc.exe { $global:LASTEXITCODE = 0; 'Windows Resource Protection did not find any integrity violations.' }
function Get-Service($Name) { [pscustomobject]@{ Name = $Name; DisplayName = $Name; StartType = 'Manual'; Status = 'Running' } }; function Get-HotFix { }; function Get-WinEvent { throw 'none' }; function powercfg.exe { }
function Test-Connection { $true }; function Get-InternetTimeUtc { }
function Get-MpComputerStatus { if ($t_defender) { [pscustomobject]@{ AntivirusEnabled = $true; RealTimeProtectionEnabled = $t_realtime; IsTamperProtected = $true } } }
function Update-MpSignature { [Console]::WriteLine('UPDATE RAN') }; function Start-MpScan { }; function Get-MpThreatDetection { $t_threats }; function Get-MpThreat { [pscustomobject]@{ ThreatName = 'Trojan:Win32/Test' } }
function Get-AuthenticodeSignature($LiteralPath) { [pscustomobject]@{ Status = $(if ($LiteralPath -match 'signed') { 'Valid' } else { 'NotSigned' }); SignerCertificate = $null } }
function Get-MpPreference { [pscustomobject]@{ EnableControlledFolderAccess = 1 } }; function Set-MpPreference { }
function Start-Process($FilePath, $ArgumentList, $WorkingDirectory, $WindowStyle, [switch]$PassThru) { if ($PassThru) { Microsoft.PowerShell.Management\Start-Process -FilePath $FilePath -ArgumentList $ArgumentList -WorkingDirectory $WorkingDirectory -PassThru } }
function New-JsonStandIn {
  $o = [pscustomobject]@{ MaxJsonLength = 0; RecursionLimit = 0 }
  $o | Add-Member ScriptMethod DeserializeObject { param($t) $t | ConvertFrom-Json -AsHashtable }
  $o | Add-Member ScriptMethod Serialize { param($j) $j | ConvertTo-Json -Depth 50 -Compress }; $o
}
function Get-Process($Name, $Id) { if ($Name -and $Name -eq $t_open) { [pscustomobject]@{ Name = $Name } } }
$t_open = ''; $t_health = 'Healthy'; $t_volume = 'Healthy'; $t_chkdsk = 0; $t_defender = $true; $t_realtime = $true; $t_threats = @(); $t_av = @(); $t_mem = 8MB
'''

@unittest.skipUnless(PWSH, "PowerShell is not installed")
class WholeScan(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="unbrick-win2-"); self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(self.p("tmp")); os.makedirs(self.p("Users", "Jo", "Downloads"))
        for n in ("windows-scan-fix.ps1", "ransomware.ps1", "quarantine.ps1", "notification-spam.ps1"):
            t = src(n).replace("if (-not $isAdmin)", "if ($false)").replace("$env:SystemDrive\\Users", "$env:SystemDrive/Users").replace("$out\\f", "$out/f").replace("$out\\photorec", "$out/photorec").replace("5000)", "300)")      # look more often than every 5 seconds
            t = re.sub(r"function Get-InternetTimeUtc \{.*?\n\}\n", "", t, flags=re.S)      # never the real internet
            self.put("stick/ScanAndFix/" + n, t.replace("Add-Type -AssemblyName System.Web.Extensions", "").replace("New-Object System.Web.Script.Serialization.JavaScriptSerializer", "New-JsonStandIn"))
        self.put("stick/Tools/clamav-db/main.cvd", "x")
    def p(self, *a): return os.path.join(self.d, *a)
    def put(self, path, data, mode=0o644):
        path = self.p(*path.split("/")); os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f: f.write(data if isinstance(data, bytes) else data.encode())
        os.chmod(path, mode); return path
    def clam(self, body):
        if os.name == "nt": self.skipTest("the stand-in scanner is a shell script")      # real Windows runs the real check instead
        self.put("stick/Tools/Windows/clamav/clamscan.exe", "#!/bin/sh\necho \"$@\" >'%s'\n%s\n" % (self.p("args"), body), 0o755)
    def scans(self, mode, setups, script="windows-scan-fix.ps1", **env):      # several situations in one go, as PowerShell is slow to start
        f = self.put("run.ps1", STUBS + "".join("\n& {\n%s\n& '%s' -Mode %s\n}\n'%%%%%%'" % (x, self.p("stick", "ScanAndFix", script), mode) for x in setups))
        e = dict(os.environ, DOTNET_SYSTEM_GLOBALIZATION_INVARIANT="1", POWERSHELL_TELEMETRY_OPTOUT="1", HOME=self.p("tmp"), TEMP=self.p("tmp"), SystemDrive=self.d,
                 SystemRoot=self.p("Windows"), ProgramData=self.p("pd"), ProgramFiles=self.p("pf"), COMPUTERNAME="PC", **env)
        r = subprocess.run([PWSH, "-NoProfile", "-File", f], env=e, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        self.assertNotRegex(r.stdout + r.stderr, r"Exception|At line:|\x1b\[31;1m"); outs = r.stdout.split("%%%")[:-1]; self.assertEqual(len(outs), len(setups)); return outs
    def scan(self, mode, setup="", script="windows-scan-fix.ps1", **env): return self.scans(mode, [setup], script, **env)[0]
    def result(self, out): return [l for l in out.splitlines() if l.strip()][-1]
    def loops(self, out): return [l for l in out.splitlines() if PROBLEM.search(l)]

    def test_healthy_pc(self):
        self.clam("echo '/a: OK'; echo '/b: OK'; echo '/a: OK'")
        o = self.scan("scan"); self.assertIn("nothing found (2 files checked)", o)      # the same file twice counts once
        self.assertEqual(self.result(o), "Result: no problems found. There is nothing you need to do.")
        self.assertRegex(o, r"Done\. Report saved to .+\.txt\n"); self.assertLess(len(o.splitlines()), 60); self.assertNotIn("UPDATE RAN", o)      # a check changes nothing
    def test_auto_locks_away_and_does_not_make_the_app_loop(self):
        a, b, c = (self.put("Users/Jo/Downloads/" + n, "MZ" + n) for n in ("a.exe", "signed.exe", "Outlook.pst"))
        self.clam("cat <<'E'\n%s: Win.Bad FOUND\n%s: Win.Bad FOUND\n%s: Win.Bad FOUND\n%s: Win.Bad FOUND\nE\nexit 1" % (a, a, b, c))
        o = self.scan("auto"); self.assertFalse(os.path.exists(a)); self.assertTrue(os.path.exists(b) and os.path.exists(c)); self.assertEqual(o.count("FOUND: "), 1)
        self.assertIn("1 thing fixed, 2 to look at. Do this next: restart the PC", self.result(o)); self.assertNotIn("SHA256", o)
        with open(self.p("stick", "Reports", os.listdir(self.p("stick", "Reports"))[0]), encoding="utf-8-sig") as f: self.assertRegex(f.read(), r"size 7 bytes, SHA256 [0-9A-F]{64}")
        with open(self.p("args")) as f: self.assertIn(".unbrick-quarantined(-[0-9]+-[0-9]+)?$", f.read())      # skipped, but not evil.unbrick-quarantined.exe
        self.clam("cat <<'E'\n%s: Win.Bad FOUND\n%s: Win.Bad FOUND\nE\nexit 1" % (b, c))      # what is left behind can't be fixed by going round again
        o = self.scan("auto"); self.assertEqual(self.loops(o), []); self.assertEqual(o.count("ALERT possible virus"), 2)
    def test_missing_scanner_parts_do_not_make_the_app_loop(self):
        self.clam("echo 'LibClamAV Error: cli_loaddbdir: No supported database files found in x' >&2; exit 2")
        a, b = self.scans("auto", ["", "Remove-Item '%s' -Recurse" % self.p("stick", "Tools", "clamav-db")])
        self.assertIn("could not run properly", a); self.assertIn("is missing from the stick", b); self.assertEqual(self.loops(a + b), [])
    def test_scan_that_never_ends_is_stopped(self):
        f = self.p("stick", "ScanAndFix", "windows-scan-fix.ps1")
        with open(f, encoding="utf-8") as h: t = h.read()
        self.assertIn("$limit = if ($Mode -eq 'scan') { 15 } else { 120 }", t); self.put("stick/ScanAndFix/windows-scan-fix.ps1", t.replace("{ 15 } else { 120 }", "{ 0.02 } else { 0.02 }"))
        self.clam("echo '/a: OK'; echo $$ >'%s'; exec sleep 50" % self.p("pid")); o = self.scan("scan"); self.assertIn("nothing found so far", o)
        with open(self.p("pid")) as h: pid = int(h.read())
        try:
            with open("/proc/%d/cmdline" % pid) as h: self.assertNotIn("sleep", h.read())
        except FileNotFoundError: pass
    def test_failing_disk_comes_first_and_is_not_hammered(self):
        self.clam("echo ran >'%s'" % self.p("clamran")); bad = "$t_health = 'Unhealthy'"
        a, b = self.scans("auto", [bad, bad + "; if (Test-Path '%s') { 'HAMMERED' }; function Get-Partition { [pscustomobject]@{ DiskNumber = 1 } }" % self.p("clamran")])
        self.assertNotIn("DISM RAN", a); self.assertNotIn("HAMMERED", b); self.assertIn("Do this next: copy your files to another drive today", self.result(a)); self.assertIn("DISM RAN", b)      # b: another disk, so Windows is still repaired
    def test_chkdsk_that_could_not_look_schedules_nothing(self):
        a, b = self.scans("auto", ["$t_chkdsk = 3", "$t_chkdsk = 3; $t_volume = 'Warning'"])
        self.assertIn("could not finish this check", a); self.assertNotIn("Schedule a full disk repair", a); self.assertIn("errors that need a repair", b)
    def test_protection_that_is_off_is_said(self):
        av = "$t_defender = $false; $t_av = @([pscustomobject]@{ displayName = 'Avast'; productState = %s })"
        a, b, c = self.scans("scan", ["$t_realtime = $false", av % "0x40000", av % "0x41000"])
        self.assertIn("turn on real-time protection", self.result(a)); self.assertIn("turn on Microsoft Defender", self.result(b)); self.assertIn("Avast protects this PC", c)
    def test_what_defender_found_while_clamav_ran(self):
        t = "$t_threats = @([pscustomobject]@{ ThreatID = 7; InitialDetectionTime = (Get-Date).AddSeconds(5); ActionSuccess = %s })"
        a, b = self.scans("scan", [t % "$true", t % "$false"]); self.assertIn("FIXED Defender dealt with Trojan:Win32/Test", a); self.assertIn("remove what Defender found", self.result(b))
    def test_a_check_does_not_update_defender(self):
        """On a real PC the "look only" check made Defender replace its own program files."""
        self.put("stick/Tools/clamav-db/main.cvd", b"x" * 1000000); old = "function Get-MpComputerStatus { [pscustomobject]@{ RealTimeProtectionEnabled = $true; IsTamperProtected = $true; AntivirusEnabled = $true; AMServiceEnabled = $true; AntivirusSignatureAge = 30 } }"
        a, b = self.scan("scan", old), self.scan("auto")
        self.assertNotIn("UPDATE RAN", a); self.assertIn("30 days old", a); self.assertIn("UPDATE RAN", b)
    def test_small_memory(self):
        self.put("stick/Tools/clamav-db/main.cvd", b"x" * 1000000); self.clam("echo '/a: OK'")
        o = self.scan("scan", "$t_mem = 1000"); self.assertIn("too little free memory", o); self.assertIn("not every check could run", self.result(o))
    def test_online_only_parts_are_left_out(self):
        t = src("windows-scan-fix.ps1"); fn = t[t.index("function Has-OnlineOnly"):t.index("function GB(")]
        for f in ("Users/Jo/OneDrive/Work \u00e9/a.txt", "Users/Jo/OneDrive/Home/b.txt"): self.put(f, "x")
        fn = fn.replace("[int]$k.Attributes -band 0x441000", "$k.Name -eq 'a.txt'")
        f = self.put("run.ps1", "function Say($t) { Write-Host \"SAY$t\" }\nfunction Profiles { Get-ChildItem '%s' }\n%s\nSkip-Online" % (self.p("Users"), fn))
        o = subprocess.run([PWSH, "-NoProfile", "-File", f], capture_output=True, text=True, timeout=60, env=dict(os.environ, HOME=self.p("tmp"))).stdout
        self.assertRegex(o, r"--exclude-dir=\^.*OneDrive(/|\\\\)Work\\ \[\^\\\\\]\+\$"); self.assertNotIn("Home", o)

    def test_self_repair_is_honest_about_other_languages(self):      # PowerShell runs here without a language, so this is "not English"
        self.put("stick/ScanAndFix/selfheal-windows.ps1", src("selfheal-windows.ps1").replace("(IsAdmin)", "($true)"))
        f = self.put("run.ps1", "function Register-ScheduledTask { 'SCHEDULED' }\n& '%s' install" % self.p("stick", "ScanAndFix", "selfheal-windows.ps1"))
        o = subprocess.run([PWSH, "-NoProfile", "-File", f], capture_output=True, text=True, timeout=60, env=dict(os.environ, DOTNET_SYSTEM_GLOBALIZATION_INVARIANT="1", HOME=self.p("tmp"), ProgramData=self.p("pd"))).stdout
        self.assertIn("WARNING: self-repair can only read", o); self.assertNotIn("SCHEDULED", o); self.assertNotIn("FIXED", o)

    # ---- pop-ups
    def test_scam_popups_are_said_and_removed(self):
        f = self.put("Users/Jo/AppData/Local/Google/Chrome/User Data/Default/Preferences", '{"x":{"y":[1,2]},"profile":{"content_settings":{"exceptions":{"notifications":{"https://virus-alert.live:443,*":{"setting":1},"https://www.bbc.co.uk:443,*":{"setting":1}}}}}}')
        a = self.scan("scan", script="notification-spam.ps1"); self.assertIn("WARNING 1 site(s) that look like scams can show pop-ups in Chrome", a)
        b, c = self.scans("auto", ["$t_open = 'chrome'", ""], script="notification-spam.ps1"); self.assertIn("WARNING Chrome is open", b); self.assertIn("FIXED removed 1 site(s) from Chrome notifications", c)
        with open(f) as h: t = h.read()
        self.assertNotIn("virus-alert", t); self.assertIn("bbc", t); self.assertIn('"y":[1,2]', t)

    # ---- ransomware
    def rans(self, mode="auto", setup="", **env):
        if os.name == "nt": self.skipTest("the stand-in scanner is a shell script")      # real Windows runs the real check instead
        self.put("stick/Tools/Windows/testdisk/testdisk-7.2/photorec_win.exe", PHOTOREC, 0o755)
        return self.scan(mode, setup, "ransomware.ps1", **env)
    def attack(self):
        for i in range(60): self.put(f"Users/Jo/Documents/m{i}.docx.wncry", b"WANACRY!" + noise(i, 6000))      # its own opening bytes on every file
    def test_ransomware_with_its_own_header(self):
        self.attack(); o = self.rans("scan"); self.assertIn("60 recent files now end in '.wncry'", o); self.assertIn("unplug this PC", self.result(o))
    def test_note_hidden_among_ordinary_readmes(self):
        for i in range(30): self.put(f"Users/Jo/apps/{i}/readme.txt", "How to install."); os.utime(self.p("Users", "Jo", "apps", str(i), "readme.txt"), (1e9 + i, 1e9 + i)) if i % 2 else None
        for i in range(4): self.put(f"Users/Jo/docs/{i}/readme.txt", "All of your files are currently encrypted. Install Tor browser.")
        self.assertIn("ransom note 'readme.txt' appears in 4 folders", self.rans("scan"))
    def test_compressed_and_signed_files_are_not_ransomware(self):
        for i in range(60): self.put(f"Users/Jo/web/m{i}.js.br", noise(i, 6000)); self.put(f"Users/Jo/post/m{i}.pdf.p7m", b"\x30\x82\x01" + noise(i, 6000)); self.put(f"Users/Jo/data/m{i}.bin", noise(i, 6000))
        o = self.rans("scan"); self.assertIn("No signs of ransomware.", o); self.assertIn("Result: no sign of locked files", self.result(o))
    def test_deleted_originals_really_come_back(self):
        self.attack(); o = self.rans(); self.assertIn("FIXED 3 recovered files", o); self.assertNotIn("may be more", o)
        with open(self.p("stick", "Recovered", "PC-ransomware", "photorec.log")) as f: self.assertNotRegex(f.read(), "Syntax|whole disk")
        self.assertLess(o.index("ransomware shield"), o.index("Deleted originals")); self.assertIn("Files recovered earlier", self.rans())
    def test_never_recovers_onto_the_disk_being_searched(self):
        self.attack(); f = self.p("stick", "ScanAndFix", "ransomware.ps1")
        with open(f, encoding="utf-8") as h: t = h.read()
        self.put("stick/ScanAndFix/ransomware.ps1", t.replace("$stickRoot = [IO.Path]::GetPathRoot($Stick)", "$stickRoot = \"$env:SystemDrive\\\""))
        self.assertIn("would overwrite the files you want back", self.rans()); self.assertFalse(os.path.exists(self.p("stick", "Recovered")))
    def test_full_stick_stops_the_search(self):
        self.attack(); t = "$global:asked = 0; function Get-CimInstance($ClassName, $Filter) { if ($Filter -like 'DeviceID*') { [pscustomobject]@{ FreeSpace = $(if ($global:asked++) { 100MB } else { 50GB }) } } }"
        o = self.rans(setup=t, PHOTOREC_SECONDS="25"); self.assertIn("because the stick is nearly full", o); self.assertIn("FIXED 3 recovered files", o)

if __name__ == "__main__": unittest.main()
