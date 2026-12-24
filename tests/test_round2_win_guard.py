# Round two tests for Guardian and the behaviour watch on Windows. They need pwsh (on PATH or in UNBRICK_PWSH) and are
# skipped without it. Every Windows command is a stand-in; only temp folders are touched.
import os, random, shutil, subprocess, tempfile, unittest

SAF = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ScanAndFix")
PWSH = os.environ.get("UNBRICK_PWSH") or shutil.which("pwsh")
def src(n):
    with open(os.path.join(SAF, n), encoding="utf-8") as f: return f.read()

# A pretend Windows: Defender, scheduled tasks, network adapters, and a registry with one signed-in person whose Pictures are on D:
FAKE = r"""
$global:pref = [pscustomobject]@{ EnableControlledFolderAccess = 0; PUAProtection = 0; CloudBlockLevel = 6; CloudExtendedTimeout = 0; MAPSReporting = 1; SubmitSamplesConsent = 1
  EnableNetworkProtection = 0; DisableRealtimeMonitoring = $false; AttackSurfaceReductionRules_Ids = @('01443614-CD74-433A-B99E-2ECDC07BFC25'); AttackSurfaceReductionRules_Actions = @(1) }
$global:tasks = @{}; $global:managed = $false
function Get-MpPreference { $global:pref.PSObject.Copy() }
function Get-MpComputerStatus { [pscustomobject]@{ AntivirusEnabled = $true; IsTamperProtected = $true } }
function Set-MpPreference { $a = @{}; for ($i = 0; $i -lt $args.Count; $i += 2) { $a["$($args[$i])".Trim('-', ':')] = $args[$i + 1] }
  foreach ($k in $a.Keys) { if ($global:managed -and $k -eq 'PUAProtection') { continue }; $v = $a[$k]; if ("$v" -in 'Enabled') { $v = 1 }; if ("$v" -in 'High', 'Advanced') { $v = 2 }; if ("$v" -eq 'SendSafeSamples') { $v = 1 }; $global:pref.$k = $v } }
function Add-MpPreference($AttackSurfaceReductionRules_Ids, $AttackSurfaceReductionRules_Actions) { for ($i = 0; $i -lt @($AttackSurfaceReductionRules_Ids).Count; $i++) {
  $at = [array]::IndexOf(@($global:pref.AttackSurfaceReductionRules_Ids | % { $_.ToLower() }), @($AttackSurfaceReductionRules_Ids)[$i].ToLower())
  if ($at -ge 0) { $global:pref.AttackSurfaceReductionRules_Actions[$at] = @($AttackSurfaceReductionRules_Actions)[$i] } else { $global:pref.AttackSurfaceReductionRules_Ids += @($AttackSurfaceReductionRules_Ids)[$i]; $global:pref.AttackSurfaceReductionRules_Actions += @($AttackSurfaceReductionRules_Actions)[$i] } } }
function Remove-MpPreference {}
function Get-Acl { [pscustomobject]@{} | Add-Member -PassThru ScriptMethod GetOwner { [pscustomobject]@{ Value = $global:owner } } }; $global:owner = 'S-1-5-32-544'
function icacls.exe { $global:LASTEXITCODE = 0; $global:acl = "$args" }
function New-ScheduledTaskAction($Execute, $Argument) { [pscustomobject]@{ Argument = $Argument } }; function New-ScheduledTaskTrigger {}; function New-ScheduledTaskPrincipal {}
function New-ScheduledTaskSettingsSet { "$args" }
function Register-ScheduledTask($TaskName, $Action, $Trigger, $Settings, $Principal, [switch]$Force) { $global:tasks[$TaskName] = @($Action.Argument, $Settings) }
function Start-ScheduledTask($TaskName) { [Console]::WriteLine("BOX $($global:tasks[$TaskName][0])") }
function Unregister-ScheduledTask($TaskName, $Confirm) { $global:tasks.Remove($TaskName) }; function Get-ScheduledTask($TaskName) { if ($global:tasks[$TaskName]) { 1 } }
$global:net = 'Up'; function Get-NetAdapter { [pscustomobject]@{ Name = 'Wi-Fi'; Status = $global:net } }; function Disable-NetAdapter { $global:net = 'Disabled'; [Console]::WriteLine('CUT') }
function Enable-NetAdapter($Name, $Confirm) { if ($Name -ne 'Wi-Fi') { throw 'no such adapter' }; $global:net = 'Up' }
$global:folders = @{ 'My Pictures' = 'D:\Fotos'; 'Personal' = '%USERPROFILE%\Documents'; 'Desktop' = '\\server\desk' }
function Get-ChildItem { if ("$args" -like '*Registry::*') { [pscustomobject]@{ PSChildName = 'S-1-5-21-1-2-3-1001' }; return }; Microsoft.PowerShell.Management\Get-ChildItem @args }
function Get-Item { if ("$args" -like '*Registry::*') { return [pscustomobject]@{} | Add-Member -PassThru ScriptMethod GetValue { if ($args[0] -eq 'USERPROFILE') { 'C:\Users\Jo' } else { $global:folders[$args[0]] } } }; Microsoft.PowerShell.Management\Get-Item @args }
"""

@unittest.skipUnless(PWSH, "PowerShell is not installed")
class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="unbrick-wg-"); self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(self.p("stick", "ScanAndFix")); os.makedirs(self.p("tmp")); self.home = self.p("Users", "Jo")
    def p(self, *a): return os.path.join(self.d, *a)
    def put(self, path, data=b"x"):
        path = self.p(*path.split("/")); os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f: f.write(data if isinstance(data, bytes) else data.encode())
        return path
    def read(self, *a):
        with open(self.p(*a), encoding="utf-8-sig") as f: return f.read()
    def ps(self, text, stdin=""):
        env = dict(os.environ, DOTNET_SYSTEM_GLOBALIZATION_INVARIANT="1", POWERSHELL_TELEMETRY_OPTOUT="1", HOME=self.p("tmp"), TEMP=self.p("tmp"), SystemDrive=self.d,
                   SystemRoot=self.p("Windows"), ProgramData=self.p("pd"), ProgramFiles=self.p("pf"), COMPUTERNAME="PC", USERPROFILE=self.home)
        r = subprocess.run([PWSH, "-NoProfile", "-File", self.put("run.ps1", text)], env=env, capture_output=True, text=True, timeout=110, input=stdin)
        return r.stdout + r.stderr

class Guardian(Base):
    def setUp(self):
        super().setUp()
        t = src("guardian.ps1").replace("if (-not $isAdmin)", "if ($false)").replace("$env:SystemDrive\\Users", "$env:SystemDrive/Users")
        self.g = self.put("stick/ScanAndFix/guardian.ps1", t); self.h = self.p("pd", "RepairStickGuardian")
    def trip(self):      # the tripwire as installed, with a pretend culprit and freezer
        t = src("guardian.ps1"); i = t.index("$Tripwire = @'\n") + 15; t = t[i:t.index("\n'@\n", i)]
        i = t.index("function Top-Writers {"); j = t.index("\n}\n", i) + 3
        return self.put("trip.ps1", t[:i] + "function Top-Writers { [pscustomobject]@{ Id = 4242; Name = \"o'dd.exe\"; Path = 'x' } }\n" + t[j:]), t[i:j]
    FREEZER = """Add-Type 'public static class UnbrickFreeze { public static string Suspend(int p) { return null; } public static string Resume(int p) { return null; }
  public static string Dump(int p, string f, uint t) { System.Console.WriteLine("DUMP " + f); return f.Contains("stick") ? "full" : null; } }'
function Get-CimInstance {}
"""
    def test_install_follow_onedrive_alarm_and_undo(self):
        for f in ("Documents", "Desktop", "Pictures", "OneDrive - Work/Documents"): os.makedirs(self.p("Users", "Jo", *f.split("/")))
        os.makedirs(self.p("Users", "Jo", "Pictures", "!0000-do-not-touch.jpg"))      # stands for a folder Windows won't let us write in
        trip, _ = self.trip()
        o = self.ps(FAKE + self.FREEZER + f"""& '{self.g}' install; "RULE $($global:pref.AttackSurfaceReductionRules_Actions[0]) CLOUD $($global:pref.CloudBlockLevel) RULES $($global:pref.AttackSurfaceReductionRules_Ids.Count)"
'=== again'; & '{self.g}' install
'=== moved'; Move-Item '{self.home}/Documents' '{self.home}/OneDrive'; New-Item -ItemType Directory '{self.home}/OneDrive/Dokumente' | Out-Null
Move-Item '{self.home}/OneDrive/!0000-do-not-touch.docx' '{self.home}/OneDrive/Dokumente/'; & '{trip}'; "TRIPPED $(Test-Path '{self.h}/tripped')"; Get-Content '{self.h}/bait.txt'
'=== attack'; Rename-Item '{self.home}/OneDrive/Dokumente/!0000-do-not-touch.docx' '!0000-do-not-touch.docx.lockd'; & '{trip}'; "TRIPPED $(Test-Path '{self.h}/tripped')"
'=== install after'; & '{self.g}' install; "ACL $global:acl"
'=== reconnect'; Add-Content '{self.h}/cut-adapters.txt' 'Old VPN'; & '{self.g}' reconnect
'=== uninstall'; & '{self.g}' uninstall; Get-ChildItem '{self.p('Users')}' -Recurse -Force -File | % {{ "LEFT $($_.Name)" }}; "CFA $($global:pref.EnableControlledFolderAccess)"
'=== twice'; & '{self.g}' uninstall""")
        part = dict((x.split("\n", 1) + [""])[:2] for x in ("first\n" + o).split("=== "))
        a = part["first"]; self.assertIn("3 hidden bait files", a); self.assertIn("1 folder(s) could not be given a bait file", a); self.assertIn("FIXED Guardian is on. Next: unplug", a)
        self.assertIn("RULE 1 CLOUD 6 RULES 8", a)      # what was already stricter is not turned down
        self.assertIn("3 hidden bait files", part["again"])
        self.assertIn("TRIPPED False", part["moved"]); self.assertIn("Dokumente", part["moved"]); self.assertNotIn(os.path.join("Jo", "Documents", "!0000"), part["moved"])
        a = part["attack"]; self.assertIn("TRIPPED True", a)
        order = [a.index(x) for x in ("CUT", "'o_dd.exe'' was frozen", "DUMP", "now shut down this PC")]; self.assertEqual(order, sorted(order))      # told before the slow part, then what to do
        self.assertIn("internet is still off since an earlier alarm", part["install after"]); self.assertNotIn("Guardian is on.", part["install after"])
        self.assertRegex(part["install after"], r"ACL \S+memory /inheritance:r /grant:r \*S-1-5-18:\S+ \*S-1-5-32-544:\S+\n")      # saved memory: administrators only
        a = part["reconnect"]; self.assertIn("'Wi-Fi' switched back on", a); self.assertIn("'Old VPN' is not on this PC any more", a)
        self.assertIn("tripwire watching again", a)
        a = part["uninstall"]; self.assertIn("FIXED Guardian removed", a); self.assertIn("CFA 0", a); self.assertEqual([l for l in a.splitlines() if l.startswith("LEFT")], ["LEFT !0000-do-not-touch.docx.lockd"])
        self.assertIn("nothing to remove", part["twice"])
    def test_uninstall_says_what_it_leaves_on(self):
        for off, want in (("$true", True), ("$false", False)):
            o = self.ps(FAKE + f"$global:pref | Add-Member -Force DisableRealtimeMonitoring {off}; & '{self.g}' install; & '{self.g}' uninstall"); self.assertIn("put back as they were", o); self.assertEqual("it was left on" in o, want, o)
    def test_honest_when_windows_ignores_it_and_strangers_folder_not_used(self):
        self.put("Users/Jo/Documents/a.txt"); self.put("pd/RepairStickGuardian/defender-before.json", "{}")
        o = self.ps(FAKE + f"$global:managed = $true; $global:owner = 'S-1-5-21-9'; & '{self.g}' install; function icacls.exe {{ $global:LASTEXITCODE = 5 }}; & '{self.g}' install; \"EXIT $LASTEXITCODE\"")
        self.assertIn("could not switch on: blocking of unwanted apps", o); self.assertNotIn("Defender now has: ransomware shield, blocking of unwanted", o)
        self.assertTrue([d for d in os.listdir(self.p("pd")) if "not-ours" in d]); self.assertIn("could not finish", o); self.assertIn("EXIT 1", o)
    def test_frozen_programs_are_asked_about_and_numbers_reused_are_ignored(self):
        t, _ = self.trip(); self.put("pd/RepairStickGuardian/tripwire.ps1")
        go = FAKE + self.FREEZER + f"$began = (Get-Process -Id $PID).StartTime.ToFileTimeUtc()\n\"$PID|$began|word.exe\", \"$PID|123|other.exe\" | Set-Content '{self.h}/frozen.txt'\n"
        o = self.ps(go + f"& '{self.g}' reconnect; '=== yes'; function Read-Host {{ 'y' }}; & '{self.g}' reconnect")
        a, b = o.split("=== yes"); self.assertIn("word.exe", a); self.assertNotIn("other.exe", o); self.assertIn("Left frozen", a); self.assertIn("running again: word.exe", b)
    def test_culprit_calling_itself_svchost_is_seen(self):
        _, fn = self.trip()
        o = self.ps("$env:SystemRoot = 'C:\\Windows'; function Start-Sleep {}; $n = 0\nfunction Row($i, $name, $path, $w) { [pscustomobject]@{ ProcessId = $i; ParentProcessId = 1; Name = $name; ExecutablePath = $path; WriteTransferCount = $w } }\n"
                    "function Get-CimInstance { $script:n++; Row 50 'svchost.exe' 'C:\\Windows\\System32\\svchost.exe' ($n * 90MB); Row 51 'svchost.exe' 'C:\\Users\\Jo\\svchost.exe' ($n * 50MB); Row 52 'a.exe' 'C:\\a.exe' ($n * 5MB) }\n" + fn + "\n\"TOP $(@(Top-Writers)[0].Id)\"")
        self.assertIn("TOP 51", o)
    def test_folders_moved_to_another_drive(self):
        t = src("guardian.ps1"); fn = t[t.index("function Profiles {"):t.index("$isAdmin = $false")] + t[t.index("function Person-Folders {"):t.index("# Bait files: one per")]
        o = self.ps(FAKE + "function Test-Path { $true }\n" + fn + "\nPerson-Folders | % { \"F $($_.Who) $($_.Dir) $($_.Ext)\" }")
        self.assertIn("F C:\\Users\\Jo D:\\Fotos .jpg", o); self.assertIn("C:\\Users\\Jo\\Documents .docx", o); self.assertNotIn("server", o)

class Behaviour(Base):
    def beh(self, body):
        t = src("behaviour-windows.ps1"); t = t[t.index("$ErrorActionPreference"):t.index("# ------------------------------------------------------------------ main:")]
        return self.ps("$env:SystemRoot = 'C:\\Windows'; $Stick = '%s'; $DryRun = $false; $Watch = @()\n" % self.p("stick") + t + "\n$script:State = New-State; function Save-State {}\n" + body)
    def test_scripts_warnings_and_services(self):
        o = self.beh("""$global:rows = @(); function Row($i, $up, $exe, $cmd) { $global:rows += [pscustomobject]@{ ProcessId = $i; ParentProcessId = $up; Name = 'n'; ExecutablePath = $exe; CommandLine = $cmd; WriteTransferCount = 0; KernelModeTime = 0; UserModeTime = 0; CreationDate = "$i" } }
function Get-CimInstance { $global:rows }; function Get-ScheduledTask { $global:asked++ }
Row 10 1 'C:\\o\\WINWORD.EXE' 'w'; Row 11 1 'C:\\c\\chrome.exe' 'c'; Update-Processes 1
Row 20 10 'C:\\p\\powershell.exe' 'powershell.exe -enc AAAA'; Row 21 11 'C:\\p\\cmd.exe' 'cmd.exe /c C:\\Users\\x\\evil.bat'; Row 22 11 'C:\\d\\setup.exe' 'setup'; Row 23 22 'C:\\p\\cmd.exe' 'cmd /c x'
Row 24 11 'C:\\p\\cmd.exe' 'cmd.exe /c C:\\h\\host.bat chrome-extension://abc'; Update-Processes 2; '=== allow'
$p = $script:Procs[20]; $script:State.allow = @(Get-AllowId $p.ident $p.cmd); "SKIP $(Test-Skip $p) $(Test-Skip (@{ pid = 99; name = 'x'; exe = $p.exe; ident = $p.ident; cmd = 'powershell -enc BBBB' }))"
'=== weak'; function Invoke-Protect {}; $q = @{ pid = 500; ppid = 1; name = 'tool.exe'; exe = 'C:\\t.exe'; ident = 'C:\\t.exe'; cmd = ''; events = (New-Object System.Collections.ArrayList); level = 0; floor = 0 }; $script:Procs[500] = $q
foreach ($k in 'unsigned', 'net', 'cpu', 'persist') { Add-Points $q $k $POINTS[$k] $k 100 }; Invoke-Escalate 100; Invoke-Escalate 101
'=== services'; $script:PersistSeen = @{ 'task|a|x' = 'x'; 'service|a|x' = 'x' }; function Get-StartupEntries { @{ 'service|CDPUserSvc_4a1b2|s' = 'C:\\Windows\\System32\\svchost.exe -k u'; 'service|Evil|s' = 'C:\\Windows\\System32\\svchost.exe -k e' } }; Test-Persistence 100""")
        part = dict((x.split("\n", 1) + [""])[:2] for x in ("first\n" + o).split("=== ")); a = part["first"]
        self.assertIn("(process 20) is a script engine started by WINWORD.EXE", a); self.assertIn("(process 21) is a script engine started by chrome.exe", a)
        self.assertNotIn("(process 23)", a); self.assertNotIn("(process 24)", a)
        self.assertIn("SKIP True False", part["allow"])      # allowing one typed-in command does not allow them all
        self.assertEqual(part["weak"].count("ALERT 'tool.exe'"), 1); self.assertIn("run a repair", part["weak"])
        self.assertIn("'Evil'", part["services"]); self.assertNotIn("CDPUserSvc", part["services"])
    def test_tasks_listed_only_when_changed_and_home_warning(self):
        self.put("Windows/System32/Tasks/A")
        o = self.beh(f"""$env:SystemRoot = '{self.p('Windows')}'; $global:asked = 0; function Get-ScheduledTask {{ $global:asked++; [pscustomobject]@{{ TaskPath = '/'; TaskName = "T$asked"; Actions = @([pscustomobject]@{{ Execute = 'x'; Arguments = '' }}) }} }}
[void](Get-Tasks); $n = (Get-Tasks).Count; "ASKED $asked $n"; Set-Content '{self.p('Windows', 'System32', 'Tasks', 'B')}' x; [void](Get-Tasks); "ASKED $asked"; $script:TaskAge -= 400; [void](Get-Tasks); "ASKED $asked"
function Start-Process($FilePath, $WindowStyle, [switch]$PassThru, $ArgumentList) {{ [Console]::WriteLine("BOX $ArgumentList"); [pscustomobject]@{{ Id = 77 }} }}; Show-Warning "Unbrick froze 'a.exe'"; "OURS $($script:Parents[77])"
[void](Load-Native); "ONLINE $([UnbrickNative]::OnlineOnly(5248544)) $([UnbrickNative]::OnlineOnly(525344))"
function Get-Item {{ [pscustomobject]@{{}} | Add-Member -PassThru ScriptMethod GetValue {{ @{{ Personal = 'D:\\Papers'; Desktop = 'D:\\'; 'My Pictures' = '%USERPROFILE%\\Pictures' }}[$args[0]] }} }}
function Get-ChildItem {{ if ("$args" -like '*Registry*') {{ [pscustomobject]@{{ PSChildName = 'S-1-12-1-5-6' }} }} }}; function Test-Path {{ $true }}; "ROOTS $((Get-WatchRoots) -join ' ')" """)
        for w in ("ASKED 1 1", "ASKED 2\n", "ASKED 3", "Popup('Unbrick froze ''a.exe''', 0, 'Unbrick', 4144)", "OURS 1", "ONLINE True False", "ROOTS D:\\Papers\n"): self.assertIn(w, o)

class AutoStart(Base):
    def test_status_without_administrator_rights_is_not_called_broken(self):
        s = self.put("a.ps1", src("autostart-install.ps1").replace("function Do-Status", "function Is-Admin { $global:adm }\nfunction Do-Status", 1)); self.put("pd/Unbrick-AutoStart/trusted.sha256")
        o = self.ps(f"$global:adm = $false; function Get-ScheduledTask {{}}; & '{s}' status; '==='; $global:adm = $true; & '{s}' status; '==='; $global:adm = $false; function Start-Process {{ [pscustomobject]@{{ ExitCode = 0 }} }}; & '{s}' uninstall")
        a, b, c = o.split("==="); self.assertIn("as administrator to see", a); self.assertNotIn("partly", a); self.assertIn("only partly set up", b); self.assertIn("still set up", c)

if __name__ == "__main__": unittest.main()
