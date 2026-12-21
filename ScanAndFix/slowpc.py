#!/usr/bin/env python3
"""Unbrick slow computer doctor: measures (does not guess) why this computer is slow, ranks the causes, and fixes
the safe ones. Mac, Linux, Windows.

Each step takes a real measurement:
  1 CPU        which programs used the processor over a 6-second sample window
  2 memory     how full memory is and whether the computer is swapping to disk
  3 disk space how full the main disk is (under 10% free makes everything crawl)
  4 disk speed a quick write/read test on a temp file, plus the disk's own health report (diskguard.py)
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

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
HOME = os.environ.get("SLOWPC_HOME") or os.path.expanduser("~")
SAMPLE = float(os.environ.get("SLOWPC_SAMPLE") or 6)
LOG, CAUSES, FIXES = [], [], []   # CAUSES: (score 0-100, what, what to do, fix-key or None)

def say(s=""): print(s, flush=True); LOG.append(s)
def log(s): LOG.append(str(s))
def how(s): say(f"  (How it works: {s})")
def ok(s): say(f"  ok: {s}")
def cause(score, what, todo, fix=None):
    CAUSES.append((score, what, todo, fix)); say(f"  SLOWING IT DOWN: {what}"); say(f"     What to do: {todo}")
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
def run(cmd, t=30):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace"); log(f"$ {cmd} -> {r.returncode}"); return r.stdout
    except Exception as e: log(f"$ {cmd} failed: {e}"); return ""
def ps(script, t=60): return run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], t)
def ps_json(script, t=60):
    try: j = json.loads(ps(script + " | ConvertTo-Json -Depth 3 -Compress", t) or "null")
    except Exception: return []
    return j if isinstance(j, list) else ([j] if j else [])
def gb(n): return f"{n / 1e9:.1f} GB"
def is_admin():
    if OS == "Windows": return "True" in ps("([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole('Administrators')")
    return os.geteuid() == 0

def reports_dir():
    for d in (os.path.join(STICK, "Reports"), os.path.join(tempfile.gettempdir(), "unbrick-reports")):
        try: os.makedirs(d, exist_ok=True); open(os.path.join(d, ".w"), "w").close(); os.remove(os.path.join(d, ".w")); return d
        except OSError: continue
    return tempfile.gettempdir()
def undo_path(): return os.path.join(reports_dir(), "slowpc-undo.json")
def load_undo():
    try: return json.load(open(undo_path()))
    except Exception: return []
def save_undo(items): json.dump(items, open(undo_path(), "w"), indent=1)

# ---------- 1 CPU ----------
def cpu_times():
    """{pid: (cpu seconds, name)} for every process."""
    out = {}
    if OS == "Windows":
        for p in ps_json("Get-Process | Where-Object {$_.CPU} | Select-Object Id,ProcessName,CPU"):
            out[p.get("Id")] = (float(p.get("CPU") or 0), p.get("ProcessName") or "?")
        return out
    for line in run(["ps", "-A", "-o", "pid=,time=,comm="]).splitlines():
        m = re.match(r"\s*(\d+)\s+(?:(\d+)-)?(?:(\d+):)?(\d+):([\d.]+)\s+(.*)", line)
        if not m: continue
        d, h, mi, s = int(m.group(2) or 0), int(m.group(3) or 0), int(m.group(4)), float(m.group(5))
        out[int(m.group(1))] = (d * 86400 + h * 3600 + mi * 60 + s, os.path.basename(m.group(6).strip()))
    return out

SAMPLED = {}
def step_cpu():
    say("[1/10] Processor (CPU) hogs")
    how(f"we note how much processor time every program has used, wait {SAMPLE:g} seconds, and look again; the difference is what each one used just now.")
    a = cpu_times(); t0 = time.time(); time.sleep(SAMPLE); b = cpu_times(); dt = time.time() - t0
    cores = os.cpu_count() or 1; use = {}
    for pid, (t, name) in b.items():
        if pid in a and a[pid][1] == name and t >= a[pid][0]: use[name] = use.get(name, 0) + (t - a[pid][0]) / dt * 100
    SAMPLED.update(use)
    top = sorted(use.items(), key=lambda x: -x[1])[:5]; total = sum(use.values()) / cores
    say(f"  processor busy: about {total:.0f}% of {cores} cores")
    for n, p in top: say(f"    {n}: {p:.0f}% of one core")
    log(f"cpu all: {sorted(use.items(), key=lambda x: -x[1])[:25]}")
    skip = {"kernel_task", "idle", "Idle", "System Idle Process", "WindowServer", "System"}
    for n, p in top:
        if n in skip or re.search(r"mds|mdworker|SearchIndexer|SearchProtocol|tracker|baloo|MsMpEng|python", n): continue
        if p >= 80: cause(min(95, 40 + p / 4), f"'{n}' is using {p:.0f}% of a processor core all by itself",
                          f"If you don't need '{n}' right now, quit it (Activity Monitor / Task Manager / System Monitor). If it keeps coming back at 100%, it is stuck: restart the computer or update/reinstall that program.")
    if total >= 85 and not CAUSES: cause(70, f"the processor is {total:.0f}% busy overall", "Close programs you are not using.")
    if not top or top[0][1] < 80: ok("no single program is hogging the processor")

# ---------- 2 memory ----------
def step_memory():
    say("[2/10] Memory (RAM) and swapping")
    total = avail = swap_used = None; pressure = None
    if OS == "Linux":
        how("Linux /proc/meminfo says how much memory is truly free, /proc/pressure/memory how long programs waited for memory.")
        mi = {}
        for l in open("/proc/meminfo"):
            k, v = l.split(":", 1); mi[k] = int(v.split()[0]) * 1024
        total, avail = mi.get("MemTotal"), mi.get("MemAvailable"); swap_used = mi.get("SwapTotal", 0) - mi.get("SwapFree", 0)
        try:
            m = re.search(r"some avg60=([\d.]+)", open("/proc/pressure/memory").read()); pressure = float(m.group(1)) if m else None
        except OSError: pass
    elif OS == "Darwin":
        how("macOS 'memory_pressure' reports the percentage of memory free, and 'sysctl vm.swapusage' how much is pushed out to disk.")
        total = int(run(["sysctl", "-n", "hw.memsize"]).strip() or 0) or None
        m = re.search(r"free percentage:\s*(\d+)%", run(["memory_pressure"], 20))
        if total and m: avail = total * int(m.group(1)) / 100
        m = re.search(r"used = ([\d.]+)M", run(["sysctl", "-n", "vm.swapusage"]))
        swap_used = float(m.group(1)) * 1e6 if m else None
    else:
        how("Windows reports total and free memory and how much of the page file (swap) is in use.")
        j = ps_json("Get-CimInstance Win32_OperatingSystem | Select-Object TotalVisibleMemorySize,FreePhysicalMemory")
        if j: total, avail = int(j[0]["TotalVisibleMemorySize"]) * 1024, int(j[0]["FreePhysicalMemory"]) * 1024
        u = ps_json("Get-CimInstance Win32_PageFileUsage | Select-Object CurrentUsage")
        swap_used = sum(int(x.get("CurrentUsage") or 0) for x in u) * 1e6
    if not total: say("  could not read memory figures"); return
    say(f"  memory: {gb(total)} in total, {gb(avail or 0)} free or reusable" + (f", {gb(swap_used)} swapped to disk" if swap_used else ""))
    if pressure is not None: say(f"  programs waited for memory {pressure:.1f}% of the last minute")
    free_pct = (avail or 0) / total * 100
    if free_pct < 10 or (pressure or 0) > 10:
        cause(85, f"memory is nearly full (only {free_pct:.0f}% free), so the computer keeps swapping to disk",
              "Close browser tabs and programs you are not using. If it is always like this, the computer needs more memory (RAM)" + (" - it has only " + gb(total) if total < 8.5e9 else "") + ".")
    elif swap_used and swap_used > total * 0.5 and free_pct < 25:
        cause(55, f"{gb(swap_used)} of memory has been pushed out to disk", "Restart the computer to clear it, then keep fewer programs open.")
    else: ok("enough free memory")

# ---------- 3 disk space ----------
def main_disk(): return os.environ.get("SystemDrive", "C:") + "\\" if OS == "Windows" else ("/System/Volumes/Data" if os.path.isdir("/System/Volumes/Data") else "/")
def step_space():
    say("[3/10] Disk space")
    how("we ask the system how big the main disk is and how much is free; under about 10% free, the system has no room for swap and updates.")
    u = shutil.disk_usage(main_disk()); pct = u.free / u.total * 100
    say(f"  main disk: {gb(u.free)} free of {gb(u.total)} ({pct:.0f}%)")
    if pct < 5 or u.free < 5e9: cause(90, f"the main disk is almost full ({gb(u.free)} free)", "Free space: empty the Trash/Recycle Bin, remove large downloads, or use Unbrick's disk space tool.")
    elif pct < 10: cause(60, f"the main disk is nearly full ({pct:.0f}% free)", "Free some space: aim for at least 15% free.")
    else: ok("plenty of free space")

# ---------- 4 disk speed and health ----------
def step_speed():
    say("[4/10] Disk speed and health")
    how("we write a 128 MB temporary file, force it onto the disk, read it back and time both; then delete only that temp file.")
    d = tempfile.gettempdir() if OS == "Windows" else "/var/tmp"   # /tmp can be in memory, which would measure nothing
    f = os.path.join(d, f"unbrick-speedtest-{os.getpid()}.tmp"); blk = os.urandom(1 << 20); n = 128
    try:
        if shutil.disk_usage(d).free < 1e9: raise OSError("under 1 GB free, speed test skipped")
        t0 = time.time()
        with open(f, "wb") as h:
            for _ in range(n): h.write(blk)
            h.flush(); os.fsync(h.fileno())
        w = n / max(time.time() - t0, 1e-6)
        t0 = time.time()
        with open(f, "rb") as h:
            while h.read(1 << 20): pass
        r = n / max(time.time() - t0, 1e-6)
        say(f"  write {w:.0f} MB/s, read {r:.0f} MB/s (read may be helped by memory cache)")
        if w < 15: cause(80, f"the disk is very slow (writes at {w:.0f} MB/s; a normal hard disk does 80+, an SSD several hundred)",
                         "This is usually an old spinning hard disk or one that is failing. Swapping it for an SSD is the single biggest speed-up for an old computer.")
        elif w < 50: cause(45, f"the disk is slow (writes at {w:.0f} MB/s)", "An old hard disk: an SSD would make this computer much faster.")
        else: ok("disk speed is normal")
    except OSError as e: say("  speed test skipped: not enough free space for a test file"); log(e)
    finally:
        try: os.remove(f)
        except OSError: pass
    dg = os.path.join(HERE, "diskguard.py")
    if os.path.exists(dg):
        how("diskguard.py reads the disk's own health report (SMART) and the system log for read errors.")
        try:
            o = subprocess.run([sys.executable, dg, "check"], capture_output=True, text=True, timeout=240, errors="replace",
                               env={**os.environ, "MODE": "scan"}).stdout
        except Exception as e: o = ""; log(f"diskguard: {e}")
        log("--- diskguard ---\n" + o)
        bad = [l for l in o.splitlines() if re.search(r"\bALERT\b|FAILING|failing", l)]
        if bad: cause(95, "the disk is reporting faults: " + re.sub(r"^\S+ ALERT ", "", bad[0]).strip()[:160],
                      "Back up your files now (Unbrick's Disk health / Grab tool), then replace the disk. A failing disk is slow because it retries every read.")
        else: ok("disk health report shows no failure")

# ---------- 5 heat ----------
def step_heat():
    say("[5/10] Heat (thermal throttling)")
    if OS == "Darwin":
        how("'pmset -g therm' says if macOS is limiting the processor speed because of heat.")
        o = run(["pmset", "-g", "therm"]); m = re.search(r"CPU_Speed_Limit\s*=\s*(\d+)", o)
        if m and int(m.group(1)) < 100:
            cause(85, f"the Mac is too hot and has slowed its processor to {m.group(1)}% speed", "Let it breathe: use it on a hard surface, clean dust from the vents; if the fan is silent or loud constantly, run the Hardware detective."); return
        if "thermal warning level" in o.lower() and "no thermal warning" not in o.lower():
            cause(70, "macOS has raised a heat warning", "Clean the vents and use it on a hard surface."); return
        ok("no heat slow-down recorded"); return
    try:
        sys.path.insert(0, HERE); import hwdetective as hw
        how("hwdetective.py reads the temperature sensors and the system's own throttling counters.")
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf): hw.heat()
        log("--- hwdetective heat ---\n" + buf.getvalue())
        hot = [f for f in hw.FIND if f[0] in ("bad", "warn")]
        if hot: cause(80 if hot[0][0] == "bad" else 55, "heat: " + hot[0][1], hot[0][2])
        else: ok("temperatures normal, no heat slow-down")
    except Exception as e: log(f"heat: {e}"); say("  could not read the heat sensors")

# ---------- 6 start-up ----------
MAC_ESSENTIAL = re.compile(r"^com\.apple\.|unbrick", re.I)
def mac_agents():
    """User/system launch agents that are not Apple's: (label, plist path, program name)."""
    res = []
    for d in (os.path.join(HOME, "Library/LaunchAgents"), "/Library/LaunchAgents", "/Library/LaunchDaemons"):
        for p in sorted(glob.glob(os.path.join(d, "*.plist"))):
            label = os.path.basename(p)[:-6]
            if MAC_ESSENTIAL.search(label): continue
            prog = ""
            try:
                import plistlib; j = plistlib.load(open(p, "rb"))
                prog = j.get("Program") or (j.get("ProgramArguments") or [""])[0]
            except Exception: pass
            res.append((label, p, os.path.basename(prog or label)))
    return res

def step_startup():
    say("[6/10] Programs that start with the computer")
    heavy = []
    if OS == "Darwin":
        how("we list the non-Apple launch agents and login items, and measure how much processor time each one's program has used since start-up.")
        boot = re.search(r"sec = (\d+)", run(["sysctl", "-n", "kern.boottime"])); up = time.time() - int(boot.group(1)) if boot else 0
        cpu = {}
        for t, n in cpu_times().values(): cpu[n] = cpu.get(n, 0) + t
        ag = mac_agents()
        li = [x.strip() for x in run(["osascript", "-e", 'tell application "System Events" to get the name of every login item'], 15).split(",") if x.strip()]
        say(f"  {len(ag)} non-Apple background agents, {len(li)} login items" + (f" ({', '.join(li[:8])})" if li else ""))
        for label, p, prog in ag:
            c = cpu.get(prog, 0); log(f"agent {label} {p} cpu={c:.0f}s")
            if c > max(120, up * 0.01): heavy.append((c, label, p))
        for c, label, p in sorted(heavy, reverse=True)[:5]: say(f"    {label}: has used {c / 60:.0f} min of processor time since start-up")
        if heavy:
            user = [h for h in heavy if h[2].startswith(HOME)]
            cause(50, f"{len(heavy)} background helper(s) keep using the processor ({', '.join(h[1] for h in sorted(heavy, reverse=True)[:3])})",
                  "Auto mode switches off the heavy ones in your user account (undo puts them back); others: System Settings > General > Login Items.",
                  "startup" if user else None)
        elif len(ag) + len(li) > 15: cause(30, f"{len(ag) + len(li)} programs start with the Mac", "Switch off ones you don't need: System Settings > General > Login Items.")
        else: ok("start-up list is reasonable")
        STARTUP[:] = [h for h in heavy if h[2].startswith(HOME)]
    elif OS == "Linux":
        how("'systemd-analyze blame' measures how many seconds each service took during the last start-up.")
        tot = run(["systemd-analyze"]).strip().splitlines()[:1]
        if tot: say("  " + tot[0])
        bl = []
        for l in run(["systemd-analyze", "blame"]).splitlines()[:40]:
            m = re.match(r"\s*(?:(\d+)min )?([\d.]+)(ms|s)\s+(\S+)", l)
            if m: bl.append(((int(m.group(1) or 0) * 60 + float(m.group(2)) / (1000 if m.group(3) == "ms" else 1)), m.group(4)))
        for s, u in bl[:5]: say(f"    {u}: {s:.1f} s")
        slow = [(s, u) for s, u in bl if s >= 10 and not re.search(r"wait-online|plymouth|fsck|systemd-|cloud-|unbrick", u)]
        if any(u.startswith("NetworkManager-wait-online") or u == "systemd-networkd-wait-online.service" for s, u in bl if s >= 10):
            say("    (waiting for the network at start-up is normal on some setups and doesn't slow the desktop)")
        auto = glob.glob(os.path.join(HOME, ".config/autostart/*.desktop"))
        say(f"  {len(auto)} desktop programs start when you log in")
        if slow: cause(40, f"start-up services take long: {', '.join(f'{u} ({s:.0f} s)' for s, u in slow[:3])}", "If you don't use them, ask a helper to disable them with 'sudo systemctl disable <name>'.")
        elif len(auto) > 10: cause(30, f"{len(auto)} programs start when you log in", "Auto mode can switch off the ones you pick in Startup Applications.")
        else: ok("start-up is reasonable")
    else:
        how("Windows records how long each start-up took and which program made it slow (Diagnostics-Performance log); we also list the start-up programs.")
        ev = ps_json("Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-Diagnostics-Performance/Operational';Id=100,101} -MaxEvents 40 -ErrorAction SilentlyContinue | "
                     "ForEach-Object { $x=[xml]$_.ToXml(); $d=@{}; $x.Event.EventData.Data | ForEach-Object { $d[$_.Name]=$_.'#text' }; [pscustomobject]@{Id=$_.Id;Boot=$d['BootTime'];Name=$d['FriendlyName'];File=$d['Name'];Ms=$d['DegradationTime']} }", 90)
        boots = [int(e["Boot"]) for e in ev if e.get("Id") == 100 and e.get("Boot")]
        if boots: say(f"  last start-up took {boots[0] / 1000:.0f} s")
        blame = {}
        for e in ev:
            if e.get("Id") == 101 and e.get("File"): blame[e["File"].lower()] = blame.get(e["File"].lower(), 0) + int(e.get("Ms") or 0)
        items = ps_json(r"$r=@(); foreach($k in 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run','HKLM:\Software\Microsoft\Windows\CurrentVersion\Run'){ $p=Get-ItemProperty $k -ErrorAction SilentlyContinue; if($p){ $p.PSObject.Properties | Where-Object { $_.Name -notlike 'PS*' } | ForEach-Object { $r += [pscustomobject]@{Hive=$k.Substring(0,4);Name=$_.Name;Cmd=[string]$_.Value} } } }; $r")
        say(f"  {len(items)} programs start with Windows")
        for it in items:
            exe = os.path.basename((re.match(r'"?([^"]+?\.exe)', it.get("Cmd", ""), re.I) or [None, ""])[1]).lower()
            ms = blame.get(exe, 0); it["ms"] = ms
            if ms >= 3000 and not re.search(r"securityhealth|windows defender|onedrive|unbrick", it["Name"] + exe, re.I): heavy.append(it)
        for it in heavy: say(f"    {it['Name']}: delayed start-up by {it['ms'] / 1000:.0f} s (measured by Windows)")
        if heavy: cause(55, f"{len(heavy)} start-up program(s) measurably slow the start ({', '.join(i['Name'] for i in heavy[:3])})",
                        "Auto mode switches them off the same way Task Manager's Startup tab does (undo puts them back).", "startup")
        elif boots and boots[0] > 120000: cause(40, f"start-up takes {boots[0] / 1000:.0f} s", "Switch off start-up programs you don't need in Task Manager > Startup.")
        elif len(items) > 15: cause(30, f"{len(items)} programs start with Windows", "Switch off ones you don't need in Task Manager > Startup.")
        else: ok("start-up is reasonable")
        STARTUP[:] = heavy
STARTUP = []

# ---------- 7 browsers ----------
BROWSERS = {"Chrome": r"chrome|Google Chrome", "Edge": r"msedge|Microsoft Edge", "Brave": r"brave|Brave Browser", "Firefox": r"firefox|plugin-container", "Safari": r"Safari|com.apple.WebKit"}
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
    how("each open tab runs as its own browser process, so we count them and add up their memory; we also count installed extensions.")
    pm = proc_mem(); found = False
    for b, pat in BROWSERS.items():
        procs = [(n, m) for n, m in pm if re.search(pat, n, re.I)]
        exts = sum(len([e for e in glob.glob(os.path.join(HOME, g)) if os.path.basename(e) != "Temp"]) for g in EXT_DIRS.get(b, []))
        if b == "Firefox":
            for f in glob.glob(os.path.join(HOME, "Library/Application Support/Firefox/Profiles/*/extensions.json")) + glob.glob(os.path.join(HOME, ".mozilla/firefox/*/extensions.json")) + glob.glob(os.path.join(HOME, "AppData/Roaming/Mozilla/Firefox/Profiles/*/extensions.json")):
                try: exts += sum(1 for a in json.load(open(f)).get("addons", []) if a.get("location") == "app-profile" and a.get("active"))
                except Exception: pass
        if not procs and not exts: continue
        found = True; mem = sum(m for _, m in procs); cpu = sum(v for k, v in SAMPLED.items() if re.search(pat, k, re.I))
        say(f"  {b}: {len(procs)} processes using {gb(mem)} of memory, {cpu:.0f}% processor, {exts} extensions")
        if len(procs) > 40 or mem > 4e9:
            cause(60 if mem > 4e9 else 45, f"{b} has a lot open ({len(procs)} processes, {gb(mem)} of memory - roughly one per tab)",
                  f"Close tabs you are not reading (bookmark them first), or use {b}'s memory saver / tab sleeping setting.")
        if exts > 15: cause(35, f"{b} has {exts} extensions installed; each one runs on every page", f"Remove extensions you don't use ({b} menu > Extensions).")
    if not found: ok("no browser open")

# ---------- 8 updates ----------
def step_updates():
    say("[8/10] Updates waiting")
    if OS == "Darwin":
        how("'softwareupdate -l' asks Apple which macOS updates are waiting (this can take a minute).")
        o = run(["softwareupdate", "-l"], 90); n = len(re.findall(r"^\s*\* Label:", o, re.M))
        say(f"  {n} macOS update(s) waiting")
        if n: cause(25, f"{n} macOS update(s) are waiting; they download and prepare in the background", "Install them: System Settings > General > Software Update, then restart.")
        else: ok("macOS is up to date")
    elif OS == "Linux":
        how("the package manager lists updates waiting; /var/run/reboot-required means an update needs a restart.")
        n = 0
        if shutil.which("apt"): n = len([l for l in run(["apt", "list", "--upgradable"], 60).splitlines() if "/" in l])
        elif shutil.which("dnf"): n = len([l for l in run(["dnf", "-q", "check-update"], 90).splitlines() if l.strip() and not l.startswith(" ")])
        say(f"  {n} update(s) waiting")
        if os.path.exists("/var/run/reboot-required"): cause(40, "an update is waiting for a restart", "Restart the computer.")
        elif n > 50: cause(20, f"{n} updates are waiting", "Install them with the Software Updater, then restart.")
        else: ok("no restart pending")
    else:
        how("Windows keeps a 'reboot required' flag in the registry while an update is half-installed; the update service also busies the disk while downloading.")
        rr = "True" in ps(r"(Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired') -or (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending')")
        busy = sum(v for k, v in SAMPLED.items() if re.search(r"TiWorker|TrustedInstaller|wuauclt|MoUsoCoreWorker", k, re.I))
        if rr: cause(50, "Windows is waiting to restart to finish an update; until then it runs half-updated", "Save your work and restart (Start > Power > Update and restart).")
        if busy > 30: cause(40, f"Windows Update is busy installing right now ({busy:.0f}% processor)", "Let it finish (leave it plugged in), then restart.")
        if not rr and busy <= 30: ok("no update pending a restart")

# ---------- 9 indexing ----------
INDEXER = {"Darwin": r"^(mds|mds_stores|mdworker.*|mdbulkimport)$", "Windows": r"^(SearchIndexer|SearchProtocolHost|SearchFilterHost)$", "Linux": r"tracker|baloo"}
def step_indexing():
    say("[9/10] File search indexing")
    how("Spotlight (Mac), Windows Search and Linux trackers read every file to make search fast; we measured their processor use in step 1.")
    use = sum(v for k, v in SAMPLED.items() if re.search(INDEXER.get(OS, "^$"), k, re.I))
    say(f"  indexer is using {use:.0f}% of a processor core")
    if OS == "Darwin":
        st = run(["mdutil", "-s", "/"]); log(st)
    if use >= 50:
        cause(45, f"file search indexing is busy ({use:.0f}% of a core)",
              "Normal for a while after an update or after copying many files; if it lasts more than a day it is stuck and auto mode restarts it.", "indexer")
    else: ok("indexing is quiet")
    return use

# ---------- 10 antivirus ----------
AV_APPS = r"Norton|McAfee|Avast|AVG|Avira|Bitdefender|Kaspersky|Sophos|ESET|Trend Micro|Malwarebytes|Intego|Webroot|Panda|F-Secure|ClamXAV|CrowdStrike|SentinelOne"
def step_av():
    say("[10/10] Antivirus")
    if OS == "Windows":
        how("Windows Security Center lists every antivirus that is registered and switched on.")
        avs = ps_json(r"Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct -ErrorAction SilentlyContinue | Select-Object displayName,productState")
        on = [a["displayName"] for a in avs if (int(a.get("productState") or 0) >> 12) & 0xF in (1, 3)]
        say(f"  antivirus switched on: {', '.join(on) or 'none reported'}")
        if len(on) > 1: cause(70, f"{len(on)} antivirus programs are scanning at once ({', '.join(on)}); every file is scanned twice",
                              "Keep one. Microsoft Defender is enough for most people: uninstall the other in Settings > Apps (use the maker's removal tool if offered).")
        else: ok("one antivirus")
    else:
        how("we look for third-party antivirus apps; macOS and Linux need at most one, and two scan every file twice.")
        roots = ["/Applications", "/Library/Application Support"] if OS == "Darwin" else ["/opt", "/etc"]
        names = set()
        for r in roots:
            for e in (os.listdir(r) if os.path.isdir(r) else []):
                m = re.search(AV_APPS, e, re.I)
                if m: names.add(next(a for a in AV_APPS.split('|') if a.lower() == m.group(0).lower()))
        if OS == "Linux" and shutil.which("clamd"): names.add("ClamAV")
        say(f"  third-party antivirus found: {', '.join(sorted(names)) or 'none'}")
        if len(names) > 1: cause(65, f"{len(names)} antivirus programs installed ({', '.join(sorted(names))}); they scan every file twice", "Keep one and uninstall the other with the maker's uninstaller.")
        else: ok("no double scanning")

# ---------- fixes ----------
def quarantine_dir():
    d = os.path.join(HOME, "Unbrick-disabled-startup"); os.makedirs(d, exist_ok=True); return d
def fix_startup(undo):
    n = 0
    if OS == "Darwin":
        for c, label, p in STARTUP:
            dest = os.path.join(quarantine_dir(), os.path.basename(p))
            run(["launchctl", "bootout", f"gui/{os.getuid()}", p]); shutil.move(p, dest)
            undo.append({"kind": "mac-agent", "from": p, "to": dest}); fixed(f"switched off start-up helper {label} (moved to {dest})"); n += 1
    elif OS == "Windows":
        for it in STARTUP:
            hive = it["Hive"]; key = hive + r"\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
            name = it["Name"].replace("'", "''")
            old = ps(f"$v=(Get-ItemProperty '{key}' -Name '{name}' -ErrorAction SilentlyContinue).'{name}'; if($v){{[Convert]::ToBase64String($v)}}").strip()
            ps(f"New-Item '{key}' -Force -ErrorAction SilentlyContinue | Out-Null; Set-ItemProperty '{key}' -Name '{name}' -Type Binary -Value ([byte[]](3,0,0,0,0,0,0,0,0,0,0,0))")
            undo.append({"kind": "win-startup", "key": key, "name": it["Name"], "old": old}); fixed(f"switched off start-up program {it['Name']} (as Task Manager does)"); n += 1
    return n
def fix_indexer(undo):
    if OS == "Darwin": run(["killall", "mds_stores"]); run(["killall", "mdworker_shared"]); fixed("restarted Spotlight indexing (macOS starts it again by itself)")
    elif OS == "Windows": ps("Restart-Service WSearch -Force", 90); fixed("restarted the Windows Search service")
    else:
        # the desktop session starts these again by itself; stopping them is safe
        if shutil.which("tracker3"): run(["tracker3", "daemon", "-k"])
        run(["pkill", "-f", r"^\S*(tracker-miner|tracker-extract|baloo_file)"])
        fixed("stopped the stuck file indexer (it starts again fresh by itself)")
    return 1

def do_undo():
    items = load_undo()
    if not items: say("Nothing to undo: the slow computer doctor has not switched anything off."); return 0
    for u in reversed(items):
        k = u.get("kind")
        try:
            if k == "mac-agent":
                if os.path.exists(u["to"]) and not os.path.exists(u["from"]):
                    shutil.move(u["to"], u["from"]); run(["launchctl", "bootstrap", f"gui/{os.getuid()}", u["from"]]); say(f"  put back {os.path.basename(u['from'])}")
            elif k == "win-startup":
                n = u["name"].replace("'", "''")
                if u.get("old"): ps(f"Set-ItemProperty '{u['key']}' -Name '{n}' -Type Binary -Value ([Convert]::FromBase64String('{u['old']}'))")
                else: ps(f"Remove-ItemProperty '{u['key']}' -Name '{n}' -ErrorAction SilentlyContinue")
                say(f"  switched {u['name']} back on")
        except Exception as e: log(f"undo {u}: {e}"); say(f"  could not put back one item (details in the log)")
    save_undo([]); say("Undo finished. Changes take effect at the next restart or log-in."); return 0

def save_log():
    p = os.path.join(reports_dir(), time.strftime("slowpc-%Y%m%d-%H%M%S.log"))
    try: open(p, "w").write("\n".join(map(str, LOG)) + "\n"); return p
    except OSError: return None

def main():
    if len(sys.argv) > 1 and sys.argv[1] == "undo": return do_undo()
    say(f"Unbrick slow computer doctor ({OS}, {'check and fix' if MODE == 'auto' else 'check only, nothing is changed'})")
    say("")
    steps = (step_cpu, step_memory, step_space, step_speed, step_heat, step_startup, step_browsers, step_updates, step_indexing, step_av)
    for s in steps:
        try: s()
        except Exception as e: log(f"{s.__name__}: {e!r}"); say("  this check could not run here (details in the log)")
        say("")
    ranked = sorted(CAUSES, key=lambda c: -c[0])
    say("=" * 60)
    if not ranked: say("RESULT: nothing measurable is slowing this computer down right now. If it still feels slow, run this while it is slow.")
    else:
        say("RESULT: what is slowing this computer down, biggest first:")
        for i, (sc, what, todo, _) in enumerate(ranked, 1): say(f" {i}. {what}"); say(f"    -> {todo}")
    rc = 1 if ranked else 0
    if MODE == "auto":
        fixes = {c[3] for c in ranked if c[3]}
        if fixes:
            say(""); say("Applying the safe fixes:")
            undo = load_undo(); n = 0
            if "startup" in fixes: n += fix_startup(undo)
            if "indexer" in fixes: n += fix_indexer(undo)
            save_undo(undo)
            if n:
                say("Measuring again..."); time.sleep(5); CAUSES.clear(); SAMPLED.clear()
                for s in (step_cpu, step_indexing): s()
                say("Every change can be reversed with Undo.")
        else: say("Nothing here can be fixed automatically and safely; follow the steps above.")
    p = save_log()
    if p: say(f"Details saved to {p}")
    return rc

if __name__ == "__main__":
    try: sys.exit(main())
    except KeyboardInterrupt: sys.exit(130)
    except Exception as e:
        log(f"fatal: {e!r}"); p = save_log()
        print("The slow computer doctor hit a problem it could not handle." + (f" Details: {p}" if p else "")); sys.exit(2)
