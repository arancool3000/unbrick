#!/usr/bin/env python3
"""The stick's memory, with hardware. Same job as learn.sh (which hands over to this file when python3 works),
plus two things that make the right past case come up first:

  * every saved case is tagged with the kind of computer it was: model, CPU and graphics maker, the kind of
    system disk (NVMe, SSD, hard disk, SD card, USB) and the system version and build;
  * every case gets an error signature: the exact fault names in the report (Windows stop codes, failing
    drivers, kernel panics, file system names, failed services), so "same error" means the same fault,
    not just a few shared words.

Recall prefers a case with the same hardware and the same error signature, then the same error on other
hardware, then shared problem words (the old learn.sh rule). Successes count double, failures are kept as
warnings, exactly like learn.sh.

  python3 learnhw.py recall <report>                      print past cases that match this report
  python3 learnhw.py record <report> <ai-log> <yes|no|partly>
  python3 learnhw.py tag                                  this computer's hardware tag (JSON)
  python3 learnhw.py signature <report>                   the error signature of a report

Privacy: never reads a serial number, UUID, MAC address, user or computer name. Model names come from the
fields that describe the product, never the ones that identify one unit. Stored in <stick>/Learned/cases.jsonl,
one line per case, the same file and fields learn.sh writes (old cases without hardware still match).
Standard library only; exit code 3 means "could not do it" so learn.sh can fall back to its own jq path.
"""
import functools, json, os, platform, re, socket, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # Windows' small Python does not look beside the script

STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OS = platform.system()      # Linux / Darwin / Windows

# ----------------------------------------------------------------------------------------- the old learn.sh rules
PROBLEM = re.compile(r"error|fail|warn|found|corrupt|throttl|crash|stopped|not match|could not|problem|bsod|under-voltage|unable", re.I)
NOT_PROBLEM = re.compile(r"no problems|nothing found|found no", re.I)
STOP = {"user", "host", "found", "error", "with", "from", "this", "that", "have", "been"}


def _run(cmd, t=10):
    """Output of a small system command, or "" (never raises, never hangs)."""
    try:
        kw = {}
        if OS == "Windows":
            kw["creationflags"] = 0x08000000     # no console window
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                           timeout=t, **kw)
        return r.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""


def _read(path, n=4096):
    try:
        with open(path, "rb") as f:
            return f.read(n).decode("utf-8", "replace").replace("\0", "").strip()
    except OSError:
        return ""


GENERIC = {"root", "localhost", "pi", "ubuntu", "debian", "admin", "administrator", "user", "guest", "test", "kali",
           "fedora", "live", "liveuser", "rescue", "sysrescue", "default", "owner", "system", "home", "computer",
           "vm", "server", "desktop", "laptop", "linux", "windows", "mac", "macbook", "pc", "nas"}


@functools.lru_cache(maxsize=1)
def _me():
    """(host names, user names) of this computer, longest first."""
    hosts, users = set(), set()
    try: hosts.add(socket.gethostname().split(".")[0])
    except OSError: pass
    if os.environ.get("COMPUTERNAME"): hosts.add(os.environ["COMPUTERNAME"])
    for k in ("USER", "USERNAME", "LOGNAME", "SUDO_USER"):
        if os.environ.get(k): users.add(os.environ[k])
    home = os.environ.get("UNBRICK_HOME")         # run as administrator, the names above are only "root": this is the person
    if home: users.add(re.split(r"[\\/]", home.rstrip("\\/"))[-1])
    try:
        import getpass
        users.add(getpass.getuser())
    except Exception:
        pass
    keep = lambda xs: sorted((n for n in xs if n and len(n) > 1 and n.lower() not in GENERIC), key=len, reverse=True)
    return keep(hosts), keep(users - hosts)


def anon(s):
    """The same anonymising learn.sh does: user and home folders, this computer's names, IP and MAC addresses,
    long ID strings."""
    s = re.sub(r"/(Users|home)/[^/ ]+", r"/\1/USER", s)
    s = re.sub(r"[A-Za-z]:\\Users\\(?:[^\\\n\"'<>|:*?]{1,64}(?=\\)|[^\\\s\"']+)", r"C:\\Users\\USER", s)  # "John Smith" too
    hosts, users = _me()
    for names, label in ((hosts, "HOST"), (users, "USER")):
        for n in names:
            s = re.sub(r"(?<![A-Za-z0-9])" + re.escape(n) + r"(?![A-Za-z0-9])", label, s, flags=re.I)
    s = re.sub(r"([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", "MAC", s)
    s = re.sub(r"([0-9]{1,3}\.){3}[0-9]{1,3}", "IP", s)
    s = re.sub(r"[0-9a-fA-F]{24,}", "ID", s)
    return s


def private(s, command=False):
    """For what is kept on the stick: also no passwords, recovery keys, e-mail addresses or Wi-Fi names (redact.py)."""
    try:
        import redact
        s = redact.redact(s, system=False, stick=None)
    except Exception:
        s = re.sub(r"\d{6}(?:[\s-]?\d{6}){7}|\b[A-Z0-9]{4}(?:-[A-Z0-9]{4}){5}\b", "[SECRET]", s)
        s = re.sub(r"(?i)(pass(?:word|phrase|wd)?|psk|token)(\s*[=:]\s*)\S+", r"\1\2[SECRET]", s)
    if command:
        word = r"(?:\"[^\"]*\"|'[^']*'|\S+)"
        s = re.sub(r"(?i)\b(pass(?:word|phrase)?\s+|wifi\s+connect\s+)" + word, r"\1[SECRET]", s)
        s = re.sub(r"(?i)\becho\s.+?(?=\s*\|\s*(?:sudo|su|cryptsetup|passwd|chpasswd)\b)", "echo [SECRET]", s)
    return anon(s)


def problems(text):
    lines = sorted({l for l in text.splitlines() if PROBLEM.search(l) and not NOT_PROBLEM.search(l)})
    return lines[:40]


def keys(text):
    words = set()
    for l in problems(text):
        for w in re.split(r"[^a-z0-9_.-]+", anon(l).lower()):
            if re.fullmatch(r"[a-z][a-z0-9_.-]{3,}", w) and w not in STOP:
                words.add(w)
    return sorted(words)


# ------------------------------------------------------------------------------------------------ error signature
# Windows stop codes by name and number (both spellings appear in reports and event logs)
STOP_NAMES = {
    0x0A: "irql_not_less_or_equal", 0x1A: "memory_management", 0x1E: "kmode_exception_not_handled",
    0x3B: "system_service_exception", 0x50: "page_fault_in_nonpaged_area", 0x7A: "kernel_data_inpage_error",
    0x7B: "inaccessible_boot_device", 0x7E: "system_thread_exception_not_handled", 0x9F: "driver_power_state_failure",
    0xC2: "bad_pool_caller", 0xD1: "driver_irql_not_less_or_equal", 0xEF: "critical_process_died",
    0xED: "unmountable_boot_volume", 0xF4: "critical_object_termination", 0x101: "clock_watchdog_timeout",
    0x116: "video_tdr_failure", 0x117: "video_tdr_timeout_detected", 0x119: "video_scheduler_internal_error",
    0x124: "whea_uncorrectable_error", 0x133: "dpc_watchdog_violation", 0x139: "kernel_security_check_failure",
    0x13A: "kernel_mode_heap_corruption", 0x154: "unexpected_store_exception",
    0x18B: "secure_kernel_error", 0x1D3: "driver_pnp_watchdog", 0x3D: "interrupt_exception_not_handled",
    0x24: "ntfs_file_system", 0x4E: "pfn_list_corrupt", 0xBE: "attempted_write_to_readonly_memory",
    0xC4: "driver_verifier_detected_violation", 0xC5: "driver_corrupted_expool", 0xFC: "attempted_execute_of_noexecute_memory",
}
NAME_TO_STOP = {v: k for k, v in STOP_NAMES.items()}
SIG_RULES = [   # (regex, how to name what it found)
    (re.compile(r"\b0x0{0,6}([0-9a-f]{1,3})\b(?=[^\n]{0,40}(?:stop|bug ?check|blue screen|bsod|crash))|"
                r"(?:stop code|bug ?check(?: code)?|bugcheck|blue screen)[^\n]{0,20}?\b0x0{0,6}([0-9a-f]{1,3})\b", re.I),
     lambda m: "stop:0x%x" % int(m.group(1) or m.group(2), 16)),
    (re.compile(r"\b(" + "|".join(sorted(NAME_TO_STOP, key=len, reverse=True)) + r")\b", re.I),
     lambda m: "stop:0x%x" % NAME_TO_STOP[m.group(1).lower()]),
    (re.compile(r"\b([a-z][a-z0-9_]{2,31}\.sys)\b", re.I), lambda m: "driver:" + m.group(1).lower()),
    (re.compile(r"\b([a-z][a-z0-9_.]{2,40}\.kext)\b", re.I), lambda m: "kext:" + m.group(1).lower()),
    (re.compile(r"\b(EXT4-fs|EXT3-fs|XFS|BTRFS|F2FS|NTFS|FAT-fs|exFAT-fs|APFS|HFS)\b[^\n]{0,20}(error|corrupt|warning)", re.I),
     lambda m: "fs:" + m.group(1).lower().replace("-fs", "")),
    (re.compile(r"\b(I/O error|Buffer I/O error|blk_update_request|medium error|UNC\b|uncorrectable|bad sector|reallocated)", re.I),
     lambda m: "disk:io-error"),
    (re.compile(r"\b(nvme\d*(?:n\d+)?|ata\d+|mmc\d+|sd[a-z])\b[^\n]{0,40}?(timeout|reset|error|failed)", re.I),
     lambda m: "disk:" + re.sub(r"^sd[a-z]$", "sd", re.sub(r"\d.*$", "", m.group(1).lower())) + "-" + m.group(2).lower()),
    (re.compile(r"under-?voltage", re.I), lambda m: "power:undervoltage"),
    (re.compile(r"\b(throttl\w*|overheat\w*|thermal (?:shutdown|trip|event)|temperature above threshold)", re.I), lambda m: "heat:throttling"),
    (re.compile(r"\b(Out of memory|oom-kill|oom_reaper|invoked oom-killer)", re.I), lambda m: "memory:out-of-memory"),
    (re.compile(r"\b(Machine check|MCE|Hardware Error|WHEA|EDAC|corrected error)\b", re.I), lambda m: "hw:machine-check"),
    (re.compile(r"\b(segfault|general protection fault|SIGSEGV|EXC_BAD_ACCESS|access violation|0xc0000005)\b", re.I),
     lambda m: "crash:memory-access"),
    (re.compile(r"\bpanic\b[^\n]{0,60}?\b(watchdog|GPU|AppleNVMe|SSD|thermal|kernel trap|userspace watchdog)", re.I),
     lambda m: "panic:" + m.group(1).lower().replace(" ", "-")),
    (re.compile(r"\bKernel panic\b|\bpanic\(cpu", re.I), lambda m: "panic:kernel"),
    (re.compile(r"Failed to start ([\w@.-]+?)(?:\.service)?\b|([\w@.-]+)\.service: (?:Failed|Main process exited)", re.I),
     lambda m: "unit:" + (m.group(1) or m.group(2)).lower()),
    (re.compile(r"\b(nouveau|amdgpu|radeon|i915|nvidia|NVRM|nvlddmkm|atikmdag|igdkmd\w*|vc4|v3d)\b", re.I),
     lambda m: "gpu:" + {"nvrm": "nvidia", "nvlddmkm": "nvidia", "atikmdag": "amd", "radeon": "amd", "amdgpu": "amd"}
     .get(m.group(1).lower(), "intel" if m.group(1).lower().startswith("igdkmd") else m.group(1).lower())),
    (re.compile(r"Kernel-Power[^\n]{0,30}\b41\b|unexpected shutdown|shut down unexpectedly|Previous shutdown cause: -?\d+", re.I),
     lambda m: "power:unexpected-shutdown"),
    (re.compile(r"(changed file|missing file|not match)", re.I), lambda m: "files:changed-system-files"),
    (re.compile(r"\b(sfc|DISM)\b[^\n]{0,60}(corrupt|could not|repair)", re.I), lambda m: "files:windows-image"),
    (re.compile(r"FOUND: ", re.I), lambda m: "malware:found"),
    (re.compile(r"\b(locked|encrypted) files?\b|\.locked\b|ransom", re.I), lambda m: "malware:ransomware"),
]


def signature(text):
    """Sorted list of the exact fault names in a report or log, e.g. ['disk:io-error', 'stop:0x7a']."""
    sig = set()
    for line in text.splitlines():
        if NOT_PROBLEM.search(line) or re.search(r"\bOK\b:?\s", line):
            continue
        for rx, name in SIG_RULES:
            for m in rx.finditer(line):
                try:
                    v = name(m)
                except (ValueError, KeyError, TypeError):
                    continue
                if v and len(v) <= 48:
                    sig.add(v)
    return sorted(sig)[:30]


# ---------------------------------------------------------------------------------------------- hardware tag
JUNK = re.compile(r"^(to be filled.*|system product name|system manufacturer|default string|not applicable|"
                  r"o\.?e\.?m\.?|none|unknown|n/a|x\.x|0+|invalid|not specified|type1productconfigid.*|sku)$", re.I)


def _clean(s, n=60):
    s = re.sub(r"\(r\)|\(tm\)|®|™", "", str(s or ""), flags=re.I)
    s = re.sub(r"[^A-Za-z0-9 ,.()+_/@-]", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" ,.-")
    return "" if not s or JUNK.match(s) else s[:n]


def _vendor(s):
    s = (s or "").lower()
    for k, v in (("nvidia", "nvidia"), ("10de", "nvidia"), ("advanced micro", "amd"), ("amd", "amd"), ("ati ", "amd"),
                 ("radeon", "amd"), ("1002", "amd"), ("authenticamd", "amd"), ("genuineintel", "intel"),
                 ("intel", "intel"), ("8086", "intel"), ("apple", "apple"), ("broadcom", "broadcom"), ("bcm", "broadcom"),
                 ("vc4", "broadcom"), ("v3d", "broadcom"), ("qualcomm", "qualcomm"), ("snapdragon", "qualcomm"),
                 ("virtio", "virtual"), ("vmware", "virtual"), ("qxl", "virtual"), ("1af4", "virtual"), ("1234", "virtual"),
                 ("15ad", "virtual"), ("microsoft basic", "none (basic driver)"), ("mali", "arm"), ("0x41", "arm")):
        if k in s:
            return v
    return ""


def _linux_hw():
    hw = {}
    pi = _read("/proc/device-tree/model") or _read("/sys/firmware/devicetree/base/model")
    if pi:
        hw["model"] = _clean(pi)
    else:
        vend = _clean(_read("/sys/class/dmi/id/sys_vendor"), 30)
        name = _clean(_read("/sys/class/dmi/id/product_name"), 50)
        ver = _clean(_read("/sys/class/dmi/id/product_version"), 50)
        if vend.lower() == "lenovo" and ver:       # Lenovo puts the friendly name in the version field
            name = ver
        hw["model"] = _clean(" ".join(x for x in (vend, name) if x)) or _clean(_read("/sys/class/dmi/id/board_name"))
    cpu = _read("/proc/cpuinfo", 65536)
    vid = re.search(r"^vendor_id\s*:\s*(\S+)", cpu, re.M)
    impl = re.search(r"^CPU implementer\s*:\s*(\S+)", cpu, re.M)
    hw["cpu"] = _vendor(vid.group(1)) if vid else ("broadcom" if "BCM" in cpu or "Raspberry" in pi else
                                                   {"0x41": "arm", "0x61": "apple", "0x51": "qualcomm", "0x48": "huawei"}.get(
                                                       impl.group(1).lower() if impl else "", "") or "unknown")
    nm = re.search(r"^model name\s*:\s*(.+)$", cpu, re.M)
    if nm:
        hw["cpu_name"] = _clean(nm.group(1), 50)
    gpus = []
    for card in sorted(os.listdir("/sys/class/drm")) if os.path.isdir("/sys/class/drm") else []:
        if not re.fullmatch(r"card\d+", card):
            continue
        d = "/sys/class/drm/%s/device" % card
        v = _vendor(_read(d + "/vendor"))
        if not v:
            try: v = _vendor(os.path.basename(os.path.realpath(d + "/driver")))
            except OSError: v = ""
        if v and v not in gpus:
            gpus.append(v)
    if not gpus and "Raspberry" in pi:
        gpus = ["broadcom"]
    hw["gpu"] = "+".join(gpus) or "unknown"
    hw["disk"] = _linux_disk()
    rel = _read("/etc/os-release")
    pretty = re.search(r'^PRETTY_NAME="?([^"\n]+)', rel, re.M)
    hw["os"] = _clean(pretty.group(1) if pretty else "Linux", 40)
    hw["os_build"] = _clean(platform.release(), 40)
    return hw


def _linux_disk():
    """The kind of disk the system runs from: nvme / ssd / hdd / sd-card / emmc / usb-... / virtual."""
    try:
        dev = os.stat("/").st_dev
        p = os.path.realpath("/sys/dev/block/%d:%d" % (os.major(dev), os.minor(dev)))
        if not os.path.isdir(p):       # btrfs, overlay, zfs: take the disk behind the first real mount of /
            src = ""
            for line in _read("/proc/self/mounts", 65536).splitlines():
                f = line.split()
                if len(f) > 2 and f[1] == "/" and f[0].startswith("/dev/"):
                    src = os.path.basename(os.path.realpath(f[0]))
            p = os.path.realpath("/sys/class/block/" + src) if src else ""
        if not p or not os.path.isdir(p):
            return "unknown"
        if os.path.isfile(os.path.join(p, "partition")):
            p = os.path.dirname(p)
        name = os.path.basename(p)
        usb = "/usb" in p
        if name.startswith("nvme"): kind = "nvme"
        elif name.startswith("mmcblk"):
            t = _read(os.path.join(p, "device/type")).lower()
            kind = "emmc" if t == "mmc" else "sd-card"
        elif name.startswith("vd") or "virtio" in p: kind = "virtual"
        else: kind = "hdd" if _read(os.path.join(p, "queue/rotational")) == "1" else "ssd"
        return ("usb-" + kind) if usb and not kind.startswith("usb") else kind
    except (OSError, ValueError, AttributeError):
        return "unknown"


def _mac_hw():
    hw = {"model": _clean(_run(["sysctl", "-n", "hw.model"]))}
    brand = _run(["sysctl", "-n", "machdep.cpu.brand_string"])
    hw["cpu"] = _vendor(brand) or ("apple" if platform.machine() == "arm64" else "intel")
    hw["cpu_name"] = _clean(brand, 50)
    if hw["cpu"] == "apple":
        hw["gpu"] = "apple"
    else:
        out = _run(["system_profiler", "SPDisplaysDataType", "-detailLevel", "mini"], 20)
        gpus = []
        for m in re.finditer(r"Chipset Model:\s*(.+)", out):
            v = _vendor(m.group(1))
            if v and v not in gpus: gpus.append(v)
        hw["gpu"] = "+".join(gpus) or "unknown"
    info = _run(["diskutil", "info", "/"], 15)
    ssd = re.search(r"Solid State:\s*(\w+)", info)
    proto = re.search(r"Protocol:\s*(.+)", info)
    loc = re.search(r"Device Location:\s*(\w+)", info)
    kind = "ssd" if ssd and ssd.group(1).lower() == "yes" else ("hdd" if ssd else "unknown")
    if proto and re.search(r"pci|nvme|apple fabric", proto.group(1), re.I) and kind == "ssd":
        kind = "nvme"
    if loc and loc.group(1).lower() == "external":
        kind = "usb-" + kind
    hw["disk"] = kind
    hw["os"] = _clean("macOS " + _run(["sw_vers", "-productVersion"]).strip(), 40)
    hw["os_build"] = _clean(_run(["sw_vers", "-buildVersion"]).strip(), 20)
    return hw


PS_HW = r"""
$ErrorActionPreference='SilentlyContinue'
$cs = Get-CimInstance Win32_ComputerSystem; $csp = Get-CimInstance Win32_ComputerSystemProduct
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
$os = Get-CimInstance Win32_OperatingSystem
$ubr = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion').UBR
$gpu = @(Get-CimInstance Win32_VideoController | ForEach-Object { "$($_.AdapterCompatibility) $($_.Name)" }) -join ';'
$disk = ''
try { $n = (Get-Partition -DriveLetter ($env:SystemDrive.Trim(':')) | Select-Object -First 1).DiskNumber
      $pd = Get-PhysicalDisk | Where-Object { $_.DeviceId -eq "$n" } | Select-Object -First 1
      $disk = "$($pd.MediaType)|$($pd.BusType)" } catch {}
"MAKER`t$($cs.Manufacturer)"; "MODEL`t$($cs.Model)"; "FAMILY`t$($cs.SystemFamily)"; "VERSION`t$($csp.Version)"
"CPU`t$($cpu.Manufacturer)`t$($cpu.Name)"; "GPU`t$gpu"; "DISK`t$disk"
"OS`t$($os.Caption)"; "BUILD`t$($os.Version).$ubr"
"""


def _win_hw():
    import base64
    enc = base64.b64encode(PS_HW.encode("utf-16-le")).decode()
    out = _run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc], 40)
    f = {}
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            f[parts[0].strip()] = parts[1:]
    g = lambda k, i=0: (f.get(k) or [""] * (i + 1))[i] if len(f.get(k) or []) > i else ""
    maker, model = _clean(g("MAKER"), 30), _clean(g("MODEL"), 50)
    if maker.lower() == "lenovo" and _clean(g("VERSION")):
        model = _clean(g("VERSION"), 50)
    hw = {"model": _clean(" ".join(x for x in (maker, model) if x and x.lower() not in model.lower()) or model)}
    hw["cpu"] = _vendor(g("CPU")) or "unknown"
    hw["cpu_name"] = _clean(g("CPU", 1), 50)
    gpus = []
    for one in g("GPU").split(";"):
        v = _vendor(one)
        if v and v not in gpus: gpus.append(v)
    hw["gpu"] = "+".join(gpus) or "unknown"
    media, _, bus = g("DISK").partition("|")
    bus, media = bus.lower(), media.lower()
    kind = "nvme" if bus == "nvme" else ("hdd" if media == "hdd" else "ssd" if media == "ssd" else
                                          "sd-card" if bus in ("sd", "mmc") else "unknown")
    hw["disk"] = ("usb-" + kind) if bus == "usb" else kind
    hw["os"] = _clean(g("OS").replace("Microsoft ", ""), 40)
    hw["os_build"] = _clean(g("BUILD").rstrip("."), 30)
    return hw


def hardware():
    """Privacy-safe description of this computer. Never fails: unknown parts are "unknown"."""
    try:
        hw = _linux_hw() if OS == "Linux" else _mac_hw() if OS == "Darwin" else _win_hw() if OS == "Windows" else {}
    except Exception:
        hw = {}
    hw["arch"] = platform.machine().lower() or "unknown"
    for k in ("model", "cpu", "gpu", "disk", "os", "os_build"):
        hw[k] = anon(hw.get(k) or "unknown")      # a renamed model string can't carry a user or computer name
    return hw


def hw_text(hw):
    if not hw: return ""
    bits = [hw.get("model"), (hw.get("cpu") or "") + " CPU", (hw.get("gpu") or "") + " graphics",
            (hw.get("disk") or "") + " disk", " ".join(x for x in (hw.get("os"), hw.get("os_build")) if x)]
    return ", ".join(b for b in bits if b and not b.startswith("unknown"))


# ---------------------------------------------------------------------------------------------- record / recall
def db_path():
    return os.path.join(STICK, "Learned", "cases.jsonl")


def load_cases(limit=2000):
    out = []
    try:
        with open(db_path(), encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line: continue
                try:
                    c = json.loads(line)
                except ValueError:
                    continue
                if isinstance(c, dict): out.append(c)
    except OSError:
        pass
    return out[-limit:]


def _osfam(s):
    s = (s or "").lower()
    for k in ("windows 11", "windows 10", "windows", "macos", "raspberry", "debian", "ubuntu", "fedora", "arch", "linux"):
        if k in s: return k
    return s.split(" ")[0] if s else ""


def _major(build):
    m = re.match(r"(\d+(?:\.\d+)?)", build or "")
    return m.group(1) if m else ""


def hw_similarity(a, b):
    """0..1: how alike two computers are. Model counts most, then CPU/graphics maker, disk kind, system."""
    if not isinstance(a, dict) or not isinstance(b, dict): return 0.0
    same = lambda k: bool(a.get(k)) and a.get(k) != "unknown" and str(a.get(k)).lower() == str(b.get(k, "")).lower()
    s = 0.40 * same("model") + 0.12 * same("cpu") + 0.12 * same("gpu") + 0.12 * same("disk")
    s += 0.12 * (_osfam(a.get("os")) != "" and _osfam(a.get("os")) == _osfam(b.get("os")))
    s += 0.12 * (_major(a.get("os_build")) != "" and _major(a.get("os_build")) == _major(b.get("os_build")))
    return round(s, 3)


def rank(cases, want_keys, want_sig, hw, top=6):
    """Best past cases for this report: same hardware + same error signature first."""
    want_keys, want_sig = set(want_keys), set(want_sig)
    scored, seen = [], set()
    for c in reversed(cases):                       # newest first, so a repeated case keeps its latest result
        if c.get("fixed") not in ("yes", "no", "partly"): continue
        same = json.dumps([c.get("problems"), c.get("commands"), c.get("fixed")], sort_keys=True)
        if same in seen: continue
        seen.add(same)
        ck = {k for k in c.get("keys") or [] if isinstance(k, str)}
        cs = {k for k in c.get("sig") or [] if isinstance(k, str)}
        hit, shit = len(want_keys & ck), len(want_sig & cs)
        if hit < 2 and shit < 1: continue
        # the signature is the strong evidence: each shared fault name is worth three shared words
        base = hit + 3 * shit + (4 if want_sig and cs and want_sig == cs else 0)
        sim = hw_similarity(hw, c.get("hw"))
        score = base * (1.0 + 1.5 * sim) * (2 if c["fixed"] == "yes" else 1 if c["fixed"] == "partly" else 0.5)
        tier = 2 if shit and sim >= 0.5 else 1 if shit else 0     # same error on the same kind of computer first
        scored.append((tier, score, shit, sim, c))
    scored.sort(key=lambda x: (-x[0], -x[1]))
    return [x[1:] for x in scored[:top]]


def describe(score, shit, sim, c):
    why = []
    if shit: why.append("same error")
    if sim >= 0.7: why.append("same kind of computer")
    elif sim >= 0.35: why.append("similar computer")
    on = hw_text(c.get("hw")) if c.get("hw") else c.get("os", "?")
    res = ("FIXED IT" if c["fixed"] == "yes" else "partly fixed" if c["fixed"] == "partly"
           else "did NOT fix it, avoid repeating")
    probs = "; ".join(c.get("problems") or [])[:400]
    cmds = " && ".join(c.get("commands") or [])[:500]
    on = ("a computer (%s)" % on) if c.get("hw") else ("a %s computer" % on)
    return ("- On %s%s with: %s\n  ran: %s\n  result: %s"
            % (on, (" [" + ", ".join(why) + "]") if why else "", probs, cmds, res))


def _text(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def cmd_recall(report):
    try: text = _text(report)
    except OSError: return 0
    cases = load_cases()
    if not cases: return 0
    k, s = keys(text), signature(text)
    if not k and not s: return 0
    if not rank(cases, k, s, {}, 1): return 0        # nothing alike: don't spend seconds asking what computer this is
    for row in rank(cases, k, s, hardware()):
        print(describe(*row))
    return 0


def cmd_record(report, ailog, fixed):
    fixed = fixed if fixed in ("yes", "no", "partly") else "no"
    text = _text(report)
    cmds = []
    try:
        with open(ailog, encoding="utf-8", errors="replace") as f:
            cmds = [private(l[2:].rstrip("\n"), True) for l in f if l.startswith("$ ")]
    except OSError:
        pass
    case = {"date": time.strftime("%Y-%m-%d"), "os": "%s %s" % (platform.system(), platform.machine()),
            "problems": [private(p) for p in problems(text)], "commands": cmds, "fixed": fixed,
            "keys": keys(text), "sig": signature(text), "hw": hardware()}
    line = json.dumps(case, ensure_ascii=False) + "\n"
    os.makedirs(os.path.dirname(db_path()), exist_ok=True)
    with open(db_path(), "a", encoding="utf-8") as f:     # one write of one line: a half case is never saved
        f.write(line)
    try:
        print("Saved to the stick's memory. Repairs learned so far: %d." % len(load_cases(10 ** 9)))
    except (OSError, ValueError):
        pass        # saved already; a closed output must not make learn.sh save it a second time
    return 0


def main(argv):
    if len(argv) >= 2 and argv[0] == "recall": return cmd_recall(argv[1])
    if len(argv) >= 4 and argv[0] == "record": return cmd_record(argv[1], argv[2], argv[3])
    if argv[:1] == ["tag"]:
        print(json.dumps(hardware(), indent=1)); return 0
    if len(argv) >= 2 and argv[0] == "signature":
        print("\n".join(signature(_text(argv[1])))); return 0
    print("usage: learnhw.py recall <report> | record <report> <ai-log> <yes|no|partly> | tag | signature <report>")
    return 1


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception:
        # never a traceback: learn.sh takes over with its own (jq) path when this exits 3
        sys.exit(3)
