#!/usr/bin/env python3
"""Unbrick "Stretch the memory": makes the memory (RAM) this computer has hold more, by compressing what programs aren't
using right now. Mac, Linux, Windows.

  python3 morememory.py         MODE=scan looks; MODE=auto switches compression on
  python3 morememory.py undo    puts it back

It can't add memory, and it never pretends to: the computer still reports its real size. What changes is how much fits.
  Linux    sets up zram: a compressed store in memory, tried before the slow disk (unbrick-zram.sh, kept on after restarts)
  Windows  compression is built in; some "speed-up" tools switch it off, and Fix switches it back on
  Mac      compression is built in and always on: this shows how well it's doing
"""
import glob, os, re, shutil, sys
import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # Windows' small Python does not look beside the script
from doctorkit import *
from slowpc import this_pc

HELPER, UNIT = "/usr/local/sbin/unbrick-zram", "/etc/systemd/system/unbrick-zram.service"
UNIT_TEXT = """[Unit]
Description=Unbrick compressed memory
After=local-fs.target
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=%s start
ExecStop=%s stop
[Install]
WantedBy=multi-user.target
""" % (HELPER, HELPER)

def gb(b): return f"{b / 2**30:.1f} GB" if b >= 2**30 else f"{b / 2**20:.0f} MB"   # the way memory is sold: 16 GB is 16 * 2**30
NEXT = []      # the best next step, when it isn't about closing programs
FREE = [None]  # the share of memory that's free, if the computer says
def read(p):
    try:
        with open(p) as f: return f.read()
    except OSError: return ""

def stretch(before, after):
    """'held 3.0 GB in 1.0 GB' in plain words, or None if there isn't enough to judge."""
    if after < 20e6 or before <= after: return None
    return f"right now {gb(before)} of programs' data is squeezed into {gb(after)}: {gb(before - after)} of extra room"

# ---------------- Linux ----------------
def meminfo(k): return int((re.search(k + r":\s+(\d+)", read("/proc/meminfo")) or [0, 0])[1]) * 1024
def zram_stats():
    """(data held, memory it takes) over every compressed store in use as swap."""
    a = b = 0
    for n in re.findall(r"^/dev/(zram\d+)", read("/proc/swaps"), re.M):
        s = read(f"/sys/block/{n}/mm_stat").split()
        if len(s) > 2: a += int(s[0]); b += int(s[2])
    return a, b
def systemd(): return os.path.isdir("/run/systemd/system")
def helper(*a):
    r = subprocess.run(["sh", os.path.join(HERE, "unbrick-zram.sh"), *a], capture_output=True, text=True, errors="replace"); return r.returncode, r.stdout.strip()

def linux():
    total = meminfo("MemTotal"); say(f"  memory: {gb(total)}")
    if total and meminfo("MemAvailable"): FREE[0] = meminfo("MemAvailable") / total
    a, b = zram_stats(); on = bool(re.search(r"^/dev/zram", read("/proc/swaps"), re.M)); zswap = read("/sys/module/zswap/parameters/enabled").strip() == "Y"
    if zswap and not on and len(read("/proc/swaps").splitlines()) < 2:
        say("  Memory compression (zswap) is switched on, but it only works with a swap file and this computer has none, so it does nothing yet."); NEXT.append("nothing here needs Unbrick."); return 0
    if on or zswap:
        ok("compressed memory is already on" + ("" if on else " (zswap)")); s = stretch(a, b)
        if s: ok(s)
        return 0
    probe = shutil.which("modprobe") or shutil.which("modprobe", path="/usr/sbin:/sbin")   # not on an ordinary Debian user's PATH
    can = os.path.isdir("/sys/class/zram-control") or (probe and subprocess.run([probe, "-n", "zram"], capture_output=True).returncode == 0)
    if not can:
        say("  This Linux has no compressed-memory support (zram), so nothing can be changed here."); return 0
    problem("memory compression is off, so " + ("a full memory spills onto the much slower disk" if len(read("/proc/swaps").splitlines()) > 1 else "programs get shut down when memory fills up"), f"Fix sets aside room to squeeze up to {gb(total)} of idle data into at most {gb(total / 2)}.")
    if not wants_fix(): NEXT.append("press Fix to switch memory compression on." + (" Memory isn't short right now, so it helps when it next fills up." if roomy() else "")); return 0
    if os.geteuid() != 0: NEXT.append("open Unbrick with admin rights and press Fix again: this needs them."); return 2
    rc, why = helper("start")
    if rc: say(f"  Couldn't switch it on: {why}."); return 2
    if systemd() and not os.environ.get("UNBRICK_RESCUE"):
        try:
            shutil.copyfile(os.path.join(HERE, "unbrick-zram.sh"), HELPER); os.chmod(HELPER, 0o755)
            with open(UNIT, "w") as f: f.write(UNIT_TEXT)
            keep = all(subprocess.run(["systemctl", *c], capture_output=True).returncode == 0 for c in (["daemon-reload"], ["enable", "--now", "unbrick-zram.service"]))
        except OSError: keep = False
        fixed("compressed memory is on" + (", and stays on after a restart" if keep else " until the next restart (it couldn't be made permanent)"))
    else: fixed("compressed memory is on until the next restart")
    say("  How much more fits depends on the programs: text and web pages squeeze well, photos and video hardly at all.")
    NEXT.append("memory compression is on, so more fits before the computer slows down. Undo switches it off.")
    return 0

def linux_undo():
    if os.geteuid() != 0: say("  This needs admin rights. Open Unbrick with admin rights and press Undo again."); return 2
    was = os.path.exists(UNIT) or helper("status")[1] == "on"
    if not was: say("  Nothing to undo: Unbrick hasn't changed the memory settings here."); return 0
    rc, why = helper("stop")
    if rc: say(f"  Couldn't switch it off: {why}."); return 2
    if os.path.exists(UNIT): subprocess.run(["systemctl", "disable", "--now", "unbrick-zram.service"], capture_output=True)
    gone = [p for p in (UNIT, HELPER) if os.path.exists(p)]
    for p in gone: os.remove(p)
    if gone: subprocess.run(["systemctl", "daemon-reload"], capture_output=True)
    fixed("compressed memory is off and the old settings are back"); return 0

# ---------------- Mac ----------------
def mac_stats(text):
    page = int((re.search(r"page size of (\d+)", text) or [0, 4096])[1]); g = lambda k: int((re.search(re.escape(k) + r":\s+(\d+)", text) or [0, 0])[1]) * page
    return g("Pages stored in compressor"), g("Pages occupied by compressor")
def mac():
    say(f"  memory: {gb(int(run(['sysctl', '-n', 'hw.memsize']).strip() or 0))}")
    level = run(["sysctl", "-n", "kern.memorystatus_level"]).strip()   # percent free, what Apple's memory_pressure shows
    if level.isdigit(): FREE[0] = int(level) / 100
    ok("macOS compresses memory by itself, all the time; there's nothing to switch on")
    s = stretch(*mac_stats(run(["vm_stat"])))
    if s: ok(s)
    m = re.search(r"used = ([\d.]+)M", run(["sysctl", "-n", "vm.swapusage"]).replace(",", "."))
    if m and float(m.group(1)) > 2000: problem(f"{float(m.group(1)) / 1000:.1f} GB has still spilled onto the disk", "close what you don't need (list below), or restart the Mac to clear it."); FREE[0] = None
    return 0

# ---------------- Windows ----------------
STATE = """$o = Get-CimInstance Win32_OperatingSystem; $m = try { [string](Get-MMAgent -ErrorAction Stop).MemoryCompression } catch { '' }
[pscustomobject]@{ total = $o.TotalVisibleMemorySize; free = $o.FreePhysicalMemory; on = $m; sysmain = [string](Get-Service SysMain -ErrorAction SilentlyContinue).StartType; pagefile = @(Get-CimInstance Win32_PageFileUsage).Count }"""   # one question: starting PowerShell is the slow part
def windows():
    j = (ps_json(STATE) or [{}])[0]; total = int(j.get("total") or 0) * 1024; say(f"  memory: {gb(total) if total else 'unknown'}")
    if total and j.get("free"): FREE[0] = int(j["free"]) * 1024 / total
    state = str(j.get("on") or "").lower(); off = str(j.get("sysmain") or "").lower() == "disabled"
    if state not in ("true", "false"):
        if not off: say("  Windows wouldn't say whether memory compression is on, so it was left alone."); return 2
        problem("Windows can't compress memory: the service that does it, SysMain, is switched off (some 'speed-up' tools do this)", "press Start, type services, open SysMain, set Startup type to Automatic, press Start and OK, then press Fix here.")
        NEXT.append("switch the SysMain service back on, as above."); return 0
    if state == "true": ok("memory compression is on in Windows")
    else:
        problem("memory compression is switched off in Windows (some 'speed-up' tools do this)", "Fix switches it back on.")
        if wants_fix():
            try: save_undo(undo_name(), ["windows-compression"] + (["sysmain-disabled"] if off else []))   # first: no way back, no change. (Windows switches SysMain on with it)
            except OSError: say("  The notes Undo needs couldn't be saved on the stick (is it full or write-protected?), so nothing was changed."); return 2
            ps("Enable-MMAgent -MemoryCompression")
            if ps("(Get-MMAgent).MemoryCompression").strip().lower() == "true":
                fixed("memory compression is back on"); NEXT.append("restart Windows to finish.")
            else: save_undo(undo_name(), []); say("  Windows refused. " + ("The SysMain service is switched off: press Start, type services, open it, set Startup type to Automatic, restart, and try again." if off else "Restart Windows, open Unbrick as administrator and try again.")); return 2
        else: NEXT.append("press Fix to switch memory compression back on.")
    if total and j.get("pagefile") == 0:
        problem("Windows has no page file, so programs crash when memory fills up", "press Start, type 'advanced system settings', then Performance > Settings > Advanced > Change, and tick 'Automatically manage'.")
        if not NEXT: NEXT.append("let Windows manage its page file, as above.")
    return 0
def undo_name(): return "-".join(filter(None, ("morememory", this_pc())))   # one record per computer: the stick moves between them
def windows_undo():
    un = undo_name(); un = un if load_undo(un) else "morememory"   # "morememory": saved by older versions
    if "windows-compression" not in load_undo(un): say("  Nothing to undo: Unbrick hasn't changed the memory settings here."); return 0
    ps("Disable-MMAgent -MemoryCompression")
    if ps("(Get-MMAgent).MemoryCompression").strip().lower() != "false": say("  Windows refused; nothing changed."); return 2
    if "sysmain-disabled" in load_undo(un) and ps("Stop-Service SysMain -Force -ErrorAction SilentlyContinue; Set-Service SysMain -StartupType Disabled; [string](Get-Service SysMain).StartType").strip().lower() != "disabled":
        say("  WARNING: memory compression is off again, but Windows left its service, SysMain, switched on. Press Undo again as administrator."); return 2
    save_undo(un, []); fixed("memory compression is off again, as it was; restart Windows to finish"); return 0

# ---------------- what's using it ----------------
# parts of the system itself: closing them isn't an option, so they aren't suggested
CORE = re.compile(r"^(kernel_task|launchd|windowserver|loginwindow|finder|dock|mds(_stores)?|systemd.*|xorg|xwayland|gnome-shell|plasmashell|kwin.*|svchost|system|registry|memory compression|secure system|idle|dwm|explorer|csrss|lsass|services|"
                  r"wininit|winlogon|msmpeng|searchindexer|searchhost|startmenuexperiencehost|shellexperiencehost|vmmem.*|dockerd|containerd|python[\d.]*|unbrick)$", re.I)
NAMES = {"chrome": "Chrome", "google chrome": "Chrome", "msedge": "Edge", "microsoft edge": "Edge", "firefox": "Firefox", "firefox-bin": "Firefox", "web content": "Firefox", "isolated web co": "Firefox", "webextensions": "Firefox",
         "com.apple.webkit.webcontent": "Web pages (Safari and others)", "safari": "Safari", "winword": "Word", "excel": "Excel", "powerpnt": "PowerPoint", "outlook": "Outlook", "olk": "Outlook", "ms-teams": "Teams"}
def linux_use():
    """[(program, memory only it holds)]. Adding up "ps" counts what a browser's many parts share again for each of them."""
    for p in glob.glob("/proc/[0-9]*/status"):
        t = read(p); n, m = re.search(r"^Name:\s+(.+)", t, re.M), re.search(r"^RssAnon:\s+(\d+)", t, re.M)
        if n and m: yield n[1], int(m[1]) * 1024
def biggest():
    use = {}
    if OS == "Windows": rows = [(p.get("ProcessName") or "?", min(int(p.get("WorkingSet64") or 0), int(p.get("PrivateMemorySize64") or 0))) for p in ps_json("Get-Process | Select-Object ProcessName,WorkingSet64,PrivateMemorySize64")]
    elif OS == "Linux": rows = linux_use()
    else: rows = [(os.path.basename(m.group(2).strip()), int(m.group(1)) * 1024) for m in (re.match(r"\s*(\d+)\s+(.+)", l) for l in run(["ps", "-A", "-o", "rss=,comm="]).splitlines()) if m]
    for n, b in rows:
        n = re.sub(r"( Helper.*|\.exe)$", "", n); n = NAMES.get(n.lower(), n)
        if not CORE.match(n): use[n] = use.get(n, 0) + b
    return [x for x in sorted(use.items(), key=lambda x: -x[1])[:5] if x[1] >= 100 * 2**20]
def roomy(): return FREE[0] is not None and FREE[0] > 0.4

def main(a):
    if a[:1] == ["undo"]:
        say("Stretch the memory: putting it back"); return {"Linux": linux_undo, "Windows": windows_undo}.get(OS, lambda: say("  Nothing to undo on a Mac.") or 0)()
    header("memory stretcher"); say("[1/2] Memory compression"); NEXT.clear(); FREE[0] = None
    how("data that programs aren't using right now is squeezed and kept in memory, so more fits. No memory is added.")
    rc = {"Linux": linux, "Darwin": mac, "Windows": windows}[OS]()
    say("[2/2] Which programs use the most memory"); top = biggest()
    for n, b in top: say(f"  - {n}: about {gb(b)}")
    if not top: say("  Nothing big is open.")
    if any(n in ("Chrome", "Edge") for n, _ in top): say("  Chrome's Memory Saver (Settings > Performance) puts unused tabs to sleep. Edge does this by itself.")
    say(""); say("Summary: " + (NEXT[0] if NEXT else "this wasn't finished; the lines above say why." if rc else "memory isn't short right now, so there's nothing to do." if roomy() else f"to free memory now, close {top[0][0]} (about {gb(top[0][1])})." if top else "nothing here needs fixing."))
    return rc

if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")   # a program name Windows can't print must not stop the tool
    sys.exit(main(sys.argv[1:]))
