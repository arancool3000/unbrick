# Audit tests for the Windows scripts. The PowerShell tests need pwsh (on PATH or in UNBRICK_PWSH) and are skipped without it.
# Every Windows command is a stand-in function; only temp folders are touched.
import os, random, re, shutil, subprocess, tempfile, unittest

SAF = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ScanAndFix")
FILES = ["windows-scan-fix.ps1", "behaviour-windows.ps1", "guardian.ps1", "defender-shield.ps1", "autostart-install.ps1",
         "ransomware.ps1", "quarantine.ps1", "notification-spam.ps1", "selfheal-windows.ps1"]
PWSH = os.environ.get("UNBRICK_PWSH") or shutil.which("pwsh")
need = unittest.skipUnless(PWSH, "PowerShell is not installed")
def src(n):
    with open(os.path.join(SAF, n), encoding="utf-8") as f: return f.read()
def noise(seed, n): return random.Random(seed).randbytes(n)

class Static(unittest.TestCase):
    def test_powershell_51_encoding(self):
        for n in FILES:
            with open(os.path.join(SAF, n), "rb") as f: b = f.read()
            self.assertTrue(b.startswith(b"\xef\xbb\xbf") or all(c < 128 for c in b), n + " has accents but no BOM")
    def test_language_independent_admins(self):
        for n in ("defender-shield.ps1", "selfheal-windows.ps1"): self.assertNotIn("IsInRole('Administrators')", src(n))
        self.assertNotIn("'Administrators:", src("defender-shield.ps1"))
    def test_scan_never_installs_the_shield(self):
        self.assertNotRegex(src("windows-scan-fix.ps1"), r"\$sh install")

@need
class Run(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="unbrick-win-"); self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(self.p("stick", "ScanAndFix")); os.makedirs(self.p("tmp"))
    def p(self, *a): return os.path.join(self.d, *a)
    def put(self, path, data):
        path = self.p(*path.split("/")); os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f: f.write(data if isinstance(data, bytes) else data.encode())
        return path
    def ps(self, text):
        f = self.put("run.ps1", text)
        env = dict(os.environ, DOTNET_SYSTEM_GLOBALIZATION_INVARIANT="1", POWERSHELL_TELEMETRY_OPTOUT="1", HOME=self.p("tmp"), TEMP=self.p("tmp"),
                   SystemDrive=self.d, SystemRoot=self.p("Windows"), ProgramData=self.p("pd"), ProgramFiles=self.p("pf"), COMPUTERNAME="PC", USERPROFILE=self.p("Users", "Jo"))
        r = subprocess.run([PWSH, "-NoProfile", "-File", f], env=env, capture_output=True, text=True, errors="replace", timeout=60, stdin=subprocess.DEVNULL)
        return r.stdout + r.stderr
    def script(self, n):      # a copy that thinks it is an administrator, with paths this system understands
        t = src(n).replace("if (-not $isAdmin)", "if ($false)").replace("(IsAdmin)", "($true)").replace("$env:SystemDrive\\Users", "$env:SystemDrive/Users")
        self.put("stick/ScanAndFix/" + n, t); return self.p("stick", "ScanAndFix", n)
    def part(self, n, a, b):  # one piece of a script
        t = src(n); i = t.index(a); return t[i:t.index(b, i)]

    # ---- notification pop-ups
    def test_ordinary_sites_not_scams(self):
        fn = self.part("notification-spam.ps1", "$words =", "Say \"`n[pop-ups]")
        good = ["https://www.windowscentral.com:443,*", "https://www.bbc.co.uk:443,*", "https://news.sky.com:443,*", "https://app.clickup.com:443,*",
                "https://www.youtube.com:443,*", "https://scandinavian.example:443,*", "https://abc.xyz:443,*", "https://securebank.example:443,*"]
        bad = ["https://virus-alert.example:443,*", "https://click-allow.com:443,*", "https://captcha77.top:443,*"]
        out = self.ps(fn + "\n" + "\n".join(f"\"$(Is-Scam '{s}')\"" for s in good + bad))
        self.assertEqual(out.split(), ["False"] * len(good) + ["True"] * len(bad))

    # ---- ransomware check
    def rans(self): return self.ps(f"function Get-CimInstance {{}}\nfunction Get-MpComputerStatus {{}}\n& '{self.script('ransomware.ps1')}' -Mode scan -Report '{self.p('rep.txt')}'")
    def test_developer_and_readmes_are_not_ransomware(self):
        for i in range(60): self.put(f"Users/Jo/code/m{i}.java", "class A { int x; }\n" * 400)
        for i in range(60): self.put(f"Users/Jo/3d/m{i}.blend", b"\x28\xb5\x2f\xfd" + noise(i, 6000))
        for i in range(5): self.put(f"Users/Jo/apps/{i}/README.txt", "How to install. Your files are kept in Documents.")
        self.assertIn("No signs of ransomware.", self.rans())
    def test_real_ransomware_still_found(self):
        for i in range(60): self.put(f"Users/Jo/Documents/m{i}.docx.lockd", noise(i, 6000))
        for i in range(3): self.put(f"Users/Jo/d{i}/README.txt", "All your files have been encrypted! Buy bitcoin for the decryptor.")
        o = self.rans(); self.assertIn("ALERT", o); self.assertIn("60 recent files now end in '.lockd'", o); self.assertIn("appears in 3 folders", o)

    # ---- quarantine
    def quar(self, f, sig="Win.Test", status="NotSigned", extra=""):
        s = self.script("quarantine.ps1")
        return self.ps(f"function Get-AuthenticodeSignature {{ [pscustomobject]@{{ Status = '{status}'; SignerCertificate = [pscustomobject]@{{ Subject = 'CN=X' }} }} }}\n{extra}\n"
                       f"& '{s}' -File '{f}' -Signature '{sig}' -QDir '{self.p('q')}' -Report '{self.p('rep.txt')}' -Mode auto")
    def test_quarantine_leaves_mail_and_signed_programs(self):
        f = self.put("Users/Jo/Outlook.pst", "mail"); self.assertIn("mailbox", self.quar(f)); self.assertTrue(os.path.exists(f))
        f = self.put("Users/Jo/a.exe", "MZ"); self.assertIn("false alarm", self.quar(f, status="Valid")); self.assertTrue(os.path.exists(f))
        self.assertIn("only a guess", self.quar(f, sig="Heuristics.X")); self.assertTrue(os.path.exists(f))
    def test_quarantine_twice(self):
        f = self.put("Users/Jo/a.exe", "MZ"); self.assertIn("FIXED", self.quar(f)); self.assertFalse(os.path.exists(f))
        self.assertIn("already quarantined", self.quar(f + ".unbrick-quarantined"))
        self.put("Users/Jo/a.exe", "MZ"); self.assertIn("FIXED", self.quar(f)); self.assertEqual(len([n for n in os.listdir(self.p("Users", "Jo")) if n.startswith("a.exe.")]), 2)
    def test_quarantine_garbled_accents(self):
        f = self.put("Users/José/a.exe", "MZ")
        o = self.quar(f.encode().decode("latin-1"), extra="[Console]::OutputEncoding = [Text.Encoding]::GetEncoding(28591)")
        self.assertFalse(os.path.exists(f), o)

    # ---- the main scan's ClamAV step
    def clam(self, lines, code):
        if os.name == "nt": self.skipTest("the stand-in scanner is a shell script")      # real Windows runs the real check instead
        self.put("clam.sh", "#!/bin/sh\necho \"$@\" >'%s'\ncat <<'E'\n%s\nE\nexit %d\n" % (self.p("args"), lines, code)); os.chmod(self.p("clam.sh"), 0o755)
        self.put("db/x.cvd", "x"); t = self.part("windows-scan-fix.ps1", "    $hits = 0; $broken", "\n  }\n\n  $mp = $null")
        fn = self.part("windows-scan-fix.ps1", "function Has-OnlineOnly", "function GB")
        return self.ps(f"function Say($t) {{ $t }}\nfunction Warn($t) {{ \"WARNING $t\" }}\nfunction Alert($t) {{ \"ALERT $t\" }}\nfunction Profiles {{}}\nfunction Note-Failure {{}}\nfunction Next-Step {{}}\n{fn}\n$limit = 9; $Mode = 'scan'; $clam = '{self.p('clam.sh')}'; $db = '{self.p('db')}'\n{t}")
    def test_locked_files_are_not_a_broken_database(self):
        o = self.clam("WARNING: Can't open file C:\\Users\\Jo\\NTUSER.DAT: Permission denied\nC:\\x: Access denied ERROR", 2)
        self.assertIn("nothing found (0 files checked, 2 in use", o); self.assertNotIn("WARNING", o)
    def test_broken_database_is_reported(self):
        self.assertIn("could not run properly", self.clam("LibClamAV Error: cli_loaddbdir: No supported database files found in x", 2))
        self.assertIn("could not run properly", self.clam("", 134)); self.assertIn("ClamAV: nothing found (1 files checked)\n", self.clam("C:\\a: OK", 0)); self.assertIn("could not run properly", self.clam("", 0))
    def test_many_hits_are_capped(self):
        o = self.clam("\n".join(f"C:\\f{i}: Bad.X FOUND" for i in range(500)), 1); self.assertLess(o.count("Bad.X"), 11); self.assertIn("500 suspicious files in total", o)

    # ---- self-repair
    def test_unclear_sfc_answer_repairs_nothing(self):
        fn = self.part("selfheal-windows.ps1", "function RunCheck", "function Install")
        def run(ans): return self.ps(f"function Say($t) {{ $t }}\nfunction Note {{}}\nfunction sfc.exe {{ '{ans}' }}\nfunction DISM.exe {{ [Console]::WriteLine('DISM RAN') }}\n{fn}\nRunCheck")
        self.assertNotIn("DISM RAN", run("Der Windows-Ressourcenschutz hat keine Integritätsverletzungen gefunden."))
        self.assertIn("DISM RAN", run("Windows Resource Protection found integrity violations."))
        self.assertIn("intact", run("Windows Resource Protection did not find any integrity violations."))

    # ---- Defender shield
    SHIELD = """$global:pref = @{ ids = @('56A863A9-875E-4185-98A7-B882C64B5CE5'); acts = @(2); pua = 2; net = 0; ex = @('C:\\Dev') }
function Get-MpPreference { [pscustomobject]@{ AttackSurfaceReductionRules_Ids = $pref.ids; AttackSurfaceReductionRules_Actions = $pref.acts; ExclusionPath = $pref.ex; PUAProtection = $pref.pua; EnableNetworkProtection = $pref.net } }
function Get-MpComputerStatus { [pscustomobject]@{ AntivirusEnabled = $av; RealTimeProtectionEnabled = $true; IsTamperProtected = $true } }
function Add-MpPreference($AttackSurfaceReductionRules_Ids, $AttackSurfaceReductionRules_Actions) { if ($deny) { return }; $a = if ("$AttackSurfaceReductionRules_Actions" -eq 'Enabled') { 1 } else { [int]$AttackSurfaceReductionRules_Actions }
  $i = [array]::IndexOf(@($pref.ids | % { $_.ToLower() }), $AttackSurfaceReductionRules_Ids); if ($i -ge 0) { $pref.acts[$i] = $a } else { $pref.ids += $AttackSurfaceReductionRules_Ids; $pref.acts += $a } }
function Remove-MpPreference($AttackSurfaceReductionRules_Ids, $ExclusionPath) { if ($ExclusionPath) { $pref.ex = @($pref.ex | ? { $_ -ne $ExclusionPath }); return }
  $i = [array]::IndexOf($pref.ids, $AttackSurfaceReductionRules_Ids); if ($i -ge 0) { $k = @(0..($pref.ids.Count - 1) | ? { $_ -ne $i }); $pref.ids = @($pref.ids[$k]); $pref.acts = @($pref.acts[$k]) } }
function Set-MpPreference($DisableRealtimeMonitoring, $PUAProtection, $EnableNetworkProtection) { if ($null -ne $PUAProtection) { $pref.pua = if ("$PUAProtection" -eq 'Enabled') { 1 } else { $PUAProtection } }; if ($null -ne $EnableNetworkProtection) { $pref.net = if ("$EnableNetworkProtection" -eq 'Enabled') { 1 } else { $EnableNetworkProtection } } }
function icacls {}; function New-ScheduledTaskAction {}; function Get-CimClass {}; function New-CimInstance { [pscustomobject]@{ Enabled = 0; Subscription = '' } }; function New-ScheduledTaskTrigger {}; function New-ScheduledTaskSettingsSet {}
function Register-ScheduledTask { $global:task = 1 }; function Unregister-ScheduledTask { $global:task = 0 }; function Get-ScheduledTask { if ($task) { 1 } }
$av = $true
"""
    def test_shield_install_twice_then_undo(self):
        s = self.script("defender-shield.ps1")
        o = self.ps(self.SHIELD + f"& '{s}' install; & '{s}' install; & '{s}' uninstall; \"END $($pref.ids.Count) $($pref.acts -join ',') $($pref.pua) $($pref.net)\"")
        self.assertIn("END 1 2 2 0", o); self.assertIn("8 of 8", o); self.assertFalse(os.path.exists(self.p("pd", "UnbrickShield")), "its folder stays behind")
    def test_self_repair_leaves_nothing_behind(self):
        s = self.script("selfheal-windows.ps1"); self.put("pd/UnbrickSelfHeal/selfheal.log", "x installed")
        o = self.ps(self.SHIELD + f"function Get-ScheduledTask {{}}; & '{s}' uninstall"); self.assertIn("FIXED Self-repair schedule removed", o); self.assertFalse(os.path.exists(self.p("pd", "UnbrickSelfHeal")))
    def test_shield_honest_when_it_cannot(self):
        s = self.script("defender-shield.ps1")
        self.assertNotIn("FIXED", self.ps(self.SHIELD + f"$av = $false; & '{s}' install")); self.assertNotIn("FIXED", self.ps(self.SHIELD + f"$deny = $true; & '{s}' install"))
    def test_shield_lost_notes_keep_exclusions(self):
        s = self.script("defender-shield.ps1"); self.assertIn("END C:\\Dev", self.ps(self.SHIELD + f"& '{s}' check; \"END $($pref.ex)\""))

    # ---- Guardian's tripwire
    def trip(self, setup, writer=False):
        h = self.p("pd", "RepairStickGuardian"); os.makedirs(h, exist_ok=True)
        t = src("guardian.ps1"); t = t[t.index("$Tripwire = @'\n") + 15:]; t = t[:t.index("\n'@\n")]
        t = re.sub(r"function Top-Writers \{.*?\n\}\n", "function Top-Writers { [pscustomobject]@{ Id = 4242; Name = 'word.exe'; Path = 'x' } }\n", t, flags=re.S)
        t = t[:t.index("$text = 'RANSOMWARE")]; self.put("trip.ps1", t)
        for n, e in (("Documents", "docx"), ("Desktop", "xlsx"), ("Pictures", "jpg")): self.put(f"Users/Jo/{n}/!0000-do-not-touch.{e}", noise(1, 70696))
        return self.ps(f"""Add-Type 'public static class UnbrickFreeze {{ public static string Suspend(int p) {{ return null; }} public static string Resume(int p) {{ return null; }} public static string Dump(int p, string f, uint t) {{ return "no"; }} }}'
function Get-CimInstance {{}}; function Get-NetAdapter {{ [pscustomobject]@{{ Name = 'Wi-Fi'; Status = 'Up' }} }}; function Disable-NetAdapter {{ 'CUT' }}; function Stop-Process {{ [Console]::WriteLine('KILLED') }}
$b = @(Get-ChildItem '{self.p('Users', 'Jo')}' -Recurse -Force -File); $b | % {{ (Get-FileHash $_.FullName).Hash + '|' + $_.FullName }} | Set-Content '{h}/bait.txt'
{setup}
& '{self.p('trip.ps1')}'; & '{self.p('trip.ps1')}'
"TRIPPED $(Test-Path '{h}/tripped')"; Get-Content '{h}/alerts.log'""")
    def test_tripwire_ignores_tidying_and_busy_files(self):
        o = self.trip("$b | Remove-Item -Force"); self.assertIn("TRIPPED False", o); self.assertEqual(o.count("were deleted"), 1)
        self.assertIn("TRIPPED False", self.trip("function Get-FileHash { throw 'in use' }"))
    def test_tripwire_catches_and_freezes_without_killing(self):
        o = self.trip("$b | % { Rename-Item $_.FullName ($_.Name + '.lockd') }"); self.assertIn("TRIPPED True", o); self.assertIn("froze word.exe", o); self.assertNotIn("KILLED", o)
        shutil.rmtree(self.p("pd")); shutil.rmtree(self.p("Users"))
        o = self.trip("$b | %% { [IO.File]::Move($_.FullName, (Join-Path $_.DirectoryName ([guid]::NewGuid().ToString()))) }; Get-ChildItem '%s' -Recurse -File | %% { $_.LastWriteTime = Get-Date }" % self.p("Users")); self.assertIn("TRIPPED True", o)
    def test_tripwire_rearm_ignores_old_encrypted_bait(self):
        h = self.p("pd", "RepairStickGuardian")
        o = self.trip(f"$f = $b[0]; $o = $f.FullName + '.lockd'; Copy-Item $f.FullName $o; \"$o|$((Get-Item $o -Force).LastWriteTimeUtc.Ticks)\" | Set-Content '{h}/seen.txt'; Remove-Item $f.FullName -Force")
        self.assertIn("TRIPPED False", o)

    # ---- behaviour engine
    def beh(self, body):
        t = src("behaviour-windows.ps1"); t = t[t.index("$ErrorActionPreference"):t.index("# ------------------------------------------------------------------ main:")]
        t = t.replace("function Say([string]$t) { [Console]", "function Say([string]$t) { [Console]", 1)
        mocks = """function Invoke-Freeze($p) { "FROZE $($p.name)" }
function Invoke-Protect($w) { "PROTECT $w" }
function Invoke-Lockdown { 'LOCK' }
$script:State = New-State
function P($n, $exe, $ppid, $id) { $p = @{ pid = $id; ppid = $ppid; name = $n; exe = $exe; cmd = "$n x"; ident = $exe; events = (New-Object System.Collections.ArrayList); level = 0; floor = 0 }; $script:Procs[$id] = $p; $p }
"""
        return self.ps("$Stick = '%s'; $DryRun = $false\n" % self.p("stick") + t + mocks + body)
    def test_ordinary_new_program_is_never_frozen(self):
        o = self.beh("""$p = P 'tool.exe' 'C:\\Users\\Jo\\Downloads\\tool.exe' 1 500
foreach ($k in 'unsigned', 'net', 'cpu', 'persist') { Add-Points $p $k $POINTS[$k] $k 100 }; Invoke-Escalate 100
$q = P 'bad.exe' 'C:\\Users\\Jo\\Downloads\\bad.exe' 1 501; Add-Points $q 'mass' 60 'm' 100; Invoke-Escalate 100""")
        self.assertNotIn("FROZE tool.exe", o); self.assertIn("FROZE bad.exe", o); self.assertIn("note: 'tool.exe'", o)
    def test_installer_from_browser_is_not_a_script_attack(self):
        o = self.beh("""[void](P 'chrome.exe' 'C:\\c\\chrome.exe' 1 10); [void](P 'setup.exe' 'C:\\d\\setup.exe' 10 11); On-NewProcess (P 'node.exe' 'C:\\n\\node.exe' 11 12) 100; 'NEXT'
[void](P 'winword.exe' 'C:\\c\\winword.exe' 1 20); [void](P 'cmd.exe' 'C:\\d\\cmd.exe' 20 21); On-NewProcess (P 'powershell.exe' 'C:\\n\\powershell.exe' 21 22) 100""")
        a, b = o.split("NEXT"); self.assertNotIn("script engine", a); self.assertIn("script engine", b)
    def test_sign_in_and_hiccups_add_no_startup_warnings(self):
        o = self.beh("""$script:PersistSeen = @{ 'task|a|x' = 'x'; 'hive|S-1-5-21-1' = '' }
function Get-StartupEntries { $global:cur }
$global:cur = @{ 'hive|S-1-5-21-1' = ''; 'hive|S-1-5-21-2' = ''; 'run|OneDrive|C:\\o.exe|Registry::HKEY_USERS\\S-1-5-21-2\\Run' = 'C:\\o.exe' }; Test-Persistence 100
$global:cur = @{ 'task|a|x' = 'x' } + $cur; Test-Persistence 100; 'NEXT'
$global:cur = $cur + @{ 'run|Bad|C:\\b.exe|Registry::HKEY_USERS\\S-1-5-21-1\\Run' = 'C:\\b.exe' }; Test-Persistence 100""")
        a, b = o.split("NEXT"); self.assertNotIn("WARNING", a); self.assertIn("new start-up entry", b)
    def test_backup_software_and_query_failure_are_not_attacks(self):
        o = self.beh("""$script:ShadowCount = 0; function Get-CimInstance { [pscustomobject]@{ Persistent = $false } }; Test-Shadows 1; function Get-CimInstance { }; Test-Shadows 2
$script:ShadowCount = 3; function Get-CimInstance { throw 'busy' }; Test-Shadows 3; 'NEXT'; function Get-CimInstance { }; Test-Shadows 4""")
        a, b = o.split("NEXT"); self.assertNotIn("disappeared", a); self.assertIn("disappeared", b)
    def test_shield_is_put_back(self):
        o = self.beh("""function Save-State {}; $global:cfa = 0; function Get-MpPreference { [pscustomobject]@{ EnableControlledFolderAccess = $cfa } }
function Set-MpPreference($EnableControlledFolderAccess) { $global:cfa = if ("$EnableControlledFolderAccess" -eq 'Enabled') { 1 } else { $EnableControlledFolderAccess } }
Enable-Shield; "ON $cfa"; $script:State.frozen['5'] = 1; Restore-Shield $script:State; "HELD $cfa"; $script:State.frozen.Remove('5'); Restore-Shield $script:State; "BACK $cfa" """)
        for w in ("ON 1", "HELD 1", "BACK 0"): self.assertIn(w, o)
    def test_moved_photos_and_accented_zips_look_normal(self):
        a = self.put("Users/a.heif", b"\0\0\0\x18ftypmif1" + noise(1, 9000)); n = "été.txt".encode()
        z = self.put("Users/z.zip", b"PK\x03\x04" + bytes(22) + bytes([len(n), 0, 0, 0]) + n + noise(2, 9000)); x = self.put("Users/x.heif", noise(3, 9000))
        self.assertIn("R 0 0 1", self.beh(f"[void](Load-Native); \"R $([UnbrickNative]::Scrambled('{a}')) $([UnbrickNative]::Scrambled('{z}')) $([UnbrickNative]::Scrambled('{x}'))\""))

if __name__ == "__main__": unittest.main()
