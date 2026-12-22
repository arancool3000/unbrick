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
import os, re, shutil, sys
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

def gb(b): return f"{b / 1e9:.1f} GB"
def read(p):
    try:
        with open(p) as f: return f.read()
    except OSError: return ""

def stretch(before, after):
    """'held 3.0 GB in 1.0 GB' in plain words, or None if there isn't enough to judge."""
    if after < 20e6 or before <= after: return None
    return f"right now {gb(before)} of programs' data is squeezed into {gb(after)}: {gb(before - after)} of extra room"

# ---------------- Linux ----------------
def mem_total(): return int(re.search(r"MemTotal:\s+(\d+)", read("/proc/meminfo")).group(1)) * 1024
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
    total = mem_total(); say(f"  memory fitted: {gb(total)}")
    a, b = zram_stats(); on = bool(re.search(r"^/dev/zram", read("/proc/swaps"), re.M)); zswap = read("/sys/module/zswap/parameters/enabled").strip() == "Y"
    if zswap and not on and len(read("/proc/swaps").splitlines()) < 2:
        say("  Memory compression (zswap) is switched on, but it only works with a swap file and this computer has none, so it does nothing yet."); return 0
    if on or zswap:
        ok("compressed memory is already on" + ("" if on else " (zswap)")); s = stretch(a, b)
        if s: ok(s)
        return 0
    can = os.path.isdir("/sys/class/zram-control") or (shutil.which("modprobe") and subprocess.run(["modprobe", "-n", "zram"], capture_output=True).returncode == 0)
    if not can:
        say("  This Linux has no compressed-memory support (zram), so nothing can be changed here."); return 0
    problem("memory compression is off, so a full memory spills onto the slow disk", f"Fix sets aside room to squeeze up to {gb(total)} of idle data into at most {gb(total / 2)}.")
    if not wants_fix(): return 0
    if os.geteuid() != 0: say("  This needs admin rights. Open Unbrick with admin rights and press Fix again."); return 2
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
    return 0

def linux_undo():
    if os.geteuid() != 0: say("  This needs admin rights. Open Unbrick with admin rights and press Undo again."); return 2
    was = os.path.exists(UNIT) or helper("status")[1] == "on"
    if not was: say("  Nothing to undo: Unbrick hasn't changed the memory settings here."); return 0
    rc, why = helper("stop")
    if rc: say(f"  Couldn't switch it off: {why}."); return 2
    if os.path.exists(UNIT):
        subprocess.run(["systemctl", "disable", "--now", "unbrick-zram.service"], capture_output=True)
        for p in (UNIT, HELPER):
            if os.path.exists(p): os.remove(p)
        subprocess.run(["systemctl", "daemon-reload"], capture_output=True)
    fixed("compressed memory is off and the old settings are back"); return 0

# ---------------- Mac ----------------
def mac_stats(text):
    page = int((re.search(r"page size of (\d+)", text) or [0, 4096])[1]); g = lambda k: int((re.search(re.escape(k) + r":\s+(\d+)", text) or [0, 0])[1]) * page
    return g("Pages stored in compressor"), g("Pages occupied by compressor")
def mac():
    say(f"  memory fitted: {gb(int(run(['sysctl', '-n', 'hw.memsize']).strip() or 0))}")
    ok("macOS compresses memory by itself, all the time; there's nothing to switch on")
    s = stretch(*mac_stats(run(["vm_stat"])))
    if s: ok(s)
    m = re.search(r"used = ([\d.]+)M", run(["sysctl", "-n", "vm.swapusage"]).replace(",", "."))
    if m and float(m.group(1)) > 2000: problem(f"{float(m.group(1)) / 1000:.1f} GB has still spilled onto the disk", "close what you don't need (list below), or restart the Mac to clear it.")
    return 0

# ---------------- Windows ----------------
def windows():
    j = ps_json("Get-CimInstance Win32_OperatingSystem | Select-Object TotalVisibleMemorySize"); say(f"  memory fitted: {gb(int(j[0]['TotalVisibleMemorySize']) * 1024) if j else 'unknown'}")
    state = ps("(Get-MMAgent).MemoryCompression").strip().lower()
    if state not in ("true", "false"): say("  Windows wouldn't say whether memory compression is on, so it was left alone."); return 2
    if state == "true": ok("Windows is already compressing memory")
    else:
        problem("memory compression is switched off in Windows (some 'speed-up' tools do this)", "Fix switches it back on.")
        if wants_fix():
            ps("Enable-MMAgent -MemoryCompression")
            if ps("(Get-MMAgent).MemoryCompression").strip().lower() == "true":
                save_undo(undo_name(), ["windows-compression"]); fixed("memory compression is back on; restart Windows to finish")
            else: say("  Windows refused. Check the 'SysMain' service isn't disabled (press Start, type services), restart, and try again."); return 2
    if j and not ps_json("Get-CimInstance Win32_PageFileUsage | Select-Object Name"):
        problem("Windows has no page file, so programs crash when memory fills up", "press Start, type 'advanced system settings', then Performance > Settings > Advanced > Change, and tick 'Automatically manage'.")
    return 0
def undo_name(): return "-".join(filter(None, ("morememory", this_pc())))   # one record per computer: the stick moves between them
def windows_undo():
    un = undo_name(); un = un if load_undo(un) else "morememory"   # "morememory": saved by older versions
    if "windows-compression" not in load_undo(un): say("  Nothing to undo: Unbrick hasn't changed the memory settings here."); return 0
    ps("Disable-MMAgent -MemoryCompression")
    if ps("(Get-MMAgent).MemoryCompression").strip().lower() != "false": say("  Windows refused; nothing changed."); return 2
    save_undo(un, []); fixed("memory compression is off again, as it was; restart Windows to finish"); return 0

# ---------------- what's using it ----------------
def biggest():
    use = {}
    if OS == "Windows": rows = [(p.get("ProcessName") or "?", int(p.get("WorkingSet64") or 0)) for p in ps_json("Get-Process | Select-Object ProcessName,WorkingSet64")]
    else: rows = [(os.path.basename(m.group(2).strip()), int(m.group(1)) * 1024) for m in (re.match(r"\s*(\d+)\s+(.+)", l) for l in run(["ps", "-A", "-o", "rss=,comm="]).splitlines()) if m]
    for n, b in rows:
        n = re.sub(r"( Helper.*|\.exe)$", "", n); use[n] = use.get(n, 0) + b
    return sorted(use.items(), key=lambda x: -x[1])[:5]

def main(a):
    if a[:1] == ["undo"]:
        say("Stretch the memory: putting it back"); return {"Linux": linux_undo, "Windows": windows_undo}.get(OS, lambda: say("  Nothing to undo on a Mac.") or 0)()
    header("memory stretcher"); say("[1/2] Memory compression")
    how("data that programs aren't using right now is squeezed and kept in memory, so more fits. No memory is added.")
    rc = {"Linux": linux, "Darwin": mac, "Windows": windows}[OS]()
    say("[2/2] Biggest users of memory (closing one frees the most)")
    for n, b in biggest(): say(f"    {n}: about {gb(b)}")
    say("  Browsers: turn on Memory Saver (Chrome, Edge: Settings > Performance), which puts unused tabs to sleep.")
    return rc

if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")   # a program name Windows can't print must not stop the tool
    sys.exit(main(sys.argv[1:]))
