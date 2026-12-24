# Unbrick behaviour engine (Windows): catch brand-new malware by what it DOES, not by a known fingerprint.
# Run as administrator (Live protection starts it):
#   behaviour-windows.ps1 [-Stick <stick>]                       watch
#   behaviour-windows.ps1 -DryRun [-Seconds N] [-Watch <folder>]  watch and report, but never snapshot, freeze or touch the network
#   behaviour-windows.ps1 status                                  what is frozen / blocked / switched off
#   behaviour-windows.ps1 resume <pid>                            un-freeze a program (its internet stays blocked until you allow it)
#   behaviour-windows.ps1 allow <pid|path>                        trust a program: un-freeze, unblock, never score it again
#   behaviour-windows.ps1 network-on                              switch back on the adapters LOCKDOWN switched off
#   behaviour-windows.ps1 end <pid>                               end a frozen program for good (asks: type END)
#   behaviour-windows.ps1 selftest                                checks the detectors on harmless lab files (works on any OS with PowerShell 7)
#
# Every program gets a score from what it does (points expire after 10 minutes):
#   files in the users' folders rewritten into random-looking data or renamed en masse  60 (+30 each further burst)
#   shadow copies / backups deleted (vssadmin, wmic shadowcopy, wbadmin, bcdedit recovery)  70
#   new start-up entry pointing at it (Run keys, Startup folder, tasks, services, WMI)    30
#   unsigned program running from Downloads or a Temp folder                             20
#   script engine (PowerShell, cmd, wscript, mshta...) started by a browser or Office     40
#   clipboard crypto address swapped for another one                                     25 to every new program + PROTECT
#   new program using more than 80% of a core for over a minute                          20
#   new program connecting out to the internet                                           15
# Escalation, protect first (the same steps as the Linux engine):
#   30+  1 PROTECT  : (60+ when there is only weak evidence, see FREEZE) shadow copy of C: right now (Win32_ShadowCopy.Create, vssadmin on Server), its ID kept in a
#                     folder only administrators can open. Controlled Folder Access is switched on when files
#                     are scrambled, backups vanish or a program is frozen, and off again when you allow it
#   60+  2 FREEZE   : (only with at least one of: files scrambled, backups deleted, script engine; the rest is what
#                     ordinary new or home-made programs do too) the program is suspended (NtSuspendProcess, never killed), its writable memory saved to the stick
#                     (MiniDumpWriteDump: encryption keys live there), its internet blocked (firewall rule for its program)
#   90+  3 LOCKDOWN : every network adapter off, and a warning on screen
# Nothing is deleted and nothing is killed automatically.
param(
  [string]$Action = 'watch',      # watch, status, resume, allow, network-on, end, selftest
  [string]$Target = '',
  [string]$Stick = (Split-Path -Parent $PSScriptRoot),
  [switch]$DryRun,
  $Seconds = 0,
  [string[]]$Watch = @(),
  [switch]$NoClipboard
)
$ErrorActionPreference = 'SilentlyContinue'      # no red error text: every failure is reported as one plain line
$ProgressPreference = 'SilentlyContinue'

$POINTS = @{ mass = 60; mass_more = 30; backup = 70; persist = 30; unsigned = 20; script = 40; clip = 25; cpu = 20; net = 15 }
$LEVEL = @{ protect = 30; freeze = 60; lockdown = 90 }
$WINDOW = 600; $MASS_N = 12; $MASS_S = 20
$MASS_SLOW = 30       # ...or 30 files within 10 minutes (ransomware that goes slowly to stay under the 20 s count)
$StateDir = Join-Path ([Environment]::GetFolderPath('CommonApplicationData')) 'Unbrick\behaviour'
$QDir = Join-Path $Stick 'Quarantine\behaviour-windows'
$ME = $PID
$script:Warned = 0

function Say([string]$t) { if ($t -match '^(WARNING|ALERT) ') { $script:Warned++ }; [Console]::Out.WriteLine((Get-Date -Format 'HH:mm:ss') + ' ' + $t) }
function Get-HowTo { "powershell -ExecutionPolicy Bypass -File `"$PSCommandPath`"" }      # ready to paste
function Clean([string]$t) { if (-not $t) { return '?' }; $c = $t -replace '[^\w .+@-]', '_'; if ($c.Length -gt 60) { $c = $c.Substring(0, 60) }; $c }
function Tidy([string]$p) { if (-not $p) { return '' }; $p -replace '^[A-Za-z]:\\Users\\[^\\]+', '~' }
function Now { [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000.0 }

# ------------------------------------------------------------------ native helpers (C#, compiled once)
$Native = @'
using System;
using System.IO;
using System.Collections.Generic;
using System.Collections.Concurrent;
using System.Runtime.InteropServices;
using System.Threading;

public static class UnbrickNative {
    [DllImport("kernel32.dll", SetLastError = true)] static extern IntPtr OpenProcess(uint access, bool inherit, int pid);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool CloseHandle(IntPtr h);
    [DllImport("ntdll.dll")] static extern int NtSuspendProcess(IntPtr h);
    [DllImport("ntdll.dll")] static extern int NtResumeProcess(IntPtr h);
    [DllImport("dbghelp.dll", SetLastError = true)]
    static extern bool MiniDumpWriteDump(IntPtr hProcess, int pid, Microsoft.Win32.SafeHandles.SafeFileHandle hFile, uint type, IntPtr exc, IntPtr user, IntPtr cb);

    const uint SUSPEND_RESUME = 0x0800, QUERY_INFORMATION = 0x0400, VM_READ = 0x0010;

    public static int Suspend(int pid) {
        IntPtr h = OpenProcess(SUSPEND_RESUME, false, pid);
        if (h == IntPtr.Zero) return -1;
        try { return NtSuspendProcess(h); } finally { CloseHandle(h); }
    }
    public static int Resume(int pid) {
        IntPtr h = OpenProcess(SUSPEND_RESUME, false, pid);
        if (h == IntPtr.Zero) return -1;
        try { return NtResumeProcess(h); } finally { CloseHandle(h); }
    }
    // Writable memory only (data segments + private read/write memory + handles): where encryption keys live.
    public static bool Dump(int pid, string path) {
        IntPtr h = OpenProcess(QUERY_INFORMATION | VM_READ, false, pid);
        if (h == IntPtr.Zero) return false;
        try {
            using (FileStream fs = new FileStream(path, FileMode.Create, FileAccess.ReadWrite, FileShare.None)) {
                return MiniDumpWriteDump(h, pid, fs.SafeFileHandle, 0x1 | 0x4 | 0x200, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero);
            }
        } finally { CloseHandle(h); }
    }

    // ---- random-looking contents that the file's name says shouldn't be random (what encryption leaves behind)
    static readonly Dictionary<string, string[]> Magic = new Dictionary<string, string[]>(StringComparer.OrdinalIgnoreCase) {
        {".pdf", new[]{"0:255044462D"}}, {".png", new[]{"0:89504E47"}}, {".jpg", new[]{"0:FFD8FF"}}, {".jpeg", new[]{"0:FFD8FF"}},
        {".gif", new[]{"0:47494638"}}, {".zip", new[]{"0:504B"}}, {".docx", new[]{"0:504B"}}, {".xlsx", new[]{"0:504B"}},
        {".pptx", new[]{"0:504B"}}, {".odt", new[]{"0:504B"}}, {".ods", new[]{"0:504B"}}, {".epub", new[]{"0:504B"}},
        {".jar", new[]{"0:504B"}}, {".doc", new[]{"0:D0CF11E0"}}, {".xls", new[]{"0:D0CF11E0"}}, {".ppt", new[]{"0:D0CF11E0"}},
        {".msg", new[]{"0:D0CF11E0"}}, {".rtf", new[]{"0:7B5C727466"}}, {".exe", new[]{"0:4D5A"}}, {".dll", new[]{"0:4D5A"}},
        {".mp4", new[]{"4:66747970"}}, {".m4a", new[]{"4:66747970"}}, {".heic", new[]{"4:66747970"}},
        {".mov", new[]{"4:66747970", "4:6D6F6F76", "4:77696465", "4:6D646174"}}, {".gz", new[]{"0:1F8B"}}, {".7z", new[]{"0:377ABCAF"}},
        {".rar", new[]{"0:52617221"}}, {".xz", new[]{"0:FD377A585A"}}, {".bz2", new[]{"0:425A68"}}, {".webp", new[]{"0:52494646"}},
        {".avi", new[]{"0:52494646"}}, {".wav", new[]{"0:52494646"}}, {".mp3", new[]{"0:494433", "0:FFFB", "0:FFF3", "0:FFF2"}},
        {".flac", new[]{"0:664C6143"}}, {".ogg", new[]{"0:4F676753"}}, {".mkv", new[]{"0:1A45DFA3"}}, {".psd", new[]{"0:38425053"}},
        {".tif", new[]{"0:49492A", "0:4D4D002A"}}, {".tiff", new[]{"0:49492A", "0:4D4D002A"}}, {".sqlite", new[]{"0:53514C697465"}},
        {".db", new[]{"0:53514C697465"}}, {".iso", new string[0]}, {".vhdx", new string[0]}, {".pst", new[]{"0:2142444E"}},
        {".whl", new[]{"0:504B"}}, {".apk", new[]{"0:504B"}}, {".xpi", new[]{"0:504B"}}, {".nupkg", new[]{"0:504B"}}, {".vsix", new[]{"0:504B"}},
        {".odp", new[]{"0:504B"}}, {".webm", new[]{"0:1A45DFA3"}}, {".m4v", new[]{"4:66747970"}}, {".3gp", new[]{"4:66747970"}},
        {".wmv", new[]{"0:3026B275"}}, {".wma", new[]{"0:3026B275"}}, {".flv", new[]{"0:464C56"}}, {".zst", new[]{"0:28B52FFD"}},
        {".heif", new[]{"4:66747970"}}, {".avif", new[]{"4:66747970"}}, {".jfif", new[]{"0:FFD8FF"}}, {".mpg", new[]{"0:000001"}}, {".mpeg", new[]{"0:000001"}},
        {".m2ts", new[]{"4:47"}}, {".woff", new[]{"0:774F4646"}}, {".3mf", new[]{"0:504B"}}, {".kra", new[]{"0:504B"}}, {".aup3", new[]{"0:53514C697465"}},
        {".dwg", new[]{"0:414331"}}, {".blend", new[]{"0:424C454E444552", "0:28B52FFD", "0:1F8B"}},
        {".cr2", new[]{"0:49492A"}}, {".nef", new[]{"0:4D4D002A", "0:49492A"}}, {".arw", new[]{"0:49492A"}}, {".dng", new[]{"0:49492A", "0:4D4D002A"}}
    };
    static readonly HashSet<string> Text = new HashSet<string>(StringComparer.OrdinalIgnoreCase) {
        ".txt", ".csv", ".tsv", ".md", ".json", ".xml", ".html", ".htm", ".log", ".py", ".js", ".ts", ".c", ".h", ".cpp", ".cs", ".java",
        ".svg", ".tex", ".ini", ".yaml", ".yml", ".sql", ".eml", ".vcf", ".ics", ".bat", ".ps1", ".css", ".srt", ".reg"
    };
    static readonly HashSet<string> Other = new HashSet<string>(StringComparer.OrdinalIgnoreCase) {
        ".bak", ".old", ".orig", ".tmp", ".lnk", ".url", ".ini", ".heif", ".mpg", ".mpeg", ".m2ts", ".jfif"
    };
    // a name a person or a normal program would give a file (photo.jpeg -> photo.jpg is a tidy-up; x.docx -> x.docx.locked is not)
    public static bool Known(string ext) { return Magic.ContainsKey(ext) || Text.Contains(ext) || Natural.Contains(ext) || Other.Contains(ext); }
    // kept only online (OneDrive and others): reading it would download it, and anything that scrambles it brings it back first
    public static bool OnlineOnly(int attributes) { return (attributes & 0x400000) != 0; }
    static bool Away(string path) { try { return OnlineOnly((int)File.GetAttributes(path)); } catch { return false; } }
    // a zip whose entries are password-protected (Qlocker-style: files moved into a password zip)
    public static bool EncryptedZip(string path) {
        if (Away(path)) return false;
        byte[] b = new byte[8]; int n;
        try { using (FileStream f = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete)) { n = f.Read(b, 0, 8); } }
        catch { return false; }
        return n == 8 && b[0] == 0x50 && b[1] == 0x4B && b[2] == 3 && b[3] == 4 && (b[6] & 1) == 1;
    }
    static uint Crc32(byte[] b, int off, int len) {
        uint c = 0xFFFFFFFF;
        for (int i = off; i < off + len; i++) { c ^= b[i]; for (int k = 0; k < 8; k++) c = (c & 1) != 0 ? (c >> 1) ^ 0xEDB88320u : c >> 1; }
        return ~c;
    }
    // the type header is right but what follows isn't (ransomware that keeps the first bytes so the type check passes)
    static bool BrokenInside(string ext, byte[] b, int n) {
        ext = ext.ToLowerInvariant();
        if (ext == ".png") {
            if (n < 20) return true;
            long len = ((long)b[8] << 24) | ((long)b[9] << 16) | ((long)b[10] << 8) | b[11];
            if (len > n - 20) return true;
            uint want = ((uint)b[16 + len] << 24) | ((uint)b[17 + len] << 16) | ((uint)b[18 + len] << 8) | b[19 + len];
            return Crc32(b, 12, (int)len + 4) != want;
        }
        if (ext == ".jpg" || ext == ".jpeg") {
            if (n < 6) return true;
            if (b[3] < 0xE0 && Array.IndexOf(new byte[]{0xDB, 0xC0, 0xC2, 0xC4, 0xDD, 0xFE}, b[3]) < 0) return true;
            int at = 4 + (b[4] << 8 | b[5]);
            return at + 1 < n && b[at] != 0xFF;
        }
        if (ext == ".pdf") {
            string head = System.Text.Encoding.ASCII.GetString(b, 0, Math.Min(n, 2048));
            return !System.Text.RegularExpressions.Regex.IsMatch(head, @"\d+\s+\d+\s+obj\s*(<<|\[)");
        }
        string[] m;
        if (Magic.TryGetValue(ext, out m) && m.Length == 1 && m[0] == "0:504B" && n > 30 && b[2] == 3 && b[3] == 4) {
            int len = b[26] | b[27] << 8;
            if (len <= 0 || len >= 512 || 30 + len > n) return true;
            for (int i = 30; i < 30 + len; i++) if (b[i] < 32 || b[i] == 127) return true;      // accented letters are fine
        }
        return false;
    }
    static readonly HashSet<string> Natural = new HashSet<string>(StringComparer.OrdinalIgnoreCase) {
        ".gpg", ".pgp", ".age", ".asc", ".bin", ".dat", ".img", ".vmdk", ".vhd", ".qcow2", ".aac", ".opus", ".woff2", ".pack", ".idx",
        ".jxl", ".c9r", ".skp", ".wim", ".lz4", ".br",
        ".cab", ".msi", ".tmp", ".part", ".crdownload", ".partial", ".!ut", ".etl", ".edb", ".ost", ".kdbx", ".bitlocker"
    };
    public static double Entropy(byte[] b, int n) {
        if (n <= 0) return 0;
        int[] c = new int[256];
        for (int i = 0; i < n; i++) c[b[i]]++;
        double h = 0;
        for (int i = 0; i < 256; i++) { if (c[i] == 0) continue; double p = (double)c[i] / n; h -= p * Math.Log(p, 2); }
        return h;
    }
    static bool Starts(byte[] b, int n, string spec) {
        string[] parts = spec.Split(':'); int off = int.Parse(parts[0]); string hex = parts[1];
        if (off + hex.Length / 2 > n) return false;
        for (int i = 0; i < hex.Length / 2; i++) if (b[off + i] != Convert.ToByte(hex.Substring(i * 2, 2), 16)) return false;
        return true;
    }
    // 1 = scrambled, 0 = looks normal, -1 = couldn't read it
    public static int Scrambled(string path) {
        if (Away(path)) return 0;
        byte[] b = new byte[65536]; int n;
        try { using (FileStream f = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete)) { n = f.Read(b, 0, b.Length); } }
        catch { return -1; }
        if (n < 512) return 0;
        string ext = Path.GetExtension(path);
        if (Text.Contains(ext)) {      // a text file is never random anywhere: also catches encrypting only every few KB
            byte[] blk = new byte[4096];
            for (int i = 0; i == 0 || i < n - 1023; i += 4096) {
                int k = Math.Min(4096, n - i); Array.Copy(b, i, blk, 0, k);
                if (Entropy(blk, k) > (k >= 4096 ? 7.5 : 7.0)) return 1;
            }
            return 0;
        }
        if (Entropy(b, n) < (n >= 4096 ? 7.5 : 7.0)) return 0;
        if (Natural.Contains(ext)) return 0;
        string[] m;
        if (Magic.TryGetValue(ext, out m)) {
            if (m.Length == 0) return 0;
            foreach (string s in m) if (Starts(b, n, s)) return BrokenInside(ext, b, n) ? 1 : 0;
            return 1;
        }
        return 1;
    }
}

// FileSystemWatcher events go straight into a thread-safe queue; the script drains it once a second.
public class UnbrickWatch {
    public ConcurrentQueue<string> Q = new ConcurrentQueue<string>();
    public int Overflows = 0;
    List<FileSystemWatcher> ws = new List<FileSystemWatcher>();
    public bool Add(string root) {
        try {
            FileSystemWatcher w = new FileSystemWatcher(root);
            w.IncludeSubdirectories = true; w.InternalBufferSize = 65536;
            w.NotifyFilter = NotifyFilters.FileName | NotifyFilters.LastWrite | NotifyFilters.Size;
            w.Changed += (s, e) => Q.Enqueue("W|" + e.FullPath);
            w.Created += (s, e) => Q.Enqueue("C|" + e.FullPath);
            w.Deleted += (s, e) => Q.Enqueue("D|" + e.FullPath);
            w.Renamed += (s, e) => Q.Enqueue("R|" + e.OldFullPath + "|" + e.FullPath);
            w.Error += (s, e) => Interlocked.Increment(ref Overflows);
            w.EnableRaisingEvents = true; ws.Add(w); return true;
        } catch { return false; }
    }
    public void Stop() { foreach (FileSystemWatcher w in ws) { w.EnableRaisingEvents = false; w.Dispose(); } ws.Clear(); }
}
'@

function Load-Native {
  if ('UnbrickNative' -as [type]) { return $true }
  try { Add-Type -TypeDefinition $Native -Language CSharp -ErrorAction Stop; return $true } catch { return $false }
}

# ------------------------------------------------------------------ state: a folder only administrators (and Windows) can open
function ConvertTo-HT($o) {
  if ($null -eq $o) { return $null }
  if ($o -is [System.Management.Automation.PSCustomObject]) {
    $h = @{}; foreach ($p in $o.PSObject.Properties) { $h[$p.Name] = ConvertTo-HT $p.Value }; return $h
  }
  if ($o -is [System.Collections.IList] -and $o -isnot [string]) { return , @($o | ForEach-Object { ConvertTo-HT $_ }) }
  return $o
}
function New-State { @{ allow = @(); known = @(); frozen = @{}; resumed = @{}; network_off = @(); snapshots = @(); cfa_before = '' } }
function Load-State {
  $s = New-State
  if ($script:UntrustedState -and $DryRun) { return $s }
  try {
    $f = Join-Path $StateDir 'state.json'
    if (Test-Path -LiteralPath $f) {
      $h = ConvertTo-HT (Get-Content -LiteralPath $f -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop)
      foreach ($k in @($h.Keys)) { if ($null -ne $h[$k]) { $s[$k] = $h[$k] } }
    }
  } catch { }
  foreach ($k in 'allow', 'known', 'network_off', 'snapshots') { $s[$k] = @($s[$k] | Where-Object { $_ }) }
  $s
}
function Protect-Folder([string]$d) {
  # SYSTEM and Administrators only (well-known SIDs, so it works in every language); hidden + system attribute.
  # Owner first, then every old permission dropped: a folder someone else made keeps no way back in.
  New-Item -ItemType Directory -Force -Path $d | Out-Null
  & icacls.exe $d /setowner '*S-1-5-32-544' /T /C 2>&1 | Out-Null
  & icacls.exe $d /reset /T /C 2>&1 | Out-Null
  & icacls.exe $d /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' /T /C 2>&1 | Out-Null
  try { (Get-Item -LiteralPath $d -Force).Attributes = 'Directory, Hidden, System' } catch { }
}
function Test-StateTrusted([string]$d) {
  # ProgramData lets any user make folders: a program could make Unbrick's folder first and write itself into the allow list
  if (-not (Test-Path -LiteralPath $d)) { return $true }
  try { $acl = Get-Acl -LiteralPath $d -ErrorAction Stop } catch { return $false }
  $ok = @('S-1-5-18', 'S-1-5-32-544')
  if ($acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -notin $ok) { return $false }
  foreach ($r in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
    if ([string]$r.AccessControlType -eq 'Allow' -and ([int]$r.FileSystemRights -band 0xD0156) -and $r.IdentityReference.Value -notin $ok) { return $false }
  }
  $true
}
$script:UntrustedState = $false
function Confirm-StateDir {
  if (Test-StateTrusted $StateDir) { return }
  Say 'WARNING Unbrick''s notes folder on this PC was made or changed by another program: its allow list is ignored and the folder is locked again'
  $script:UntrustedState = $true
  if ($DryRun) { return }
  $f = Join-Path $StateDir 'state.json'
  try { if (Test-Path -LiteralPath $f) { Move-Item -LiteralPath $f -Destination (Join-Path $StateDir ('state.untrusted-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.json')) -Force -ErrorAction Stop } } catch { }
  Protect-Folder $StateDir
}
function Save-State($s) {
  if ($DryRun) { return }
  try {
    if (-not (Test-Path -LiteralPath $StateDir)) { Protect-Folder $StateDir }
    $tmp = Join-Path $StateDir 'state.tmp'
    $s | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $tmp -Encoding UTF8 -ErrorAction Stop
    Move-Item -LiteralPath $tmp -Destination (Join-Path $StateDir 'state.json') -Force -ErrorAction Stop
  } catch { Say "WARNING could not save Unbrick's notes on this PC (disk full?): free some space and restart Live protection" }
}

# ------------------------------------------------------------------ who a process is
$INTERP = '^(powershell|pwsh|cmd|wscript|cscript|mshta|python[0-9.]*|pythonw|node|perl|ruby|php|java|javaw|rundll32|regsvr32|msbuild|installutil|wmic|bitsadmin|certutil|bash|wsl)\.exe$'
$PARENT_APPS = '^(chrome|msedge|firefox|brave|opera|vivaldi|iexplore|winword|excel|powerpnt|outlook|onenote|msaccess|mspub|visio|acrord32|acrobat|thunderbird)\.exe$'
$SAFE_NAMES = '^(System|Idle|Registry|Memory Compression|smss|csrss|wininit|winlogon|services|lsass|lsaiso|svchost|dwm|explorer|fontdrvhost|conhost|MsMpEng|MpDefenderCoreService|NisSrv|SecurityHealthService|SgrmBroker|VSSVC|SearchIndexer|SearchProtocolHost|SearchFilterHost|TrustedInstaller|TiWorker|audiodg|spoolsv|WmiPrvSE|sihost|taskhostw|ctfmon|LogonUI|dllhost|RuntimeBroker)(\.exe)?$'
$TEMPISH = '\\(Downloads|AppData\\Local\\Temp|Windows\\Temp|AppData\\Local\\Microsoft\\Windows\\INetCache|Temporary Internet Files)\\'
$BACKUP_DELETE = 'vssadmin(\.exe)?["\s]+(delete\s+shadows|resize\s+shadowstorage)|wmic(\.exe)?["\s]+shadowcopy\s+delete|wbadmin(\.exe)?["\s]+delete\s+(catalog|systemstatebackup|backup)|bcdedit(\.exe)?["\s]+/set\s+\S*\s*(recoveryenabled\s+no|bootstatuspolicy\s+ignoreallfailures)|Win32_ShadowCopy.*(Delete|Remove)|Remove-CimInstance.*ShadowCopy|diskshadow'

function Get-FileName([string]$path) { ($path -split '[\\/]')[-1] }
function Get-Identity([string]$exe, [string]$cmd) {
  # for script engines: the script it runs, so allowing PowerShell doesn't allow every script
  $name = Get-FileName $exe
  if ($name -match $INTERP) {
    $m = [regex]::Match([string]$cmd, '([A-Za-z]:\\[^"]+?\.(ps1|psm1|vbs|vbe|js|jse|wsf|hta|py|bat|cmd|jar))', 'IgnoreCase')
    if ($m.Success) { return "$exe $($m.Groups[1].Value)" }
    if ($cmd -match '(?i)\s-(e|enc|encodedcommand|c|command)\b|\s/c\s') { return "$exe (inline)" }
  }
  $exe
}
function Get-AllowId([string]$ident, [string]$cmd) {
  # commands typed straight into a script engine: only this very command, so allowing one doesn't allow them all
  if ($ident -notlike '* (inline)') { return $ident }
  $sha = [Security.Cryptography.SHA256]::Create()
  "$ident " + ([BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($cmd))) -replace '-', '').Substring(0, 32)
}

$SignCache = @{}
function Get-SignClass([string]$path) {
  if (-not $path -or -not (Test-Path -LiteralPath $path)) { return 'other' }
  if ($SignCache.ContainsKey($path)) { return $SignCache[$path] }
  $s = Get-AuthenticodeSignature -LiteralPath $path
  $c = switch ([string]$s.Status) { 'Valid' { if ($s.SignerCertificate.Subject -match 'O=Microsoft Corporation') { 'microsoft' } else { 'signed' } } 'NotSigned' { 'unsigned' } default { 'invalid' } }
  $SignCache[$path] = $c; $c
}

# ------------------------------------------------------------------ clipboard: a crypto address swapped for another (only a hash is kept)
$ADDR = [ordered]@{
  bitcoin = '^(bc1[a-z0-9]{25,62}|[13][a-km-zA-HJ-NP-Z1-9]{25,34})$'; ethereum = '^0x[a-fA-F0-9]{40}$'
  monero = '^[48][0-9AB][1-9A-HJ-NP-Za-km-z]{93}$'; litecoin = '^(ltc1[a-z0-9]{25,62}|[LM3][a-km-zA-HJ-NP-Z1-9]{26,33})$'
  tron = '^T[1-9A-HJ-NP-Za-km-z]{33}$'; solana = '^[1-9A-HJ-NP-Za-km-z]{32,44}$'
}
function Get-AddrKind([string]$t) { $t = ([string]$t).Trim(); foreach ($k in $ADDR.Keys) { if ($t -cmatch $ADDR[$k]) { return $k } }; $null }
$script:ClipLast = $null
function Test-ClipSwap([string]$text, [double]$now) {
  $sha = [Security.Cryptography.SHA256]::Create()
  $h = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes([string]$text)))
  $k = Get-AddrKind $text; $prev = $script:ClipLast; $script:ClipLast = @($h, $k, $now)
  if ($prev -and $prev[0] -ne $h -and $k -and $prev[1] -eq $k -and ($now - $prev[2]) -le 3) { return $k }
  $null
}

function Get-Pearson([double[]]$a, [double[]]$b) {
  $n = [Math]::Min($a.Count, $b.Count); if ($n -lt 3) { return 0.0 }
  $ma = 0.0; $mb = 0.0; for ($i = 0; $i -lt $n; $i++) { $ma += $a[$i]; $mb += $b[$i] }; $ma /= $n; $mb /= $n
  $va = 0.0; $vb = 0.0; $cv = 0.0
  for ($i = 0; $i -lt $n; $i++) { $x = $a[$i] - $ma; $y = $b[$i] - $mb; $va += $x * $x; $vb += $y * $y; $cv += $x * $y }
  if ($va -eq 0 -or $vb -eq 0) { return 0.0 }
  $cv / [Math]::Sqrt($va * $vb)
}

# ------------------------------------------------------------------ file events -> scrambled / renamed counts
function Read-FileBurst($watcher, [double]$now) {
  # returns @{ hits = files changed or renamed into scrambled data; fresh = brand-new scrambled files; gone; archives }
  # A file made in the last minute and then written is still "new" (a download or a backup writing its own new files).
  $changed = New-Object 'System.Collections.Generic.HashSet[string]'; $renamed = New-Object 'System.Collections.Generic.HashSet[string]'
  $gone = New-Object 'System.Collections.Generic.HashSet[string]'
  $added = New-Object 'System.Collections.Generic.HashSet[string]'      # x.docx -> x.docx.locked; a.js -> a.tsx is only counted if scrambled
  $item = $null
  while ($watcher.Q.TryDequeue([ref]$item)) {
    $f = $item.Split('|')
    if ($f[0] -eq 'C') {      # really new (not an old file written over, which some systems also report as "created")
      if (([DateTime]::UtcNow - [IO.File]::GetCreationTimeUtc($f[1])).TotalSeconds -lt 60) { $script:Created[$f[1]] = $now }
      [void]$changed.Add($f[1])
    }
    elseif ($f[0] -eq 'W') { [void]$changed.Add($f[1]) }
    elseif ($f[0] -eq 'D') { [void]$gone.Add($f[1]) }
    elseif ($f[0] -eq 'R') {
      $old = $f[1]; $new = $f[2]
      if ($script:Created.ContainsKey($old)) { $script:Created[$new] = $now }       # a new file getting its final name
      elseif ($new.StartsWith($old + '.')) { [void]$renamed.Add($new); [void]$added.Add($new) }
      elseif ([IO.Path]::GetFileNameWithoutExtension($new) -eq [IO.Path]::GetFileNameWithoutExtension($old) -or
          [IO.Path]::GetFileNameWithoutExtension($new) -eq [IO.Path]::GetFileName($old)) { [void]$renamed.Add($new) }
      [void]$changed.Add($new)
    }
  }
  foreach ($k in @($script:Created.Keys)) { if ($now - $script:Created[$k] -gt 60) { $script:Created.Remove($k) } }
  $hits = @(); $fresh = @(); $archives = @(); $look = 0
  foreach ($p in $changed) {
    if ($look -ge 300) { break }
    if ($p -match '\\(AppData|\.git|node_modules|\$RECYCLE\.BIN)\\' -or (Test-Path -LiteralPath $p -PathType Container)) { continue }
    $look++
    $ext = [IO.Path]::GetExtension($p)
    $bad = [UnbrickNative]::Scrambled($p) -eq 1
    if ($ext -eq '.zip' -and [UnbrickNative]::EncryptedZip($p)) { $archives += $p }
    $size = 0L; try { $size = (New-Object IO.FileInfo $p).Length } catch { }
    if ($renamed.Contains($p) -and ($bad -or ($added.Contains($p) -and -not [UnbrickNative]::Known($ext)))) { $hits += , @($p, $size) }
    elseif ($bad -and $script:Created.ContainsKey($p)) { $fresh += , @($p, $size) }
    elseif ($bad) { $hits += , @($p, $size) }
  }
  @{ hits = $hits; fresh = $fresh; gone = @($gone); archives = $archives }
}

# ------------------------------------------------------------------ the engine
$script:Procs = @{}; $script:FBins = New-Object System.Collections.ArrayList; $script:Created = @{}
$script:Win = @{ hits = @{}; fresh = @{}; gone = @{}; arch = @{} }; $script:SlowArmed = 0; $script:Pending = $null      # path -> @(time, size): each file counts once
$script:GlobalEvents = New-Object System.Collections.ArrayList; $script:LastSnapshot = 0; $script:SnapJob = $null
$script:LockedDown = $false; $script:MassArmed = 0; $script:FirstRun = $false; $script:Parents = @{}
$script:PersistSeen = $null; $script:ShadowCount = $null; $script:State = $null

function Get-Score($p, [double]$now) {
  $keep = @($p.events | Where-Object { $now - $_[0] -lt $WINDOW }); $p.events = New-Object System.Collections.ArrayList
  foreach ($e in $keep) { [void]$p.events.Add($e) }
  $s = 0; foreach ($e in $p.events) { $s += $e[1] }; $s
}
# Windows' own folder, minus its corners anyone can write to (malware hides there, under Windows' own names)
function Test-WinOwn([string]$exe) {
  ($exe -like "$env:SystemRoot\*") -and $exe -notmatch '(?i)\\Windows\\(Temp|Tasks|Tracing|debug|Registration\\CRMLog|System32\\(Tasks|spool\\(drivers\\color|PRINTERS)|Microsoft\\Crypto\\RSA\\MachineKeys|com\\dmp|FxsTmp)|SysWOW64\\(Tasks|com\\dmp|FxsTmp))\\'
}
function Test-Skip($p) {
  # a Windows name only counts for Windows' own program (malware calling itself svchost.exe is still scored); only this
  # very script is skipped, not any program that merely mentions its name
  $script:Parents.ContainsKey($p.pid) -or $p.pid -le 4 -or
  ($p.name -match $SAFE_NAMES -and ($p.exe -notmatch '\\' -or (Test-WinOwn $p.exe) -or $p.exe -like "$env:ProgramData\Microsoft\Windows Defender\*" -or $p.exe -like "$env:ProgramFiles\Windows Defender\*")) -or
  ($script:State.allow -contains (Get-AllowId $p.ident $p.cmd)) -or ($script:State.allow -contains $p.exe) -or ($PSCommandPath -and $p.ident -eq "$($p.exe) $PSCommandPath")
}
function Test-New($p) { -not ($script:State.known -contains $p.ident) -and -not (Test-WinOwn $p.exe) }
function Test-Has($p, [string]$kind) { foreach ($e in $p.events) { if ($e[2] -eq $kind) { return $true } }; $false }

function Add-Points($p, [string]$kind, [int]$pts, [string]$why, [double]$now) {
  if (-not $p -or (Test-Skip $p) -or ($kind -ne 'mass' -and (Test-Has $p $kind))) { return }
  [void]$p.events.Add(@($now, $pts, $kind, $why))
  $s = Get-Score $p $now      # one small sign is what ordinary new programs do too: a note, not a warning
  Say "$(if ($s -ge $LEVEL.protect) { 'WARNING ' } else { 'note: ' })'$($p.name)' (process $($p.pid)) $why (+$pts, score $s)"
}
function Add-Global([int]$pts, [string]$why, [double]$now) { [void]$script:GlobalEvents.Add(@($now, $pts)); Say "WARNING $why (+$pts)" }

function Get-Ancestors($p, [int]$n = 4) {
  $out = @(); $id = $p.ppid
  while ($id -gt 4 -and $out.Count -lt $n) {
    $q = $script:Procs[[int]$id]; if (-not $q) { break }
    $out += $q; $id = $q.ppid
    if ($q.pid -eq $id) { break }
  }
  $out
}

function Get-MyAncestors {
  $t = @{}; Get-CimInstance Win32_Process -Property ProcessId, ParentProcessId | ForEach-Object { $t[[int]$_.ProcessId] = [int]$_.ParentProcessId }
  $out = @{ $ME = 1 }; $id = $t[$ME]
  while ($id -and $id -gt 4 -and -not $out.ContainsKey($id)) { $out[$id] = 1; $id = $t[$id] }
  $out
}

function On-NewProcess($p, [double]$now) {
  if ($script:FirstRun) { return }
  # backups deleted: blame the program(s) that ran the command, unless someone typed it in a console
  if ($p.cmd -match $BACKUP_DELETE -and -not $script:Parents.ContainsKey($p.ppid)) {
    $chain = @(Get-Ancestors $p 6)
    $typed = $false
    for ($i = 0; $i -lt [Math]::Min(2, $chain.Count); $i++) {
      if ($chain[$i].name -match '^(cmd|powershell|pwsh)\.exe$' -and $i + 1 -lt $chain.Count -and $chain[$i + 1].name -match '^(explorer|WindowsTerminal|OpenConsole)\.exe$') { $typed = $true }
    }
    if ($typed) { Say 'WARNING Windows backups (shadow copies) are being deleted from a command window: if that was not you, start Repair from the stick' }
    else { foreach ($q in ($chain | Select-Object -First 2)) { Add-Points $q 'backup' $POINTS.backup 'deleted Windows backups (shadow copies)' $now } }
  }
  if (Test-Skip $p) { return }
  if ($p.exe -match $TEMPISH -and (Get-SignClass $p.exe) -in 'unsigned', 'invalid') {
    Add-Points $p 'unsigned' $POINTS.unsigned 'is an unsigned program running from Downloads or a Temp folder' $now
  }
  # (the program's own file name: the label in $p.name also carries the script it runs)
  if ((Get-FileName $p.exe) -match $INTERP -and $p.cmd -notmatch 'chrome-extension://|moz-extension://|--parent-window' -and   # browsers' extension helpers are normal
      -not ($p.ident -ne $p.exe -and $p.ident -notlike '* (inline)' -and $script:State.known -contains $p.ident)) {   # and so is a script that was here from the start
    foreach ($a in (Get-Ancestors $p 3)) {      # an ordinary program in between (an installer opened from the browser) breaks the chain
      if ($a.name -match $PARENT_APPS) { Add-Points $p 'script' $POINTS.script "is a script engine started by $($a.name)" $now; break }
      if ((Get-FileName $a.exe) -notmatch $INTERP) { break }
    }
  }
}

function Update-Processes([double]$now) {
  $rows = Get-CimInstance Win32_Process -Property ProcessId, ParentProcessId, Name, ExecutablePath, CommandLine, WriteTransferCount, KernelModeTime, UserModeTime, CreationDate
  $alive = @{}
  $new = @()
  foreach ($r in $rows) {
    $id = [int]$r.ProcessId; $alive[$id] = 1
    $start = [string]$r.CreationDate
    $p = $script:Procs[$id]
    if (-not $p -or $p.start -ne $start) {
      $exe = [string]$r.ExecutablePath; if (-not $exe) { $exe = [string]$r.Name }
      $ident = Get-Identity $exe ([string]$r.CommandLine)
      $label = Get-FileName $exe; if ($ident -ne $exe) { $label += ' ' + (Get-FileName $ident.Substring($exe.Length + 1)) }
      $p = @{ pid = $id; ppid = [int]$r.ParentProcessId; name = (Clean $label); exe = $exe; cmd = [string]$r.CommandLine; ident = $ident
              start = $start; seen = $now; events = (New-Object System.Collections.ArrayList); level = 0; floor = 0
              writes = (New-Object System.Collections.ArrayList); cpuPrev = $null; cpu = 0.0; hotSince = $null }
      $script:Procs[$id] = $p; $new += $p
    }
    [void]$p.writes.Add(@($now, [double]$r.WriteTransferCount)); if ($p.writes.Count -gt 120) { $p.writes.RemoveAt(0) }
    $t = [double]$r.KernelModeTime + [double]$r.UserModeTime
    if ($null -ne $p.cpuPrev) { $dt = $now - $p.cpuPrev[0]; if ($dt -gt 0) { $p.cpu = ($t - $p.cpuPrev[1]) / 1e7 / $dt * 100 } }
    $p.cpuPrev = @($now, $t)
  }
  foreach ($id in @($script:Procs.Keys)) { if (-not $alive.ContainsKey($id)) { $script:Procs.Remove($id) } }
  foreach ($p in ($new | Sort-Object { $_.pid })) { On-NewProcess $p $now }
  if ($script:FirstRun) {
    $script:State.known = @(@($script:State.known) + @($script:Procs.Values | ForEach-Object { $_.ident }) | Sort-Object -Unique)
    $script:FirstRun = $false; Save-State $script:State
  }
  foreach ($p in $script:Procs.Values) {
    if ($p.cpu -lt 80) { $p.hotSince = $null; continue }      # nearly all of them: the slower questions only for the busy few
    if ((Test-Skip $p) -or -not (Test-New $p)) { continue }
    if (-not $p.hotSince) { $p.hotSince = $now }
    if ($now - $p.hotSince -ge 60) { Add-Points $p 'cpu' $POINTS.cpu 'is a new program using the processor flat out for over a minute' $now }
  }
}

function Test-Network([double]$now) {
  foreach ($c in (Get-NetTCPConnection -State Established)) {
    if ([string]$c.RemoteAddress -match '^(::ffff:)?(127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|169\.254\.|0\.0\.0\.0)|^::1$|^f(e80|[cd][0-9a-f]{2}):') { continue }
    $p = $script:Procs[[int]$c.OwningProcess]
    if ($p -and (Test-New $p)) { Add-Points $p 'net' $POINTS.net 'is a new program connecting out to the internet' $now }
  }
}

$PEOPLE = '^S-1-(5-21|12-1)-[\d-]+$'      # signed-in people's settings (12-1: a work or school account)
$script:TaskList = @{}; $script:TaskMark = ''; $script:TaskAge = 0
function Get-Tasks {
  # Listing every task takes Windows seconds, and freezing a program must not wait for that: ask again only when a file
  # in the tasks folder is new or changed, or after 5 minutes
  $mark = ''
  try {
    $newest = [DateTime]::MinValue; $n = 0
    foreach ($f in (New-Object IO.DirectoryInfo (Join-Path $env:SystemRoot 'System32\Tasks')).GetFiles('*', 'AllDirectories')) { $n++; if ($f.LastWriteTimeUtc -gt $newest) { $newest = $f.LastWriteTimeUtc } }
    if ($n) { $mark = "$n $($newest.Ticks)" }
  } catch { }
  if ($mark -and $mark -eq $script:TaskMark -and (Now) - $script:TaskAge -lt 300) { return $script:TaskList }
  $list = @{}
  foreach ($t in (Get-ScheduledTask)) { $a = @($t.Actions)[0]; $list["task|$($t.TaskPath)$($t.TaskName)|$($a.Execute)"] = "$($a.Execute) $($a.Arguments)" }
  if ($list.Count) { $script:TaskList = $list; $script:TaskMark = $mark; $script:TaskAge = Now }
  $list
}
function Get-StartupEntries {
  $out = @{}
  $keys = @('HKLM:\Software\Microsoft\Windows\CurrentVersion\Run', 'HKLM:\Software\Microsoft\Windows\CurrentVersion\RunOnce',
            'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run', 'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\RunOnce')
  foreach ($sid in (Get-ChildItem 'Registry::HKEY_USERS' | Where-Object { $_.PSChildName -match $PEOPLE })) {
    $out["hive|$($sid.PSChildName)"] = ''
    $keys += "Registry::HKEY_USERS\$($sid.PSChildName)\Software\Microsoft\Windows\CurrentVersion\Run"
    $keys += "Registry::HKEY_USERS\$($sid.PSChildName)\Software\Microsoft\Windows\CurrentVersion\RunOnce"
  }
  foreach ($k in $keys) {
    $item = Get-ItemProperty -LiteralPath $k
    if ($item) { foreach ($pr in $item.PSObject.Properties) { if ($pr.Name -notmatch '^PS') { $out["run|$($pr.Name)|$($pr.Value)|$k"] = [string]$pr.Value } } }
  }
  $folders = @("$env:ProgramData\Microsoft\Windows\Start Menu\Programs\Startup") +
             @(Get-ChildItem "$env:SystemDrive\Users" -Directory | ForEach-Object { Join-Path $_.FullName 'AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup' })
  foreach ($f in $folders) { Get-ChildItem -LiteralPath $f -File | ForEach-Object { $out["startup|$($_.Name)|$($_.Length)"] = $_.FullName } }
  $tasks = Get-Tasks; foreach ($k in $tasks.Keys) { $out[$k] = $tasks[$k] }
  foreach ($s in (Get-CimInstance Win32_Service -Property Name, PathName)) { $out["service|$($s.Name)|$($s.PathName)"] = [string]$s.PathName }
  foreach ($c in (Get-CimInstance -Namespace root\subscription -ClassName __EventConsumer)) { $out["wmi|$($c.Name)"] = [string]("$($c.CommandLineTemplate) $($c.ScriptText)") }
  $out
}
function Test-Persistence([double]$now) {
  $cur = Get-StartupEntries; $shown = 0
  if ($null -ne $script:PersistSeen) {      # Windows gave no list this time: keep the last one, or all of it would look new next time
    foreach ($kind in 'task|', 'service|') { if (-not @($cur.Keys | Where-Object { $_.StartsWith($kind) }).Count) { foreach ($k in @($script:PersistSeen.Keys)) { if ($k.StartsWith($kind)) { $cur[$k] = $script:PersistSeen[$k] } } } }
  }
  if ($null -ne $script:PersistSeen) {
    foreach ($k in $cur.Keys) {
      if ($script:PersistSeen.ContainsKey($k) -or $k.StartsWith('hive|')) { continue }
      if ($k -match '^run\|.*HKEY_USERS\\(S-[\d-]+)' -and -not $script:PersistSeen.ContainsKey("hive|$($Matches[1])")) { continue }      # someone just signed in: their usual programs aren't new
      $kind, $name = $k.Split('|')[0, 1]; $cmd = $cur[$k]
      $m = [regex]::Match($cmd, '([A-Za-z]:\\[^"]+?\.(exe|ps1|vbs|js|bat|cmd|dll|hta|scr|lnk))', 'IgnoreCase')
      $prog = if ($m.Success) { $m.Groups[1].Value } else { '' }
      if ($kind -eq 'service' -and $name -match '_[0-9a-f]{4,16}$' -and $prog -like '*\svchost.exe' -and (Test-WinOwn $prog)) { continue }      # Windows makes a set of these at every sign-in (CDPUserSvc_4a1b2)
      $what = @{ run = 'Run key'; startup = 'Startup folder'; task = 'scheduled task'; service = 'service'; wmi = 'WMI subscription' }[$kind]
      $shown++; if ($shown -le 10) { Say "WARNING new start-up entry ($what '$(Clean ([IO.Path]::GetFileName($name)))', runs $(if ($prog) { Clean ([IO.Path]::GetFileName($prog)) } else { 'a command' }))" }
      $hit = $false
      foreach ($p in @($script:Procs.Values)) {
        if ($prog -and ($p.exe -eq $prog -or $p.ident -like "* $prog")) { Add-Points $p 'persist' $POINTS.persist 'was set to start by itself with Windows' $now; $hit = $true }
      }
      if (-not $hit -and ($prog -match $TEMPISH -or $kind -eq 'wmi')) { Add-Global $POINTS.persist 'a start-up entry points into Downloads or a Temp folder (or is a WMI subscription)' $now }
    }
  }
  if ($shown -gt 10) { Say "WARNING and $($shown - 10) more new start-up entries" }
  $script:PersistSeen = $cur
}

function Test-Shadows([double]$now) {
  # lasting copies only (backup programs make a passing one and remove it); no answer from Windows isn't the same as none
  try { $n = @(Get-CimInstance Win32_ShadowCopy -ErrorAction Stop | Where-Object { $_.Persistent }).Count } catch { return }
  if ($null -ne $script:ShadowCount -and $n -lt $script:ShadowCount -and ($n -eq 0 -or $script:ShadowCount - $n -ge 2)) {
    Add-Global $POINTS.backup "$($script:ShadowCount - $n) Windows backup(s) (shadow copies) disappeared" $now
  }
  $script:ShadowCount = $n
}

function Get-Writers([double]$now, [double]$size) {
  # Who did it: a program whose writing rises and falls with the scrambling, second by second, and adds up to about the
  # size of the scrambled files. (Windows tells nobody which program wrote a file without a kernel driver.)
  $secs = [int][Math]::Floor($now) - 30
  $files = New-Object double[] 31
  foreach ($b in $script:FBins) { $i = [int][Math]::Floor($b[0]) - $secs; if ($i -ge 0 -and $i -le 30) { $files[$i] += $b[1] } }
  $hits = @{}
  # rising and falling together means something only over several seconds: with one burst, any program that happened
  # to write once at that moment would "match" perfectly
  if (@($files | Where-Object { $_ -gt 0 }).Count -lt 3) { return @() }
  foreach ($p in @($script:Procs.Values)) {
    if ($p.writes.Count -lt 5 -or (Test-Skip $p)) { continue }
    $w = New-Object double[] 31
    for ($j = 1; $j -lt $p.writes.Count; $j++) {
      $i = [int][Math]::Floor($p.writes[$j][0]) - $secs
      if ($i -ge 0 -and $i -le 30) { $w[$i] += [Math]::Max(0, $p.writes[$j][1] - $p.writes[$j - 1][1]) }
    }
    $sum = ($w | Measure-Object -Sum).Sum
    # enough writing to matter and not wildly more than the scrambled files (a VM or a big download); no lower limit from
    # their size: ransomware that encrypts only the first KBs of each file writes little
    if ($sum -lt 50000 -or $sum -gt [Math]::Max($size, 1) * 20 -or @($w | Where-Object { $_ -gt 0 }).Count -lt 2) { continue }
    $best = 0.0
    for ($lag = 0; $lag -le 3; $lag++) { $r = Get-Pearson $w[0..(30 - $lag)] $files[$lag..30]; if ($r -gt $best) { $best = $r } }
    if ($best -ge 0.6) {
      $h = 2 * $best        # tie-breaks between programs that match: a new or unsigned program is the likelier culprit
      if (Test-New $p) { $h += 0.5 }
      if ((Get-SignClass $p.exe) -in 'unsigned', 'invalid') { $h += 0.5 }
      $hits[$p.pid] = $h
    }
  }
  $ranked = @($hits.GetEnumerator() | Where-Object { $_.Value -ge 1.5 } | Sort-Object Value -Descending)
  if ($ranked.Count -gt 1 -and $ranked[0].Value -ge 1.5 * $ranked[1].Value) { $ranked = @($ranked[0]) }
  @($ranked | Select-Object -First 2 | ForEach-Object { $script:Procs[[int]$_.Key] })
}

function Get-Counted([double]$since) {
  # distinct files scrambled since a time: changed or renamed ones, plus brand-new scrambled files only as far as originals
  # vanished alongside them (a backup or a download writes new files but deletes nothing), plus every vanished file if a
  # password zip appeared (files moved into an encrypted archive)
  $h = 0; $size = 0.0; $fresh = 0; $gone = 0; $arch = $false
  foreach ($v in $script:Win.hits.Values) { if ($v[0] -ge $since) { $h++; $size += $v[1] } }
  foreach ($v in $script:Win.fresh.Values) { if ($v[0] -ge $since) { $fresh++; $size += $v[1] } }
  foreach ($v in $script:Win.gone.Values) { if ($v[0] -ge $since) { $gone++ } }
  foreach ($v in $script:Win.arch.Values) { if ($v[0] -ge $since) { $arch = $true } }
  $explained = if ($arch) { $gone } else { [Math]::Min($fresh, $gone) }
  @(($h + $explained), $size)
}
function On-Files($burst, [double]$now) {
  if (-not ($burst.hits.Count + $burst.fresh.Count + $burst.gone.Count + $burst.archives.Count)) { return }
  $before = (Get-Counted ($now - $MASS_S))[0]
  foreach ($x in $burst.hits) { if (-not $script:Win.hits.ContainsKey($x[0])) { $script:Win.hits[$x[0]] = @($now, $x[1]) }; $script:Win.fresh.Remove($x[0]) }
  foreach ($x in $burst.fresh) { if (-not $script:Win.fresh.ContainsKey($x[0])) { $script:Win.fresh[$x[0]] = @($now, $x[1]) } }
  foreach ($x in $burst.gone) { if (-not $script:Win.gone.ContainsKey($x)) { $script:Win.gone[$x] = @($now, 0) } }
  foreach ($x in $burst.archives) { $script:Win.arch[$x] = @($now, 0) }
  foreach ($d in $script:Win.Values) { foreach ($k in @($d.Keys)) { if ($now - $d[$k][0] -gt $WINDOW) { $d.Remove($k) } } }
  $c = Get-Counted ($now - $MASS_S); $total = $c[0]; $size = $c[1]
  if ($total -gt $before) { [void]$script:FBins.Add(@($now, ($total - $before))); while ($script:FBins.Count -gt 200) { $script:FBins.RemoveAt(0) } }
  $slow = Get-Counted ($now - $WINDOW)
  if ($total -lt $MASS_N) { $script:MassArmed = 0 }
  if ($slow[0] -lt $MASS_SLOW) { $script:SlowArmed = 0 }
  if ($total -ge $MASS_N -and $total -ge $script:MassArmed) {
    $script:MassArmed = $total + $MASS_N; $script:SlowArmed = $slow[0] + $MASS_SLOW; $what = "$total files in your folders were rewritten into scrambled data or renamed in $MASS_S s"
  } elseif ($slow[0] -ge $MASS_SLOW -and $slow[0] -ge $script:SlowArmed) {
    $script:SlowArmed = $slow[0] + $MASS_SLOW; $size = $slow[1]
    $what = "$($slow[0]) files in your folders were rewritten into scrambled data or renamed in the last $($WINDOW / 60) minutes"
  } else { return }
  $exts = @(@($script:Win.hits.Keys) | Select-Object -Last 50 | ForEach-Object { $e = [IO.Path]::GetExtension($_).ToLower(); if ($e) { $e } else { 'no extension' } } | Sort-Object -Unique | Select-Object -First 3)
  Say "ALERT $what$(if ($exts.Count) { " ($($exts -join ', '))" })"
  Invoke-Protect 'files are being scrambled' $now; Enable-Shield          # protect first: the shadow copy starts before anything else
  $who = @(Get-Writers $now $size)
  if ($who.Count) { Add-Blame $who $now }
  elseif (-not $script:Pending) { $script:Pending = @($now, $size) }      # a program only seconds old has too little history: keep looking
}
function Add-Blame($who, [double]$now) {
  foreach ($p in $who) {
    if (Test-Has $p 'mass') { Add-Points $p 'mass' $POINTS.mass_more 'is still rewriting files' $now }
    else { Add-Points $p 'mass' $POINTS.mass 'is rewriting files in your folders' $now }
  }
}
function Step-Pending([double]$now) {
  # keep trying to find who scrambled the files for 30 s; only then count it against nobody in particular
  if (-not $script:Pending) { return }
  $who = @(Get-Writers $now $script:Pending[1])
  if ($who.Count) { $script:Pending = $null; Add-Blame $who $now }
  elseif ($now - $script:Pending[0] -gt 30) { $script:Pending = $null; Add-Global $POINTS.mass 'no program could be pinned down for it' $now }
}

# ------------------------------------------------------------------ the three steps
function Invoke-Protect([string]$why, [double]$now) {
  if ($now - $script:LastSnapshot -lt 600) { return }
  $script:LastSnapshot = $now
  if ($DryRun) { Say "DRY-RUN would take a shadow copy of $env:SystemDrive now ($why)"; return }
  Say "ALERT ${why}: taking a shadow copy of $env:SystemDrive"
  # the shadow copy runs in the background so freezing isn't delayed by it
  $ps = [PowerShell]::Create()
  [void]$ps.AddScript({
      param($vol)
      $r = Invoke-CimMethod -ClassName Win32_ShadowCopy -MethodName Create -Arguments @{ Volume = $vol; Context = 'ClientAccessible' } -ErrorAction SilentlyContinue
      if ($r -and $r.ReturnValue -eq 0) { return [string]$r.ShadowID }
      $o = & vssadmin.exe create shadow "/for=$($vol.TrimEnd('\'))" 2>&1 | Out-String       # Windows Server only
      $m = [regex]::Match($o, '\{[0-9A-Fa-f-]{36}\}'); if ($m.Success) { return $m.Value }
      ''
    }).AddArgument("$env:SystemDrive\")
  $script:SnapJob = @{ ps = $ps; h = $ps.BeginInvoke() }
}
function Enable-Shield {      # it stops ordinary programs saving too, so only on strong evidence, and Restore-Shield undoes it
  if ($DryRun) { Say 'DRY-RUN would switch on Controlled Folder Access now'; return }
  try {
    $cfa = (Get-MpPreference -ErrorAction Stop).EnableControlledFolderAccess
    if ($cfa -ne 1) {
      if (-not $script:State.cfa_before) { $script:State.cfa_before = [string][int]$cfa; Save-State $script:State }
      Set-MpPreference -EnableControlledFolderAccess Enabled -ErrorAction Stop
      Say "FIXED Controlled Folder Access is on: unknown programs can't change Documents, Pictures or Desktop (to allow one or switch it off: Windows Security > Virus & threat protection > Ransomware protection)"
    }
  } catch { Say 'WARNING could not switch on Controlled Folder Access (another antivirus is in charge): that antivirus has its own ransomware shield' }
}

function Restore-Shield($s) {      # once nothing is frozen any more
  if (-not $s.cfa_before -or $s.frozen.Count) { return }
  try {
    Set-MpPreference -EnableControlledFolderAccess ([int]$s.cfa_before) -ErrorAction Stop
    $s.cfa_before = ''; Say 'FIXED Controlled Folder Access is back to how it was'
  } catch { Say 'WARNING could not put Controlled Folder Access back: see Windows Security > Virus & threat protection > Ransomware protection' }
}

function Complete-Snapshot {
  if (-not $script:SnapJob -or -not $script:SnapJob.h.IsCompleted) { return }
  $id = ''; try { $id = [string](@($script:SnapJob.ps.EndInvoke($script:SnapJob.h))[0]) } catch { }
  $script:SnapJob.ps.Dispose(); $script:SnapJob = $null
  if ($id) {
    $when = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    $script:State.snapshots = @(@($script:State.snapshots) + "$when|$id"); Save-State $script:State
    try { Add-Content -LiteralPath (Join-Path $StateDir 'shadow-ids.txt') -Value "$when|$id" -ErrorAction Stop } catch { }
    Say "FIXED shadow copy taken at $(Get-Date -Format 'HH:mm'): files can be put back from it (right-click a folder > Restore previous versions, or Repair on the stick)"
  } else { Say 'WARNING the shadow copy did not work (the Volume Shadow Copy service is off or the disk is full): copy important files to the stick now' }
}

function Invoke-Freeze($p, [double]$now) {
  if ($DryRun) { Say "DRY-RUN would freeze '$($p.name)' (process $($p.pid)), save its memory to the stick and block its internet"; return }
  $rc = [UnbrickNative]::Suspend($p.pid)
  if ($rc -ne 0 -and -not (Get-Process -Id $p.pid)) { Say "WARNING '$($p.name)' had already ended: nothing left to freeze"; return }
  if ($rc -ne 0) { Say "WARNING could not freeze '$($p.name)' (it is protected or has ended): cutting the network instead"; Invoke-Lockdown "'$($p.name)' could not be frozen"; return }
  $rules = @()
  if ($p.exe -match '^[A-Za-z]:\\' -and -not (Test-WinOwn $p.exe)) {
    foreach ($dir in 'Outbound', 'Inbound') {
      $n = "Unbrick-block-$($p.pid)-$dir"
      if (New-NetFirewallRule -Name $n -DisplayName "Unbrick: blocked $($p.name) ($dir)" -Program $p.exe -Direction $dir -Action Block -Profile Any) { $rules += $n }
    }
  }
  $script:State.frozen["$($p.pid)"] = @{ name = $p.name; ident = (Tidy $p.ident); exe = $p.exe; start = $p.start; since = $now; rules = $rules }
  Save-State $script:State
  Say "FIXED froze '$($p.name)' (process $($p.pid)): it can't do anything more. Nothing was deleted. If you don't know it, run a repair now"
  Say "if you trust it: open PowerShell as administrator and run  $(Get-HowTo) allow $($p.pid)"
  if ($rules.Count) { Say "FIXED its internet is blocked (firewall rule for that program)" }
  elseif (Test-WinOwn $p.exe) { Say "its program is part of Windows, so its internet can't be blocked on its own: all network goes off if it scores higher" }
  Enable-Shield
  Save-Evidence $p
  Show-Warning "Unbrick froze '$($p.name)': it was behaving like malware. Nothing was deleted."
}

function Save-Evidence($p) {
  $d = Join-Path $QDir ("{0}-{1}-{2}" -f (Get-Date -Format 'yyyyMMdd-HHmmss'), ($p.name -replace '\s', '_'), $p.pid)
  try { New-Item -ItemType Directory -Force -Path $d -ErrorAction Stop | Out-Null } catch { Say 'WARNING the stick is full or read-only: the frozen program''s details were not saved'; return }
  $script = if ($p.ident -ne $p.exe) { $p.ident.Substring($p.exe.Length + 1) } else { '' }
  $info = [ordered]@{ name = $p.name; pid = $p.pid; program = (Tidy $p.exe); runs = (Tidy $script); signature = (Get-SignClass $p.exe)
    program_sha256 = [string](Get-FileHash -LiteralPath $p.exe -Algorithm SHA256).Hash
    reasons = @($p.events | ForEach-Object { $_[3] }); parents = @(Get-Ancestors $p 6 | ForEach-Object { $_.name }) }
  $info | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath (Join-Path $d 'details.json') -Encoding UTF8
  $free = (Get-PSDrive -Name ($Stick.Substring(0, 1))).Free
  $need = (Get-Process -Id $p.pid).PrivateMemorySize64
  if ($free -and $need -and $need -gt $free - 200MB) { Say 'WARNING not enough room on the stick for its memory: details saved, memory not saved'; return }
  if ([UnbrickNative]::Dump($p.pid, (Join-Path $d 'memory.dmp'))) { Say "saved its memory ($([int]($need / 1MB)) MB) and details to the stick's Quarantine folder (encryption keys can be found in it)" }
  else { Say 'saved its details to the stick (Windows would not let Unbrick copy its memory)' }
}

function Invoke-Lockdown([string]$why) {
  if ($script:LockedDown) { return }
  $script:LockedDown = $true
  if ($DryRun) { Say "DRY-RUN would switch ALL network adapters off and show a warning ($why)"; return }
  Say "ALERT ${why}: switching all network off so nothing can spread or be sent out"
  $off = @()
  foreach ($a in (Get-NetAdapter | Where-Object { $_.Status -eq 'Up' })) {
    Disable-NetAdapter -Name $a.Name -Confirm:$false
    if ((Get-NetAdapter -Name $a.Name).Status -ne 'Up') { $off += $a.Name }
  }
  $script:State.network_off = @(@($script:State.network_off) + $off | Sort-Object -Unique); Save-State $script:State
  if ($off.Count) { Say "FIXED network off ($($off.Count) adapter(s)). Once the PC is clean, turn it back on: open PowerShell as administrator and run  $(Get-HowTo) network-on" }
  else { Say 'WARNING could not switch the network off: unplug the cable and turn Wi-Fi off by hand now' }
  Show-Warning 'Unbrick cut the network: something is behaving like ransomware or spyware. Do not restart until you have run Repair.'
}

function Show-Warning([string]$msg) {
  if ($DryRun) { return }
  $exe = Join-Path $env:SystemRoot 'System32\msg.exe'
  if (Test-Path -LiteralPath $exe) { & $exe '*' '/TIME:86400' "UNBRICK: $msg" 2>&1 | Out-Null; return }
  # Home editions have no msg.exe: a box in front of everything, opened by a helper so the watch doesn't wait for it
  $box = Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') -WindowStyle Hidden -PassThru -ArgumentList (
    "-NoProfile -Command `"[void](New-Object -ComObject WScript.Shell).Popup('" + ($msg -replace "'", "''" -replace '"', '') + "', 0, 'Unbrick', 4144)`"")
  if ($box) { $script:Parents[[int]$box.Id] = 1 }
}

function Invoke-Escalate([double]$now) {
  $g = 0; foreach ($e in $script:GlobalEvents) { if ($now - $e[0] -lt $WINDOW) { $g += $e[1] } }
  if ($g -ge $LEVEL.protect) { Invoke-Protect 'something on this PC is behaving like malware' $now }
  if ($g -ge $LEVEL.freeze) { if (-not $script:ShieldTried) { $script:ShieldTried = $true; Enable-Shield } } else { $script:ShieldTried = $false }
  if ($g -ge $LEVEL.lockdown) { Invoke-Lockdown 'several malware-like actions with no single program to blame' }
  foreach ($p in @($script:Procs.Values)) {
    if (-not $p.events.Count -or (Test-Skip $p)) { continue }
    $s = Get-Score $p $now
    if ($s -lt $LEVEL.protect) { continue }
    if (-not ((Test-Has $p 'mass') -or (Test-Has $p 'backup') -or (Test-Has $p 'script'))) {      # new, unsigned, online, self-starting: many good programs are all four
      if ($s -ge $LEVEL.freeze -and $p.level -lt 1) { $p.level = 1; Say "ALERT '$($p.name)' (process $($p.pid)) is new and shows several small warning signs. It may be fine, so it keeps running. If you don't know it, run a repair now"
        Invoke-Protect "there is a new program to be careful with" $now }
      continue
    }
    if ($p.level -lt 1) { $p.level = 1; Invoke-Protect "'$($p.name)' (process $($p.pid)) is behaving like malware" $now }
    if ($s -ge [Math]::Max($LEVEL.freeze, $p.floor) -and $p.level -lt 2) { $p.level = 2; Invoke-Protect "'$($p.name)' is about to be frozen" $now; Invoke-Freeze $p $now }
    if ($s -ge [Math]::Max($LEVEL.lockdown, $p.floor + 30) -and $p.level -lt 3) { $p.level = 3; Invoke-Lockdown "'$($p.name)' (process $($p.pid)) scored $s" }
  }
}

function Sync-State([double]$now) {
  $f = Join-Path $StateDir 'state.json'
  $m = (Get-Item -LiteralPath $f -Force).LastWriteTimeUtc
  if (-not $m -or $m -eq $script:StateTime) { return }
  $script:StateTime = $m
  $fresh = Load-State
  $script:State.allow = $fresh.allow; $script:State.network_off = $fresh.network_off; $script:State.frozen = $fresh.frozen; $script:State.cfa_before = $fresh.cfa_before
  foreach ($k in @($fresh.resumed.Keys)) {
    $p = $script:Procs[[int]$k]
    if ($p -and $p.level -ge 2) { $p.floor = (Get-Score $p $now) + 30; $p.level = 1 }       # needs fresh evidence to be frozen again
  }
  if (-not $script:State.network_off.Count) { $script:LockedDown = $false }
}

function Get-WatchRoots {
  if ($Watch.Count) { return @($Watch | ForEach-Object { (Resolve-Path -LiteralPath $_).Path }) }
  $roots = @()
  foreach ($u in (Get-ChildItem "$env:SystemDrive\Users" -Directory | Where-Object { $_.Name -notmatch '^(Public|Default|Default User|All Users)$' })) {
    foreach ($f in 'Documents', 'Desktop', 'Pictures', 'Downloads', 'Videos', 'Music') { $p = Join-Path $u.FullName $f; if (Test-Path -LiteralPath $p) { $roots += $p } }
    $roots += @(Get-ChildItem -LiteralPath $u.FullName -Directory -Filter 'OneDrive*' | ForEach-Object FullName)
  }
  # Documents, Pictures and so on that were moved elsewhere, like D:\Documents (never a whole drive or a network folder)
  foreach ($h in (Get-ChildItem 'Registry::HKEY_USERS' | Where-Object { $_.PSChildName -match $PEOPLE })) {
    $key = Get-Item -LiteralPath "Registry::HKEY_USERS\$($h.PSChildName)\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
    foreach ($v in 'Personal', 'Desktop', 'My Pictures', 'My Video', 'My Music', '{374DE290-123F-4565-9164-39C4925E467B}') {
      $p = [string]$(if ($key) { $key.GetValue($v, '', 'DoNotExpandEnvironmentNames') })
      if ($p -notmatch '^[A-Za-z]:\\[^%]+$' -or -not (Test-Path -LiteralPath $p)) { continue }
      if (-not @($roots | Where-Object { "$p\".StartsWith("$_\", [StringComparison]::OrdinalIgnoreCase) }).Count) { $roots += $p }
    }
  }
  $roots
}

function Start-Watch {
  $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
  if (-not $isAdmin -and -not $DryRun) { Say 'WARNING Live protection needs administrator rights to snapshot, freeze and cut the network: start it from the Unbrick app'; return 1 }
  Say 'getting ready to watch this PC (a few seconds)'
  if (-not (Load-Native)) { Say 'WARNING Windows could not prepare the behaviour watch (.NET is missing or blocked): run Windows Update, then start Live protection again'; return 1 }
  Confirm-StateDir
  $script:State = Load-State; $script:FirstRun = -not @($script:State.known).Count; $script:Parents = Get-MyAncestors
  $roots = @(Get-WatchRoots); $w = New-Object UnbrickWatch; $ok = 0
  foreach ($r in $roots) { if ($w.Add($r)) { $ok++ } }
  try { Register-CimIndicationEvent -Query "SELECT * FROM __InstanceCreationEvent WITHIN 1 WHERE TargetInstance ISA 'Win32_Process'" -SourceIdentifier UnbrickNewProc -ErrorAction Stop | Out-Null } catch { }
  Say ("behaviour watch on: $ok folder(s), every program, start-up entries, backups" + $(if (-not $NoClipboard) { ', clipboard' } else { '' }) + $(if ($DryRun) { ' (DRY-RUN: nothing will be changed)' } else { '' }))
  $t0 = Now; $tick = 0; $overflows = 0; $lastOver = 0
  try {
    while (-not $Seconds -or (Now) - $t0 -lt $Seconds) {
      $now = Now; $tick++
      Update-Processes $now
      foreach ($e in @(Get-Event -SourceIdentifier UnbrickNewProc)) {          # short-lived programs (like vssadmin) the 1 s poll can miss
        $ti = $e.SourceEventArgs.NewEvent.TargetInstance; Remove-Event -EventIdentifier $e.EventIdentifier
        $id = [int]$ti.ProcessId
        if (-not $script:Procs.ContainsKey($id) -and [string]$ti.CommandLine -match $BACKUP_DELETE) {
          $exe = [string]$ti.ExecutablePath; if (-not $exe) { $exe = [string]$ti.Name }
          $p = @{ pid = $id; ppid = [int]$ti.ParentProcessId; name = (Clean ([IO.Path]::GetFileName($exe))); exe = $exe; cmd = [string]$ti.CommandLine
                  ident = $exe; start = ''; seen = $now; events = (New-Object System.Collections.ArrayList); level = 0; floor = 0; writes = (New-Object System.Collections.ArrayList) }
          On-NewProcess $p $now
        }
      }
      On-Files (Read-FileBurst $w $now) $now
      if ($w.Overflows -gt $overflows) { $overflows = $w.Overflows; if ($now - $lastOver -gt 600) { $lastOver = $now; Say 'WARNING so many files changed at once that Windows dropped some notices: the next check catches up' } }
      if (-not $NoClipboard) { $c = Get-Clipboard -Raw; if ($null -ne $c -and $c -ne $script:ClipPrev) { $script:ClipPrev = $c; $k = Test-ClipSwap $c $now
          if ($k) {
            Say "ALERT a copied $k address was swapped for a different one: check the address before you pay anything"
            Add-Global $LEVEL.protect 'clipboard rewriting' $now
            foreach ($p in @($script:Procs.Values)) { if ((Test-New $p) -and -not (Test-Skip $p)) { Add-Points $p 'clip' $POINTS.clip 'was running when the clipboard was rewritten' $now } }
          } } }
      if ($tick % 5 -eq 1) { Test-Network $now; Sync-State $now }
      if ($tick % 15 -eq 1) { Test-Persistence $now; Test-Shadows $now }
      if ($tick % 600 -eq 0) {     # programs that behaved for an hour become known
        $script:State.known = @(@($script:State.known) + @($script:Procs.Values | Where-Object { $now - $_.seen -gt 3600 -and -not $_.events.Count } | ForEach-Object { $_.ident }) | Sort-Object -Unique)
        Save-State $script:State
      }
      if ($tick % 2 -eq 0) { Step-Pending $now }
      Invoke-Escalate $now; Complete-Snapshot
      $rest = 1.0 - ((Now) - $now); if ($rest -gt 0) { Start-Sleep -Milliseconds ([int]($rest * 1000)) }
    }
  } finally { $w.Stop(); Unregister-Event -SourceIdentifier UnbrickNewProc }
  Say "behaviour watch stopped: $(if ($script:Warned) { "$($script:Warned) warning(s), listed above. Run a repair to check this PC" } else { 'nothing suspicious was seen' })"; 0
}

# ------------------------------------------------------------------ commands
function Remove-Blocks([string]$exe) {
  # every firewall rule Unbrick made for this program (they outlive a resume, so look them up rather than trust notes)
  $n = 0
  foreach ($r in @(Get-NetFirewallRule -Name 'Unbrick-block-*')) {
    if ([string]($r | Get-NetFirewallApplicationFilter).Program -eq $exe) { Remove-NetFirewallRule -Name $r.Name; $n++ }
  }
  $n
}

function Get-FrozenEntry($s, [int]$id) {
  $f = $s.frozen["$id"]; if (-not $f) { return $null }
  $now = (Get-CimInstance Win32_Process -Filter "ProcessId=$id" -Property CreationDate)
  if (-not $now -or ($f.start -and [string]$now.CreationDate -ne $f.start)) { $s.frozen.Remove("$id"); Save-State $s; return $null }   # it ended / number reused
  $f
}

function Invoke-Action {
  if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Say 'WARNING this needs administrator rights: open Unbrick (or PowerShell) as administrator and try again'; return 1 }
  if (-not (Load-Native)) { Say 'WARNING Windows could not prepare Unbrick''s helpers (.NET is missing or blocked): run Windows Update, then try again'; return 1 }
  Confirm-StateDir
  $s = Load-State
  switch ($Action) {
    'status' {
      foreach ($k in $s.frozen.Keys) { $f = $s.frozen[$k]; Say "frozen: '$($f.name)' (process $k) since $((Get-Date '1970-01-01').AddSeconds($f.since).ToLocalTime().ToString('HH:mm'))" }
      if (@($s.network_off).Count) { Say "network switched off by Unbrick: $(@($s.network_off) -join ', ')" }
      if (@($s.snapshots).Count) { Say "shadow copies taken: $(@($s.snapshots | ForEach-Object { $_.Split('|')[0] }) -join ', ')" }
      if (-not $s.frozen.Count -and -not @($s.network_off).Count) { Say 'nothing frozen, network untouched' }
      return 0
    }
    'network-on' {
      $n = @($s.network_off).Count
      foreach ($a in @($s.network_off)) { Enable-NetAdapter -Name $a -Confirm:$false }
      $left = @(Get-NetAdapter | Where-Object { $_.Name -in @($s.network_off) -and [string]$_.Status -eq 'Disabled' } | ForEach-Object { $_.Name })
      $s.network_off = $left; Save-State $s
      if ($left.Count) { Say "WARNING could not switch on: $($left -join ', '). Do it in Settings > Network & internet"; return 1 }
      if ($n) { Say "FIXED network back on ($n adapter(s))" } else { Say 'network was not switched off by Unbrick' }
      return 0
    }
  }
  if (-not $Target) { Say "WARNING say which program: $(Get-HowTo) $Action <process number>"; return 1 }
  if ($Action -eq 'allow' -and $Target -notmatch '^\d+$') {
    $s.allow = @(@($s.allow) + $Target | Sort-Object -Unique); Save-State $s
    $u = Remove-Blocks $Target; Restore-Shield $s; Save-State $s
    Say "FIXED $(Clean ([IO.Path]::GetFileName($Target))) allowed: Live protection won't score it again$(if ($u) { ', and its internet is unblocked' })"; return 0
  }
  if ($Target -notmatch '^\d+$') { Say "WARNING '$(Clean $Target)' is not a process number: check it with 'status'"; return 1 }
  $id = [int]$Target; $f = Get-FrozenEntry $s $id
  if ($Action -eq 'allow') {
    $r = Get-CimInstance Win32_Process -Filter "ProcessId=$id" -Property ExecutablePath, CommandLine, Name
    if (-not $r -and -not $f) { Say "WARNING no program with number $id is running: check the number with 'status'"; return 1 }
    $exe = if ($r -and $r.ExecutablePath) { [string]$r.ExecutablePath } else { $f.exe }
    $s.allow = @(@($s.allow) + (Get-AllowId (Get-Identity $exe ([string]$r.CommandLine)) ([string]$r.CommandLine)) | Sort-Object -Unique)
    $u = Remove-Blocks $exe
    Save-State $s
    Say "FIXED '$(Clean ([IO.Path]::GetFileName($exe)))' allowed: Live protection won't score it again$(if ($u) { ', and its internet is unblocked' })"
    if (-not $f) { Restore-Shield $s; Save-State $s; return 0 }
    $f.rules = @()
  }
  if ($Action -in 'allow', 'resume') {
    if (-not $f) { Say "WARNING process $id isn't frozen by Unbrick: check the number with 'status'"; return 1 }
    if ([UnbrickNative]::Resume($id) -ne 0) { Say 'WARNING could not resume it (it has ended, or this needs administrator rights)'; return 1 }
    $s.frozen.Remove("$id"); $s.resumed["$id"] = (Now); if ($Action -eq 'allow') { Restore-Shield $s }; Save-State $s
    Say "FIXED '$($f.name)' (process $id) is running again$(if (@($f.rules).Count) { '. Its internet stays blocked until you allow it' })"; return 0
  }
  if ($Action -eq 'end') {
    if (-not $f) { Say "WARNING process $id isn't frozen by Unbrick: nothing was ended"; return 1 }
    [Console]::Out.Write("End '$($f.name)' (process $id) for good? Its files stay where they are. Type END to confirm: ")
    if ([Console]::In.ReadLine() -cne 'END') { Say 'nothing was ended'; return 0 }
    try { Stop-Process -Id $id -Force -ErrorAction Stop } catch { Say 'WARNING could not end it (it may already have ended)'; return 1 }
    $s.frozen.Remove("$id"); Save-State $s; Say "FIXED ended '$($f.name)' (process $id). Its internet block stays until you allow its program"; return 0
  }
  1
}

# ------------------------------------------------------------------ self-test on harmless lab files (no Windows APIs used)
function Invoke-SelfTest {
  if (-not (Load-Native)) { Say 'WARNING could not compile the helpers'; return 1 }
  $script:fail = 0
  function Check([string]$what, $got, $want) { if ($got -ne $want) { Say "WARNING selftest: $what gave '$got', expected '$want'"; $script:fail++ } else { Say "ok  $what" } }
  $d = Join-Path ([IO.Path]::GetTempPath()) ("unbrick-lab-selftest-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
  New-Item -ItemType Directory -Force -Path $d | Out-Null
  $rnd = New-Object byte[] 20000; (New-Object Random 7).NextBytes($rnd)
  [IO.File]::WriteAllText((Join-Path $d 'a.txt'), ('hello world ' * 1000))
  [IO.File]::WriteAllBytes((Join-Path $d 'b.txt'), $rnd)
  [IO.File]::WriteAllBytes((Join-Path $d 'c.jpg'), [byte[]](0xFF, 0xD8, 0xFF, 0xE0, 0x00, 0x10, 0x4A, 0x46, 0x49, 0x46, 0, 1, 1, 0, 0, 1, 0, 1, 0, 0, 0xFF, 0xDB) + $rnd)
  [IO.File]::WriteAllBytes((Join-Path $d 'd.jpg'), $rnd)
  [IO.File]::WriteAllBytes((Join-Path $d 'e.docx.locked'), $rnd)
  [IO.File]::WriteAllBytes((Join-Path $d 'f.gpg'), $rnd)
  Check 'plain text' ([UnbrickNative]::Scrambled((Join-Path $d 'a.txt'))) 0
  Check 'random .txt' ([UnbrickNative]::Scrambled((Join-Path $d 'b.txt'))) 1
  Check 'real jpg' ([UnbrickNative]::Scrambled((Join-Path $d 'c.jpg'))) 0
  Check 'scrambled jpg' ([UnbrickNative]::Scrambled((Join-Path $d 'd.jpg'))) 1
  Check '.locked' ([UnbrickNative]::Scrambled((Join-Path $d 'e.docx.locked'))) 1
  Check '.gpg' ([UnbrickNative]::Scrambled((Join-Path $d 'f.gpg'))) 0
  Check 'clip first' (Test-ClipSwap 'bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq' 10) $null
  Check 'clip swap' (Test-ClipSwap 'bc1qxy2kgdygjrsqtzq2n0yrf2493p83kkfjhx0wlh' 11) 'bitcoin'
  Check 'clip slow' (Test-ClipSwap '0x52908400098527886E0F7030069857D2E4169EE7' 20) $null
  Check 'backup cmd' ('cmd /c vssadmin.exe Delete Shadows /all /quiet' -match $BACKUP_DELETE) $true
  Check 'backup wmic' ('wmic shadowcopy delete' -match $BACKUP_DELETE) $true
  Check 'not backup' ('vssadmin list shadows' -match $BACKUP_DELETE) $false
  Check 'identity ps1' (Get-Identity 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe' 'powershell -File "C:\Users\x\Downloads\a.ps1"') 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe C:\Users\x\Downloads\a.ps1'
  Check 'identity exe' (Get-Identity 'C:\Program Files\App\app.exe' 'app.exe --x') 'C:\Program Files\App\app.exe'
  Check 'tempish' ('C:\Users\x\Downloads\setup.exe' -match $TEMPISH) $true
  Check 'pearson' ([Math]::Round((Get-Pearson @(1, 2, 3, 4) @(2, 4, 6, 8)), 3)) 1
  # the watcher pipeline on a lab burst: 30 plain files scrambled and renamed to .locked
  $lab = Join-Path $d 'docs'; New-Item -ItemType Directory -Path $lab | Out-Null
  0..29 | ForEach-Object { [IO.File]::WriteAllText((Join-Path $lab "lab-$_.txt"), ("lab file $_ " * 800)) }
  $w = New-Object UnbrickWatch; [void]$w.Add($lab); Start-Sleep -Milliseconds 300
  0..29 | ForEach-Object { $p = Join-Path $lab "lab-$_.txt"; $b = New-Object byte[] 9600; (New-Object Random $_).NextBytes($b); [IO.File]::WriteAllBytes($p, $b); Move-Item -LiteralPath $p -Destination "$p.locked" }
  Start-Sleep -Milliseconds 1500
  $burst = Read-FileBurst $w 100; $w.Stop()
  Check 'lab burst counted' ($burst.hits.Count -ge 25) $true
  Check 'lab burst extension' ((@($burst.hits | ForEach-Object { [IO.Path]::GetExtension($_[0]) }) | Sort-Object -Unique) -join ',') '.locked'
  # adversarial cases (tests-behaviour-adversarial.py has the same ones for the Mac engine)
  $jfif = [byte[]](0xFF, 0xD8, 0xFF, 0xE0, 0x00, 0x10) + [Text.Encoding]::ASCII.GetBytes('JFIF') + [byte[]](0, 1, 1, 0, 0, 1, 0, 1, 0, 0, 0xFF, 0xDB, 0, 0x43) + $rnd
  [IO.File]::WriteAllBytes((Join-Path $d 'g.jpg'), $jfif)
  $kept = [byte[]]($jfif[0..15] + $rnd[0..9999]); [IO.File]::WriteAllBytes((Join-Path $d 'h.jpg'), $kept)
  [IO.File]::WriteAllBytes((Join-Path $d 'i.pdf'), [Text.Encoding]::ASCII.GetBytes("%PDF-1.7`n1 0 obj`n<< >>`nendobj`n") + $rnd)
  [IO.File]::WriteAllBytes((Join-Path $d 'j.pdf'), [Text.Encoding]::ASCII.GetBytes("%PDF-1.7`n%") + $rnd)
  $txt = [Text.Encoding]::ASCII.GetBytes(('plain words ' * 20000)); [Array]::Copy($rnd, 0, $txt, 0, 4096); [IO.File]::WriteAllBytes((Join-Path $d 'k.txt'), $txt)
  [IO.File]::WriteAllBytes((Join-Path $d 'l.zip'), [byte[]](0x50, 0x4B, 3, 4, 20, 0, 1, 0) + $rnd)
  Check 'real-looking jpg' ([UnbrickNative]::Scrambled((Join-Path $d 'g.jpg'))) 0
  Check 'jpg scrambled after its header' ([UnbrickNative]::Scrambled((Join-Path $d 'h.jpg'))) 1
  Check 'real-looking pdf' ([UnbrickNative]::Scrambled((Join-Path $d 'i.pdf'))) 0
  Check 'pdf scrambled after its header' ([UnbrickNative]::Scrambled((Join-Path $d 'j.pdf'))) 1
  Check 'txt with only its first 4 KB scrambled' ([UnbrickNative]::Scrambled((Join-Path $d 'k.txt'))) 1
  Check 'password zip' ([UnbrickNative]::EncryptedZip((Join-Path $d 'l.zip'))) $true
  Check 'known .jpg' ([UnbrickNative]::Known('.jpg')) $true
  Check 'odd .locked' ([UnbrickNative]::Known('.locked')) $false
  $lab2 = Join-Path $d 'photos'; New-Item -ItemType Directory -Path $lab2 | Out-Null
  0..19 | ForEach-Object { [IO.File]::WriteAllBytes((Join-Path $lab2 "p$_.jpeg"), $jfif) }
  $w = New-Object UnbrickWatch; [void]$w.Add($lab2); Start-Sleep -Milliseconds 300
  0..19 | ForEach-Object { Move-Item -LiteralPath (Join-Path $lab2 "p$_.jpeg") -Destination (Join-Path $lab2 "p$_.jpg") }   # a tidy-up, not ransomware
  0..29 | ForEach-Object { [IO.File]::WriteAllBytes((Join-Path $lab2 ("chunk{0:x8}" -f $_)), $rnd) }                          # a backup writing new files
  Start-Sleep -Milliseconds 1500
  $burst = Read-FileBurst $w 200; $w.Stop()
  Check 'renamed .jpeg to .jpg not counted' (@($burst.hits).Count) 0
  Check 'new backup files are only new' (@($burst.fresh).Count) 30
  $script:Win = @{ hits = @{}; fresh = @{}; gone = @{}; arch = @{} }
  0..29 | ForEach-Object { $script:Win.fresh["c$_"] = @(200, 1000) }
  Check 'new files alone are not mass scrambling' ((Get-Counted 190)[0]) 0
  0..29 | ForEach-Object { $script:Win.gone["o$_"] = @(200, 0) }
  Check 'new files replacing vanished ones are' ((Get-Counted 190)[0]) 30
  $script:Win = @{ hits = @{}; fresh = @{}; gone = @{}; arch = @{} }
  if (-not $env:SystemRoot) { $env:SystemRoot = 'C:\Windows' }
  $script:State = New-State; $script:Parents = @{}
  Check 'svchost.exe from Downloads is scored' (Test-Skip @{ pid = 999; name = 'svchost.exe'; exe = 'C:\Users\x\Downloads\svchost.exe'; ident = 'C:\Users\x\Downloads\svchost.exe' }) $false
  Check 'svchost.exe from Windows\Temp is scored' (Test-Skip @{ pid = 999; name = 'svchost.exe'; exe = 'C:\Windows\Temp\svchost.exe'; ident = 'C:\Windows\Temp\svchost.exe' }) $false
  Check 'the real svchost.exe is skipped' (Test-Skip @{ pid = 999; name = 'svchost.exe'; exe = 'C:\Windows\System32\svchost.exe'; ident = 'C:\Windows\System32\svchost.exe' }) $true
  Check 'naming this script in arguments is not enough' (Test-Skip @{ pid = 999; name = 'evil.exe'; exe = 'C:\Users\x\evil.exe'; ident = 'C:\Users\x\evil.exe'; cmd = 'evil.exe behaviour-windows.ps1' }) $false
  Remove-Item -LiteralPath $d -Recurse -Force          # only the folder this test made
  if ($script:fail) { Say "WARNING selftest: $($script:fail) check(s) failed"; return 1 }
  Say 'FIXED selftest passed'; 0
}

# ------------------------------------------------------------------ main: one plain line on any failure, never a stack trace
$Action = ([string]$Action).ToLower()
$n = 0; if (-not [int]::TryParse([string]$Seconds, [ref]$n)) { Say "WARNING -Seconds needs a number, like -Seconds 60"; exit 1 }; $Seconds = $n
if ($args.Count) { Say "WARNING '$(Clean ([string]$args[0]))' isn't an option this understands: see the top of behaviour-windows.ps1"; exit 1 }
if ($Action -notin 'watch', 'status', 'resume', 'allow', 'network-on', 'end', 'selftest') {
  Say "WARNING '$(Clean $Action)' isn't something this can do: use watch, status, resume, allow, network-on, end or selftest"; exit 1
}
if ([Environment]::OSVersion.Platform -ne 'Win32NT' -and $Action -ne 'selftest') {
  Say 'WARNING this is the Windows behaviour engine: on a Mac use behaviour-mac.py, on Linux live.py'; exit 1
}
try {
  $rc = switch ($Action) { 'watch' { Start-Watch } 'selftest' { Invoke-SelfTest } default { Invoke-Action } }
  exit ([int](@($rc)[-1]))
} catch {
  if ($env:UNBRICK_DEBUG) { [Console]::Error.WriteLine(($_ | Out-String) + $_.ScriptStackTrace) }      # developers only
  Say 'WARNING behaviour watch stopped unexpectedly: start Live protection again, and if it keeps stopping restart the PC'
  exit 1
}
