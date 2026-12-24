#!/usr/bin/env python3
"""Unbrick slow computer doctor: measures (does not guess) why this computer is slow, ranks the causes, and fixes
the safe ones. Mac, Linux, Windows.

Each step takes a real measurement:
  1 CPU        which programs used the processor over a 6-second sample window
  2 memory     how full memory is and whether the computer is swapping to disk
  3 disk space how full the main disk is (under 10% free makes everything crawl)
  4 disk speed a quick write test on a temp file, plus the disk's own health report (diskguard.py)
  5 heat       is the processor slowing itself down because it is too hot (hwdetective.py)
  6 start-up   programs that start with the computer and how much they cost (systemd-analyze blame, Windows
               boot-performance log, CPU time used by Mac launch agents)
  7 browsers   how many tabs (browser processes) and extensions are open, and how much memory they hold
  8 updates    updates waiting to install, or a restart waiting to finish one
  9 indexing   is Spotlight / Windows Search / Linux file indexing busy right now
 10 antivirus  two antivirus programs scanning every file twice
MODE=scan explains only. MODE=auto also applies the safe fixes (switches off heavy non-essential start-up items
reversibly, restarts a stuck indexer) and measures again. "slowpc.py undo" puts every switched-off item back.
Details go to Reports/slowpc-<time>.log. For tests: SLOWPC_SAMPLE=<seconds>, SLOWPC_HOME=<dir>.
"""
import os, sys, re, json, time, shutil, platform, subprocess, tempfile, glob
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from doctorkit import as_user, person, own, personal, ahead, asked, things, upper1, PS_UTF8

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
HOME = os.environ.get("SLOWPC_HOME") or os.environ.get("UNBRICK_HOME") or os.path.expanduser("~")
SAMPLE = float(os.environ.get("SLOWPC_SAMPLE") or 6)
LOG, CAUSES, SKIPPED, NOTES = [], [], [], []   # CAUSES: (score 0-100, what, what to do, fix-key or None)

QUIET = False   # the second look, after the fixes, only needs its verdict
def say(s=""):
    LOG.append(s)
    if not QUIET: print(s, flush=True)
def log(s): LOG.append(str(s))
def how(s): say(f"  (How it works: {s})")
def ok(s): say(f"  ok: {s}")
def skip(s): SKIPPED.append(s); say(f"  {s}")   # couldn't be measured: never counts as "fine"
def cause(score, what, todo, fix=None):
    CAUSES.append((score, what, todo, fix)); say(f"  SLOWING IT DOWN: {what}"); say(f"     What to do: {todo}")
def note(what, todo): NOTES.append((what, todo)); say(f"  worth doing: {what}. {todo}")   # true, but not what makes it slow
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
def run_now(cmd, t=30, enc=None):
    try:
        r = subprocess.run(personal(cmd), capture_output=True, text=True, timeout=t, encoding=enc, errors="replace"); log(f"$ {cmd} -> {r.returncode}"); return r.stdout
    except Exception as e: log(f"$ {cmd} failed: {e}"); return ""
def run(cmd, t=30, enc=None):
    a = asked(cmd); return run_now(cmd, t, enc) if a is None else a
def did(cmd, t=60):
    """Run a command that changes something; True only if it worked."""
    try: r = subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace"); log(f"$ {cmd} -> {r.returncode} {r.stderr.strip()[:200]}"); return r.returncode == 0
    except Exception as e: log(f"$ {cmd} failed: {e}"); return False
JSON = " | ConvertTo-Json -Depth 3 -Compress"
def ps_cmd(script): return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", PS_UTF8 + script]
def ps(script, t=60): return run(ps_cmd(script), t, "utf-8")   # without UTF-8 "Müller" came back garbled, and Fix then switched off a name that doesn't exist
def ps_json(script, t=60):
    try: j = json.loads(ps(script + JSON, t) or "null")
    except Exception: return []
    return j if isinstance(j, list) else ([j] if j else [])
def gb(n): return f"{n / 1e9:.1f} GB"

def reports_dir():
    for d in (os.path.join(STICK, "Reports"), os.path.join(tempfile.gettempdir(), "unbrick-reports")):
        try: os.makedirs(d, exist_ok=True); open(os.path.join(d, ".w"), "w").close(); os.remove(os.path.join(d, ".w")); return d
        except OSError: continue
    return tempfile.gettempdir()
_PC = None
def this_pc():
    """A short code for this computer ("" if unknown): the stick moves between computers, and undo belongs to one of them."""
    global _PC
    if _PC is None:
        i = ""
        try:
            if OS == "Windows":
                import winreg
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k: i = winreg.QueryValueEx(k, "MachineGuid")[0]
            elif OS == "Darwin": i = (re.search(r'"IOPlatformUUID" = "([^"]+)"', run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"])) or ["", ""])[1]
            else:
                with open("/etc/machine-id") as f: i = f.read().strip()
        except Exception: pass
        import hashlib; _PC = hashlib.sha256(i.encode()).hexdigest()[:8] if i else ""
    return _PC
def undo_path(): return os.path.join(reports_dir(), "-".join(filter(None, ("slowpc", this_pc(), "undo.json"))))
def load_undo(p=None):
    try:
        with open(p or undo_path()) as f: return json.load(f)
    except Exception: return []
def save_undo(items, p=None):
    p = p or undo_path()   # written beside it first: a stick pulled out halfway must not cost anyone their undo
    with open(p + ".new", "w") as f: json.dump(items, f, indent=1); f.flush(); os.fsync(f.fileno())
    os.replace(p + ".new", p)

# ---------- 1 CPU ----------
def cpu_times():
    """{pid: (cpu seconds, name)} for every process."""
    out = {}
    if OS == "Windows":
        for p in ps_json("Get-Process | Where-Object {$_.CPU} | Select-Object Id,ProcessName,CPU"):
            out[p.get("Id")] = (float(p.get("CPU") or 0), p.get("ProcessName") or "?")
        return out
    if OS == "Linux" and os.path.exists("/proc/self/stat"):   # to a hundredth of a second; "ps" only counts whole ones
        tick = os.sysconf("SC_CLK_TCK")
        for p in os.listdir("/proc"):
            try:
                with open(f"/proc/{int(p)}/stat", errors="replace") as f: s = f.read()
                v = s[s.rindex(")") + 2:].split(); out[int(p)] = ((int(v[11]) + int(v[12])) / tick, s[s.index("(") + 1:s.rindex(")")])
            except (ValueError, IndexError, OSError): continue
        return out
    for line in run(["ps", "-A", "-o", "pid=,time=,comm="]).splitlines():
        m = re.match(r"\s*(\d+)\s+(?:(\d+)-)?(?:(\d+):)?(\d+):([\d.,]+)\s+(.*)", line)   # a comma on Macs set to German, French...
        if not m: continue
        d, h, mi, s = int(m.group(2) or 0), int(m.group(3) or 0), int(m.group(4)), float(m.group(5).replace(",", "."))
        out[int(m.group(1))] = (d * 86400 + h * 3600 + mi * 60 + s, os.path.basename(m.group(6).strip()))
    return out

SAMPLED = {}; INDEXED = [0]; STUCK = 8 * 3600   # processor seconds the file indexer has used since it started; a healthy one needs minutes a day
def busy(): return sum(SAMPLED.values()) / (os.cpu_count() or 1)
# parts of the system: nobody can just quit these, so say what they are doing instead
SYSTEM_HOGS = ((r"^(WindowServer|dwm|Xorg|Xwayland|gnome-shell|kwin_\w+|plasmashell)$", "drawing the screen", "Close windows you don't need, above all ones playing video, and unplug extra screens to see if that helps. If it stays like this, restart the computer."),
               (r"^MsMpEng$", "Microsoft Defender's virus check", "Let it finish: leave the computer switched on and plugged in for an hour. If it is busy all day, restart."),
               (r"^System$", "Windows itself, often one of its drivers,", "Restart the computer. If it comes back, install the waiting Windows updates."))
WEB_PAGE = re.compile(r"^(Web Content|Isolated Web Co|WebKitWebProces|com\.apple\.WebKit\.WebContent|.*Helper \(Renderer\)$)")
def step_cpu():
    say("[1/10] Programs keeping the processor busy")
    how(f"we note how much processor time every program has used, wait {SAMPLE:g} seconds, and look again.")
    a = cpu_times(); t0 = time.time(); time.sleep(SAMPLE); b = cpu_times(); dt = time.time() - t0
    if not a or not b: skip("couldn't measure the processor on this computer"); return
    cores = os.cpu_count() or 1; use = {}
    for pid, (t, name) in b.items():
        if pid != os.getpid() and name not in ("Idle", "idle") and pid in a and a[pid][1] == name and t >= a[pid][0]: use[name] = use.get(name, 0) + (t - a[pid][0]) / dt * 100
    SAMPLED.update(use); INDEXED[0] = max([t for t, name in b.values() if re.search(INDEXER.get(OS, "^$"), name, re.I)] or [0])
    top = sorted(use.items(), key=lambda x: -x[1])[:5]; total = busy()
    say(f"  processor busy: about {total:.0f}% in all")
    for n, p in top:
        if p >= 1: say(f"    {n}: {p:.0f}% of one core" + (f" (this computer has {cores})" if n == top[0][0] else ""))
    log(f"cpu all: {sorted(use.items(), key=lambda x: -x[1])[:25]}")
    for n, p in top:
        if p < 80 or re.search(INDEXER.get(OS, "^$"), n, re.I): continue   # indexing has its own step
        sys_ = next((x for x in SYSTEM_HOGS if re.search(x[0], n)), None)
        if sys_: cause(min(95, 40 + p / 4), f"{sys_[1]} is using {p:.0f}% of a processor core ({n})", sys_[2]); continue
        cause(min(95, 40 + p / 4), f"'{n}' is using {p:.0f}% of a processor core all by itself",
              "This is a page open in a web browser: close tabs until it goes quiet." if WEB_PAGE.search(n) else
              f"If you don't need it right now, quit it ({TASKS}). If it keeps doing this, restart the computer and update that program.")
    if total >= 85 and not CAUSES: cause(70, f"the processor is {total:.0f}% busy overall", "Close programs you are not using.")
    if not top or top[0][1] < 80: ok("no single program is hogging the processor")
TASKS = {"Darwin": "in Activity Monitor", "Windows": "in Task Manager"}.get(OS, "in System Monitor")

# ---------- 2 memory ----------
PS_MEMORY = "Get-CimInstance Win32_OperatingSystem | Select-Object TotalVisibleMemorySize,FreePhysicalMemory"
PS_SWAP = "Get-CimInstance Win32_PageFileUsage | Select-Object CurrentUsage"
def step_memory():
    say("[2/10] Memory")
    total = avail = swap_used = None; pressure = None
    if OS == "Linux":
        how("the system says how much memory is truly free, and how long programs had to wait for some.")
        mi = {}
        for l in open("/proc/meminfo"):
            k, v = l.split(":", 1); mi[k] = int(v.split()[0]) * 1024
        total, avail = mi.get("MemTotal"), mi.get("MemAvailable"); swap_used = mi.get("SwapTotal", 0) - mi.get("SwapFree", 0)
        try:
            m = re.search(r"some avg60=([\d.]+)", open("/proc/pressure/memory").read()); pressure = float(m.group(1)) if m else None
        except OSError: pass
    elif OS == "Darwin":
        how("macOS says how much memory is free, and how much had to be moved to the disk to make room.")
        total = int(run(["sysctl", "-n", "hw.memsize"]).strip() or 0) or None
        m = re.search(r"free percentage:\s*(\d+)%", run(["memory_pressure"], 20))
        if total and m: avail = total * int(m.group(1)) / 100
        m = re.search(r"used = ([\d.]+)M", run(["sysctl", "-n", "vm.swapusage"]).replace(",", "."))
        swap_used = float(m.group(1)) * 1e6 if m else None
    else:
        how("Windows says how much memory is free, and how much had to be moved to the disk to make room.")
        j = ps_json(PS_MEMORY)
        if j: total, avail = int(j[0]["TotalVisibleMemorySize"]) * 1024, int(j[0]["FreePhysicalMemory"]) * 1024
        u = ps_json(PS_SWAP)
        swap_used = None if not u else sum(int(x.get("CurrentUsage") or 0) for x in u) * 1e6
    if not total or avail is None: skip("couldn't read how full the memory is"); return
    say(f"  memory: {gb(total)} in total, {gb(avail)} free or reusable" + (f", {gb(swap_used)} moved out to the disk" if swap_used and swap_used >= 5e7 else ""))
    if pressure is not None: say(f"  programs waited for memory {pressure:.1f}% of the last minute")
    free_pct = avail / total * 100; SAMPLED_MEM[:] = [free_pct]
    if free_pct < 10 or (pressure or 0) > 10:
        cause(85, f"memory is nearly full (only {free_pct:.0f}% free), so the computer keeps using the much slower disk instead",
              "Close browser tabs and programs you are not using. If it is always like this, the computer needs more memory (RAM)" + (" - it has only " + gb(total) if total < 8.5e9 else "") + ".")
    elif swap_used and swap_used > total * 0.5 and free_pct < 25:
        cause(55, f"{gb(swap_used)} of memory has been pushed out to disk", "Restart the computer to clear it, then keep fewer programs open.")
    else: ok("enough free memory")

SAMPLED_MEM = []

# ---------- 3 disk space ----------
def main_disk(): return os.environ.get("SystemDrive", "C:") + "\\" if OS == "Windows" else ("/System/Volumes/Data" if os.path.isdir("/System/Volumes/Data") else "/")
def step_space():
    say("[3/10] Disk space")
    how("under about 10% free, the system has no room to work in.")
    u = shutil.disk_usage(main_disk()); pct = u.free / u.total * 100
    say(f"  main disk: {gb(u.free)} free of {gb(u.total)} ({pct:.0f}%)")
    if u.free < 5e9 or pct < 5 and u.free < 50e9: cause(90, f"the main disk is almost full ({gb(u.free)} free)", "Free space: empty the Trash/Recycle Bin, remove large downloads, or use Unbrick's disk space tool.")
    elif pct < 10 and u.free < 50e9: cause(60, f"the main disk is nearly full ({pct:.0f}% free)", "Free some space: aim for at least 15% free.")
    else: ok("plenty of free space")

# ---------- 4 disk speed and health ----------
def step_speed():
    say("[4/10] Disk speed and health")
    if not disk_health(): say("  speed test skipped: writing to a failing disk could finish it off"); return
    how("we time writing a 128 MB temporary file, then delete it.")
    d = tempfile.gettempdir() if OS == "Windows" else "/var/tmp"   # /tmp can be in memory, which would measure nothing
    f = os.path.join(d, f"unbrick-speedtest-{os.getpid()}.tmp"); blk = os.urandom(1 << 20); n = 0
    try:
        if shutil.disk_usage(d).free < 1e9: raise OSError("under 1 GB free")
        t0 = time.time()
        with open(f, "wb") as h:
            while n < 128 and time.time() - t0 < 20:   # a very slow disk is measured on less, so this never hangs for minutes
                for _ in range(16): h.write(blk)
                h.flush(); os.fsync(h.fileno()); n += 16
        w = n / max(time.time() - t0, 1e-6)
        say(f"  writes at {w:.0f} MB a second")
        if w < 15: cause(80, f"the disk is very slow (writes at {w:.0f} MB/s; a normal hard disk does 80+, an SSD several hundred)",
                         "This is usually an old spinning hard disk or one that is failing. Swapping it for an SSD is the single biggest speed-up for an old computer.")
        elif w < 50: cause(45, f"the disk is slow (writes at {w:.0f} MB/s)", "An old hard disk: an SSD would make this computer much faster.")
        else: ok("disk speed is normal")
    except OSError as e: skip("speed test skipped: " + ("not enough free space for a test file" if "free" in str(e) or e.errno == 28 else "couldn't write a test file here")); log(e)
    finally:
        try: os.remove(f)
        except OSError: pass
FAILING = "Copy your files off it now (Unbrick's 'Copy my files off'), then replace it. A failing disk is slow because it tries every read again and again."
DISKGUARD = os.path.join(HERE, "diskguard.py")
def disk_report(*_):
    try:
        r = subprocess.run([sys.executable, DISKGUARD, "check", "--json"], capture_output=True, text=True, timeout=240, errors="replace", env={**os.environ, "MODE": "scan"}); return r.stdout, r.returncode
    except Exception as e: log(f"diskguard: {e}"); return "", None
def disk_health():
    """False if the disk is failing."""
    if os.path.exists(DISKGUARD):
        how("we read the disk's own health report and look for disk faults in the system log. This can take a minute.")
        o, rc = asked([DISKGUARD]) or disk_report()
        log("--- diskguard ---\n" + o)
        try: disks = json.loads(next(l for l in o.splitlines() if l.startswith("{")))["disks"]
        except Exception: disks = []
        is_ = lambda grade: next((d for d in sorted(disks, key=lambda d: not d.get("system")) if d.get("grade") == grade), None)
        name = lambda d: ("this computer's main disk" if d.get("system") else f"the disk {d.get('name')}") + (f" ({d['desc']})" if d.get("desc") else "")
        if is_("failing"): cause(95, name(is_("failing")) + " is failing: " + ((is_("failing").get("reasons") or ["its health check says so"])[0]), FAILING)
        elif rc == 3 and any(d.get("cable") for d in disks): cause(90, "a disk's cable or connection keeps dropping out", "Back up your files, then reseat or replace the cable (or use another port).")
        elif rc == 3: cause(95, "the disk is reporting faults", FAILING)
        elif is_("worn"): say(f"  {name(is_('worn'))} is wearing out: back up your files soon")
        elif disks and all(d.get("grade") == "healthy" for d in disks): ok("the disk's health report shows no fault")
        else: skip("couldn't read the disk's own health report")
        return rc != 3
    return True

# ---------- 5 heat ----------
def step_heat():
    say("[5/10] Heat")
    if OS == "Darwin":
        how("macOS says if it has slowed the processor down because of heat.")
        o = run(["pmset", "-g", "therm"])
        if not o.strip(): skip("couldn't read the heat record"); return
        m = re.search(r"CPU_Speed_Limit\s*=\s*(\d+)", o)
        if m and int(m.group(1)) < 100:
            cause(85, f"the Mac is too hot and has slowed its processor to {m.group(1)}% speed", "Let it breathe: use it on a hard surface, clean dust from the vents; if the fan is silent or loud constantly, run the Hardware detective."); return
        if "thermal warning level" in o.lower() and "no thermal warning" not in o.lower():
            cause(70, "macOS has raised a heat warning", "Clean the vents and use it on a hard surface."); return
        ok("no heat slow-down recorded"); return
    try:
        sys.path.insert(0, HERE); import hwdetective as hw
        how("we read the temperature sensors, and how often the processor had to slow itself down.")
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf): hw.heat()
        log("--- hwdetective heat ---\n" + buf.getvalue())
        hot = [f for f in hw.FIND if f[0] in ("bad", "warn")]
        if hot: cause(80 if hot[0][0] == "bad" else 55, "heat: " + hot[0][1], hot[0][2])
        elif "°C" in buf.getvalue() or "Pi" in buf.getvalue() or any(l.startswith("hwmon ") for l in hw.LOG): ok("temperatures normal, no heat slow-down")
        else: skip("this computer doesn't report its temperature")
    except Exception as e: log(f"heat: {e}"); skip("couldn't read the heat sensors")

# ---------- 6 start-up ----------
# Fix never switches these off: protection, managed-computer tools, backup and file sync, passwords, VPN, touchpad and sound drivers
KEEP = re.compile(r"unbrick|defender|security|antivirus|anti-?malware|jamf|kandji|mosyle|intune|munki|onedrive|dropbox|google.?drive|drivefs|icloud|nextcloud|syncthing|"
                  r"backup|backblaze|carbonite|crashplan|haystack|1password|bitwarden|lastpass|keepass|vpn|tailscale|wireguard|touchpad|synaptics|syntp|elantech|etdctrl|realtek|rtk|accessib|nvda|"
                  r"norton|mcafee|avast|avira|bitdefender|kaspersky|sophos|malwarebytes|intego|webroot|crowdstrike|falcon|sentinel", re.I)
# programs that only run other programs: their processor time can't be blamed on one start-up item
SHARED = re.compile(r"^(sh|bash|zsh|env|open|osascript|node|java|javaw|python[\d.]*|pythonw|ruby|perl|rundll32|cmd|powershell|pwsh|wscript|cscript|msiexec|explorer|conhost|regsvr32|update)(\.exe)?$", re.I)
def mac_agents():
    """User/system launch agents that are not Apple's: (label, plist path, program name)."""
    res = []
    for d in (os.path.join(HOME, "Library/LaunchAgents"), "/Library/LaunchAgents", "/Library/LaunchDaemons"):
        for p in sorted(glob.glob(os.path.join(d, "*.plist"))):
            label = os.path.basename(p)[:-6]
            if "unbrick" in label.lower() or label.startswith("com.apple.") and not d.startswith(HOME): continue   # Apple keeps nothing in people's own folder, but malware there likes its name
            prog = ""
            try:
                import plistlib
                with open(p, "rb") as f: j = plistlib.load(f)
                prog = j.get("Program") or (j.get("ProgramArguments") or [""])[0]
            except Exception: pass
            res.append((label, p, os.path.basename(prog or label)))
    return res

PS_BOOTS = ("Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-Diagnostics-Performance/Operational';Id=100,101} -MaxEvents 40 -ErrorAction SilentlyContinue | "
            "ForEach-Object { $x=[xml]$_.ToXml(); $d=@{}; $x.Event.EventData.Data | ForEach-Object { $d[$_.Name]=$_.'#text' }; [pscustomobject]@{Id=$_.Id;Boot=$d['BootTime'];Name=$d['FriendlyName'];File=$d['Name'];Ms=$d['DegradationTime']} }")
# every Run entry, with whether Task Manager has it switched off already (an odd first byte), and where it keeps that
PS_STARTUP = (r"$r=@(); $w='Software\Microsoft\Windows\CurrentVersion'; foreach($k in @(('HKCU',$w,'Run'),('HKLM',$w,'Run'),('HKLM','Software\WOW6432Node\Microsoft\Windows\CurrentVersion','Run32'))){ "
              r"$a=$k[0]+':\'+$w+'\Explorer\StartupApproved\'+$k[2]; $off=Get-ItemProperty $a -ErrorAction SilentlyContinue; $p=Get-ItemProperty ($k[0]+':\'+$k[1]+'\Run') -ErrorAction SilentlyContinue; "
              r"if($p){ foreach($v in $p.PSObject.Properties){ if('PSPath','PSParentPath','PSChildName','PSDrive','PSProvider' -contains $v.Name){ continue }; $b=@($off.($v.Name)); "
              r"$r+=[pscustomobject]@{Hive=$k[0];Key=$a;Name=$v.Name;Cmd=[string]$v.Value;Off=(($b[0] -band 1) -eq 1)} } } }; $r")
def step_startup():
    say("[6/10] Programs that start with the computer")
    heavy = []
    if OS == "Darwin":
        how("we list what starts with the Mac and how much work each one has made it do since then.")
        say("  (If macOS asks about System Events: that is Unbrick reading the names of your login items. Either answer is fine.)")
        boot = re.search(r"sec = (\d+)", run(["sysctl", "-n", "kern.boottime"])); up = time.time() - int(boot.group(1)) if boot else 0
        cpu = {}
        for t, n in cpu_times().values(): cpu[n] = cpu.get(n, 0) + t
        ag = mac_agents()
        lo = run(["osascript", "-e", 'tell application "System Events" to get the name of every login item'], 15); li = [x.strip() for x in lo.split(",") if x.strip()]
        if not lo: skip("macOS didn't let Unbrick read the login items")
        say(f"  {len(ag)} background helpers that aren't Apple's, {len(li)} login items" + (f" ({', '.join(li[:8])})" if li else ""))
        for label, p, prog in ag:
            c = cpu.get(prog, 0); log(f"agent {label} {p} cpu={c:.0f}s")
            if c > max(120, up * 0.01) and not SHARED.search(prog): heavy.append((c, label, p))
        for c, label, p in sorted(heavy, reverse=True)[:5]: say(f"    {label}: has used {c / 60:.0f} min of processor time since start-up")
        if heavy:
            user = [h for h in heavy if h[2].startswith(HOME) and not KEEP.search(h[1] + " " + h[2])]
            cause(50, f"background helpers keep using the processor ({', '.join(h[1] for h in sorted(heavy, reverse=True)[:3])})",
                  ("Fix switches off " + ", ".join(h[1] for h in user[:5]) + " (Undo puts it back)." + (" For the others: " if len(user) < len(heavy) else "") if user else "Switch off ones you don't need: ") + ("" if user and len(user) == len(heavy) else "System Settings > General > Login Items."),
                  "startup" if user else None)
        elif len(ag) + len(li) > 15: cause(30, f"{len(ag) + len(li)} programs start with the Mac", "Switch off ones you don't need: System Settings > General > Login Items.")
        else: ok("start-up list is reasonable")
        STARTUP[:] = [h for h in heavy if h[2].startswith(HOME) and not KEEP.search(h[1] + " " + h[2])]
    elif OS == "Linux":
        how("the system notes how many seconds each part of the last start-up took.")
        tot = run(["systemd-analyze"]).strip().splitlines()[:1]
        if tot: say("  " + tot[0].strip())
        m = re.search(r"= (?:(\d+)h )?(?:(\d+)min )?([\d.]+)s", tot[0] if tot else ""); whole = int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + float(m.group(3)) if m else 0
        bl = []
        for l in run(["systemd-analyze", "blame"]).splitlines()[:40]:
            m = re.match(r"\s*(?:(\d+)min )?([\d.]+)(ms|s)\s+(\S+)", l)
            if m: bl.append(((int(m.group(1) or 0) * 60 + float(m.group(2)) / (1000 if m.group(3) == "ms" else 1)), m.group(4)))
        for s, u in bl[:5]: say(f"    {u}: {s:.1f} s")
        slow = [(s, u) for s, u in bl if s >= 10 and not re.search(r"wait-online|plymouth|fsck|systemd-|cloud-|unbrick|apt-|unattended|fstrim|man-db|logrotate|locate|e2scrub|dnf-|packagekit|fwupd|motd|\.(device|mount|swap|timer)$", u)]   # these run in the background after start-up, or are the disks themselves
        if any(u.startswith("NetworkManager-wait-online") or u == "systemd-networkd-wait-online.service" for s, u in bl if s >= 10):
            say("    (waiting for the network at start-up is normal on some setups and doesn't slow the desktop)")
        auto = glob.glob(os.path.join(HOME, ".config/autostart/*.desktop"))
        say(f"  {len(auto)} desktop programs start when you log in")
        if slow: cause(40, f"start-up services take long: {', '.join(f'{u} ({s:.0f} s)' for s, u in slow[:3])}", "If you don't use them, ask someone who knows Linux to switch them off.")
        elif len(auto) > 10: cause(30, f"{len(auto)} programs start when you log in", "Open Startup Applications and switch off the ones you don't need.")
        elif whole >= 60: say(f"  the whole start-up took {whole:.0f} seconds, but no single part of it stands out")
        else: ok("start-up is reasonable")
    else:
        how("Windows notes how long each start-up took and which program held it up.")
        ev = ps_json(PS_BOOTS, 90)
        boots = [int(e["Boot"]) for e in ev if e.get("Id") == 100 and e.get("Boot")]
        if boots: say(f"  last start-up took {boots[0] / 1000:.0f} s")
        else: skip("Windows has no record of how long start-up takes")
        blame = {}
        for e in ev:
            if e.get("Id") == 101 and e.get("File"): blame[e["File"].lower()] = blame.get(e["File"].lower(), 0) + int(e.get("Ms") or 0)
        items = ps_json(PS_STARTUP)
        items = [i for i in items if not i.get("Off")]   # already switched off in Task Manager
        say(f"  {len(items)} programs start with Windows")
        for it in items:
            exe = (re.match(r'"?([^"]+?\.exe)', it.get("Cmd", ""), re.I) or [None, ""])[1].split("\\")[-1].lower()
            ms = blame.get(exe, 0) / max(1, len(boots)); it["ms"] = ms   # the average for one start-up
            if ms >= 3000 and not KEEP.search(it["Name"] + " " + it.get("Cmd", "")) and not SHARED.search(exe): heavy.append(it)
        for it in heavy: say(f"    {it['Name']}: delayed start-up by {it['ms'] / 1000:.0f} s (measured by Windows)")
        if heavy: cause(55, f"start-up is held up by programs that start with Windows ({', '.join(i['Name'] for i in heavy[:3])})",
                        "Fix switches them off, as Task Manager does. They still open when you want them, and Undo puts them back.", "startup")
        elif boots and boots[0] > 120000: cause(40, f"start-up takes {boots[0] / 1000:.0f} s", "Switch off start-up programs you don't need in Task Manager > Startup.")
        elif len(items) > 15: cause(30, f"{len(items)} programs start with Windows", "Switch off ones you don't need in Task Manager > Startup.")
        else: ok("start-up is reasonable")
        STARTUP[:] = heavy
STARTUP = []

# ---------- 7 browsers ----------
BROWSERS = {"Chrome": r"chrome|Google Chrome", "Edge": r"msedge(?!webview)|Microsoft Edge", "Brave": r"brave|Brave Browser", "Firefox": r"firefox|plugin-container", "Safari": r"Safari|com.apple.WebKit"}
EXT_DIRS = {"Chrome": ["Library/Application Support/Google/Chrome/*/Extensions/*", ".config/google-chrome/*/Extensions/*", "AppData/Local/Google/Chrome/User Data/*/Extensions/*"],
            "Edge": ["Library/Application Support/Microsoft Edge/*/Extensions/*", ".config/microsoft-edge/*/Extensions/*", "AppData/Local/Microsoft/Edge/User Data/*/Extensions/*"],
            "Brave": ["Library/Application Support/BraveSoftware/Brave-Browser/*/Extensions/*", ".config/BraveSoftware/Brave-Browser/*/Extensions/*", "AppData/Local/BraveSoftware/Brave-Browser/User Data/*/Extensions/*"]}
def proc_mem():
    """[(name, resident bytes)]"""
    if OS == "Windows": return [(p.get("ProcessName") or "", int(p.get("WS") or 0)) for p in ps_json("Get-Process | Select-Object ProcessName,WS")]
    out = []
    for l in run(["ps", "-A", "-o", "rss=,comm="]).splitlines():
        m = re.match(r"\s*(\d+)\s+(.*)", l)
        if m: out.append((m.group(2).strip(), int(m.group(1)) * 1024))
    return out
def step_browsers():
    say("[7/10] Web browsers")
    how("open tabs and extensions each take memory, so we add up what every browser holds.")
    pm = proc_mem(); found = False
    for b, pat in BROWSERS.items():
        procs = [(n, m) for n, m in pm if re.search(pat, n, re.I)]
        exts = sum(len([e for e in glob.glob(os.path.join(HOME, g)) if os.path.basename(e) != "Temp"]) for g in EXT_DIRS.get(b, []))
        if b == "Firefox":
            for f in glob.glob(os.path.join(HOME, "Library/Application Support/Firefox/Profiles/*/extensions.json")) + glob.glob(os.path.join(HOME, ".mozilla/firefox/*/extensions.json")) + glob.glob(os.path.join(HOME, "AppData/Roaming/Mozilla/Firefox/Profiles/*/extensions.json")):
                try: exts += sum(1 for a in json.load(open(f, encoding="utf-8")).get("addons", []) if a.get("location") == "app-profile" and a.get("active"))
                except Exception: pass
        if not procs and not exts: continue
        found = True; mem = sum(m for _, m in procs); cpu = sum(v for k, v in SAMPLED.items() if re.search(pat, k, re.I))
        say(f"  {b}: " + (f"using {gb(mem)} of memory and {cpu:.0f}% of a processor core, " if procs else "not open, ") + f"{exts} extensions")
        if (len(procs) > 40 or mem > 4e9) and not (SAMPLED_MEM and SAMPLED_MEM[0] >= 25):   # with a quarter of the memory free, open tabs slow nothing down
            cause(60 if mem > 4e9 else 45, f"{b} has a lot open ({gb(mem)} of memory)",
                  f"Close tabs you are not reading (bookmark them first), or use {b}'s memory saver / tab sleeping setting.")
        if exts > 15: cause(35, f"{b} has {exts} extensions installed; many of them run on every page", f"Remove extensions you don't use ({b} menu > Extensions).")
    if not found: ok("no web browser open")

# ---------- 8 updates ----------
MAC_UPDATES = ["sh", "-c", "exec softwareupdate -l 2>&1"]; APT = ["apt", "list", "--upgradable"]
PS_RESTART = (r"(Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired') -or "
              r"(Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending')")
def step_updates():
    say("[8/10] Updates waiting")
    if OS == "Darwin":
        how("we ask Apple which macOS updates are waiting. This can take a minute.")
        o = run(MAC_UPDATES, 90); n = len(re.findall(r"^\s*\* Label:", o, re.M))
        if n or "No new software" in o: say(f"  macOS updates waiting: {n}")
        if n: note("install the waiting macOS updates", "System Settings > General > Software Update, then restart.")
        elif "No new software" in o: ok("macOS is up to date")
        else: skip("couldn't ask Apple about updates (is the internet working?)")
    elif OS == "Linux":
        how("the system knows which updates are waiting, and if one needs a restart.")
        n = None
        if shutil.which("apt"): n = len([l for l in run(APT, 60).splitlines() if "/" in l])
        elif shutil.which("dnf"): n = len([l for l in run(["dnf", "-q", "check-update"], 90).splitlines() if l.strip() and not l.startswith(" ")])
        if n is None: say("  this Linux's updates can't be counted here: look in its own updater"); n = 0
        else: say(f"  updates waiting: {n}")
        if os.path.exists("/var/run/reboot-required"): note("restart the computer", "An update is waiting for it.")
        elif n > 50: note(f"install the {n} waiting updates", "Use the system's own updater, then restart.")
        else: ok("no restart pending")
    else:
        how("Windows notes when an update is half installed and needs a restart.")
        ro = ps(PS_RESTART)
        rr = "True" in ro
        busy = sum(v for k, v in SAMPLED.items() if re.search(r"TiWorker|TrustedInstaller|wuauclt|MoUsoCoreWorker", k, re.I))
        if rr: cause(50, "Windows is waiting for a restart to finish an update", "Save your work and restart (Start > Power > Update and restart).")
        if busy > 30: cause(40, f"Windows is busy installing an update right now ({busy:.0f}% of a processor core)", "Let it finish (leave it plugged in), then restart.")
        if "True" not in ro and "False" not in ro: skip("couldn't ask Windows about updates")
        elif not rr and busy <= 30: ok("no update pending a restart")

# ---------- 9 indexing ----------
INDEXER = {"Darwin": r"^(mds|mds_stores|mdworker.*|mdbulkimport)$", "Windows": r"^(SearchIndexer|SearchProtocolHost|SearchFilterHost)$", "Linux": r"tracker|baloo"}
def step_indexing():
    say("[9/10] File search indexing")
    how("the computer reads every file once so that searching is quick. We measured how busy that is in step 1.")
    if not SAMPLED: skip("couldn't measure it, because step 1 couldn't run"); return 0
    use = sum(v for k, v in SAMPLED.items() if re.search(INDEXER.get(OS, "^$"), k, re.I))
    if use >= 50 and INDEXED[0] < STUCK:   # restarting an index that is getting on with it makes it begin again
        cause(45, f"file search indexing is busy ({use:.0f}% of a core)", "Normal after an update or after copying many files. Leave the computer switched on and plugged in, and it finishes by itself.")
    elif use >= 50:
        cause(45, f"file search indexing looks stuck: it has worked for {INDEXED[0] / 3600:.0f} hours and is still busy ({use:.0f}% of a core)", "Press Fix to restart it.", "indexer")
    else: ok("indexing is quiet")
    return use

# ---------- 10 antivirus ----------
AV_APPS = r"Norton|McAfee|Avast|AVG|Avira|Bitdefender|Kaspersky|Sophos|ESET|Trend Micro|Malwarebytes|Intego|Webroot|Panda|F-Secure|ClamXAV|CrowdStrike|SentinelOne"
PS_AV = "Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct -ErrorAction SilentlyContinue | Select-Object displayName,productState"
def step_av():
    say("[10/10] Antivirus")
    if OS == "Windows":
        how("Windows lists every antivirus that is switched on. Two at once check every file twice.")
        avs = ps_json(PS_AV)
        on = [a["displayName"] for a in avs if (int(a.get("productState") or 0) >> 12) & 0xF in (1, 3)]
        say(f"  antivirus switched on: {', '.join(on) or 'none reported'}")
        if len(on) > 1: cause(70, f"{len(on)} antivirus programs are scanning at once ({', '.join(on)}); every file is scanned twice",
                              "Keep one. Microsoft Defender is enough for most people: uninstall the other in Settings > Apps (use the maker's removal tool if offered).")
        else: ok("no double scanning")
    else:
        how("we look for antivirus apps. Two at once check every file twice.")
        roots = ["/Applications"] if OS == "Darwin" else ["/opt"]   # not settings folders: removed programs leave those behind
        names = set()
        for r in roots:
            for e in (os.listdir(r) if os.path.isdir(r) else []):
                m = re.search(rf"(?<![a-z])({AV_APPS})", e, re.I)   # whole word: "Presets" isn't ESET
                if m: names.add(next(a for a in AV_APPS.split('|') if a.lower() == m.group(1).lower()))
        if OS == "Linux" and shutil.which("clamd"): names.add("ClamAV")
        say(f"  antivirus apps found: {', '.join(sorted(names)) or 'none'}")
        if len(names) > 1: cause(65, f"{len(names)} antivirus programs installed ({', '.join(sorted(names))}); they scan every file twice", "Keep one and uninstall the other with the maker's uninstaller.")
        else: ok("no double scanning")

# ---------- fixes ----------
def quarantine_dir():
    d = os.path.join(HOME, "Unbrick-disabled-startup"); os.makedirs(d, exist_ok=True); return own(d)
def fix_startup(undo):
    n = 0
    for it in STARTUP:
        name = it[1] if OS == "Darwin" else it["Name"]
        try: n += (switch_off_mac if OS == "Darwin" else switch_off_win)(it, undo)
        except Exception as e: log(f"startup {it}: {e!r}"); say(f"  couldn't switch off {name}; it was left as it was")
    return n
def switch_off_mac(it, undo):
    _, label, p = it; dest = os.path.join(quarantine_dir(), os.path.basename(p))
    undo.append({"kind": "mac-agent", "from": p, "to": dest}); save_undo(undo)   # written down before anything moves
    try: shutil.move(p, dest)
    except Exception: undo.pop(); save_undo(undo); raise
    run(as_user(["launchctl", "bootout", f"gui/{person() or os.getuid()}/{label_of(dest)}"]))
    fixed(f"switched off start-up helper {label} (moved to {dest})"); return 1
def label_of(p):
    import plistlib
    try:
        with open(p, "rb") as f: return plistlib.load(f)["Label"]
    except Exception: return os.path.basename(p)[:-6]
def startup_state(key, name): return ps(f"$v=(Get-ItemProperty '{key}' -ErrorAction SilentlyContinue).'{name}'; if($v){{[Convert]::ToBase64String($v)}}").strip()
def switch_off_win(it, undo):
    key = it.get("Key") or it["Hive"] + r":\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"; name = it["Name"].replace("'", "''")
    old = startup_state(key, name)
    undo.append({"kind": "win-startup", "key": key, "name": it["Name"], "old": old}); save_undo(undo)
    # never New-Item -Force on a key that exists: that empties it, and with it every other choice made in Task Manager
    ps(f"if(-not (Test-Path '{key}')){{ New-Item '{key}' -Force | Out-Null }}; Set-ItemProperty '{key}' -Name '{name}' -Type Binary -Value ([byte[]](3,0,0,0,0,0,0,0,0,0,0,0))")
    if not startup_state(key, name).startswith("Aw"):   # 3 = off
        undo.pop(); save_undo(undo); say(f"  Windows didn't let Unbrick switch off {it['Name']}: use Task Manager > Startup, or open Unbrick as administrator"); return 0
    fixed(f"switched off start-up program {it['Name']} (as Task Manager does)"); return 1
def fix_indexer(undo):
    if OS == "Darwin":
        if did(["killall", "mds_stores"]): fixed("restarted Spotlight indexing (macOS starts it again by itself)"); return 1
        say("  Restarting Spotlight needs admin rights. Restarting the Mac does the same.")
    elif OS == "Windows":
        if did(["powershell", "-NoProfile", "-Command", "$ErrorActionPreference='Stop'; Restart-Service WSearch -Force"], 90): fixed("restarted the Windows Search service"); return 1
        say("  Windows didn't let Unbrick restart its search. Restart the computer, or open Unbrick as administrator.")
    else:
        # the desktop session starts these again by itself; stopping them is safe
        a = shutil.which("tracker3") and did(as_user(["tracker3", "daemon", "-k"])); b = did(["pkill", "-f", r"^\S*(tracker-miner|tracker-extract|baloo_file)"])
        if a or b: fixed("stopped the stuck file indexer (it starts again fresh by itself)"); return 1
        say("  The file indexer couldn't be stopped. Restarting the computer does the same.")
    return 0

def do_undo():
    path = undo_path(); items = load_undo()
    if not items: path = os.path.join(reports_dir(), "slowpc-undo.json"); items = load_undo(path)   # saved by older versions
    if not items: say("Nothing to undo: the slow computer doctor has not switched anything off."); return 0
    left = []
    for u in reversed(items):
        k = u.get("kind")
        try:
            if k == "mac-agent":
                if os.path.exists(u["to"]) and not os.path.exists(u["from"]):
                    os.makedirs(os.path.dirname(u["from"]), exist_ok=True)
                    shutil.move(u["to"], u["from"])
                    try: os.rmdir(os.path.dirname(u["to"]))   # Unbrick made this folder; it only goes when it's empty
                    except OSError: pass
                    run(as_user(["launchctl", "bootstrap", f"gui/{person() or os.getuid()}", u["from"]])); say(f"  put back {os.path.basename(u['from'])}")
                else: say(f"  {os.path.basename(u['from'])} is already back, or its file is gone; left alone")
            elif k == "win-startup" and ":" in u["key"]:   # older versions wrote the key without its colon, and changed nothing
                n = u["name"].replace("'", "''")
                if u.get("old"): ps(f"Set-ItemProperty '{u['key']}' -Name '{n}' -Type Binary -Value ([byte[]][Convert]::FromBase64String('{u['old']}'))")
                else: ps(f"Remove-ItemProperty '{u['key']}' -Name '{n}' -ErrorAction SilentlyContinue")
                if startup_state(u["key"], n) != (u.get("old") or ""): raise OSError("registry unchanged")
                say(f"  switched {u['name']} back on")
        except Exception as e: log(f"undo {u}: {e}"); left.insert(0, u); say(f"  couldn't put back {u.get('name') or os.path.basename(u.get('from', 'one item'))}")
    save_undo(left, path)
    if left: say(f"{things(len(left))} couldn't be put back. Open Unbrick as administrator and press Undo again."); return 2
    say("Undo finished. Changes take effect at the next restart or log-in."); return 0

def save_log():
    p = os.path.join(reports_dir(), time.strftime("slowpc-%Y%m%d-%H%M%S.log"))
    try:
        with open(p, "w", encoding="utf-8", errors="replace") as f: f.write("\n".join(map(str, LOG)) + "\n")
        return p
    except OSError: return None

def ask_ahead():
    """The slow questions, put side by side as soon as the processor has been measured (they would have disturbed that)."""
    slow = {"Darwin": [(MAC_UPDATES, 90)], "Linux": [(APT, 60)] if shutil.which("apt") else []}.get(OS, [])
    if OS == "Windows": slow = [(ps_cmd(q), t, "utf-8") for q, t in ((PS_MEMORY + JSON, 60), (PS_SWAP + JSON, 60), (PS_BOOTS + JSON, 90), (PS_STARTUP + JSON, 60), (PS_RESTART, 60), (PS_AV + JSON, 60))]
    if os.path.exists(DISKGUARD): ahead(disk_report, ([DISKGUARD],))
    ahead(run_now, *slow)

def main():
    global QUIET; measured = []
    if len(sys.argv) > 1 and sys.argv[1] == "undo": return do_undo()
    say(f"Unbrick slow computer doctor ({'check and fix' if MODE == 'auto' else 'check only, nothing is changed'})")
    say("")
    for s in (step_cpu, ask_ahead, step_memory, step_space, step_speed, step_heat, step_startup, step_browsers, step_updates, step_indexing, step_av):
        try: s()
        except Exception as e: log(f"{s.__name__}: {e!r}"); skip("this check couldn't run here (details in the log)")
        if s in (step_cpu, step_indexing): measured += [c for c in CAUSES if c not in measured and (s is step_cpu or c[3] == "indexer")]
        if s is not ask_ahead: say("")
    ranked = sorted(CAUSES, key=lambda c: -c[0]); more = f" Also worth doing: {NOTES[0][0]}." if NOTES else ""
    say("=" * 60)
    if len(ranked) > 1:
        say("Also slowing it down (what to do is above):")
        for _, what, *_ in ranked[1:]: say(f"  - {what}")
    n, tried = 0, set()
    if MODE == "auto":
        tried = {c[3] for c in ranked if c[3]}
        if tried:
            say(""); say("Applying the safe fixes:")
            undo = load_undo()
            if "startup" in tried: n += fix_startup(undo)
            if "indexer" in tried: n += fix_indexer(undo)
            if n and (OS != "Windows" or "indexer" in tried):   # what starts with Windows only changes at the next start
                say("Measuring again..."); time.sleep(3); was = busy(); CAUSES.clear(); SAMPLED.clear(); QUIET = True
                try: step_cpu(); step_indexing()
                finally: QUIET = False
                if SAMPLED: say(f"  the processor is now about {busy():.0f}% busy (it was {was:.0f}%)"); ranked = sorted(CAUSES + [c for c in ranked if c not in measured], key=lambda c: -c[0])
        elif ranked: say("Nothing here can be fixed automatically and safely.")
    p = save_log()
    if p: say(f"Details saved to {p}")
    # the last line is the answer: what was found, and the one thing to do next
    left = [c for c in ranked if c[3] not in tried or not n]
    if n: say(f"RESULT: {things(n)} fixed. Restart the computer to feel the difference." + (" Undo puts back what was switched off." if load_undo() else "") + (f" Still to do: {left[0][1]}. {left[0][2]}" if left else ""))
    elif ranked: say(f"RESULT: {'the biggest cause: ' if len(ranked) > 1 else ''}{ranked[0][1]}. What to do: {ranked[0][2]}")
    elif SKIPPED: say(f"RESULT: nothing found that slows this computer down, but {len(SKIPPED)} check{'s' if len(SKIPPED) > 1 else ''} couldn't run, so this isn't an all-clear.{more}")
    else: say(f"RESULT: nothing is slowing this computer down right now. If it still feels slow, run this again while it is slow.{more}")
    return 0   # finding a cause isn't a failure: the app shows anything else as "stopped before finishing"

if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")   # a program name Windows can't print must not stop the tool
    try: sys.exit(main())
    except KeyboardInterrupt: sys.exit(130)
    except Exception as e:
        log(f"fatal: {e!r}"); p = save_log()
        print("The slow computer doctor hit a problem it could not handle." + (f" Details: {p}" if p else "")); sys.exit(2)
