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
STATE = os.path.join(STICK, "Undo", "lifesupport"); os.makedirs(STATE, exist_ok=True)
LOG = os.path.join(STATE, "applied.json")

def say(s=""): print(s, flush=True)
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
def run(cmd, t=120):
    try: return subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace")
    except Exception: return subprocess.CompletedProcess(cmd, 1, "", "")
def ps(script): return run(["powershell", "-NoProfile", "-Command", script]).stdout
def remember(kind, data):
    a = json.load(open(LOG)) if os.path.isfile(LOG) else []
    a.append({"kind": kind, "data": data, "at": time.strftime("%F %T")}); json.dump(a, open(LOG, "w"), indent=1)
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
        if not os.path.isfile(q): return 0, ""
        r = run([sys.executable, q, *args], 600); return r.returncode, (r.stdout or "")
    problems = lambda out: [l.strip() for l in out.splitlines() if l.strip().startswith("PROBLEM")]
    hrc, heat = rc_out("hwdetective.py", "heat"); mrc, mem = rc_out("hwdetective.py", "memory")
    drc, _ = rc_out("diskguard.py", "check", "--no-probe"); _, slow = rc_out("slowpc.py")
    hog = re.findall(r"PROBLEM:?\s+(\S+) (?:is using|uses|is taking) (?:about )?(\d+)%", slow)
    f = {"heat": bool(problems(heat)) or hrc == 3, "disk": drc == 3, "ram": bool(problems(mem)) or mrc == 3,
         "hog": [h for h in hog if int(h[1]) >= 50]}
    for k, bad, good in (("heat", "it's overheating (a fan may be failing)", "temperatures are fine"),
                         ("disk", "its disk is wearing out", "the disk is healthy"),
                         ("ram", "its memory is reporting errors", "no memory errors")):
        say(f"  PROBLEM: {bad}" if f[k] else f"  ok: {good}")
    if f["hog"]: say(f"  PROBLEM: {f['hog'][0][0]} is taking {f['hog'][0][1]}% of the processor")
    return f

# ---------------- measures ----------------
def cap_cpu(pct=70):
    say(f"  Overheating: capping the processor at {pct}% of its top speed (less heat, slightly slower, far longer life).")
    if MODE != "auto": return
    if OS == "Linux":
        old = {}
        for d in sorted(os.listdir("/sys/devices/system/cpu")):
            p = f"/sys/devices/system/cpu/{d}/cpufreq"
            if not os.path.isdir(p): continue
            try:
                mx = int(open(p + "/cpuinfo_max_freq").read()); cur = open(p + "/scaling_max_freq").read().strip()
                open(p + "/scaling_max_freq", "w").write(str(mx * pct // 100)); old[p] = cur
            except OSError: pass
        if old: remember("cpu-linux", old); fixed(f"processor capped at {pct}% on {len(old)} cores (until undo or restart)")
    elif OS == "Darwin":
        old = run(["pmset", "-g"]).stdout; m = re.search(r"lowpowermode\s+(\d)", old)
        run(["pmset", "-a", "lowpowermode", "1"]); remember("cpu-mac", m.group(1) if m else "0")
        fixed("Low Power Mode on: the Mac runs cooler")
    elif OS == "Windows":
        cur = ps("powercfg /q SCHEME_CURRENT SUB_PROCESSOR PROCTHROTTLEMAX | Select-String 'Current AC'")
        remember("cpu-win", cur.strip())
        for side in ("/setacvalueindex", "/setdcvalueindex"):
            run(["powercfg", side, "SCHEME_CURRENT", "SUB_PROCESSOR", "PROCTHROTTLEMAX", str(pct)])
        run(["powercfg", "/setactive", "SCHEME_CURRENT"]); fixed(f"processor capped at {pct}% in the power plan")

def save_disk():
    say("  Failing disk: first copy your files off (More tools > Copy my files off), then cut the writes that wear it out.")
    if MODE != "auto": return
    if OS == "Windows":
        run(["powercfg", "/h", "off"]); remember("win-hibernate", "on"); fixed("hibernation file switched off (it rewrote GBs every time)")
    elif OS == "Darwin":
        m = re.search(r"hibernatemode\s+(\d+)", run(["pmset", "-g"]).stdout)
        run(["pmset", "-a", "hibernatemode", "0"]); remember("mac-hibernate", m.group(1) if m else "3")
        fixed("sleep image writing switched off")
    elif OS == "Linux":
        ar = os.path.join(HERE, "activerepair.sh")
        if os.path.isfile(ar):
            run(["bash", ar, "on"], 300); remember("linux-activerepair", "on")
            fixed("logs and temporary files moved to memory, swap reduced (ActiveRepair)")

def ram_help():
    say("  Memory errors: run 'Test this computer's memory' from the start menu; it lists the bad addresses.")
    if OS == "Linux": say("  Then Unbrick can fence them off: fixers/gadgets/hwfix.sh ram-fence 0x… (the kernel never uses them again).")
    elif OS == "Windows": say("  Windows can skip bad memory too: bcdedit /set {badmemory} badmemorylist <pages from the test>.")
    else: say("  On a Mac the memory is usually soldered: Apple Diagnostics (hold D at start-up) confirms it.")

def quiet_nags():
    if OS != "Windows": return
    ver = ps("(Get-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion').DisplayVersion").strip()
    prod = "Windows 11" if "Windows 11" in ps("(Get-CimInstance Win32_OperatingSystem).Caption") else "Windows 10"
    say(f"  Upgrade pop-ups: keep {prod} {ver} (security fixes keep coming) instead of pushing an upgrade this machine can't handle.")
    if MODE != "auto" or not ver: return
    k = "HKLM:\\SOFTWARE\\Policies\\Microsoft\\Windows\\WindowsUpdate"
    old = ps(f"Get-ItemProperty '{k}' -ErrorAction SilentlyContinue | ConvertTo-Json")
    ps(f"New-Item -Path '{k}' -Force | Out-Null; Set-ItemProperty '{k}' TargetReleaseVersion 1 -Type DWord; "
       f"Set-ItemProperty '{k}' ProductVersion '{prod}'; Set-ItemProperty '{k}' TargetReleaseVersionInfo '{ver}'")
    remember("win-nags", old); fixed(f"Windows stays on {prod} {ver}; upgrade offers stop (undo lifts it)")

def calm_hog(name):
    say(f"  {name} is hogging the processor: lowering its priority so everything else stays responsive.")
    if MODE != "auto": return
    if OS == "Windows": ps(f"Get-Process -Name '{name}' -ErrorAction SilentlyContinue | ForEach-Object {{ $_.PriorityClass = 'BelowNormal' }}")
    else:
        for pid in run(["pgrep", "-x", name]).stdout.split(): run(["renice", "+10", "-p", pid])
    fixed(f"{name} now runs at low priority (until it's restarted)")

# ---------------- undo ----------------
def undo():
    if not os.path.isfile(LOG): say("Nothing to undo."); return 0
    for a in reversed(json.load(open(LOG))):
        k, d = a["kind"], a["data"]
        try:
            if k == "cpu-linux":
                for p, v in d.items(): open(p + "/scaling_max_freq", "w").write(v)
            elif k == "cpu-mac": run(["pmset", "-a", "lowpowermode", d])
            elif k == "cpu-win":
                for side in ("/setacvalueindex", "/setdcvalueindex"): run(["powercfg", side, "SCHEME_CURRENT", "SUB_PROCESSOR", "PROCTHROTTLEMAX", "100"])
                run(["powercfg", "/setactive", "SCHEME_CURRENT"])
            elif k == "win-hibernate": run(["powercfg", "/h", "on"])
            elif k == "mac-hibernate": run(["pmset", "-a", "hibernatemode", d])
            elif k == "linux-activerepair": run(["bash", os.path.join(HERE, "activerepair.sh"), "off"], 300)
            elif k == "win-nags": ps("Remove-ItemProperty 'HKLM:\\SOFTWARE\\Policies\\Microsoft\\Windows\\WindowsUpdate' -Name TargetReleaseVersion,ProductVersion,TargetReleaseVersionInfo -ErrorAction SilentlyContinue")
            fixed(f"put back: {k}")
        except Exception: say(f"  couldn't put back {k}; see {LOG}")
    os.rename(LOG, LOG + time.strftime(".undone-%Y%m%d-%H%M%S")); return 0

def main(a):
    if a and a[0] == "undo": return undo()
    say("Life support: finding what's wearing this computer out, then buying it time.")
    f = assess()
    say("[2/2] Measures" + ("" if MODE == "auto" else " (Check only: nothing is changed; Fix applies them)"))
    if f["heat"]: cap_cpu()
    if f["disk"]: save_disk()
    if f["ram"]: ram_help()
    quiet_nags()
    if f["hog"]: calm_hog(f["hog"][0][0])
    if not (f["heat"] or f["disk"] or f["ram"] or f["hog"]): say("  No life-threatening problems found. Everyday tune-ups: More tools > Slow computer doctor / Everyday fixes.")
    say("  Junk and fake 'cleaner' software: run More tools > Scam and spying check and Everyday fixes.")
    return 0

if __name__ == "__main__":
    try: sys.exit(main(sys.argv[1:]))
    except Exception: say("Life support hit something unexpected and stopped; anything already applied can be undone."); sys.exit(2)
