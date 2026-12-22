#!/usr/bin/env python3
"""Unbrick Life support: keep an old computer that's about to give up running for months more.

It first finds what's killing the machine (using Unbrick's hardware, disk and slow-computer doctors), then applies
the measures that buy time. Every measure is recorded and `lifesupport.py undo` puts everything back.
  overheating / dead fan   cap the processor's top speed (it makes less heat; a capped computer beats a dead one)
  failing SSD or HDD       copy your files off first, then cut the writes that wear it out (hibernation file,
                           logs and temp files to memory on Linux/Pi) so it lasts as long as possible
  failing memory (RAM)     shows how to fence off the bad part once a memory test has found it
  "please replace me"      Windows 10/11: stays on its current version (still getting security fixes) instead
  upgrade pop-ups          of pushing an upgrade the machine can't handle; turns off the upgrade nags
  one program hogging it   lowers that program's priority so the rest of the computer stays usable
  junk and fake software   hands over to the scam check and everyday fixes
MODE=scan only explains; MODE=auto applies the measures.   python3 lifesupport.py [undo]
"""
import json, os, platform, re, subprocess, sys, time

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
HERE = os.path.dirname(os.path.abspath(__file__)); STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
STATE = os.path.join(STICK, "Undo", "lifesupport")
LOG = os.path.join(STATE, "applied.json")

def say(s=""): print(s, flush=True)
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
def run(cmd, t=120):
    try: return subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace")
    except Exception: return subprocess.CompletedProcess(cmd, 1, "", "")
def ps(script): return run(["powershell", "-NoProfile", "-Command", script]).stdout
def warn(s): say(f"  {time.strftime('%H:%M:%S')} WARNING {s}")
def saved():
    with open(LOG) as f: return json.load(f)
def save(a):
    os.makedirs(STATE, exist_ok=True)
    with open(LOG + ".tmp", "w") as f: json.dump(a, f, indent=1)
    os.replace(LOG + ".tmp", LOG)
def remember(kind, data):
    a = saved() if os.path.isfile(LOG) else []
    a.append({"kind": kind, "data": data, "at": time.strftime("%F %T")}); save(a)
def can_undo():
    """No note of the old setting, no change: a full or read-only stick must not leave something that can't be put back."""
    try: save(saved() if os.path.isfile(LOG) else []); return True
    except (OSError, ValueError): warn("the undo notes can't be saved on the stick (is it full or write-protected?), so nothing was changed."); return False
def pm_custom(key):
    """Mac power setting per source: {"-c": plugged in, "-b": on battery}."""
    out, flag = {}, "-c"
    for l in run(["pmset", "-g", "custom"]).stdout.splitlines():
        if l.startswith("Battery Power"): flag = "-b"
        elif l.startswith("AC Power"): flag = "-c"
        m = re.match(rf"\s+{key}\s+(\d+)", l)
        if m: out[flag] = m.group(1)
    return out
def tool(name, *args):
    p = os.path.join(HERE, name)
    if not os.path.isfile(p): return ""
    r = run([sys.executable, p, *args], 600)
    return (r.stdout or "") + (r.stderr or "")

# ---------------- what's wrong ----------------
def assess():
    say("[1/2] Finding what's wearing this computer out")
    say("  (How it works: Unbrick's hardware, disk and slow-computer doctors read the computer's own sensors and logs.)")
    def rc_out(name, *args):
        q = os.path.join(HERE, name)
        if not os.path.isfile(q): return -1, ""
        try: r = subprocess.run([sys.executable, q, *args], capture_output=True, text=True, timeout=600, errors="replace", env=dict(os.environ, MODE="scan"))
        except Exception: return -1, ""
        return r.returncode, (r.stdout or "")
    problems = lambda out: [l.strip() for l in out.splitlines() if l.strip().startswith("PROBLEM")]
    hrc, heat = rc_out("hwdetective.py", "heat"); mrc, mem = rc_out("hwdetective.py", "memory")
    drc, dout = rc_out("diskguard.py", "check", "--json"); _, slow = rc_out("slowpc.py")
    hog = re.findall(r"SLOWING IT DOWN: '(.+)' is using (\d+)% of a processor core", slow)
    st = {}
    for l in dout.splitlines():
        if l.startswith("{"):
            try: st = json.loads(l)
            except ValueError: pass
    grades = [d.get("grade") for d in st.get("disks") or []]
    f = {"heat": bool(problems(heat)) or hrc == 3, "disk": drc == 3 and "failing" in grades, "ram": bool(problems(mem)) or mrc == 3,
         "hog": [h for h in hog if int(h[1]) >= 50]}
    read_ok = lambda rc, out: rc in (0, 1) and any(l.strip().startswith("ok:") for l in out.splitlines())
    f["unchecked"] = [n for n, k, done in (("temperature", "heat", read_ok(hrc, heat)), ("disk", "disk", bool(grades) and "unknown" not in grades),
                                           ("memory", "ram", read_ok(mrc, mem))) if not f[k] and not done]
    for k, n, bad, good in (("heat", "temperature", "it's overheating (a fan may be failing)", "temperatures are fine"),
                            ("disk", "disk", "its disk is failing", "the disk is healthy"),
                            ("ram", "memory", "its memory is reporting errors", "no memory errors on record")):
        if f[k]: say(f"  PROBLEM: {bad}")
        elif n in f["unchecked"]: say(f"  not checked: this computer didn't say how its {n} is, so Unbrick can't tell")
        elif k == "disk" and drc == 3: say("  PROBLEM: a disk's cable or connection is dropping out. Reseat or replace its cable.")
        elif k == "disk" and "worn" in grades: say("  WORTH KNOWING: a disk is wearing out but still works. Back up your files soon.")
        else: say(f"  ok: {good}")
    if f["hog"]: say(f"  PROBLEM: {f['hog'][0][0]} is taking {f['hog'][0][1]}% of a processor core")
    return f

# ---------------- measures ----------------
def cap_cpu(pct=70):
    say(f"  Overheating: capping the processor at {pct}% of its top speed (less heat, slightly slower, far longer life).")
    if MODE != "auto" or not can_undo(): return
    if OS == "Linux":
        old = {}
        for d in sorted(os.listdir("/sys/devices/system/cpu")):
            p = f"/sys/devices/system/cpu/{d}/cpufreq"
            if not os.path.isdir(p): continue
            try:
                mx = int(open(p + "/cpuinfo_max_freq").read()); cur = open(p + "/scaling_max_freq").read().strip()
                if int(cur) <= mx * pct // 100: continue   # already capped this low or lower: never speed it up
                open(p + "/scaling_max_freq", "w").write(str(mx * pct // 100)); old[p] = cur
            except (OSError, ValueError): pass
        if not old: say("  Nothing to change: the speed is already capped, or this computer doesn't allow it.")
        if old: remember("cpu-linux", old); fixed(f"processor capped at {pct}% on {len(old)} cores (until undo or restart)")
    elif OS == "Darwin":
        old = pm_custom("lowpowermode")
        if not old: say("  This Mac has no Low Power Mode, so nothing was changed."); return
        if all(v == "1" for v in old.values()): say("  Low Power Mode is already on."); return
        remember("cpu-mac", old); run(["pmset", "-a", "lowpowermode", "1"])
        if all(v == "1" for v in pm_custom("lowpowermode").values()): fixed("Low Power Mode on: the Mac runs cooler")
        else: warn("Low Power Mode couldn't be switched on (it needs admin rights).")
    elif OS == "Windows":
        def now():   # the last two hex numbers are the plugged-in and battery values, whatever the language
            v = re.findall(r"0x([0-9a-fA-F]{8})", run(["powercfg", "/q", "SCHEME_CURRENT", "SUB_PROCESSOR", "PROCTHROTTLEMAX"]).stdout)
            return [int(x, 16) for x in v[-2:]]
        cur = now()
        if len(cur) != 2: warn("couldn't read the power plan, so the processor speed was left alone."); return
        if max(cur) <= pct: say("  The processor is already capped that low."); return
        remember("cpu-win", cur)
        for side, was in zip(("/setacvalueindex", "/setdcvalueindex"), cur):
            run(["powercfg", side, "SCHEME_CURRENT", "SUB_PROCESSOR", "PROCTHROTTLEMAX", str(min(was, pct))])
        run(["powercfg", "/setactive", "SCHEME_CURRENT"])
        if max(now() or [100]) <= pct: fixed(f"processor capped at {pct}% in the power plan")
        else: warn("the processor speed couldn't be capped (it needs admin rights).")

def save_disk():
    say("  Failing disk: first copy your files off (More tools > Copy my files off), then cut the writes that wear it out.")
    if MODE != "auto" or not can_undo(): return
    if OS == "Windows":
        hib = lambda: ps("(Get-ItemProperty 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\Power').HibernateEnabled").strip()
        if hib() != "1": say("  Hibernation is already off."); return
        remember("win-hibernate", "on"); run(["powercfg", "/h", "off"])
        if hib() == "0": fixed("hibernation file switched off (it rewrote GBs every time)")
        else: warn("hibernation couldn't be switched off (it needs admin rights).")
    elif OS == "Darwin":
        old = pm_custom("hibernatemode")
        if not old or all(v == "0" for v in old.values()): say("  Sleep image writing is already off."); return
        remember("mac-hibernate", old); run(["pmset", "-a", "hibernatemode", "0"])
        if all(v == "0" for v in pm_custom("hibernatemode").values()): fixed("sleep image writing switched off")
        else: warn("sleep image writing couldn't be switched off (it needs admin rights).")
    elif OS == "Linux":
        ar = os.path.join(HERE, "activerepair.sh")
        if os.path.isfile(ar):
            if run(["systemctl", "is-active", "-q", "activerepair.timer"]).returncode == 0: say("  ActiveRepair is already on."); return
            remember("linux-activerepair", "on"); r = run(["bash", ar, "on"], 300)
            if r.returncode == 0 and "ON." in r.stdout and run(["systemctl", "is-active", "-q", "activerepair.timer"]).returncode == 0:
                fixed("ActiveRepair is on: swap is off now; logs and temporary files move to memory at the next restart")
            else: warn("ActiveRepair couldn't be switched on fully. Undo puts back what changed.")

def ram_help():
    say("  Memory errors: run 'Test this computer's memory' from the start menu; it lists the bad addresses.")
    if OS == "Linux": say("  Then Unbrick can fence them off: fixers/gadgets/hwfix.sh ram-fence 0x… (the kernel never uses them again).")
    elif OS == "Windows": say("  Windows can skip bad memory too: bcdedit /set {badmemory} badmemorylist <pages from the test>.")
    else: say("  On a Mac the memory is usually soldered: Apple Diagnostics (hold D at start-up) confirms it.")

def quiet_nags():
    if OS != "Windows": return
    ver = ps("(Get-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion').DisplayVersion").strip()
    prod = "Windows 11" if "Windows 11" in ps("(Get-CimInstance Win32_OperatingSystem).Caption") else "Windows 10"
    say(f"  Upgrade pop-ups: keep {prod} {ver} instead of pushing an upgrade this machine can't handle. Security fixes keep coming only while Microsoft supports {ver}.")
    if MODE != "auto" or not ver: return
    k = "HKLM:\\SOFTWARE\\Policies\\Microsoft\\Windows\\WindowsUpdate"
    old = ps(f"if(Test-Path '{k}'){{ (Get-Item '{k}').Property -join ',' }}").strip()
    if old: say("  Someone (perhaps your work or school) already set update rules on this PC, so they were left alone."); return
    if not can_undo(): return
    remember("win-nags", old)
    ps(f"if(-not(Test-Path '{k}')){{ New-Item -Path '{k}' -Force | Out-Null }}; Set-ItemProperty '{k}' TargetReleaseVersion 1 -Type DWord; "
       f"Set-ItemProperty '{k}' ProductVersion '{prod}'; Set-ItemProperty '{k}' TargetReleaseVersionInfo '{ver}'")
    if ps(f"(Get-ItemProperty '{k}' -ErrorAction SilentlyContinue).TargetReleaseVersionInfo").strip() == ver: fixed(f"Windows stays on {prod} {ver}; upgrade offers stop (undo lifts it)")
    else: warn("the upgrade offers couldn't be switched off (it needs admin rights).")

# the parts that draw the screen, play sound or keep the computer alive: slowing these makes everything feel frozen
CORE = {"kernel_task", "launchd", "windowserver", "coreaudiod", "loginwindow", "hidd", "systemd", "init", "xorg", "xwayland", "gnome-shell", "kwin_x11",
        "kwin_wayland", "pipewire", "wireplumber", "pulseaudio", "sshd", "system", "registry", "idle", "csrss", "wininit", "winlogon", "services", "lsass", "smss", "svchost",
        "dwm", "audiodg", "memory compression", "secure system", "explorer", "finder", "dock"}

def calm_hog(name):
    if name.lower() in CORE or name.startswith("kworker"): say(f"  {name} is part of the system itself, so its priority is left alone. Restart the computer if it stays this busy."); return
    say(f"  {name} is hogging the processor: lowering its priority so everything else stays responsive.")
    if MODE != "auto": return
    if OS == "Windows":
        q = name.replace("'", "''")
        ok = ps(f"Get-Process -ErrorAction SilentlyContinue | Where-Object {{ $_.ProcessName -eq '{q}' }} | ForEach-Object {{ $_.PriorityClass = 'BelowNormal'; $_.Refresh(); \"$($_.PriorityClass)\" }}").split()
        ok = bool(ok) and set(ok) == {"BelowNormal"}
    else:
        pids = [m.group(1) for m in (re.match(r"\s*(\d+)\s+(.*)", l) for l in run(["ps", "-A", "-o", "pid=,comm="]).stdout.splitlines()) if m and os.path.basename(m.group(2).strip()) == name]
        ok = bool(pids) and all([run(["renice", "-n", "10", "-p", p]).returncode == 0 for p in pids])
    if not ok: warn(f"{name}'s priority couldn't be lowered (it may have closed already, or it needs admin rights)."); return
    fixed(f"{name} now runs at low priority (until it's restarted)")

# ---------------- undo ----------------
def undo():
    if not os.path.isfile(LOG): say("Nothing to undo."); return 0
    left = []
    def do(*cmd, t=120):
        if run(list(cmd), t).returncode != 0: raise OSError("refused")
    for a in reversed(saved()):
        k, d = a["kind"], a["data"]
        try:
            if k == "cpu-linux":
                for p, v in d.items(): open(p + "/scaling_max_freq", "w").write(v)
            elif k in ("cpu-mac", "mac-hibernate"):
                for flag, v in (d if isinstance(d, dict) else {"-a": d}).items(): do("pmset", flag, "lowpowermode" if k == "cpu-mac" else "hibernatemode", v)
            elif k == "cpu-win":
                for side, v in zip(("/setacvalueindex", "/setdcvalueindex"), d if isinstance(d, list) else (100, 100)): do("powercfg", side, "SCHEME_CURRENT", "SUB_PROCESSOR", "PROCTHROTTLEMAX", str(v))
                do("powercfg", "/setactive", "SCHEME_CURRENT")
            elif k == "win-hibernate": do("powercfg", "/h", "on")
            elif k == "linux-activerepair": do("bash", os.path.join(HERE, "activerepair.sh"), "off", t=300)
            elif k == "win-nags": ps("Remove-ItemProperty 'HKLM:\\SOFTWARE\\Policies\\Microsoft\\Windows\\WindowsUpdate' -Name TargetReleaseVersion,ProductVersion,TargetReleaseVersionInfo -ErrorAction SilentlyContinue")
            if k == "win-nags" and ps("(Get-ItemProperty 'HKLM:\\SOFTWARE\\Policies\\Microsoft\\Windows\\WindowsUpdate' -ErrorAction SilentlyContinue).TargetReleaseVersionInfo").strip(): raise OSError("refused")
            fixed(f"put back: {k}")
        except Exception: left.insert(0, a); warn(f"couldn't put back {k}. Run Undo again as administrator.")
    if left: save(left); return 1
    os.rename(LOG, LOG + time.strftime(".undone-%Y%m%d-%H%M%S")); return 0

def main(a):
    if a and a[0] == "undo": return undo()
    say("Life support: finding what's wearing this computer out, then buying it time.")
    f = assess()
    say("[2/2] Measures" + ("" if MODE == "auto" else " (Check only: nothing is changed; Fix applies them)"))
    if f["heat"]: cap_cpu()
    if f["disk"]: save_disk()
    if f["ram"]: ram_help()
    if f["heat"] or f["disk"] or f["ram"]: quiet_nags()
    if f["hog"]: calm_hog(f["hog"][0][0])
    if not (f["heat"] or f["disk"] or f["ram"] or f["hog"]): say("  No life-threatening problems found" + (f", but not everything could be checked ({', '.join(f['unchecked'])})" if f["unchecked"] else "") + ". Everyday tune-ups: More tools > Slow computer doctor / Everyday fixes.")
    say("  Junk and fake 'cleaner' software: run More tools > Scam and spying check and Everyday fixes.")
    return 0

if __name__ == "__main__":
    try: sys.exit(main(sys.argv[1:]))
    except Exception: say("Life support hit something unexpected and stopped; anything already applied can be undone."); sys.exit(2)
