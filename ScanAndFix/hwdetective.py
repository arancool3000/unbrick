#!/usr/bin/env python3
"""Unbrick hardware detective: reads the computer's own sensors and logs and turns them into plain findings
like "memory stick 2 is faulty" or "this charger is too weak". Mac, Linux, Raspberry Pi, Windows.

Each step is one kind of evidence the computer already keeps about itself:
  1 memory     errors the memory chips reported (Linux EDAC counters, machine-check logs, rasdaemon;
               Windows WHEA events and Memory Diagnostic results; Mac panic reports that blame memory)
  2 slots      which memory sticks are fitted, in which slot (dmidecode / Win32_PhysicalMemory / system_profiler)
  3 disks      the disks' own health reports (SMART), via diskguard.py
  4 heat       temperatures, fans and slow-downs from heat or weak power (thermal zones, hwmon, Pi vcgencmd,
               pmset -g therm, MSAcpi_ThermalZoneTemperature)
  5 battery    how much of its original capacity the battery still holds, its cycle count and cell voltages
  6 charger    how many watts the charger gives compared with what this computer needs
  7 USB        ports that cut power because a device drew too much (over-current)
  8 power loss unexpected shutdowns (Mac "Previous shutdown cause", Windows Kernel-Power 41, Linux journal)

Nothing here writes to the computer. MODE=scan and MODE=auto both only read; hardware faults are fixed with a
screwdriver, so each finding says what to replace or try. A plain summary is printed; details go to a log.
Exit 0 nothing wrong, 1 something worth knowing, 3 a part is failing.

For tests: HWD_ROOT=<dir> reads /sys, /proc and log files under that folder instead of /, HWD_FAKE=<dir> answers
commands from <dir>/cmd/<command_words_joined_by_underscores> files, HWD_OS=Linux|Darwin|Windows picks the code path.
"""
import os, sys, re, glob, json, time, shutil, platform, subprocess, tempfile, threading

OS = os.environ.get("HWD_OS") or platform.system()
MODE = (os.environ.get("MODE") or "scan").lower()
ROOT = os.environ.get("HWD_ROOT") or ""
FAKE = os.environ.get("HWD_FAKE") or ""
HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
LOG = []
FIND = []     # (level, what, todo)   level: "bad" / "warn" / "info"

# the steps mostly wait for the computer to answer, so they all ask at once; each keeps its lines, and they are shown in order
ME = threading.local()
def say(s=""):
    b = getattr(ME, "lines", None)
    print(s, flush=True) if b is None else b.append(s)
def log(s): LOG.append(str(s))
def P(p): return ROOT + p if ROOT else p

def run(cmd, t=30):
    if FAKE:
        key = re.sub(r"[^A-Za-z0-9]+", "_", " ".join(cmd)).strip("_")[:120]
        f = os.path.join(FAKE, "cmd", key)
        log(f"fake run {key}: {'found' if os.path.isfile(f) else 'missing'}")
        try:
            with open(f, errors="replace") as h: return h.read()
        except OSError: return ""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace")
        log(f"run {' '.join(cmd)[:120]} -> rc {r.returncode}, {len(r.stdout)} chars")
        return r.stdout
    except Exception as e:
        log(f"run {' '.join(cmd)[:120]} failed: {type(e).__name__}"); return ""

def have(name):
    if FAKE: return any(os.path.basename(f).startswith(name) for f in glob.glob(os.path.join(FAKE, "cmd", "*")))
    return bool(shutil.which(name))

def ps(script, t=60):
    return run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], t)

def ps_json(script, t=60):
    try:
        j = json.loads(ps(script, t) or "null")
    except ValueError: return []
    return j if isinstance(j, list) else ([j] if j else [])

def rd(path, default=""):
    try:
        with open(path, errors="replace") as h: return h.read().strip()
    except OSError: return default

def num(path):
    try: return int(rd(path, "x"))
    except ValueError: return None

def finds(): return getattr(ME, "find", FIND)
def bad(what, todo): finds().append(("bad", what, todo)); say(f"  PROBLEM: {what}"); say(f"     What to do: {todo}")
def warn(what, todo): finds().append(("warn", what, todo)); say(f"  WORTH KNOWING: {what}"); say(f"     What to do: {todo}")
def ok(s): say(f"  ok: {s}")
UNREAD = []
def cant(what, s): getattr(ME, "unread", UNREAD).append(what); say(f"  NOT CHECKED: {s}")
def how(s): log(f"(How it works: {s})")          # in the details file: on the screen it buried the answers

def is_admin():
    if OS == "Windows" or FAKE: return True
    try: return os.geteuid() == 0
    except AttributeError: return True

_KL = threading.Lock()
def kernel_log():
    """The kernel's recent messages: journal for this and earlier boots, else dmesg, else the old log files."""
    with _KL: return _kernel_log()
def _kernel_log():
    if not hasattr(kernel_log, "c"):
        t = run(["journalctl", "-k", "--no-pager", "-o", "short", "--since", "-30d"], 60)
        if not t.strip(): t = run(["dmesg"])
        for f in ("/var/log/kern.log", "/var/log/messages", "/var/log/syslog"):
            if not t.strip(): t = rd(P(f))
        kernel_log.c = t
    return kernel_log.c

# ============================================================ 1 memory errors
def memory_errors():
    if OS == "Linux":
        how("memory with error checking (ECC) counts every flipped bit it caught; Linux keeps those counts per stick in /sys/devices/system/edac.")
        mcs = sorted(glob.glob(P("/sys/devices/system/edac/mc/mc*")))
        found = False
        for mc in mcs:
            sticks = []
            for d in sorted(glob.glob(mc + "/dimm*")) + sorted(glob.glob(mc + "/rank*")):
                ce, ue = num(d + "/dimm_ce_count"), num(d + "/dimm_ue_count")
                label = rd(d + "/dimm_label") or rd(d + "/dimm_location") or os.path.basename(d)
                sticks.append((label, ce or 0, ue or 0))
            for cs in sorted(glob.glob(mc + "/csrow*")):
                for ch in sorted(glob.glob(cs + "/ch*_ce_count")):
                    n = os.path.basename(ch).split("_")[0]
                    label = rd(f"{cs}/{n}_dimm_label") or f"{os.path.basename(cs)} {n}"
                    if not any(s[0] == label for s in sticks): sticks.append((label, num(ch) or 0, 0))
            if not sticks: sticks = [(os.path.basename(mc), num(mc + "/ce_count") or 0, num(mc + "/ue_count") or 0)]
            lost = (num(mc + "/ue_count") or 0) - sum(x[2] for x in sticks)
            if lost > 0: sticks.append((f"{os.path.basename(mc)} (stick not named)", 0, lost))
            for label, ce, ue in sticks:
                log(f"EDAC {mc}: {label} ce={ce} ue={ue}")
                if ue:
                    found = True
                    bad(f"memory stick '{label}' had {ue} error(s) it could NOT correct. That stick is faulty.",
                        f"replace the memory stick in '{label}'. Until then, expect crashes and damaged files.")
                elif ce >= 10:
                    found = True
                    bad(f"memory stick '{label}' corrected {ce} errors. A healthy stick has none; it is wearing out.",
                        f"replace the memory stick in '{label}' soon; reseat it first (take it out, blow out the slot, put it back).")
                elif ce:
                    found = True
                    warn(f"memory stick '{label}' corrected {ce} error(s). A few can be cosmic rays; a growing number means a faulty stick.",
                         "run this again in a week; if the number grows, replace that stick.")
        if have("ras-mc-ctl"):
            o = run(["ras-mc-ctl", "--summary"])
            log("rasdaemon:\n" + o)
            m = re.findall(r"^\s*(.+?)\s+errors:\s+(\d+)", o, re.M | re.I)
            for what, n in m:
                if int(n) and not found:
                    found = True
                    warn(f"the hardware error recorder (rasdaemon) logged {n} '{what.strip()}' errors.", "run 'sudo ras-mc-ctl --errors' to see which part; a memory stick named there should be replaced.")
        kl = kernel_log()
        mce = [l for l in kl.splitlines() if re.search(r"Machine check|mce: \[Hardware Error\]|\[Hardware Error\]|EDAC .*\b\d+ (CE|UE)\b|Memory failure:|uncorrect\w+ .*(memory|DIMM|ECC)", l, re.I)]
        log("kernel hardware-error lines:\n" + "\n".join(mce[-40:]))
        if mce:
            mem = [l for l in mce if re.search(r"\bmemory\b|DIMM|EDAC", l, re.I)]
            if mem and not found:
                found = True
                bad(f"the processor reported {len(mce)} hardware error(s) ('machine checks'), {len(mem)} of them pointing at memory.",
                    "test the memory (memtest86+ from the stick, at least one full pass); replace any stick it flags. Reseating sticks often helps.")
            elif not found:
                found = True
                warn(f"the processor reported {len(mce)} hardware error(s) ('machine checks') in the system log.",
                     "these can come from memory, the processor or overheating; test memory with memtest86+ and check step 4 (heat).")
        if not found and not mcs and not kl.strip(): cant("memory errors", "the system log can't be read here (it may need administrator rights)")
        elif not found: ok("no memory errors on record" + ("" if mcs else " (most memory doesn't count its own errors, so only a memory test can prove it's good)"))
        return
    if OS == "Windows":
        how("Windows writes a 'WHEA' event every time the hardware reports an error it caught (memory, processor, PCIe).")
        rows = ps_json(r"$ErrorActionPreference='SilentlyContinue'; Get-WinEvent -FilterHashtable @{LogName='System';ProviderName='Microsoft-Windows-WHEA-Logger';Id=17,18,19,47} -MaxEvents 200 | ForEach-Object { [pscustomobject]@{Id=$_.Id;T=$_.TimeCreated.ToString('yyyy-MM-dd');M=($_.Message -split [char]10)[0..6] -join ' '} } | ConvertTo-Json -Compress")
        log("WHEA: " + json.dumps(rows)[:4000])
        n = {i: sum(1 for r in rows if isinstance(r, dict) and r.get("Id") == i) for i in (17, 18, 19, 47)}
        memmsg = [r for r in rows if isinstance(r, dict) and re.search(r"memory|DIMM", str(r.get("M")), re.I)]
        if n[18]: bad(f"Windows recorded {n[18]} fatal hardware error(s) (WHEA event 18) - the kind that causes blue screens.", "clean the fan and vents and undo any overclocking, then test the memory: search the Start menu for Windows Memory Diagnostic. The details file names the part.")
        if n[47] or memmsg: warn(f"Windows corrected {n[47] or len(memmsg)} memory error(s) (WHEA event 47).", "test the memory with Windows Memory Diagnostic (search 'mdsched'), then replace any faulty stick.")
        if n[17] or n[19]: warn(f"Windows corrected {n[17] + n[19]} hardware error(s) on the PCIe bus or processor (WHEA 17/19).", "often a loose graphics card or power-saving glitch; reseat cards, update the BIOS and chipset drivers.")
        md = ps_json(r"$ErrorActionPreference='SilentlyContinue'; Get-WinEvent -FilterHashtable @{LogName='System';ProviderName='Microsoft-Windows-MemoryDiagnostics-Results'} -MaxEvents 5 | ForEach-Object { [pscustomobject]@{Id=$_.Id;T=$_.TimeCreated.ToString('yyyy-MM-dd')} } | ConvertTo-Json -Compress")
        log("MemoryDiagnostics: " + json.dumps(md))
        if md and isinstance(md[0], dict):   # event 1101/1201 = no errors found, 1102/1202 = errors found
            if md[0].get("Id") in (1102, 1202): bad(f"Windows Memory Diagnostic found errors on {md[0].get('T')}.", "a memory stick is faulty. Take one stick out at a time and test again to find which.")
            else: ok(f"the last Windows Memory Diagnostic ({md[0].get('T')}) found no errors")
        if not any(n.values()) and not memmsg: ok("no hardware errors in the Windows log")
        return
    # Mac
    how("when a Mac crashes ('kernel panic') it writes a report; reports that mention memory or ECC point at the memory.")
    files = []
    for d in ("/Library/Logs/DiagnosticReports", "/Library/Logs/DiagnosticReports/Retired"):
        files += glob.glob(P(d) + "/*.panic") + glob.glob(P(d) + "/Kernel*.ips") + glob.glob(P(d) + "/panic-full*.ips")
    files = sorted(files, key=lambda f: os.path.getmtime(f), reverse=True)[:30]
    if files and not any(rd(f) for f in files): cant("crash reports", "there are crash reports, but they can't be read without administrator rights"); return
    mem, tot = [], 0
    for f in files:
        t = rd(f)[:200000]
        if '"bug_type":"210"' not in t.replace(" ", "") and "panic" not in t.lower(): continue
        tot += 1
        # only the reason at the top counts: further down come thousands of addresses and driver names, where 'ecc' or 'dcs' means nothing
        why = (re.search(r'"panicString"\s*:\s*"((?:[^"\\]|\\.)*)', t) or re.search(r"(panic\(.*)", t, re.S) or [0, ""])[1]
        why = re.split(r"Debugger message|Backtrace|Panicked task|Kernel Extensions", why)[0][:1000]
        if re.search(r"\bECC\b|\bDRAM\b|\bDCS\b|\bAMCC\d*\b|\buncorrectable\b.*\bmemory\b|\bmemory (controller |parity )?error|\bbad memory\b", why): mem.append(os.path.basename(f))
    log(f"panic reports {tot}; memory-related: {mem}")
    if mem: bad(f"{len(mem)} of the last {tot} crash reports point at the memory ({', '.join(mem[:3])}).",
                "on Macs with removable memory, reseat or replace it; on Apple-silicon Macs the memory is part of the chip, so book a repair (Apple Diagnostics: hold the power button at start-up, then Cmd-D).")
    elif tot: warn(f"this Mac crashed (kernel panic) {tot} time(s) recently; none of the reports blame memory.", "the 'what broke' tool reads the reports in detail; unplug USB devices and update macOS.")
    else: ok("no crash reports (kernel panics) on record")

# ============================================================ 2 memory slots
def memory_slots():
    how("the computer's firmware keeps a table of every memory slot and the stick in it; that's how a counted error becomes 'the stick in slot 2'.")
    sticks = []
    if OS == "Linux":
        o = run(["dmidecode", "-t", "17"]) if (is_admin() and have("dmidecode")) else ""
        for blk in o.split("Memory Device")[1:]:
            g = lambda k: (re.search(rf"^\s*{k}:\s*(.+)$", blk, re.M) or [None, ""])[1].strip()
            sz = g("Size")
            if not sz or "No Module" in sz: sticks.append((g("Locator") or g("Bank Locator"), "empty", "")); continue
            sticks.append((g("Locator") or g("Bank Locator"), sz, " ".join(x for x in (g("Type"), g("Speed"), g("Manufacturer"), g("Part Number")) if x and x not in ("Unknown", "Not Specified"))))
        if not o and not is_admin(): say("  (run as administrator to read the slot table)")
        if not o and os.path.exists(P("/proc/device-tree/model")):
            ok(f"{rd(P('/proc/device-tree/model')).strip(chr(0))}: memory is soldered to the board, no slots to check"); return
    elif OS == "Windows":
        for r in ps_json(r"Get-CimInstance Win32_PhysicalMemory | Select-Object DeviceLocator,BankLabel,Capacity,Speed,Manufacturer,PartNumber | ConvertTo-Json -Compress"):
            if isinstance(r, dict):
                gb = f"{int(r.get('Capacity') or 0) // 2**30} GB"
                told = lambda *k: " ".join(v for v in (str(r.get(x) or "").strip() for x in k) if v and not re.fullmatch(r"(?i)none|0|unknown|undefined|not specified|to be filled.*", v))      # makers leave these blank in odd ways
                sticks.append((told("BankLabel", "DeviceLocator") or "Memory", gb, " ".join(x for x in (f"{r['Speed']} MHz" if r.get("Speed") else "", told("Manufacturer", "PartNumber")) if x)))
    else:
        try: j = json.loads(run(["system_profiler", "SPMemoryDataType", "-json"], 60) or "{}")
        except ValueError: j = {}
        for top in j.get("SPMemoryDataType", []):
            items = top.get("_items") or []
            if not items:
                ok(f"{top.get('SPMemoryDataType') or top.get('dimm_size') or ''} {top.get('dimm_type') or ''} memory built into the chip (no slots)".replace("  ", " ")); return
            for it in items:
                st = it.get("dimm_status", "")
                sticks.append((it.get("_name", "?"), it.get("dimm_size", "?"), f"{it.get('dimm_type', '')} {it.get('dimm_speed', '')} {it.get('dimm_manufacturer', '')}".strip()))
                if st and st.lower() not in ("ok", "empty"):
                    bad(f"the Mac reports the memory in {it.get('_name')} as '{st}'.", "reseat that stick; if it still says so, replace it.")
    log("slots: " + json.dumps(sticks))
    if not sticks: say("  This computer doesn't say which memory sticks are fitted."); return
    for slot, sz, desc in sticks: say(f"  {slot}: {sz} {desc}".rstrip())
    fitted = [s for s in sticks if s[1] != "empty"]
    kinds = {re.sub(r"\s+", " ", s[2]) for s in fitted}
    if len(fitted) > 1 and len({s[1] for s in fitted}) > 1:
        say("  The memory sticks are different sizes. That's normal in many computers; only if it crashes, try with just the matching sticks fitted.")

# ============================================================ 3 disks
def disks():
    how("every modern disk keeps its own health counters (SMART): bad spots, wear, errors. diskguard reads and grades them.")
    dg = os.path.join(HERE, "diskguard.py")
    if FAKE:
        o = run(["diskguard", "check"])
    elif os.path.isfile(dg):
        try:
            o = subprocess.run([sys.executable, dg, "check", "--no-probe", "--json"], capture_output=True, text=True, timeout=600,
                               errors="replace", env=dict(os.environ, MODE="scan")).stdout
        except Exception: o = ""
    else: o = ""
    log("diskguard:\n" + o)
    st = {}
    for l in o.splitlines():
        if l.startswith("{"):
            try: st = json.loads(l)
            except ValueError: pass
    rows = [r for r in st.get("disks") or [] if isinstance(r, dict)]; read = [r for r in rows if r.get("grade") in ("healthy", "worn", "failing")]
    if len(read) < len(rows) or not rows: cant("disks", ("couldn't read the health of " + ", ".join(str(r.get("name")) for r in rows if r not in read) if rows else "couldn't read disk health here") + ". That isn't a bad sign, but keep a backup")
    if len(read) and all(r["grade"] == "healthy" for r in read): ok(f"{len(read)} disk(s) report good health")
    for r in read:
        why = (r.get("reasons") or [""])[0]; name = f"{r.get('name')} ({r.get('desc')})" + (f": {why}" if why else "")
        if r["grade"] == "failing": bad(f"a disk is failing: {name}.", "copy your files off first (the 'Copy my files off' tool), then replace the disk.")
        elif r["grade"] == "worn": warn(f"a disk is showing wear: {name}.", "keep a backup and plan to replace it.")
        elif r.get("cable"): warn(f"the connection to a disk keeps dropping out: {r.get('name')}.", "push its cable back in at both ends, or try another cable.")

# ============================================================ 4 heat, fans, throttling
PI_BITS = {0: "the power supply voltage is too low right now (under-voltage)", 1: "the processor speed is capped right now",
           2: "the processor is being slowed down (throttled) right now", 3: "the processor is at its soft temperature limit right now",
           16: "under-voltage has happened since start-up", 17: "the speed has been capped since start-up",
           18: "throttling has happened since start-up", 19: "the soft temperature limit was hit since start-up"}

def slowed_by_heat():
    """Linux: True (and reported) when heat really holds the processor back. The count only ever grows, and a healthy laptop
    adds short ones whenever it works hard, so the number alone proves nothing: it has to be happening now, or often."""
    def worst(name): return max((num(f) or 0 for f in glob.glob(P("/sys/devices/system/cpu/cpu*/thermal_throttle/") + name)), default=0)      # one core: a sum counts the same moment once per core
    n = worst("core_throttle_count")
    if not n: return False
    now = 0; last = n
    while now < 3:                                  # three seconds running is a processor being held back; no rise in the first ends it
        time.sleep(1); c = worst("core_throttle_count")
        if c <= last: break
        now += 1; last = c
    try: up = float(rd(P("/proc/uptime")).split()[0])
    except (ValueError, IndexError): up = 0
    timed = glob.glob(P("/sys/devices/system/cpu/cpu*/thermal_throttle/core_throttle_total_time_ms"))      # Linux 5.8 and later
    share = worst("core_throttle_total_time_ms") / 10 / up if up else 0; rate = last / max(up / 3600, 1) if up else 0
    log(f"throttle: {last} on the worst core, {share:.2f}% of {up / 3600:.1f} h, {rate:.0f} an hour, rising now: {now}/3")
    how_bad = ", and it is happening right now" if now == 3 else f", about {share:.0f}% of the time since start-up" if timed and share >= 5 else f", about {rate:.0f} times an hour since start-up" if not timed and rate >= 100 else ""
    if how_bad: warn(f"the processor slowed itself down {last} times because it got too hot{how_bad}.", "clean the fan and vents; this is why it feels slow when busy."); return True
    say(f"  The processor slowed itself down briefly {last} time(s) since start-up. That is normal when it works hard."); return False

def heat():
    if OS == "Linux":
        how("the chip has temperature sensors; Linux shows them in /sys/class/thermal and /sys/class/hwmon, with the maker's 'critical' limit next to them.")
        hot = []; seen = 0
        for z in sorted(glob.glob(P("/sys/class/thermal/thermal_zone*"))):
            t = num(z + "/temp")
            if t is None: continue
            c = t / 1000 if abs(t) > 200 else t
            if not -40 < c < 125 or c == 0: log(f"zone {z}: {c} is not a real reading"); continue
            seen += 1
            crit = None
            for tp in glob.glob(z + "/trip_point_*_type"):
                if rd(tp) == "critical": v = num(tp.replace("_type", "_temp")); crit = v / 1000 if v else None
            say(f"  {rd(z + '/type') or os.path.basename(z)}: {c:.0f}°C" + (f" (critical at {crit:.0f}°C)" if crit else ""))
            if c >= (crit - 5 if crit and crit > 40 else 95): hot.append((rd(z + "/type"), c))
        for h in sorted(glob.glob(P("/sys/class/hwmon/hwmon*"))):
            name = rd(h + "/name")
            for ti in sorted(glob.glob(h + "/temp*_input")):
                v = num(ti)
                if v is None: continue
                c = v / 1000; base = ti[:-6]
                crit = num(base + "_crit") or 0; lab = rd(base + "_label") or name
                if not -40 < c < 125 or c == 0 or num(base + "_fault") or re.search(r"AUXTIN|PCH_", lab): continue     # unconnected sensor inputs read nonsense
                seen += 1
                log(f"hwmon {name} {lab} {c} crit {crit}")
                if c >= (crit / 1000 - 5 if crit > 40000 else 95): hot.append((lab, c))
            for fi in sorted(glob.glob(h + "/fan*_input")):
                rpm = num(fi); lab = rd(fi[:-6] + "_label") or f"{name} {os.path.basename(fi)[:-6]}"
                say(f"  fan {lab}: {rpm} rpm")
                if rpm == 0 and (num(fi[:-6] + "_min") or 0) > 0:
                    bad(f"the fan '{lab}' is not spinning.", "clean out dust; if it still doesn't spin, replace the fan before the computer overheats.")
        for lab, c in hot:
            bad(f"'{lab}' is very hot: {c:.0f}°C.", "clean the vents and fan, keep the computer on a hard surface; old laptops need new thermal paste.")
        slow = slowed_by_heat()
        if have("vcgencmd") or os.path.exists(P("/proc/device-tree/model")) and "raspberry" in rd(P("/proc/device-tree/model")).lower():
            pi_power()
        elif not seen: cant("temperatures", "couldn't read any temperature sensor on this computer")
        elif not hot and not slow: ok("temperatures are normal")
        return
    if OS == "Windows":
        how("the firmware reports temperature zones (in tenths of a kelvin) through WMI; not every PC fills them in.")
        rows = ps_json(r"Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction SilentlyContinue | Select-Object InstanceName,CurrentTemperature,CriticalTripPoint | ConvertTo-Json -Compress")
        any_ = False
        for r in rows:
            if not isinstance(r, dict) or not r.get("CurrentTemperature"): continue
            c = r["CurrentTemperature"] / 10 - 273.15
            if not 0 < c < 125: continue
            any_ = True
            crit = (r.get("CriticalTripPoint") or 0) / 10 - 273.15
            say(f"  {str(r.get('InstanceName'))[-20:]}: {c:.0f}°C")
            if c >= (crit - 5 if crit > 40 else 95): bad(f"a temperature sensor reads {c:.0f}°C.", "clean the vents and fan; check the fan spins.")
        # one start-up can log this once per core, so what counts is how many separate hours of the last day had it
        tp = ps_json(r"$ErrorActionPreference='SilentlyContinue'; @(Get-WinEvent -FilterHashtable @{LogName='System';ProviderName='Microsoft-Windows-Kernel-Processor-Power';Id=37;StartTime=(Get-Date).AddHours(-24)} -MaxEvents 1000 | ForEach-Object { $_.TimeCreated.ToString('yyyyMMddHH') } | Select-Object -Unique).Count | ConvertTo-Json")
        n = tp[0] if tp and isinstance(tp[0], int) else 0; log(f"event 37 in {n} separate hours of the last day")
        if n >= 3: warn(f"Windows logged that the processor was slowed by the firmware in {n} separate hours of the last day (often heat or a weak charger).", "clean the fan and vents; use the original charger.")
        if not any_: cant("temperatures", "this PC doesn't report temperatures to Windows")
        return
    how("macOS records when it slows the processor to protect it from heat ('CPU speed limit' below 100).")
    o = run(["pmset", "-g", "therm"]); log("pmset therm:\n" + o)
    m = re.search(r"CPU_Speed_Limit\s*=\s*(\d+)", o)
    if m and int(m.group(1)) < 100: warn(f"the Mac is slowing its processor to {m.group(1)}% right now, usually because of heat.", "clean the vents, use it on a hard surface; a fan that never spins up needs a repair.")
    elif re.search(r"thermal warning level.*(\d+)", o) and "No thermal warning" not in o: warn("macOS has recorded a thermal warning.", "clean the vents and check the fan.")
    elif not o.strip(): cant("heat", "macOS didn't answer")
    else: ok("no heat slow-downs recorded")
    if is_admin() and have("powermetrics"):
        o = run(["powermetrics", "-n", "1", "-i", "1000", "--samplers", "smc,thermal"], 30); log("powermetrics:\n" + o)
        f = re.search(r"Fan:\s*([\d.]+)\s*rpm", o); t = re.search(r"CPU die temperature:\s*([\d.]+)", o)
        pr = re.search(r"Current pressure level:\s*(\w+)", o)
        if t: say(f"  processor: {float(t.group(1)):.0f}°C")
        if f: say(f"  fan: {float(f.group(1)):.0f} rpm")
        if pr and pr.group(1).lower() not in ("nominal",): warn(f"macOS reports thermal pressure '{pr.group(1)}'.", "let it cool, clean the vents.")
    else: say("  (run as administrator to read the fan speed and chip temperature)")

def pi_power():
    how("a Raspberry Pi's firmware keeps a bit for each power and heat problem, both 'right now' and 'since start-up'; 'vcgencmd get_throttled' reads them.")
    o = run(["vcgencmd", "get_throttled"]); log("get_throttled: " + o)
    t = run(["vcgencmd", "measure_temp"]).strip()
    if t: say(f"  {t.replace('temp=', 'chip temperature: ')}")
    m = re.search(r"0x([0-9a-fA-F]+)", o)
    under = bool(re.search(r"under-?voltage detected", kernel_log(), re.I))   # older kernels: "Under-voltage", newer: "Undervoltage"
    if not m:
        if under: bad("the Pi's log says 'Under-voltage detected': the power supply is too weak.", "use the official Pi power supply (Pi 4: 5.1 V 3 A; Pi 5: 5.1 V 5 A) and a short, thick cable.")
        else: say("  couldn't read the Pi's power flags"); return
        return
    v = int(m.group(1), 16)
    say(f"  power/heat flags: 0x{v:x}" + ("" if v else " (all clear)"))
    for b, txt in PI_BITS.items():
        if v & (1 << b): say(f"    bit {b}: {txt}")
    if v & 0x10001 or under:
        bad("the Pi is not getting enough power (under-voltage)" + (" right now." if v & 1 else ", it happened since start-up."),
            "this charger or cable is too weak; it causes SD card corruption and random reboots. Use the official supply (Pi 4: 5.1 V 3 A, 15 W; Pi 5: 5.1 V 5 A, 27 W) and don't power hard disks from the Pi's USB ports.")
    if v & 0x80008 or (v & 0x40004 and not v & 0x10001):   # soft temp limit, or throttling with no under-voltage to explain it
        warn("the Pi got hot enough to slow itself down.", "fit a heatsink or a fan case; keep it out of enclosed spaces.")
    if not v and not under: ok("no under-voltage or overheating since start-up")

# ============================================================ 5 battery
def battery():
    how("a battery's 'full' shrinks as it ages; comparing today's full charge with the design capacity gives its health. 80% or less is worn.")
    b = []   # (name, design, full, cycles, cells_mV, extra)
    if OS == "Linux":
        for d in sorted(glob.glob(P("/sys/class/power_supply/*"))):
            if rd(d + "/type") != "Battery" or rd(d + "/scope") == "Device": continue
            des = num(d + "/energy_full_design") or num(d + "/charge_full_design")
            full = num(d + "/energy_full") or num(d + "/charge_full")
            v, vmin = num(d + "/voltage_now"), num(d + "/voltage_min_design")
            extra = {"tech": rd(d + "/technology"), "health": rd(d + "/health"), "v": v, "vmin": vmin, "status": rd(d + "/status")}
            b.append((os.path.basename(d), des, full, num(d + "/cycle_count"), [], extra))
    elif OS == "Windows":
        out = os.path.join(tempfile.gettempdir(), "unbrick-battery.xml")
        run(["powercfg", "/batteryreport", "/xml", "/output", out], 60)
        x = rd(out)
        for bl in re.findall(r"<Battery>(.*?)</Battery>", x, re.S):
            g = lambda k: (re.search(rf"<{k}>([^<]*)</{k}>", bl) or [None, ""])[1]
            try: b.append((g("Id") or "battery", int(g("DesignCapacity") or 0), int(g("FullChargeCapacity") or 0), int(g("CycleCount") or 0), [], {"tech": g("Chemistry")}))
            except ValueError: pass
        try: os.remove(out)
        except OSError: pass
    else:
        o = run(["ioreg", "-rn", "AppleSmartBattery"]); log("ioreg battery:\n" + o[:3000])
        g = lambda k: (lambda m: int(m.group(1)) if m else None)(re.search(rf'"{k}" = (-?\d+)', o))
        des = g("DesignCapacity"); mx = g("MaxCapacity") or 0; full = g("AppleRawMaxCapacity") or g("NominalChargeCapacity") or (mx if mx > 100 else None)   # Apple silicon: MaxCapacity is a percentage
        cells = [int(x) for x in re.findall(r'"CellVoltage"=\(([\d,]+)\)', o)[0].split(",") if int(x) > 0] if re.search(r'"CellVoltage"=\(([\d,]+)\)', o) else []
        if des and full:
            b.append(("battery", des, full, g("CycleCount"), cells,
                      {"maxcycles": g("DesignCycleCount9C"), "pf": g("PermanentFailureStatus")}))
            if re.search(r'"PermanentFailureStatus" = [1-9]', o):
                bad("the battery has switched itself off for safety (permanent failure flag).", "replace the battery; it will not charge again.")
    log("battery: " + json.dumps(b))
    if not b: say("  no battery (desktop computer, or it isn't reported)"); return
    for name, des, full, cyc, cells, ex in b:
        pct = round(100 * full / des) if des and full else None
        say(f"  {name}: " + (f"holds {pct}% of its design capacity" if pct is not None else "capacity unknown") +
            (f", {cyc} charge cycles" if cyc else "") + (f" ({ex['tech']})" if ex.get("tech") else ""))
        if cells: say(f"    cell voltages: {', '.join(f'{c / 1000:.2f} V' for c in cells)}")
        if pct is not None and pct <= 60: bad(f"the battery only holds {pct}% of what it did new.", "replace the battery; it will run out quickly and may shut the computer down without warning.")
        elif pct is not None and pct <= 80: warn(f"the battery holds {pct}% of what it did new (worn).", "it still works, but plan a replacement if the computer runs out too quickly.")
        mc = ex.get("maxcycles")
        if cyc and mc and cyc >= mc: warn(f"the battery has done {cyc} charge cycles, its rated life is {mc}.", "expect it to wear quickly from here; plan a replacement.")
        if len(cells) > 1 and max(cells) - min(cells) > 150:
            bad(f"the battery's cells are out of balance ({min(cells) / 1000:.2f} V vs {max(cells) / 1000:.2f} V); one cell is failing.", "replace the battery. If it is swollen (case bulging, trackpad lifting), stop using the computer, don't charge it and never press or pierce it: it can catch fire.")
        if ex.get("health") in ("Cold", "Overheat", "Hot"):
            warn(f"the battery reports it is too {'cold' if ex['health'] == 'Cold' else 'hot'} right now.", "switch off, unplug the charger and let it come to room temperature. If it gets hot or swollen without being used, stop using it.")
        if ex.get("health") in ("Dead", "Over voltage", "Unspecified failure"):
            bad(f"Linux reports the battery's health as '{ex['health']}'.", "replace the battery.")
        if ex.get("v") and ex.get("vmin") and ex["v"] < ex["vmin"] * 0.9 and ex.get("status") != "Charging":
            warn("the battery's voltage is below its rated minimum.", "charge it fully; if it won't hold a charge, replace it.")

# ============================================================ 6 charger
# the smallest charger Apple shipped with each (as macOS reports it), so an original charger is never called weak
MAC_NEED = [(r"MacBook Air", 29), (r"MacBook Pro.*16", 94), (r"MacBook Pro.*14", 60), (r"MacBook Pro", 58), (r"MacBook", 27)]

def charger():
    how("a charger says how many watts it can give; if that's less than the computer uses, the battery drains while plugged in or charges very slowly.")
    if OS == "Darwin":
        try: j = json.loads(run(["system_profiler", "SPPowerDataType", "-json"], 60) or "{}")
        except ValueError: j = {}
        ch = next((x for x in j.get("SPPowerDataType", []) if x.get("_name") == "sppower_ac_charger_information"), {})
        hw = run(["system_profiler", "SPHardwareDataType"], 60)
        model = (re.search(r"Model Name:\s*(.+)", hw) or [0, ""])[1].strip()
        size = (re.search(r"Model Identifier:\s*(.+)", hw) or [0, ""])[1].strip()
        log(f"charger {ch} model {model} {size}")
        w = ch.get("sppower_ac_charger_watts")
        if not w: say("  no charger connected (or not reported)"); return
        w = int(w); say(f"  charger: {ch.get('sppower_ac_charger_name') or str(w) + ' W'} giving {w} W ({ch.get('sppower_ac_charger_manufacturer', 'unknown maker')})")
        if "MacBook" not in model: ok("this Mac isn't a laptop: its adapter is matched to it, nothing to compare"); return
        txt = model + " " + run(["sysctl", "-n", "hw.model"]) + " " + (re.search(r"Chip:\s*(.+)", hw) or [0, ""])[1]
        disp = (re.search(r"(\d\d)-inch", run(["system_profiler", "SPDisplaysDataType"], 60)) or [0, ""])[1]
        need = next((n for pat, n in MAC_NEED if re.search(pat, model + " " + disp)), None)
        if need and w < need * 0.6: bad(f"this charger ({w} W) is too weak for a {model} (it needs about {need} W). The battery can drain even while plugged in.", f"use a USB-C charger of at least {need} W and a cable rated for it (100 W / 5 A for over 60 W).")
        elif need and w < need: warn(f"this charger ({w} W) is a bit weak for a {model} (about {need} W); it will charge slowly.", f"use a {need} W or bigger charger for full speed.")
        else: ok(f"the charger is strong enough" + (f" (this model needs about {need} W)" if need else ""))
        return
    if OS == "Linux":
        found = False
        for d in sorted(glob.glob(P("/sys/class/power_supply/*"))):
            tp = rd(d + "/type")
            if tp in ("Battery",) or rd(d + "/online") != "1": continue
            found = True
            v = num(d + "/voltage_max") or num(d + "/voltage_now"); a = num(d + "/current_max")
            w = round(v * a / 1e12) if v and a else None
            say(f"  {os.path.basename(d)} ({tp}) is plugged in" + (f", offering about {w} W" if w else ""))
            bats = [x for x in glob.glob(P("/sys/class/power_supply/*")) if rd(x + "/type") == "Battery" and rd(x + "/scope") != "Device"]   # not the mouse's battery
            if any(rd(x + "/status") == "Discharging" for x in bats):
                full = all((num(x + "/capacity") or 0) >= 50 for x in bats)      # charge limits let a fuller battery drain on purpose
                (warn if full else bad)("the charger is plugged in but the battery is still draining. " + ("That can be a charge limit doing its job, or a weak charger." if full else "The charger is probably too weak, or the cable or port is faulty."), "try the original charger and cable; for USB-C laptops use at least 45-65 W.")
            elif w and w < 30 and bats: warn(f"the charger only offers about {w} W; most laptops want 45 W or more.", "use the original charger; a phone charger only trickle-charges a laptop.")
        if not found: say("  no charger reported as plugged in" + (" (a Pi's supply is checked in step 4 via under-voltage)" if os.path.exists(P("/proc/device-tree/model")) else ""))
        return
    rows = ps_json(r"Get-CimInstance Win32_Battery | Select-Object BatteryStatus,EstimatedChargeRemaining | ConvertTo-Json -Compress")
    pw = ps_json(r"$ErrorActionPreference='SilentlyContinue'; [bool](Get-CimInstance -Namespace root/wmi -ClassName BatteryStatus | Where-Object PowerOnline).Count | ConvertTo-Json")
    log(f"win battery {rows} online {pw}")
    if not rows: say("  no battery; charger check is for laptops"); return
    st = rows[0].get("BatteryStatus") if isinstance(rows[0], dict) else None
    if pw and pw[0] is True and st == 1:
        full = (rows[0].get("EstimatedChargeRemaining") or 0) >= 50
        (warn if full else bad)("the charger is plugged in but the battery is draining. " + ("That can be a charge limit doing its job, or a weak charger." if full else "The charger is probably too weak or faulty."), "use the original charger; on USB-C laptops at least 45-65 W.")
    else: ok("the charger keeps the battery charged" if st in (2, 3, 6, 7, 8, 9) else "on battery right now; plug in the charger to test it")

# ============================================================ 7 USB over-current
def usb():
    how("each USB port has a fuse-like limit; if a device draws too much the port switches off and the computer logs 'over-current'.")
    if OS == "Linux": lines = [l for l in kernel_log().splitlines() if re.search(r"over-?current", l, re.I) and re.search(r"usb|hub|port", l, re.I) and not re.search(r"protection|no over-?current", l, re.I)]
    elif OS == "Windows":
        r = ps_json(r"$ErrorActionPreference='SilentlyContinue'; @(Get-WinEvent -FilterHashtable @{LogName='System';Level=1,2,3} -MaxEvents 2000 | Where-Object { $_.Message -match 'over-?current|surge on the USB port' }).Count | ConvertTo-Json", 120)
        lines = ["x"] * (r[0] if r and isinstance(r[0], int) else 0)
    else:
        # the unified log is huge; searching only the last 6 hours of kernel messages keeps this under a minute
        o = run(["/usr/bin/log", "show", "--last", "6h", "--style", "compact", "--predicate", 'process == "kernel" AND (eventMessage CONTAINS[c] "overcurrent" OR eventMessage CONTAINS[c] "over-current" OR eventMessage CONTAINS[c] "needs too much power")'], 90)
        lines = [l for l in o.splitlines() if re.search(r"over-?current|too much power", l, re.I)]
    log("usb over-current:\n" + "\n".join(lines[-30:]))
    if lines:
        ports = sorted(set(re.findall(r"(usb [\w.-]+|port \d+)", " ".join(lines[-30:]), re.I)))[:5]
        bad(f"a USB port switched off {len(lines)} time(s) because a device drew too much power" + (f" ({', '.join(ports)})" if ports else "") + ".",
            "unplug USB devices one by one to find the culprit; power hard disks and phones-to-charge from a powered USB hub. A port that keeps doing it with nothing plugged in has a damaged socket.")
    elif OS == "Linux" and not kernel_log().strip(): cant("USB power", "the system log can't be read here (it may need administrator rights)")
    elif OS == "Windows": say("  None in the Windows log. (Windows often shows a USB power problem only as a pop-up, so this isn't proof.)")
    else: ok("no USB power cut-outs recorded")

# ============================================================ 8 unexpected power loss
MAC_CAUSES = {5: ("normal shut down from the menu", None), 3: ("hard shut down (power button held)", None), 7: ("shut down by the processor (CPU thread error)", "bad"),
              0: ("power was lost suddenly (plug pulled, outage, or the battery cut out)", "warn"), -3: ("too hot: several temperature sensors exceeded their limit", "bad"),
              -60: ("the disk's directory was damaged (bad master directory block)", "bad"), -61: ("a frozen app made the watchdog shut down", "warn"),
              -62: ("a frozen app made the watchdog restart", "warn"), -64: ("unknown or a kernel panic", "warn"), -71: ("memory got too hot", "bad"),
              -74: ("battery got too hot", "bad"), -75: ("couldn't talk to the charger", "bad"), -78: ("the charger gave the wrong current", "bad"),
              -79: ("the battery reported the wrong current", "bad"), -86: ("too hot near the logic board", "bad"), -95: ("processor too hot", "bad"),
              -100: ("power supply too hot", "bad"), -103: ("a battery cell's voltage was too low", "bad"), -104: ("unknown battery problem", "bad"),
              -112: ("the memory controller/processor hung", "bad"), -128: ("unknown, often memory", "warn")}

def power_loss():
    if OS == "Darwin":
        how("each time a Mac starts, it logs a 'Previous shutdown cause' number that says how it last went off.")
        # searching weeks of the unified log takes minutes, so look only at the few minutes after this start-up
        m = re.search(r"sec = (\d+)", run(["sysctl", "-n", "kern.boottime"]))
        o = ""
        if m:
            b = int(m.group(1)); f = lambda t: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))
            o = run(["/usr/bin/log", "show", "--start", f(b - 60), "--end", f(b + 300), "--style", "compact", "--predicate",
                     'eventMessage CONTAINS "Previous shutdown cause"'], 120)
        codes = [int(c) for c in re.findall(r"Previous shutdown cause:\s*(-?\d+)", o)]
        log(f"shutdown causes: {codes}")
        if not codes:
            say("  the start-up log didn't record how the Mac last went off" + ("" if is_admin() else " (it needs administrator rights)")); return
        seen = {}
        for c in codes: seen[c] = seen.get(c, 0) + 1
        for c, n in sorted(seen.items(), key=lambda x: -x[1]):
            txt, lvl = MAC_CAUSES.get(c, (f"unusual code {c}", "warn"))
            say(f"  {n}x code {c}: {txt}")
            if lvl == "bad": bad(f"the Mac shut down {n} time(s) for a hardware reason: {txt} (code {c}).", "for heat: clean vents; for charger/battery codes: try another genuine charger, then have the battery checked; otherwise run Apple Diagnostics (hold D, or the power button on Apple silicon).")
            elif lvl == "warn" and (c != 0 or n >= 2): warn(f"the Mac went off unexpectedly {n} time(s): {txt} (code {c}).", "if nobody pulled the plug, check the charger and battery (steps 5 and 6).")
        return
    if OS == "Windows":
        how("if Windows starts without having shut down cleanly, it logs 'Kernel-Power 41'; a 0 'bug check' with it means the power just vanished.")
        r = ps_json(r"$ErrorActionPreference='SilentlyContinue'; Get-WinEvent -FilterHashtable @{LogName='System';ProviderName='Microsoft-Windows-Kernel-Power';Id=41;StartTime=(Get-Date).AddDays(-30)} | ForEach-Object { [pscustomobject]@{T=$_.TimeCreated.ToString('yyyy-MM-dd');B=$_.Properties[0].Value} } | ConvertTo-Json -Compress")
        r = [x for x in r if isinstance(x, dict)]; log(f"kernel-power 41: {r}")
        lost = [x for x in r if not x.get("B")]
        if len(lost) >= 2: warn(f"the PC went off suddenly {len(lost)} time(s) in the last 30 days with no blue screen (Kernel-Power 41): the power was lost, or someone held the power button.", "if nobody switched it off that way: a failing power supply, loose power cable or worn battery; try another socket and cable, then replace the PSU / battery.")
        elif r: warn(f"Windows didn't shut down cleanly {len(r)} time(s) in the last 30 days.", "if the screen froze or went blue first, it's a crash, not power; the 'what broke' tool explains crashes.")
        else: ok("no unexpected shutdowns in the last 30 days")
        return
    how("each start-up is a separate 'boot' in the journal; a boot whose log ends without the normal shut-down lines ended suddenly.")
    boots = run(["journalctl", "--list-boots", "--no-pager"])
    idx = [int(l.split()[0]) for l in boots.splitlines() if re.match(r"\s*-\d+\s", l)][-10:]
    sudden = 0
    for i in idx:
        tail = run(["journalctl", "-b", str(i), "-n", "40", "--no-pager", "-o", "cat"])
        if tail and not re.search(r"Reached target.*(Shutdown|Power-Off|Reboot|Final Step)|reboot: (Power down|Restarting)|Journal stopped|systemd-shutdown|Shutting down", tail, re.I):
            sudden += 1; log(f"boot {i} ended suddenly:\n{tail[-600:]}")
    if not idx: say("  only one start-up is kept in the journal, so earlier shut-downs can't be checked"); return
    if sudden >= 2: warn(f"{sudden} of the last {len(idx)} start-ups ended suddenly: the power was lost, it froze, or someone held the power button.", "if nobody switched it off that way: on a Pi: the power supply (step 4); on a PC: the power supply, cable or battery; or overheating (step 4).")
    elif sudden: warn(f"1 of the last {len(idx)} start-ups ended suddenly (power cut, or someone held the power button).", "nothing to do unless it happens again.")
    else: ok(f"the last {len(idx)} start-ups all shut down cleanly")

# ============================================================ main
STEPS = [("Memory errors", memory_errors), ("Memory sticks and slots", memory_slots), ("Disks", disks),
         ("Heat, fans and slow-downs", heat), ("Battery", battery), ("Charger", charger), ("USB power cut-outs", usb),
         ("Unexpected power loss", power_loss)]

DANGER = re.compile(r"battery's cells|switched itself off for safety|battery got too hot|a disk is failing|power supply too hot|very hot", re.I)

def save_log():
    for d in (os.path.join(STICK, "Reports"), os.path.join(tempfile.gettempdir(), "unbrick-reports")):
        try:
            os.makedirs(d, exist_ok=True)
            f = os.path.join(d, f"hwdetective-{time.strftime('%Y%m%d-%H%M%S')}.log")
            with open(f, "w", encoding="utf-8", errors="replace") as h: h.write("\n".join(LOG))
            return f
        except OSError: continue
    return None

def main():
    only = [a for a in sys.argv[1:] if not a.startswith("-")]
    say("Hardware detective: reading this computer's own sensors and logs for signs of a failing part.")
    if not is_admin(): say("(Not running as administrator: a few sensors and logs can't be read. Run from the Unbrick app for the full picture.)")
    if OS == "Windows" and not FAKE and "ready" not in ps("'ready'"):
        say("PowerShell didn't answer, so NOTHING could be checked (it may be blocked on this computer)."); return 2
    if MODE == "auto": say("(Hardware is repaired by hand, so this tool only reads; each finding says what to do.)")
    gate = threading.Semaphore(4)
    def step(title, fn, box):
        with gate:
            ME.lines, ME.find, ME.unread = box
            try: fn()
            except Exception as e:
                import traceback; log(f"step {title} failed:\n{traceback.format_exc()}")
                cant(title.lower(), f"this part couldn't be read here ({type(e).__name__}); the details are in the log")
    jobs = []
    for i, (title, fn) in enumerate(STEPS, 1):
        if only and not any(o.lower() in title.lower() for o in only): continue
        box = ([], [], []); t = threading.Thread(target=step, args=(title, fn, box), daemon=True); t.start(); jobs.append((i, title, t, box))
    for i, title, t, (lines, find, unread) in jobs:
        say(""); say(f"[{i}/{len(STEPS)}] {title}"); t.join(3)
        if t.is_alive(): say("  Still reading; this can take a minute or two ..."); t.join()
        for l in lines: say(l)
        FIND.extend(find); UNREAD.extend(unread)
    say("")
    nb = sum(1 for f in FIND if f[0] == "bad"); nw = sum(1 for f in FIND if f[0] == "warn")
    f = save_log()
    if f: say(f"Details: {f}")
    if UNREAD: say(f"Not checked: {', '.join(UNREAD)}." + ("" if is_admin() else " Run it from the Unbrick app as administrator to read more."))
    order = sorted(FIND, key=lambda x: (0 if DANGER.search(x[1]) else 1 if x[0] == "bad" else 2))       # what can burn or lose files comes first
    if len(order) > 1:
        say(f"Found: {nb} problem(s), {nw} thing(s) worth knowing, most important first:")
        for lvl, what, todo in order: say(f"  - {what[0].upper() + what[1:]}")
    if order: say(f"Result: {order[0][1].rstrip('.')}. Next: {order[0][2].rstrip('.')}.")
    else: say("Result: nothing points at failing hardware" + (" in what could be read. Next: nothing to do unless the trouble comes back." if UNREAD else ". Next: nothing to do."))
    return 3 if nb else 1 if nw else 0

if __name__ == "__main__":
    try: sys.exit(main())
    except KeyboardInterrupt: say("Stopped."); sys.exit(130)
    except Exception: say("The hardware detective hit something unexpected and stopped."); sys.exit(2)
