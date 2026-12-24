# Unbrick Kiosk guardian watchdog: keeps a kiosk / signage / TV-display app on screen so the public never sees Windows.
# Installed and removed by kioskguard.py (Unbrick > Kiosk guardian). Settings: ProgramData\Unbrick\KioskGuard\kioskguard.json
#   kioskguard.ps1 run      the watchdog (what the scheduled task starts at sign-in and every minute; only one copy runs)
#   kioskguard.ps1 status   show the last heartbeat
# Maintenance: create an empty file called 'pause' in the folder and the guardian stands aside until it is deleted.
param([string]$Action = 'run')
$ErrorActionPreference = 'Continue'
$Dir = Join-Path $env:ProgramData 'Unbrick\KioskGuard'
$CfgPath = Join-Path $Dir 'kioskguard.json'; $Log = Join-Path $Dir 'kioskguard.log'; $StatePath = Join-Path $Dir 'state.json'

function Note([string]$t) {
  try {
    New-Item -ItemType Directory -Force $Dir | Out-Null
    if ((Test-Path $Log) -and (Get-Item $Log).Length -gt 2MB) { Move-Item $Log "$Log.old" -Force }
    Add-Content -Path $Log -Value ((Get-Date -Format 's') + " $t")
  } catch {}
}

if ($Action -eq 'status') {
  $hb = Join-Path $Dir 'heartbeat.json'
  if (Test-Path $hb) { Get-Content $hb } else { Write-Host 'No heartbeat yet.' }
  exit 0
}

# ---- only one copy at a time ----
$created = $false
$mutex = New-Object System.Threading.Mutex($true, 'Global\UnbrickKioskGuardian', [ref]$created)
if (-not $created) { exit 0 }

function LoadCfg {
  try { return (Get-Content $CfgPath -Raw | ConvertFrom-Json) } catch { Note "cannot read settings: $($_.Exception.Message)"; return $null }
}
$Cfg = LoadCfg
if (-not $Cfg) { exit 1 }
if ($Cfg.kioskUser -and ($env:USERNAME -ne $Cfg.kioskUser)) { exit 0 }   # only guard the kiosk account's screen

Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type -Namespace UnbrickKG -Name Win -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool IsHungAppWindow(IntPtr h);
[DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
[DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
[DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
[DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
[DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
[DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, System.Text.StringBuilder s, int n);
public delegate bool EnumProc(IntPtr h, IntPtr l);
[DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr l);
public static System.Collections.Generic.List<IntPtr> Visible() {
  var list = new System.Collections.Generic.List<IntPtr>();
  EnumWindows((h, l) => { if (IsWindowVisible(h)) list.Add(h); return true; }, IntPtr.Zero);
  return list;
}
public static string Title(IntPtr h) { var s = new System.Text.StringBuilder(512); GetWindowText(h, s, 512); return s.ToString(); }
public static uint Pid(IntPtr h) { uint p; GetWindowThreadProcessId(h, out p); return p; }
'@

# ---- the app ----
function AppExe {
  if ($Cfg.isUrl) {
    foreach ($p in @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe", "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe")) {
      if (Test-Path $p) { return $p } }
    return 'msedge.exe'
  }
  return [string]$Cfg.app
}
$Exe = AppExe
$ProcName = [IO.Path]::GetFileNameWithoutExtension($Exe)
function AppArgs {
  if ($Cfg.isUrl) { return "--kiosk `"$($Cfg.app)`" --edge-kiosk-type=fullscreen --no-first-run --disable-features=msEdgeTranslate --kiosk-idle-timeout-minutes=0 $($Cfg.args)".Trim() }
  return [string]$Cfg.args
}
function AppProcs { @(Get-Process -Name $ProcName -ErrorAction SilentlyContinue) }
function AppWindow {
  foreach ($p in AppProcs) { if ($p.MainWindowHandle -ne [IntPtr]::Zero) { return $p.MainWindowHandle } }
  return [IntPtr]::Zero
}
function KillApp { foreach ($p in AppProcs) { try { $p.Kill() } catch {} }; Start-Sleep -Milliseconds 300 }
function StartApp {
  KillApp
  try {
    $a = AppArgs
    if ($a) { Start-Process -FilePath $Exe -ArgumentList $a -WindowStyle Maximized | Out-Null }
    else { Start-Process -FilePath $Exe -WindowStyle Maximized | Out-Null }
    Note "app started: $Exe"
  } catch { Note "could not start app: $($_.Exception.Message)" }
}
function FrontApp([IntPtr]$h) {
  if ($h -eq [IntPtr]::Zero) { return }
  [UnbrickKG.Win]::ShowWindow($h, 3) | Out-Null            # SW_MAXIMIZE
  [UnbrickKG.Win]::keybd_event(0x12, 0, 0, [UIntPtr]::Zero)  # tap Alt: lets us take the foreground
  [UnbrickKG.Win]::keybd_event(0x12, 0, 2, [UIntPtr]::Zero)
  [UnbrickKG.Win]::SetForegroundWindow($h) | Out-Null
}

# ---- the cover screen ----
function Color([string]$c) { try { return [System.Drawing.ColorTranslator]::FromHtml($c) } catch { return [System.Drawing.Color]::Black } }
$Cover = New-Object System.Windows.Forms.Form
$Cover.FormBorderStyle = 'None'; $Cover.TopMost = $true; $Cover.ShowInTaskbar = $false; $Cover.StartPosition = 'Manual'
$Cover.Bounds = [System.Windows.Forms.SystemInformation]::VirtualScreen
$Cover.BackColor = Color ([string]$Cfg.brandColor); $Cover.Cursor = [System.Windows.Forms.Cursors]::WaitCursor
$Label = New-Object System.Windows.Forms.Label
$Label.Dock = 'Fill'; $Label.TextAlign = 'MiddleCenter'; $Label.ForeColor = [System.Drawing.Color]::White
$Label.Font = New-Object System.Drawing.Font('Segoe UI', 36)
$Cover.Controls.Add($Label)
$Cover.add_FormClosing({ param($s, $e) if (-not $script:Quitting -and $e.CloseReason -ne [System.Windows.Forms.CloseReason]::WindowsShutDown) { $e.Cancel = $true } })   # Alt+F4 does nothing
$script:Quitting = $false
function ShowCover([string]$msg) {
  $Label.Text = $msg
  $Cover.Bounds = [System.Windows.Forms.SystemInformation]::VirtualScreen
  if (-not $Cover.Visible) { $Cover.Show() }
  $Cover.TopMost = $true; $Cover.BringToFront(); $Cover.Activate()
  [System.Windows.Forms.Application]::DoEvents()
}
function HideCover { if ($Cover.Visible) { $Cover.Hide(); [System.Windows.Forms.Application]::DoEvents() } }

# ---- health and reporting ----
$State = @{ crashes = @(); reboots = @() }
try { $s = Get-Content $StatePath -Raw | ConvertFrom-Json; $State.reboots = @($s.reboots | ForEach-Object { [datetime]$_ }) } catch {}
function SaveState { try { @{ reboots = @($State.reboots | ForEach-Object { $_.ToString('s') }) } | ConvertTo-Json | Set-Content $StatePath } catch {} }
function Tell([string]$event) {
  Note $event
  if ($Cfg.webhook) {
    try {
      $wc = New-Object System.Net.WebClient; $wc.Headers['Content-Type'] = 'application/json'
      $body = @{ pc = $env:COMPUTERNAME; time = (Get-Date -Format 's'); event = $event } | ConvertTo-Json -Compress
      $wc.UploadStringAsync([Uri][string]$Cfg.webhook, 'POST', $body)   # never blocks the watchdog
    } catch {}
  }
}
$script:Mode = 'ok'
function Heartbeat {
  $hb = if ($Cfg.heartbeatFile) { [string]$Cfg.heartbeatFile } else { Join-Path $Dir 'heartbeat.json' }
  try { @{ pc = $env:COMPUTERNAME; time = (Get-Date -Format 's'); appRunning = ((AppProcs).Count -gt 0); state = $script:Mode } | ConvertTo-Json | Set-Content $hb } catch {}
}
function HealthCheck {
  try {
    $d = Get-PSDrive -Name ($env:SystemDrive.TrimEnd(':'))
    $gb = [math]::Round($d.Free / 1GB, 1)
    if ($gb -lt [double]$Cfg.minFreeGB) { Tell "LOW DISK: only $gb GB free on $env:SystemDrive" }
  } catch {}
  try {
    $t = Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop |
         ForEach-Object { ($_.CurrentTemperature / 10) - 273.15 } | Measure-Object -Maximum
    if ($t.Maximum -gt [double]$Cfg.maxTempC) { Tell ("HOT: {0:N0} C inside the PC; check vents and fans" -f $t.Maximum) }
  } catch {}   # many PCs don't report temperature; that's fine
}

# ---- error pop-ups ----
function ClosePopups {
  $titles = @($Cfg.closeTitles)
  $appPids = @(AppProcs | ForEach-Object { [uint32]$_.Id })
  foreach ($h in [UnbrickKG.Win]::Visible()) {
    $t = [UnbrickKG.Win]::Title($h)
    if (-not $t -or $h -eq $Cover.Handle) { continue }
    $pid0 = [UnbrickKG.Win]::Pid($h)
    if ($appPids -contains $pid0) { continue }   # never close the kiosk app's own windows
    foreach ($pat in $titles) {
      if ($t -like $pat) { [UnbrickKG.Win]::PostMessage($h, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero) | Out-Null; Note "closed pop-up: $t"; break }
    }
  }
  foreach ($w in @(Get-Process -Name WerFault, WerFaultSecure -ErrorAction SilentlyContinue)) {
    if ($w.MainWindowHandle -ne [IntPtr]::Zero) { try { $w.Kill(); Note 'closed crash report window (WerFault)' } catch {} }
  }
}

# ---- escalation ----
function Restarted {
  $now = Get-Date
  $State.crashes = @($State.crashes | Where-Object { $_ -gt $now.AddMinutes(-[double]$Cfg.crashWindowMinutes) }) + $now
  if ($State.crashes.Count -le [int]$Cfg.maxCrashes) { return 'retry' }
  $State.reboots = @($State.reboots | Where-Object { $_ -gt $now.AddHours(-2) })
  if ($State.reboots.Count -lt [int]$Cfg.maxReboots) {
    $State.reboots += $now; SaveState
    Tell "app crashed $($State.crashes.Count) times in $($Cfg.crashWindowMinutes) min: restarting the PC"
    ShowCover ([string]$Cfg.message)
    & shutdown.exe /r /f /t 5 /c 'Unbrick Kiosk guardian: restarting to fix the kiosk app' | Out-Null
    return 'reboot'
  }
  Tell 'app keeps crashing even after restarting the PC: showing Out of order. Needs a person.'
  return 'outoforder'
}

# ---- main loop ----
Note "guardian started (user $env:USERNAME, app $($Cfg.app))"
$hungSince = $null; $notFrontSince = $null; $lastSlow = [datetime]::MinValue; $lastHealth = [datetime]::MinValue
$outOfOrderSince = $null; $rebootAt = $null; $noWindowSince = $null; $startedAt = [datetime]::MinValue
if ((AppProcs).Count -eq 0) { ShowCover ([string]$Cfg.message); StartApp; $startedAt = Get-Date }
while ($true) {
  try {
    for ($i = 0; $i -lt 5; $i++) { [System.Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 100 }
    if (Test-Path (Join-Path $Dir 'stop')) { Note 'guardian stopped (removed)'; break }
    if (Test-Path (Join-Path $Dir 'pause')) { HideCover; Start-Sleep -Seconds 2; continue }
    $now = Get-Date

    if (($now - $lastSlow).TotalSeconds -ge 60) {   # once a minute: re-read settings, heartbeat
      $lastSlow = $now; $n = LoadCfg; if ($n) { $Cfg = $n; $Exe = AppExe; $ProcName = [IO.Path]::GetFileNameWithoutExtension($Exe) }; Heartbeat
    }
    if (($now - $lastHealth).TotalMinutes -ge 10) { $lastHealth = $now; HealthCheck }

    if ($script:Mode -eq 'outoforder') {
      ShowCover ([string]$Cfg.outOfOrderMessage)
      if (($now - $outOfOrderSince).TotalMinutes -ge 15) { $script:Mode = 'ok'; $State.crashes = @(); Note 'trying the app again after Out of order'; StartApp; $startedAt = $now }
      continue
    }
    if ($script:Mode -eq 'reboot') {   # restart didn't happen (no permission?): don't hang on the cover forever
      if (-not $rebootAt) { $rebootAt = $now }
      elseif (($now - $rebootAt).TotalMinutes -ge 2) { Tell 'PC restart did not happen: showing Out of order'; $script:Mode = 'outoforder'; $outOfOrderSince = $now; $rebootAt = $null }
      continue
    }

    ClosePopups
    $h = AppWindow
    $running = (AppProcs).Count -gt 0
    # give a freshly started app 20 s to show its window before calling it dead
    $starting = ($now - $startedAt).TotalSeconds -lt 20

    if (-not $running -and -not $starting) {
      ShowCover ([string]$Cfg.message)
      Tell 'app closed or crashed: restarting it'
      $r = Restarted
      if ($r -eq 'retry') { StartApp; $startedAt = Get-Date }
      elseif ($r -eq 'outoforder') { $script:Mode = 'outoforder'; $outOfOrderSince = $now; KillApp }
      else { $script:Mode = 'reboot' }
      continue
    }
    if ($h -eq [IntPtr]::Zero) {   # running but nothing on screen (Edge often idles in the background like this): don't sit on the cover forever
      if ($starting) { continue }
      ShowCover ([string]$Cfg.message)
      if (-not $noWindowSince) { $noWindowSince = $now }
      elseif (($now - $noWindowSince).TotalSeconds -ge [double]$Cfg.hungSeconds) {
        Tell 'app is running but shows no window: restarting it'
        $noWindowSince = $null; $r = Restarted
        if ($r -eq 'retry') { StartApp; $startedAt = Get-Date }
        elseif ($r -eq 'outoforder') { $script:Mode = 'outoforder'; $outOfOrderSince = $now; KillApp }
        else { $script:Mode = 'reboot' }
      }
      continue
    }
    $noWindowSince = $null

    # hung? ("Not Responding")
    if ([UnbrickKG.Win]::IsHungAppWindow($h)) {
      if (-not $hungSince) { $hungSince = $now }
      elseif (($now - $hungSince).TotalSeconds -ge [double]$Cfg.hungSeconds) {
        ShowCover ([string]$Cfg.message); Tell "app frozen (Not Responding) for $($Cfg.hungSeconds) s: restarting it"
        $hungSince = $null; $r = Restarted
        if ($r -eq 'retry') { StartApp; $startedAt = Get-Date }
        elseif ($r -eq 'outoforder') { $script:Mode = 'outoforder'; $outOfOrderSince = $now; KillApp }
        else { $script:Mode = 'reboot' }
        continue
      }
    } else { $hungSince = $null }

    # app is up: take the cover away and make sure the app is in front
    if ($Cover.Visible) { HideCover; FrontApp $h; Note 'app is back on screen' }
    if ($Cfg.keepInFront) {
      $fg = [UnbrickKG.Win]::GetForegroundWindow()
      $fgPid = [UnbrickKG.Win]::Pid($fg)
      $mine = @(AppProcs | ForEach-Object { [uint32]$_.Id }) -contains $fgPid
      if (-not $mine -and $fg -ne [IntPtr]::Zero) {
        if (-not $notFrontSince) { $notFrontSince = $now }
        elseif (($now - $notFrontSince).TotalSeconds -ge 3) { FrontApp $h; $notFrontSince = $null; Note "brought app back in front of: $([UnbrickKG.Win]::Title($fg))" }
      } else { $notFrontSince = $null }
    }
  } catch { Note "watchdog error (carrying on): $($_.Exception.Message)"; Start-Sleep -Seconds 1 }
}
$script:Quitting = $true; HideCover; $Cover.Close()
$mutex.ReleaseMutex()
