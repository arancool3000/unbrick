#!/usr/bin/env python3
"""Unbrick drive tools: look after USB sticks, SD cards and other drives, in plain words.
Works on Mac, Linux / Raspberry Pi and Windows with only the Python standard library.

  python3 drivetools.py list                      every drive, in plain words (the system disk is marked)
  python3 drivetools.py info <drive>              size, layout, file systems, maker, serial, USB IDs
  python3 drivetools.py health <drive>            0-100 health score with reasons (SMART, or a read test)
  python3 drivetools.py speed <drive>             read speed; write speed on a temporary file (nothing erased)
  python3 drivetools.py capacity <drive> --yes-erase-<name>   fake-capacity test. ERASES THE WHOLE DRIVE
  python3 drivetools.py inspect <drive>           look inside an unknown drive safely (read-only, virus scan)
  python3 drivetools.py fixunreadable <drive>     "drive is unreadable" with an empty partition table: rebuild it
  python3 drivetools.py wipe <drive> --yes-erase-<name>       erase before giving away or binning. ERASES ALL

<drive> is the name 'list' shows: sdb or /dev/sdb (Linux), disk4 (Mac), disk2 or E: (Windows).
Raw drive access needs admin rights (sudo on Mac and Linux). MODE=scan changes nothing; MODE=auto says yes
only to protective steps that are safe and undone by unplugging. Erasing always needs the --yes-erase flag.
The system disk and the Unbrick stick itself are never changed.
"""
import errno, glob, hashlib, json, mmap, os, platform, re, shutil, signal, stat, struct, subprocess, sys, tempfile, time

OS = "mac" if sys.platform == "darwin" else "windows" if os.name == "nt" else "linux"
MODE = (os.environ.get("MODE") or "ask").strip().lower()
MB = 1024 * 1024


def _find_stick():
    if os.environ.get("UNBRICK_STICK"): return os.environ["UNBRICK_STICK"]
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STICK = _find_stick()


class Stop(Exception):
    """A plain-English reason to stop. Printed as-is, never as a traceback."""


# ---------------------------------------------------------------- output the app understands

REPORT = None   # list of lines to save, when a subcommand keeps a report
WRITING = []    # set once a drive starts being changed, so an interruption is explained properly

def say(msg=""):
    try: print(msg, flush=True)
    except UnicodeEncodeError: print(msg.encode("ascii", "replace").decode(), flush=True)
    if REPORT is not None: REPORT.append(msg)

def ts(): return time.strftime("%H:%M:%S")
BUTTON = {"health": "Health", "speed": "Speed", "inspect": "Look inside", "capacity": "Real size", "fixunreadable": "Fix unreadable drive"}
def how(cmd, name): return f"Drive tools > {BUTTON[cmd]} (drivetools.py {cmd} {name})"
def step(n, m, title): say(""); say(f"[{n}/{m}] {title}")
def fixed(msg): say(f"{ts()} FIXED {msg}")
def warn(msg): say(f"{ts()} WARNING {msg}")
def alert(msg): say(f"{ts()} ALERT {msg}")
def found(msg): say(f"FOUND: {msg}")

def hsize(n):
    if n is None: return "unknown size"
    n = float(n)
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return f"{int(n)} bytes" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1000.0

def hdur(sec):
    sec = int(max(0, sec))
    if sec < 90: return f"{sec} s"
    if sec < 5400: return f"{sec // 60} min"
    return f"{sec // 3600} h {sec % 3600 // 60} min"

def clean(s):
    """Text from a drive or a tool, made safe to print on one line."""
    if s is None: return ""
    if isinstance(s, bytes): s = s.decode("utf-8", "replace")
    s = "".join(c if c.isprintable() else "?" for c in str(s))
    return s.strip()

def ask(question, auto_ok=False):
    """Yes/no from a person. MODE=scan: always no. MODE=auto: yes only if this step is marked safe."""
    if MODE == "scan": say(f"  {question} -> skipped (scan only)"); return False
    if MODE == "auto":
        if auto_ok: say(f"  {question} -> yes (automatic)"); return True
        say(f"  {question} -> skipped (a person has to say yes to this one)"); return False
    try:
        if sys.stdin and sys.stdin.isatty():
            a = input(f"  {question} [y/N] ")
        elif OS != "windows" and os.path.exists("/dev/tty"):
            with open("/dev/tty", "r+") as t:
                t.write(f"  {question} [y/N] "); t.flush(); a = t.readline()
        else:
            raise OSError
    except (OSError, EOFError):
        say(f"  {question} -> skipped (no one here to answer)"); return False
    return a.strip().lower() in ("y", "yes")


# ---------------------------------------------------------------- helpers that never raise

def run(cmd, timeout=120, binary=False, env=None, enc=None):
    """Run a command; returns (exit code, stdout, stderr). Missing programs give 127, timeouts 124."""
    kw = {}
    if not binary: kw = {"universal_newlines": True, "errors": "replace", "encoding": enc}
    if OS == "windows": kw["creationflags"] = 0x08000000   # no console window flashing up
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                           timeout=timeout, env=env, **kw)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, b"" if binary else "", b"" if binary else ""
    except (OSError, ValueError):
        return 127, b"" if binary else "", b"" if binary else ""

def ps(script, timeout=180):
    script = "try{[Console]::OutputEncoding=[Text.Encoding]::UTF8}catch{};" + script      # or names with accents come back garbled
    return run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script], timeout, enc="utf-8")

def ps_json(script, timeout=180):
    rc, out, _ = ps(script, timeout)
    try:
        j = json.loads(out.strip().lstrip("\ufeff") or "null")
    except ValueError:
        return []
    if j is None: return []
    return j if isinstance(j, list) else [j]

def readf(path):
    try:
        with open(path, errors="replace") as f: return f.read().strip()
    except (OSError, ValueError):
        return ""

def plist(cmd):
    import plistlib
    rc, out, _ = run(cmd, binary=True)
    if rc != 0 or not out: return {}
    try: return plistlib.loads(out)
    except Exception: return {}

def is_admin():
    if OS == "windows":
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return os.geteuid() == 0

def need_admin(what):
    if is_admin(): return
    me = "python3 " + os.path.basename(__file__) + " " + " ".join(sys.argv[1:])
    if OS == "windows":
        raise Stop(f"{what} needs admin rights. Open Unbrick (or PowerShell) with 'Run as administrator' and try again.")
    raise Stop(f"{what} needs admin rights. Run it again with sudo:  sudo {me}")

def u16(b, o): return struct.unpack_from("<H", b, o)[0]
def u32(b, o): return struct.unpack_from("<I", b, o)[0]
def u64(b, o): return struct.unpack_from("<Q", b, o)[0]


# ---------------------------------------------------------------- what a drive looks like to us

class Disk:
    def __init__(self):
        self.name = ""        # short name: sdb, disk4, disk2. Also what --yes-erase-<name> must say
        self.node = ""        # what to show: /dev/sdb, /dev/disk4, disk 2
        self.raw = ""         # path for raw reads and writes
        self.size = None; self.sector = 512
        self.model = ""; self.vendor = ""; self.serial = ""
        self.bus = ""         # usb, sata, nvme, sd, virtual...
        self.kind = "drive"   # plain words
        self.ssd = None; self.removable = False
        self.system = False; self.stick = False
        self.parts = []       # dicts: name node size fs label mount
        self.pttype = ""      # MBR, GPT, none
        self.usb = {}         # vid pid vendor product serial speed path
        self.busy = []        # reasons the system is using it (LVM, RAID, swap...)
        self.whole_fs = ""; self.whole_label = ""; self.whole_mount = ""
        self.extra = {}

    def desc(self):
        bits = [hsize(self.size), self.kind]
        m = " ".join(x for x in (self.vendor, self.model) if x)
        if m: bits.append(m)
        return ", ".join(bits)

    def about(self):
        """desc() plus the names on it: what tells one 64 GB card from another."""
        names = [n for n in [p.get("label") for p in self.parts] + [self.whole_label] if n]
        return self.desc() + (", holding " + " and ".join(f"'{n}'" for n in names[:4]) if names else "")

    def mounted(self):
        return [p for p in open_up(self.parts) if p.get("mount")] + ([{"name": self.name, "mount": self.whole_mount}] if self.whole_mount else [])


FS_NAME = {"vfat": "FAT", "exfat": "exFAT", "ntfs": "NTFS (Windows)", "hfsplus": "Mac OS Extended", "apfs": "APFS (Mac)", "crypto_LUKS": "encrypted (Linux)", "BitLocker": "encrypted (BitLocker)"}

def open_up(parts):
    """The parts that can hold files: on a Mac an APFS partition is a box with the real volumes inside."""
    return [v for p in parts for v in (p.get("apfs") or [p])]


# ----- Linux

LX_SYSTEM = ("/", "/boot", "/boot/efi", "/boot/firmware", "/efi", "/usr", "/var", "/home")

def lx_dev_of(path):
    """Block device a path lives on (by number; btrfs hides the number, so then by its mount entry). '' if none."""
    try: st = os.stat(path)
    except OSError: return ""
    k = os.path.basename(os.path.realpath(f"/sys/dev/block/{os.major(st.st_dev)}:{os.minor(st.st_dev)}"))
    if os.path.exists("/sys/class/block/" + k): return k
    for line in readf("/proc/self/mountinfo").splitlines():
        a, _, b = line.partition(" - "); f, g = a.split(), b.split()
        if len(f) > 4 and len(g) > 1 and f[2] == f"{os.major(st.st_dev)}:{os.minor(st.st_dev)}" and g[1].startswith("/dev/"):
            return os.path.basename(os.path.realpath(g[1]))
    return ""

def lx_mounts():
    mounts = {}
    for line in readf("/proc/self/mounts").splitlines():
        f = line.split()
        if len(f) < 2 or not f[0].startswith("/dev/"): continue
        src = os.path.basename(os.path.realpath(f[0]))
        mnt = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), f[1])
        mounts.setdefault(src, mnt)
    return mounts

def lx_swaps():
    s = set()
    for line in readf("/proc/swaps").splitlines()[1:]:
        f = line.split()
        if f and f[0].startswith("/dev/"): s.add(os.path.basename(os.path.realpath(f[0])))
    return s

def lx_parent(k):
    p = os.path.realpath("/sys/class/block/" + k)
    if os.path.exists(os.path.join(p, "partition")): return os.path.basename(os.path.dirname(p))
    return k

def lx_closure(k, out):
    """k, its whole disk, and everything underneath it (LVM, RAID, encryption)."""
    if not k or k in out: return
    out.add(k)
    par = lx_parent(k)
    if par != k: lx_closure(par, out)
    for s in glob.glob(f"/sys/class/block/{k}/slaves/*"): lx_closure(os.path.basename(s), out)

def lx_lsblk():
    info = {}
    for cols in ("KNAME,FSTYPE,LABEL,MODEL,VENDOR,SERIAL,TRAN,PTTYPE", "KNAME,FSTYPE,LABEL,MODEL"):
        rc, out, _ = run(["lsblk", "-P", "-o", cols], 30)
        if rc == 0 and out: break
    else:
        return info
    for line in out.splitlines():
        row = {}
        for k, v in re.findall(r'([A-Z:_-]+)="((?:[^"\\]|\\.)*)"', line):
            v = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), v)
            row[k] = v.strip()
        if row.get("KNAME"): info[row["KNAME"]] = row
    return info

def lx_blkid(node):
    if not is_admin(): return {}
    rc, out, _ = run(["blkid", "-p", "-o", "export", node], 20)
    d = {}
    for line in out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1); d[k] = v
    return d

def lx_usb_dir(k):
    p = os.path.realpath(f"/sys/block/{k}/device")
    while p.startswith("/sys/") and p != "/sys":
        if os.path.exists(os.path.join(p, "idVendor")): return p
        p = os.path.dirname(p)
    return ""

def lx_usb(k):
    d = lx_usb_dir(k)
    if not d: return {}
    u = {"path": d, "vid": readf(d + "/idVendor"), "pid": readf(d + "/idProduct"), "vendor": readf(d + "/manufacturer"),
         "product": readf(d + "/product"), "serial": readf(d + "/serial"), "speed": readf(d + "/speed"), "version": readf(d + "/version")}
    if shutil.which("lsusb") and u["vid"]:
        rc, out, _ = run(["lsusb", "-d", f"{u['vid']}:{u['pid']}"], 15)
        m = re.search(r"ID [0-9a-fA-F]{4}:[0-9a-fA-F]{4}\s+(.*)", out or "")
        if m: u["lsusb"] = m.group(1).strip()
    return u

def lx_disks():
    mounts, swaps, lsb = lx_mounts(), lx_swaps(), lx_lsblk()
    sysset = set()
    for k, mnt in mounts.items():
        if mnt in LX_SYSTEM: lx_closure(k, sysset)
    for k in swaps: lx_closure(k, sysset)
    for p in LX_SYSTEM: lx_closure(lx_dev_of(p), sysset)     # a mount can be listed as /dev/root, or hidden behind another one
    stickset = set()
    lx_closure(lx_dev_of(STICK), stickset)
    disks = []
    try: names = sorted(os.listdir("/sys/block"))
    except OSError: names = []
    for name in names:
        if re.match(r"(ram|zram|sr|fd)\d", name): continue
        base = "/sys/block/" + name
        try: sectors = int(readf(base + "/size") or 0)
        except ValueError: sectors = 0
        if sectors <= 0: continue
        d = Disk(); d.name = name; d.node = d.raw = "/dev/" + name; d.size = sectors * 512
        try: d.sector = int(readf(base + "/queue/logical_block_size") or 512)
        except ValueError: pass
        L = lsb.get(name, {})
        d.removable = readf(base + "/removable") == "1"
        rot = readf(base + "/queue/rotational")
        d.vendor = clean(L.get("VENDOR") or readf(base + "/device/vendor"))
        d.model = clean(L.get("MODEL") or readf(base + "/device/model") or readf(base + "/device/name"))
        if re.match(r"^0x[0-9a-fA-F]+$", d.vendor): d.vendor = ""     # a bus ID, not a maker's name
        if re.match(r"^0x[0-9a-fA-F]+$", d.model): d.model = ""
        d.serial = clean(L.get("SERIAL") or readf(base + "/device/serial"))
        d.pttype = {"dos": "MBR", "gpt": "GPT"}.get(L.get("PTTYPE", ""), L.get("PTTYPE", ""))
        d.whole_fs, d.whole_label = L.get("FSTYPE", ""), clean(L.get("LABEL", ""))
        d.whole_mount = mounts.get(name, "")
        d.usb = lx_usb(name)
        tran = L.get("TRAN", "") or ("usb" if d.usb else "")
        for p in sorted(os.listdir(base)):
            if not os.path.exists(os.path.join(base, p, "partition")): continue
            P = lsb.get(p, {})
            try: psize = int(readf(f"{base}/{p}/size") or 0) * 512
            except ValueError: psize = 0
            part = {"name": p, "node": "/dev/" + p, "size": psize, "fs": P.get("FSTYPE", ""), "label": clean(P.get("LABEL", "")),
                    "mount": mounts.get(p, "")}
            if not part["fs"]:
                b = lx_blkid(part["node"]); part["fs"] = b.get("TYPE", ""); part["label"] = part["label"] or clean(b.get("LABEL", ""))
            if p in swaps: d.busy.append(f"{p} is in use as swap")
            for h in os.listdir(f"{base}/{p}/holders") if os.path.isdir(f"{base}/{p}/holders") else []:
                d.busy.append(f"{p} is in use by {h} (LVM, RAID or encryption)")
            d.parts.append(part)
        if not d.parts and not d.whole_fs:
            b = lx_blkid(d.node); d.whole_fs = b.get("TYPE", ""); d.whole_label = d.whole_label or clean(b.get("LABEL", ""))
        for h in os.listdir(base + "/holders") if os.path.isdir(base + "/holders") else []:
            d.busy.append(f"it is in use by {h} (LVM, RAID or encryption)")
        if name in swaps: d.busy.append("it is in use as swap")
        d.system = name in sysset or any(p["name"] in sysset for p in d.parts)
        d.stick = name in stickset or any(p["name"] in stickset for p in d.parts)
        if name.startswith("nvme"): d.bus, d.kind, d.ssd = "nvme", "NVMe SSD", True
        elif name.startswith("mmcblk"):
            d.bus = "sd"; d.kind = "eMMC (built-in memory)" if readf(base + "/device/type") == "MMC" else "SD card"; d.ssd = True
        elif name.startswith("loop"): d.bus, d.kind = "virtual", "virtual disk (loop, backed by a file)"
        elif name.startswith("dm-"): d.bus, d.kind = "virtual", f"mapped disk ({clean(readf(base + '/dm/name')) or 'device-mapper'})"
        elif name.startswith("md"): d.bus, d.kind = "virtual", "RAID set"
        elif name.startswith("vd") or name.startswith("xvd"): d.bus, d.kind = "virtual", "virtual machine disk"
        else:
            d.bus = tran or "sata"
            d.ssd = (rot == "0") if rot in ("0", "1") else None
            if d.bus == "usb":
                d.kind = "USB stick" if d.removable or (d.size or 0) < 300e9 else ("USB SSD" if d.ssd else "USB hard drive")
            elif d.bus == "mmc": d.kind = "SD card"
            else: d.kind = "SSD" if d.ssd else "hard drive" if d.ssd is False else "drive"
        disks.append(d)
    return disks


# ----- Mac

def mac_whole(ident):
    m = re.match(r"(disk\d+)", ident or "")
    return m.group(1) if m else ""

MAC_FS = {"Windows_FAT_32": "FAT32", "DOS_FAT_32": "FAT32", "Windows_FAT_16": "FAT16", "DOS_FAT_16": "FAT16",
          "DOS_FAT_12": "FAT12", "Windows_NTFS": "NTFS or exFAT", "Apple_HFS": "Mac OS Extended", "Apple_APFS": "APFS",
          "Linux": "Linux (ext)", "Linux_Swap": "Linux swap", "EFI": "EFI", "Microsoft Basic Data": "Windows data (FAT, exFAT or NTFS)"}

def mac_disks():
    lst = plist(["diskutil", "list", "-plist"])
    entries = lst.get("AllDisksAndPartitions", []) if isinstance(lst, dict) else []
    containers = {e.get("DeviceIdentifier"): e for e in entries if "APFSPhysicalStores" in e}

    def physical(ident, seen=None):
        seen = seen or set(); w = mac_whole(ident)
        if not w or w in seen: return set()
        seen.add(w)
        if w in containers:
            out = set()
            for s in containers[w].get("APFSPhysicalStores", []): out |= physical(s.get("DeviceIdentifier", ""), seen)
            return out
        return {w}

    def owner(path):
        i = plist(["diskutil", "info", "-plist", path])
        return physical(i.get("ParentWholeDisk") or i.get("DeviceIdentifier") or "")

    sysset, stickset = owner("/"), owner(STICK)
    # an old CoreStorage Mac (or diskutil not answering) hides which real disk it runs from: then protect every likely one
    unsure = not sysset or any(plist(["diskutil", "info", "-plist", x]).get("VirtualOrPhysical") == "Virtual" for x in sysset)
    store_vols, inside = {}, {}   # partition holding an APFS container -> volume names, and the volumes themselves
    for c in containers.values():
        names = []
        for v in c.get("APFSVolumes", []):
            if v.get("VolumeName") and v["VolumeName"] not in names: names.append(v["VolumeName"])
        vols = [{"name": v["DeviceIdentifier"], "node": "/dev/" + v["DeviceIdentifier"], "size": v.get("Size"), "fs": "APFS", "label": clean(v.get("VolumeName")),
                 "mount": v.get("MountPoint", "")} for v in c.get("APFSVolumes", []) if v.get("DeviceIdentifier") and not v.get("OSInternal")]
        for s in c.get("APFSPhysicalStores", []): store_vols[s.get("DeviceIdentifier")] = names; inside[s.get("DeviceIdentifier")] = vols
    disks = []
    for e in entries:
        ident = e.get("DeviceIdentifier", "")
        if not ident or "APFSPhysicalStores" in e: continue
        info = plist(["diskutil", "info", "-plist", ident])
        d = Disk(); d.name = ident; d.node = "/dev/" + ident; d.raw = "/dev/r" + ident
        d.size = info.get("TotalSize") or e.get("Size"); d.sector = info.get("DeviceBlockSize") or 512
        d.model = clean(info.get("MediaName", "")); d.extra["info"] = info
        content = e.get("Content", "")
        d.pttype = {"GUID_partition_scheme": "GPT", "FDisk_partition_scheme": "MBR", "Apple_partition_scheme": "Apple (old)"}.get(content, "")
        if not d.pttype and content: d.whole_fs = MAC_FS.get(content, content)
        d.whole_label = clean(e.get("VolumeName", "")); d.whole_mount = e.get("MountPoint", "")
        for p in e.get("Partitions", []):
            pid = p.get("DeviceIdentifier", "")
            pi = plist(["diskutil", "info", "-plist", pid])
            fs = pi.get("FilesystemUserVisibleName") or pi.get("FilesystemName") or MAC_FS.get(p.get("Content", ""), p.get("Content", ""))
            label = p.get("VolumeName") or ", ".join(store_vols.get(pid, []))
            d.parts.append({"name": pid, "node": "/dev/" + pid, "size": p.get("Size"), "fs": clean(fs), "label": clean(label),
                            "mount": p.get("MountPoint", ""), "apfs": inside.get(pid, [])})
        bus = info.get("BusProtocol", "")
        d.ssd = info.get("SolidState")
        d.removable = bool(info.get("RemovableMediaOrExternalDevice") or info.get("Removable"))
        d.system = ident in sysset or bool(e.get("OSInternal")) or unsure and (
            not info or bool(info.get("Internal")) or any(p.get("Content") == "Apple_CoreStorage" for p in e.get("Partitions", [])))
        d.stick = ident in stickset
        if not stickset and STICK.startswith("/Volumes/") and not d.system: d.busy.append("Unbrick can't tell which drive is its own stick just now")
        if bus == "USB": d.bus, d.kind = "usb", "USB stick" if (d.size or 0) < 300e9 else "USB drive"
        elif bus == "Disk Image": d.bus, d.kind = "virtual", "disk image"
        elif bus in ("Secure Digital", "SD"): d.bus, d.kind = "sd", "SD card"
        elif bus in ("Apple Fabric", "PCI-Express", "PCI", "NVMe"): d.bus, d.kind = "nvme", "internal SSD" if info.get("Internal") else "SSD"
        elif bus == "SATA": d.bus, d.kind = "sata", "SSD" if d.ssd else "hard drive"
        else: d.bus, d.kind = (bus or "").lower(), ("internal " if info.get("Internal") else "") + "drive"
        disks.append(d)
    return disks

def mac_usb(bsd):
    """USB maker and product IDs: system_profiler (older macOS lists bsd_name), else the I/O registry."""
    for t in ("SPUSBDataType", "SPUSBHostDataType"):
        rc, out, _ = run(["system_profiler", "-json", t], 60)
        try: j = json.loads(out or "{}")
        except ValueError: continue
        hit = []

        def walk(x, dev):
            if isinstance(x, dict):
                if "vendor_id" in x or "product_id" in x: dev = x
                if x.get("bsd_name") == bsd and dev: hit.append(dev)
                for v in x.values(): walk(v, dev)
            elif isinstance(x, list):
                for v in x: walk(v, dev)
        walk(j, None)
        if hit:
            h = hit[0]
            vid = re.match(r"(0x[0-9a-fA-F]+)\s*(?:\((.*)\))?", h.get("vendor_id", "") or "")
            return {"vid": vid.group(1)[2:].zfill(4) if vid else "", "vendor": (vid.group(2) if vid and vid.group(2) else h.get("manufacturer", "")),
                    "pid": (h.get("product_id", "") or "").replace("0x", "").zfill(4), "product": h.get("_name", ""),
                    "serial": h.get("serial_num", ""), "speed": h.get("device_speed", "")}
    tree = plist(["ioreg", "-r", "-c", "IOUSBHostDevice", "-l", "-a"])

    def walk2(node, last):
        if isinstance(node, dict):
            if "idVendor" in node: last = node
            if node.get("BSD Name") == bsd: return last
            for c in node.get("IORegistryEntryChildren", []) or []:
                r = walk2(c, last)
                if r: return r
        return None
    for top in tree if isinstance(tree, list) else [tree]:
        n = walk2(top, None)
        if n:
            sp = {0: "1.5 Mb/s (USB 1)", 1: "12 Mb/s (USB 1)", 2: "480 Mb/s (USB 2)", 3: "5 Gb/s (USB 3)", 4: "10 Gb/s (USB 3)"}
            return {"vid": "%04x" % n.get("idVendor", 0), "pid": "%04x" % n.get("idProduct", 0),
                    "vendor": n.get("USB Vendor Name", ""), "product": n.get("USB Product Name") or n.get("kUSBProductString", ""),
                    "serial": n.get("USB Serial Number") or n.get("kUSBSerialNumberString", ""), "speed": sp.get(n.get("Device Speed"), "")}
    return {}


# ----- Windows

WIN_ENUM = r"""
$ErrorActionPreference='SilentlyContinue'
$out=@(); $dds=@(Get-CimInstance Win32_DiskDrive); $pds=@(Get-PhysicalDisk)
foreach($d in Get-Disk){
  $parts=@(Get-Partition -DiskNumber $d.Number | ForEach-Object { $v=$_ | Get-Volume
    [pscustomobject]@{N=$_.PartitionNumber;Size=$_.Size;Letter="$($_.DriveLetter)".Trim([char]0);FS="$($v.FileSystem)";Label="$($v.FileSystemLabel)";Type="$($_.Type)"} })
  $dd=$dds | Where-Object { $_.Index -eq $d.Number } | Select-Object -First 1
  $id="$($dd.PNPDeviceID)"; $usb=''
  for($i=0;$i -lt 4 -and $id;$i++){ $id="$((Get-PnpDeviceProperty -InstanceId $id -KeyName DEVPKEY_Device_Parent).Data)"
    if($id -match 'VID_[0-9A-Fa-f]{4}&PID_[0-9A-Fa-f]{4}'){ $usb=$id; break } }
  $usbname=''; if($usb){ $usbname="$((Get-PnpDevice -InstanceId $usb).FriendlyName)" }
  $pd=$pds | Where-Object { "$($_.DeviceId)" -eq "$($d.Number)" } | Select-Object -First 1
  $out+=[pscustomobject]@{Number=$d.Number;Name="$($d.FriendlyName)";Serial="$($d.SerialNumber)".Trim();Size=$d.Size;
    Style="$($d.PartitionStyle)";Boot=[bool]$d.IsBoot;System=[bool]$d.IsSystem;Bus="$($d.BusType)";Offline=[bool]$d.IsOffline;
    ReadOnly=[bool]$d.IsReadOnly;Sector=$d.LogicalSectorSize;Media="$($pd.MediaType)";Health="$($pd.HealthStatus)";
    Parts=$parts;Usb=$usb;UsbName=$usbname;Mfr="$($dd.Manufacturer)"}
}
ConvertTo-Json -InputObject @($out) -Depth 5 -Compress
"""

def win_disks():
    rows = ps_json(WIN_ENUM)
    stick_letter = os.path.splitdrive(STICK)[0].rstrip(":").upper()
    disks = []
    for r in rows:
        if not isinstance(r, dict) or r.get("Number") is None: continue
        d = Disk(); n = int(r["Number"])
        d.name = f"disk{n}"; d.node = f"disk {n}"; d.raw = r"\\.\PhysicalDrive%d" % n; d.extra["number"] = n
        d.size = r.get("Size"); d.sector = r.get("Sector") or 512
        d.model = clean(r.get("Name")); d.serial = clean(r.get("Serial"))
        d.pttype = {"MBR": "MBR", "GPT": "GPT", "RAW": "none"}.get(r.get("Style", ""), r.get("Style", ""))
        parts = r.get("Parts") or []
        if isinstance(parts, dict): parts = [parts]
        for p in parts:
            letter = clean(p.get("Letter"))
            d.parts.append({"name": f"{d.name}p{p.get('N')}", "node": f"partition {p.get('N')}" + (f" ({letter}:)" if letter else ""),
                            "size": p.get("Size"), "fs": clean(p.get("FS")), "label": clean(p.get("Label")),
                            "mount": (letter + ":\\") if letter else "", "letter": letter})
        d.system = bool(r.get("Boot") or r.get("System"))
        d.stick = bool(stick_letter) and any(p.get("letter", "").upper() == stick_letter for p in d.parts)
        bus = (r.get("Bus") or "").upper(); media = r.get("Media") or ""
        d.ssd = True if media == "SSD" else False if media == "HDD" else None
        d.extra["health"] = r.get("Health"); d.extra["offline"] = r.get("Offline")
        m = re.search(r"VID_([0-9A-Fa-f]{4})&PID_([0-9A-Fa-f]{4})(?:\\(.*))?", r.get("Usb") or "")
        if m: d.usb = {"vid": m.group(1).lower(), "pid": m.group(2).lower(), "product": clean(r.get("UsbName")),
                       "serial": clean(m.group(3) or ""), "vendor": ""}
        if bus == "USB": d.bus, d.kind = "usb", "USB stick" if (d.size or 0) < 300e9 else "USB drive"
        elif bus == "NVME": d.bus, d.kind = "nvme", "NVMe SSD"
        elif bus == "SD" or bus == "MMC": d.bus, d.kind = "sd", "SD card" if bus == "SD" else "eMMC (built-in memory)"
        elif "VIRTUAL" in bus or bus == "FILE BACKED VIRTUAL": d.bus, d.kind = "virtual", "virtual disk"
        else: d.bus, d.kind = bus.lower(), "SSD" if d.ssd else "hard drive" if d.ssd is False else "drive"
        disks.append(d)
    return disks


def all_disks():
    if OS == "linux": return lx_disks()
    if OS == "mac": return mac_disks()
    return win_disks()

def find_disk(arg):
    """Turn what the person typed into (disk, partition-or-None). Explains in words when it can't."""
    arg = (arg or "").strip().strip('"').strip("'")
    if not arg: raise Stop("Say which drive, for example:  drivetools.py info sdb   ('list' shows the names).")
    disks = all_disks()
    if not disks: raise Stop("Couldn't read the list of drives on this computer. Try again with admin rights.")
    key = arg
    if OS == "linux":
        if os.path.exists(arg) or arg.startswith("/dev/"): key = os.path.basename(os.path.realpath(arg))
        elif os.path.exists("/dev/" + arg): key = os.path.basename(os.path.realpath("/dev/" + arg))
    elif OS == "mac":
        key = re.sub(r"^(/dev/)?r?(disk\d+(s\d+)?)$", r"\2", arg)
    else:
        a = arg.upper().replace("\\\\.\\", "")
        m = re.match(r"^(?:PHYSICALDRIVE|DISK\s*)?(\d+)$", a)
        if m: key = f"disk{int(m.group(1))}"
        m = re.match(r"^([A-Z]):?\\?$", a)
        if m:
            for d in disks:
                for p in d.parts:
                    if p.get("letter", "").upper() == m.group(1): return d, p
            raise Stop(f"No drive is open as {m.group(1)}: right now. 'list' shows the drives.")
    for d in disks:
        if d.name == key: return d, None
        for p in d.parts + open_up(d.parts):
            if p["name"] == key: return d, p
    raise Stop(f"There's no drive called '{clean(arg)[:40]}'. Run 'drivetools.py list' to see the names. "
               "If you just plugged it in, wait a few seconds and try again.")

def whole_disk_only(disk, part, cmd):
    if part: raise Stop(f"{part['name']} is one partition. '{cmd}' works on the whole drive: use {disk.name} "
                        f"(and check that's really the drive you mean).")

def refuse_if_protected(disk, what):
    if disk.system:
        raise Stop(f"{disk.name} is the system disk (this computer runs from it). Unbrick won't {what} it. "
                   "To check this computer, use Scan and Fix instead.")
    if disk.stick:
        raise Stop(f"{disk.name} is the Unbrick stick itself, so it won't {what} it.")
    if disk.busy:
        raise Stop(f"{disk.name} is being used by this computer: " + "; ".join(disk.busy) + ". Unbrick won't " + what + " it.")

SEEN = os.path.join("Reports", "drive-names.json")
def identity(disk):
    """Size, make and serial, and what's on it: two cards in the same reader differ only in what's on them."""
    return [disk.size, disk.vendor, disk.model, disk.serial, [[p["name"], p.get("size"), p.get("label") or ""] for p in disk.parts], disk.whole_label]

def vanished(disk):
    """True when the drive has gone since we started. (No answer at all from the computer isn't proof of that.)"""
    now = all_disks()
    return bool(now) and not any(d.name == disk.name and identity(d)[:4] == identity(disk)[:4] for d in now)

def blame_the_drive(disk, during, erased=False):
    """An unplugged drive gives the same errors as a broken or fake one: check before calling it either."""
    if vanished(disk):
        raise Stop(f"{disk.name} disappeared during {during}: it was unplugged, or it dropped out by itself. So there's no result"
                   + (", and part of it is already erased" if erased else "") + ". Plug it straight into the computer (not through a hub) and "
                   "run this again. If it keeps dropping out, it's failing.")

REFUSED = (errno.EACCES, errno.EPERM, errno.EROFS, errno.EBADF)      # the computer said no: this says nothing about the drive
NOWRITE = "wouldn't let anything be written, so nothing was changed. Look for a lock switch on the side of the card or stick, close programs using it, or try unlock in Format & fix drives."

def begin_writing(disk):
    """The go-ahead is used up now; from here on, stopping leaves the drive half done."""
    WRITING.append(disk.name)
    try: os.remove(os.path.join(STICK, SEEN))
    except OSError: pass

def check_same_drive(disk):
    """Names like sdb and disk4 move to another drive after replugging. Look again just before writing."""
    now = next((d for d in all_disks() if d.name == disk.name), None)
    if now is None: raise Stop(f"{disk.name} isn't there any more. Was it unplugged? Nothing was changed.")
    if identity(now) != identity(disk):
        raise Stop(f"{disk.name} is a different drive now ({now.about()}). Drives were unplugged or swapped, so Unbrick stopped. Nothing was changed.")
    refuse_if_protected(now, "change")

def need_erase_flag(disk, flags, what):
    want = "--yes-erase-" + disk.name.lower()
    if MODE == "scan" and want in flags: raise Stop(f"This is a check only (MODE=scan), so {disk.name} was not erased. Nothing was changed.")
    seen = os.path.join(STICK, SEEN)
    try: names = json.loads(readf(seen) or "{}")
    except ValueError: names = {}
    if want in flags:
        was = names.get(disk.name)
        if was and was[0] != identity(disk):
            try: os.remove(seen)
            except OSError: pass
            raise Stop(f"{disk.name} is not the drive it was when you were asked: it was {was[1]}, now it is {disk.about()}. Names move when drives "
                       f"are replugged. Nothing was changed. If this really is the drive to erase, run the same command again.")
        return
    try:      # remember which drive this name meant, so the go-ahead can't land on another one
        os.makedirs(os.path.dirname(seen), exist_ok=True); names[disk.name] = [identity(disk), disk.about()]
        with open(seen, "w", encoding="utf-8") as f: json.dump(names, f)
    except OSError: pass
    other = [f for f in flags if f.startswith("--yes-erase-")]
    if other:
        raise Stop(f"{other[0]} names a different drive. To {what} {disk.name}, the flag must be {want}. Nothing was changed.")
    raise Stop(f"This would ERASE EVERYTHING on {disk.name} ({disk.about()}). If that's really the right drive, "
               f"run the same command again with {want} at the end. Nothing was changed.")


# ---------------------------------------------------------------- raw access

class RawDev:
    """Raw reads and writes on a whole drive, bypassing the computer's cache where it can."""

    def __init__(self, disk, write=False):
        self.disk = disk; self.fd = None; self.direct = False; self.buf = None; self.bufsize = 0
        flags = os.O_RDWR if write else os.O_RDONLY
        if OS == "windows": flags |= getattr(os, "O_BINARY", 0)
        if OS == "linux" and write: flags |= os.O_EXCL     # Linux then refuses a drive that's in use in ways mounts don't show (ZFS, Btrfs, RAID)
        try:
            if OS == "linux" and hasattr(os, "O_DIRECT"):
                try:
                    self.fd = os.open(disk.raw, flags | os.O_DIRECT); self.direct = True
                except OSError as e:
                    if e.errno in (errno.EACCES, errno.EPERM, errno.ENOENT, errno.EBUSY, errno.EROFS): raise
                    self.fd = None
            if self.fd is None: self.fd = os.open(disk.raw, flags)
        except OSError as e:
            if e.errno in (errno.EACCES, errno.EPERM): need_admin("Opening the drive directly"); raise Stop(
                f"The computer won't let Unbrick {'write to' if write else 'read'} {disk.name} directly. " + (
                "It may be write-protected (look for a lock switch on the side of the card or stick) or in use by another program." if write else "Another program may have locked it."))
            if e.errno == errno.ENOENT: raise Stop(f"{disk.name} isn't there any more. Was it unplugged?")
            if e.errno == errno.EBUSY: raise Stop(f"{disk.name} is in use by this computer. Close any windows or programs using it and try again. If it belongs to a set of drives (RAID, ZFS or Btrfs), leave it alone.")
            if e.errno == errno.EROFS: raise Stop(f"{disk.name} is write-protected. Check for a lock switch on the side of the card or stick.")
            raise Stop(f"Couldn't open {disk.name} ({os.strerror(e.errno) if e.errno else 'unknown reason'}). Is it still plugged in?")
        try:
            end = os.lseek(self.fd, 0, os.SEEK_END)
            if end > 0 and (not disk.size or OS == "linux"): disk.size = end
        except OSError:
            pass
        self.size = disk.size or 0

    def _buffer(self, n):
        if self.bufsize < n:
            if self.buf is not None: self.buf.close()
            self.buf = mmap.mmap(-1, n); self.bufsize = n
        return self.buf

    def read(self, off, n):
        if self.direct:
            b = self._buffer(n); os.lseek(self.fd, off, os.SEEK_SET)
            mv = memoryview(b)
            try: got = os.readv(self.fd, [mv[:n]])
            finally: mv.release()
            return b[:got]
        os.lseek(self.fd, off, os.SEEK_SET)
        out = b""
        while len(out) < n:
            chunk = os.read(self.fd, n - len(out))
            if not chunk: break
            out += chunk
        return out

    def write(self, off, data):
        n = len(data)
        os.lseek(self.fd, off, os.SEEK_SET)
        if self.direct:
            b = self._buffer(n); b[:n] = data
            mv = memoryview(b)
            try: wrote = os.writev(self.fd, [mv[:n]])
            finally: mv.release()
        else:
            wrote = os.write(self.fd, data)
        if wrote != n: raise OSError(errno.EIO, "short write")

    def sync(self):
        try: os.fsync(self.fd)
        except OSError: pass
        if OS == "linux" and not self.direct and hasattr(os, "posix_fadvise"):
            try: os.posix_fadvise(self.fd, 0, 0, os.POSIX_FADV_DONTNEED)
            except OSError: pass

    def close(self):
        try:
            if self.fd is not None: os.close(self.fd)
        except OSError: pass
        self.fd = None
        if self.buf is not None:
            try: self.buf.close()
            except Exception: pass
            self.buf = None

    def __enter__(self): return self
    def __exit__(self, *a): self.close()


def release_disk(disk):
    """Close every open partition so the whole drive can be written. Stops (in words) if one won't let go."""
    check_same_drive(disk)
    if OS == "linux":
        for p in disk.mounted():
            node = "/dev/" + p["name"]
            for _ in range(20):                             # the same partition can be open in more than one place
                rc, _, _ = run(["umount", node], 60)
                if rc != 0 or p["name"] not in lx_mounts(): break
            if p["name"] in lx_mounts(): raise Stop(f"Couldn't close {p['name']}: something is still using it. Close any windows "
                                   "or programs showing that drive and try again. Nothing was changed.")
            say(f"  closed {p['name']}")
        still = [k for k in lx_mounts() if lx_parent(k) == disk.name]
        if still: raise Stop(f"{still[0]} was opened again by another program. Close it and try again. Nothing was changed.")
    elif OS == "mac":
        rc, _, _ = run(["diskutil", "unmountDisk", disk.node], 120)
        if rc != 0: raise Stop(f"Couldn't close {disk.name}: something is still using it. Quit programs using "
                               "the drive (and close its Finder windows), then try again. Nothing was changed.")
    else:
        win_lock(disk)

def give_back_disk(disk):
    """Let the computer see the drive again after raw writes."""
    if OS == "linux":
        rc, _, _ = run(["blockdev", "--rereadpt", disk.node], 30)
        if rc != 0: run(["partx", "-u", disk.node], 30); run(["partx", "-a", disk.node], 30)
        run(["udevadm", "settle", "--timeout=10"], 20)
    elif OS == "mac":
        run(["diskutil", "mountDisk", disk.node], 60)
    else:
        win_unlock(disk)
        ps(f"Update-Disk -Number {disk.extra.get('number')}", 60)


# Windows can't take a USB stick or SD card "offline", and refuses writes to a drive while its volumes are open. So every
# volume on it is locked (which fails if any program has a file open there), closed, and kept locked until the job is done.

WIN_BAD = (None, 0, -1, 2 ** 64 - 1, 2 ** 32 - 1)      # what a failed CreateFile gives back
LOCK, DISMOUNT, EXTENTS, DEVNUM = 0x90018, 0x90020, 0x560000, 0x2D1080

def win_api():
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    for f, res, args in (("CreateFileW", w.HANDLE, [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]),
                         ("DeviceIoControl", w.BOOL, [w.HANDLE, w.DWORD, w.LPVOID, w.DWORD, w.LPVOID, w.DWORD, ctypes.POINTER(w.DWORD), w.LPVOID]),
                         ("FindFirstVolumeW", w.HANDLE, [w.LPWSTR, w.DWORD]), ("FindNextVolumeW", w.BOOL, [w.HANDLE, w.LPWSTR, w.DWORD]),
                         ("FindVolumeClose", w.BOOL, [w.HANDLE]), ("CloseHandle", w.BOOL, [w.HANDLE])):
        getattr(k, f).restype = res; getattr(k, f).argtypes = args
    return k

def win_ioctl(k, h, code, size=0):
    """Ask a volume or drive something: its answer as bytes, or None if Windows said no."""
    import ctypes
    from ctypes import wintypes as w
    out = ctypes.create_string_buffer(size) if size else None; got = w.DWORD(0)
    if not k.DeviceIoControl(h, code, None, 0, out, size, ctypes.byref(got), None): return None
    return out.raw[:got.value] if size else b""

def win_volumes(k, number):
    """Every volume that lies on this disk, with or without a drive letter: (its name, where it starts, its length)."""
    import ctypes
    buf = ctypes.create_unicode_buffer(300); names = []; mine = []
    f = k.FindFirstVolumeW(buf, 300)
    if f in WIN_BAD: return []
    while True:
        names.append(buf.value.rstrip("\\"))
        if not k.FindNextVolumeW(f, buf, 300): break
    k.FindVolumeClose(f)
    for v in names:
        h = k.CreateFileW(v, 0, 3, None, 3, 0, None)       # no access asked for: only to find out which disk it's on
        if h in WIN_BAD: continue
        ext = win_ioctl(k, h, EXTENTS, 8 + 24 * 32) or b""; dev = win_ioctl(k, h, DEVNUM, 12) or b""
        k.CloseHandle(h)
        on = {u32(ext, i): (v, u64(ext, i + 8), u64(ext, i + 16)) for i in range(8, len(ext) - 23, 24)}
        if len(dev) == 12 and u32(dev, 0) == 7: on.setdefault(u32(dev, 4), (v, 0, 0))
        if number in on: mine.append(on[number])
    return mine

def win_lock(disk):
    k = win_api(); held = []
    try:
        vols = win_volumes(k, disk.extra["number"])
        if not vols and any(p.get("letter") for p in disk.parts): raise Stop(f"Windows didn't say what is open on {disk.node}, so it isn't safe to write to it. Nothing was changed.")
        for v, _, _ in vols:
            h = k.CreateFileW(v, 0xC0000000, 3, None, 3, 0, None)
            if h in WIN_BAD: raise Stop(f"Windows wouldn't open {disk.node} for writing. It may be write-protected or in use. Nothing was changed.")
            held.append(h)
            for n in range(20):                             # a window or a virus scanner often lets go within seconds
                if win_ioctl(k, h, LOCK) is not None: break
                time.sleep(0.5)
            else: raise Stop(f"Couldn't close {disk.node}: something is still using it. Close any windows or programs showing that drive and try again. Nothing was changed.")
        for h in held:
            if win_ioctl(k, h, DISMOUNT) is None: raise Stop(f"Windows wouldn't close {disk.node}. Nothing was changed. Unplug it, plug it back in and try again.")
    except BaseException:
        for h in held: k.CloseHandle(h)
        raise
    disk.extra["locks"] = (k, held)

def win_unlock(disk):
    k, held = disk.extra.pop("locks", (None, []))
    for h in held: k.CloseHandle(h)

class Progress:
    """A line now and then: soon at first, then less and less often, so an overnight job doesn't print hundreds."""
    def __init__(self, verb, size): self.verb, self.size, self.t0 = verb, size, time.time(); self.last = self.t0 - 17
    def at(self, off):
        now = time.time()
        if off < self.size and now - self.last < max(20, (now - self.t0) / 15): return
        self.last = now; rate = off / max(0.001, now - self.t0)
        say(f"  {self.verb} {100 * off // self.size}% ({hsize(off)} of {hsize(self.size)}) at {rate / 1e6:.0f} MB/s, about {hdur((self.size - off) / max(1, rate))} left")

def countdown(what, secs=5):
    say(f"  Starting {what} in {secs} seconds. Last chance: press Stop in the app, or Ctrl+C in a terminal.")
    time.sleep(secs)


# ---------------------------------------------------------------- list / info

def cmd_list(args, flags):
    step(1, 1, "Drives connected to this computer")
    disks = all_disks()
    if not disks:
        say("  No drives found. If one is plugged in, try again with admin rights (sudo).")
        return 0
    loops = [d for d in disks if d.name.startswith("loop")]     # Ubuntu makes dozens of these for its own apps
    if len(loops) < len(disks): disks = [d for d in disks if d not in loops]
    disks.sort(key=lambda d: (d.system, d.stick, d.bus not in ("usb", "sd")))     # what was plugged in comes first
    for d in disks:
        tags = []
        if d.system: tags.append("SYSTEM DISK: this computer runs from it, Unbrick won't change it")
        if d.stick: tags.append("this is the Unbrick stick")
        say(f"  {d.name:<10} {d.desc()}" + (f"  [{'; '.join(tags)}]" if tags else ""))
        vols = d.parts or ([{"name": d.name, "fs": d.whole_fs, "label": d.whole_label, "mount": d.whole_mount, "size": d.size}] if d.whole_fs else [])
        for p in vols:
            bits = [p["name"], hsize(p.get("size")) if p.get("size") else "", FS_NAME.get(p.get("fs"), p.get("fs")) or "no file system found"]
            if p.get("label"): bits.append(f"'{p['label']}'")
            bits.append("open" if any(v.get("mount") for v in open_up([p])) else "not open")
            say("      " + ", ".join(b for b in bits if b))
        if not vols: say("      no partitions or file system found (blank, or the computer can't read it: try 'info')")
    say("")
    say("  Use the name on the left with the other commands, for example: drivetools.py info " + disks[0].name)
    return 0

def read_first_sectors(disk):
    """First 4 KB of the drive, or None without admin rights or on a read error."""
    if not is_admin(): return None
    try:
        with RawDev(disk) as r: return r.read(0, max(4096, disk.sector))
    except (Stop, OSError):
        return None

def cmd_info(args, flags):
    disk, part = find_disk(args[0] if args else "")
    step(1, 3, f"About {disk.name}")
    say(f"  What it is:      {disk.kind}")
    say(f"  Size:            {hsize(disk.size)}" + (f" ({disk.size:,} bytes)" if disk.size else ""))
    if disk.vendor or disk.model: say(f"  Maker and model: {' '.join(x for x in (disk.vendor, disk.model) if x)}")
    if disk.serial: say(f"  Serial number:   {disk.serial}")
    if disk.ssd is not None and disk.bus not in ("usb", "virtual"): say(f"  Type:            {'solid state (no moving parts)' if disk.ssd else 'spinning hard disk'}")
    say(f"  Sector size:     {disk.sector} bytes")
    if disk.system: say("  This is the SYSTEM DISK: this computer runs from it. Unbrick only looks at it, never changes it.")
    if disk.stick: say("  This is the Unbrick stick itself.")
    for b in disk.busy: say(f"  In use: {b}")

    step(2, 3, "Layout and file systems")
    head = read_first_sectors(disk)
    pt = disk.pttype
    if head and not pt:
        if head[510:512] == b"\x55\xaa" and not probe_bytes(head, 0):
            pt = "GPT" if any(head[446 + 16 * i + 4] == 0xEE for i in range(4)) else "MBR"
        elif probe_bytes(head, 0): pt = "none (the file system starts at the very beginning)"
    say(f"  Partition table: {pt or 'none found'}")
    vols = disk.parts or ([{"name": disk.name, "fs": disk.whole_fs, "label": disk.whole_label, "mount": disk.whole_mount, "size": disk.size}] if disk.whole_fs else [])
    for p in vols:
        mark = "  <- the one you named" if part and p["name"] == part["name"] else ""
        say(f"  {p['name']}: {hsize(p.get('size'))}, {FS_NAME.get(p.get('fs'), p.get('fs')) or 'no file system found'}"
            + (f", label '{p['label']}'" if p.get("label") else "") + (", open" if any(v.get("mount") for v in open_up([p])) else ", not open") + mark)
    empty = not vols and bool(head) and head[510:512] == b"\x55\xaa" and mbr_empty(head)
    if not vols:
        say("  No partitions found.")
        if not head and not is_admin():
            say("  (Run with sudo / as administrator to look at the start of the drive as well.)")

    step(3, 3, "USB details")
    u = disk.usb if disk.usb else (mac_usb(disk.name) if OS == "mac" and disk.bus == "usb" else {})
    if u:
        if u.get("vid"): say(f"  USB vendor:product ID: {u['vid']}:{u.get('pid', '')}")
        name = " ".join(x for x in (u.get("vendor"), u.get("product")) if x) or u.get("lsusb", "")
        if name: say(f"  USB name:        {clean(name)}")
        if u.get("lsusb") and u.get("lsusb") != name: say(f"  lsusb calls it:  {clean(u['lsusb'])}")
        if u.get("serial"): say(f"  USB serial:      {clean(u['serial'])}")
        sp = u.get("speed", "")
        if sp:
            if sp.isdigit():
                n = int(sp); sp = f"{n} Mb/s" + (" (USB 2: plug it into a USB 3 port, often blue, for more speed)" if n == 480 else " (USB 3)" if n >= 5000 else "")
            say(f"  Connected at:    {clean(sp)}")
        if u.get("vid", "").lower() in ("ffff", "0000") or u.get("serial", "") in ("0123456789ABCDEF", "1234567890"):
            warn("the USB IDs or serial look made-up. Cheap fake-capacity sticks often do this: test it with 'capacity'.")
    elif disk.bus == "usb":
        say("  It's on USB, but this computer didn't say which maker and product IDs it has.")
    else:
        say("  Not a USB device.")
    say("")
    if disk.system: say("  In short: this is the disk your computer runs from. To see how it's doing: " + how("health", disk.name))
    elif empty: say("  In short: its list of partitions is empty, so the computer can't open it. Next: " + how("fixunreadable", disk.name))
    elif not any(p.get("fs") for p in vols): say("  In short: there's nothing on it this computer can read. If it should have files on it, use Recover files before formatting it.")
    elif disk.mounted(): say("  In short: this computer can read it. To see how healthy it is: " + how("health", disk.name))
    else: say("  In short: it's formatted, but not open on this computer. To see what's on it: " + how("inspect", disk.name))
    return 0


# ---------------------------------------------------------------- health

def find_tool(name):
    p = shutil.which(name)
    if p: return p
    sub = {"linux": "Linux", "mac": "Mac", "windows": "Windows"}[OS]
    for c in (os.path.join(STICK, "Tools", sub, name), os.path.join(STICK, "Tools", sub, name + ".exe"),
              os.path.join(STICK, "Tools", sub, "smartmontools", "bin", name + (".exe" if OS == "windows" else ""))):
        if os.path.isfile(c): return c
    return ""

def smart_data(disk):
    """SMART facts as a small dict, or {} if the drive (or its USB adapter) won't say."""
    sm = find_tool("smartctl")
    if not sm: return {}
    dev = disk.node if OS != "windows" else f"/dev/pd{disk.extra.get('number')}"
    best = {}
    for extra in ([], ["-d", "sat"], ["-d", "auto"]):
        rc, out, _ = run([sm, "-a", "-j"] + extra + [dev], 120)
        try: j = json.loads(out or "{}")
        except ValueError: j = {}
        if j and ("smart_status" in j or "nvme_smart_health_information_log" in j or "ata_smart_attributes" in j):
            best = j; break
        if not j and out and "SMART" in out:   # old smartctl without JSON
            best = {"_text": out}; break
    if not best: return {}
    s = {}
    if "_text" in best:
        t = best["_text"]
        m = re.search(r"overall-health self-assessment test result:\s*(\w+)", t) or re.search(r"SMART Health Status:\s*(\w+)", t)
        if m: s["passed"] = m.group(1).upper() in ("PASSED", "OK")
        for line in t.splitlines():
            f = line.split()
            if len(f) >= 10 and f[0].isdigit():
                m2 = re.match(r"\d+", f[9])
                if m2: s.setdefault("attr", {})[int(f[0])] = (int(f[3]) if f[3].isdigit() else None, int(m2.group(0)))
        return s
    if best.get("smart_status", {}).get("passed") is not None: s["passed"] = bool(best["smart_status"]["passed"])
    for a in (best.get("ata_smart_attributes", {}) or {}).get("table", []) or []:
        try: s.setdefault("attr", {})[int(a["id"])] = (a.get("value"), int((a.get("raw") or {}).get("value", 0)))
        except (KeyError, ValueError, TypeError): pass
    nv = best.get("nvme_smart_health_information_log")
    if nv: s["nvme"] = nv
    if (best.get("power_on_time") or {}).get("hours") is not None: s["hours"] = best["power_on_time"]["hours"]
    if (best.get("temperature") or {}).get("current") is not None: s["temp"] = best["temperature"]["current"]
    return s

def smart_from_mac(disk):
    info = disk.extra.get("info", {})
    k = info.get("SMARTDeviceSpecificKeysMayVaryNotGuaranteed") or {}
    s = {}
    if info.get("SMARTStatus") in ("Verified", "Failing"): s["passed"] = info["SMARTStatus"] == "Verified"
    if k:
        s["nvme"] = {"percentage_used": k.get("PERCENTAGE_USED"), "available_spare": k.get("AVAILABLE_SPARE"),
                     "available_spare_threshold": k.get("AVAILABLE_SPARE_THRESHOLD"), "media_errors": k.get("MEDIA_ERRORS_0"),
                     "critical_warning": 0}
        if k.get("POWER_ON_HOURS_0") is not None: s["hours"] = k["POWER_ON_HOURS_0"]
        if k.get("TEMPERATURE"): s["temp"] = int(k["TEMPERATURE"]) - 273
    return s

def smart_from_windows(disk):
    n = disk.extra.get("number")
    rows = ps_json(f"""$ErrorActionPreference='SilentlyContinue'
$pd=Get-PhysicalDisk | Where-Object {{ "$($_.DeviceId)" -eq "{n}" }} | Select-Object -First 1
$r=$pd | Get-StorageReliabilityCounter
[pscustomobject]@{{Health="$($pd.HealthStatus)";Wear=$r.Wear;ReadErr=$r.ReadErrorsUncorrected;WriteErr=$r.WriteErrorsUncorrected;Temp=$r.Temperature;Hours=$r.PowerOnHours}} | ConvertTo-Json -Compress""", 90)
    if not rows: return {}
    r = rows[0]; s = {}
    if r.get("Health") in ("Healthy", "Warning", "Unhealthy"): s["passed"] = r["Health"] == "Healthy"
    if r.get("Health") == "Warning": s["warning"] = True
    if r.get("Wear") is not None: s["nvme"] = {"percentage_used": r.get("Wear"), "media_errors": (r.get("ReadErr") or 0) + (r.get("WriteErr") or 0), "critical_warning": 0}
    if r.get("Hours"): s["hours"] = r["Hours"]
    if r.get("Temp"): s["temp"] = r["Temp"]
    return s

def score_smart(s, pen, good):
    if s.get("passed") is False: pen.append((85, "the drive's own self-check (SMART) says it is FAILING"))
    elif s.get("passed"): good.append("the drive's own self-check (SMART) passed")
    if s.get("warning"): pen.append((25, "Windows reports this drive's health as 'Warning'"))
    A = s.get("attr", {})
    def raw(i): return (A.get(i) or (None, 0))[1] or 0
    if raw(5): pen.append((min(40, 10 + raw(5) // 10), f"{raw(5)} worn-out areas have already been swapped for spares (reallocated sectors)"))
    if raw(197): pen.append((min(45, 15 + raw(197) * 2), f"{raw(197)} areas are waiting to be swapped out because they couldn't be read (pending sectors)"))
    if raw(198): pen.append((min(30, 10 + raw(198) * 2), f"{raw(198)} areas could not be read even offline (uncorrectable sectors)"))
    if raw(187): pen.append((min(20, 5 + raw(187)), f"{raw(187)} read errors the drive couldn't correct"))
    if raw(199): pen.append((5, f"{raw(199)} data-transfer errors: usually a loose or poor cable, not the drive itself"))
    for i in (231, 233, 202):
        if i in A and A[i][0] is not None and 0 < A[i][0] < 20:
            pen.append((30, "the SSD is close to the end of its rated life")); break
    nv = s.get("nvme") or {}
    if nv:
        if nv.get("critical_warning"): pen.append((50, "the SSD has raised a critical warning"))
        pu = nv.get("percentage_used")
        if pu is not None:
            if pu >= 100: pen.append((40, f"the SSD is past its rated life ({pu}% used)"))
            elif pu >= 80: pen.append((20, f"the SSD has used {pu}% of its rated life"))
            elif pu >= 50: pen.append((5, f"the SSD has used {pu}% of its rated life"))
            else: good.append(f"SSD wear: {pu}% of its rated life used")
        sp, th = nv.get("available_spare"), nv.get("available_spare_threshold")
        if sp is not None and th is not None and sp < th: pen.append((40, f"the SSD is running out of spare space ({sp}% left)"))
        me = nv.get("media_errors") or 0
        if me: pen.append((min(30, 10 + me), f"{me} data errors recorded by the drive"))
    h = s.get("hours")
    if h is not None:
        if h > 50000: pen.append((10, f"it has been running for {h:,} hours (over 5 years): it's getting old"))
        else: good.append(f"{h:,} hours of use")
    t = s.get("temp")
    if t is not None and t > 60: pen.append((10, f"it's running hot ({t} C)"))

def read_scan(disk, samples, limit_s):
    """Read samples spread over the whole drive. Returns (errors, slow, done, mb/s, error offsets)."""
    last = time.time()
    errors, slow, done, total_b, total_t, bad_at = 0, 0, 0, 0, 0.0, []
    with RawDev(disk) as r:
        size = r.size
        if size <= 0: raise Stop(f"{disk.name} reports no size. It may be a card reader with no card in it.")
        chunk = MB if size >= 8 * MB else max(r.disk.sector, 4096)
        nchunks = max(1, size // chunk)
        idx = sorted(set([0, nchunks - 1] + [int(i * (nchunks - 1) / max(1, samples - 1)) for i in range(samples)]))
        start = time.time()
        for i in idx:
            if time.time() - start > limit_s: break
            off = i * chunk
            n = min(chunk, size - off)
            t0 = time.time()
            try:
                got = r.read(off, n)
                dt = time.time() - t0
                if len(got) < n: raise OSError(errno.EIO, "short read")
                total_b += n; total_t += dt
                if dt > 2.0: slow += 1
            except OSError:
                errors += 1; bad_at.append(off)
                if errors in (1, 8): blame_the_drive(disk, "the read test")
            done += 1
            if time.time() - last > 15:
                last = time.time(); say(f"  read {done} of {len(idx)} areas so far, {errors} could not be read")
    return errors, slow, done, (total_b / 1e6 / total_t if total_t > 0 else 0), bad_at

def cmd_health(args, flags):
    disk, part = find_disk(args[0] if args else "")
    need_admin("Checking drive health")
    step(1, 3, f"Asking {disk.name} for its own health report (SMART)")
    s = smart_data(disk)
    if not s and OS == "mac": s = smart_from_mac(disk)
    if not s and OS == "windows": s = smart_from_windows(disk)
    pen, good = [], []
    if s:
        score_smart(s, pen, good); say("  The drive answered.")
    else:
        say("  It doesn't give one (normal for USB sticks and SD cards)." if find_tool("smartctl") or OS != "linux" else
            "  Couldn't ask: smartctl, the program that does it, isn't on this computer.")
    n, lim = (64, 45) if s else (256, 150)
    step(2, 3, f"Reading samples from across the whole drive (nothing is written; {'a minute' if s else '3 minutes'} at most)")
    errors, slow, done, speed, bad_at = read_scan(disk, n, lim)
    say(f"  read {done} areas spread over {hsize(disk.size)}: {errors} could not be read, {slow} were very slow, average {speed:.0f} MB/s")
    if errors:
        pen.append((min(70, 30 + 10 * (errors - 1)), f"{errors} of {done} sampled areas could not be read"
                    + (f" (first at {hsize(bad_at[0])} in)" if bad_at else "")))
    else:
        good.append(f"all {done} sampled areas read back fine")
    if slow: pen.append((min(20, 2 * slow), f"{slow} areas took over 2 seconds to read (the drive is struggling or retrying)"))
    if 0 < speed < 2 and disk.bus != "virtual": pen.append((10, f"very slow overall ({speed:.1f} MB/s): typical of a worn-out or fake stick"))
    if done < min(n, 16): pen.append((10, "the drive was too slow to finish even a short read test"))

    step(3, 3, "Health score")
    score = 100
    for p, _ in pen: score -= p
    score = max(0, min(100, score))
    verdict = "good" if score >= 90 else "fair" if score >= 70 else "poor" if score >= 40 else "failing"
    say(f"  Health score: {score}/100 ({verdict})" if s else f"  Read test score: {score}/100")
    for p, why in sorted(pen, reverse=True): say(f"   - {why} (-{p})")
    for g in good: say(f"   + {g}")
    if score < 40: alert(f"{disk.name} is failing. Copy anything you need off it now, then stop using it.")
    elif score < 70: warn(f"{disk.name} has problems. Back up what's on it and plan to replace it.")
    elif not s: say(f"  No problem found on {disk.name}, but only by reading parts of it. " + ("If it's cheap or loses files, check it isn't a fake: "
                    + how("capacity", disk.name) + ", which erases it." if disk.bus in ("usb", "sd") else "Keep a backup of anything important on it."))
    elif score < 90: say(f"  {disk.name} is mostly fine. Keep a backup of anything important on it.")
    else: say(f"  {disk.name} looks healthy. Nothing needs doing.")
    return 0


# ---------------------------------------------------------------- speed

def cmd_speed(args, flags):
    disk, part = find_disk(args[0] if args else "")
    need_admin("The speed test")
    step(1, 2, f"Read speed of {disk.name} (nothing is written)")
    block = 4 * MB
    with RawDev(disk) as r:
        size = r.size
        if size < block: raise Stop(f"{disk.name} is too small ({hsize(size)}) to time properly.")
        per = min(128 * MB, max(block, size // 3 // block * block))
        total, spent, errs = 0, 0.0, 0
        for start in (0, size // 2 // block * block, size * 3 // 4 // block * block):
            off, t0 = start, time.time()
            while off < start + per and off + block <= size and time.time() - t0 < 6:
                try: got = r.read(off, block)
                except OSError: errs += 1; blame_the_drive(disk, "the speed test"); break
                total += len(got); off += block
            spent += time.time() - t0
        rd = total / 1e6 / spent if spent > 0 else 0
    say(f"  read {hsize(total)} in {spent:.2f} s: {rd:.0f} MB/s" + (f" ({errs} read errors)" if errs else ""))

    step(2, 2, "Write speed (on a temporary file, so nothing on the drive is touched)")
    wr = None
    if disk.system:
        say("  Skipped: this computer runs from this disk, and Unbrick doesn't write to it.")
    else:
        targets = []
        for p in disk.mounted():
            mnt = p["mount"]
            try:
                if not os.access(mnt, os.W_OK): continue
                free = shutil.disk_usage(mnt).free
            except OSError:
                continue
            targets.append((free, mnt, p["name"]))
        if not targets:
            say("  Skipped: this drive isn't open on this computer, or it's read-only, so a test file can't be put on it.")
        else:
            free, mnt, pname = max(targets)
            size_t = min(256 * MB, (free - 16 * MB) // 2 // block * block)
            if size_t < 8 * MB:
                say(f"  Skipped: {pname} has only {hsize(free)} free, too little for a fair test.")
            else:
                path = os.path.join(mnt, f".unbrick-speedtest-{os.getpid()}.tmp")
                data = os.urandom(block); w = 0
                t0 = time.time()
                try:
                    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
                    try:
                        while w < size_t and time.time() - t0 < 60:
                            os.write(fd, data); w += block
                        os.fsync(fd)
                    finally:
                        os.close(fd)
                    dt = time.time() - t0
                    wr = w / 1e6 / dt if dt > 0 else 0
                    say(f"  wrote {hsize(w)} to a temporary file on {pname} in {dt:.2f} s: {wr:.0f} MB/s (file removed again)")
                except OSError as e:
                    warn(f"couldn't write the test file on {pname} ({os.strerror(e.errno) if e.errno else 'error'}). "
                         "The drive may be full, write-protected or failing.")
                finally:
                    try: os.remove(path)   # our own test file, never anything of the person's
                    except OSError: pass
    say("")
    if errs: warn(f"{disk.name} had read errors, so its speed doesn't matter yet. Copy anything you need off it, then run {how('health', disk.name)}"); return 0
    v = "slow: fine for documents, painful for big files" if rd < 10 else "everyday speed" if rd < 60 else "fast"
    if (disk.usb or {}).get("speed", "") == "480" and rd > 30: v += ". The USB 2 port it's in is holding it back: a USB 3 port (often blue) may be faster"
    elif wr is not None and wr < 3 and disk.bus == "usb": v += ". Writing this slowly is common on cheap or fake sticks: " + how("capacity", disk.name) + " tells you, but erases it"
    say(f"  {disk.name} is {v}.")
    return 0


# ---------------------------------------------------------------- capacity (fake drive test)

def pattern_block(base, seed, off, page=4096):
    """A block that says where it belongs: every 4 KB page starts with our seed and its own position."""
    b = bytearray(base)
    for p in range(0, len(b), page): struct.pack_into("<8sQ", b, p, seed, off + p)
    return bytes(b)

def quick_fake_check(r, size, seed, base):
    """Marks spots all over the drive, the far end first, and reads them back. A pass proves nothing (the full test
    follows), but a fake often gives itself away here in seconds. Returns (real size at most, why) or None."""
    top = size // MB
    if top < 64: return None
    spots = sorted({0, top - 1} | {i * (top - 1) // 63 for i in range(64)} | {1 << b for b in range(40) if 1 << b < top})
    for i in reversed(spots):
        try: r.write(i * MB, pattern_block(base[:MB], seed, i * MB))
        except OSError as e:
            if i == spots[-1] and e.errno in REFUSED: raise Stop(f"{r.disk.name} {NOWRITE}")
            return None
    r.sync(); state = []
    for i in spots:
        try: got = r.read(i * MB, MB)
        except OSError: return None
        if got == pattern_block(base[:MB], seed, i * MB): state.append("ok"); continue
        other = u64(got, 8) if len(got) == MB and got[:8] == seed else i * MB
        if other != i * MB and other % MB == 0 and other // MB in spots: return abs(i * MB - other), "two far-apart places on it turned out to be the same storage"
        state.append("lost")
    n = state.count("ok")
    if 0 < n <= len(spots) - 3 and "lost" not in state[:n]: return spots[n] * MB, "everything saved past that point was lost"
    return None

def fake_verdict(disk, size, good, quick=False):
    alert(f"FAKE drive: {disk.name} claims {hsize(size)} but {'at most' if quick else 'only about'} {hsize(good)} really stores data.")
    if quick: say("  This quick test didn't erase everything, so wipe it before you give it back.")
    elif good >= 64 * MB: say(f"  To use it anyway, make one partition smaller than {hsize(good)} at the start and never fill it beyond that.")
    say("  Anything saved beyond that is lost or overwrites older files. Next: return it if you can, and don't keep files on it.")
    return 1

def cmd_capacity(args, flags):
    disk, part = find_disk(args[0] if args else "")
    whole_disk_only(disk, part, "capacity")
    refuse_if_protected(disk, "erase")
    need_erase_flag(disk, flags, "test")
    need_admin("The capacity test")
    step(1, 3, f"Getting {disk.name} ready")
    say(f"  {disk.name}: {disk.about()}")
    say("  This fills the WHOLE drive with test data and reads it back, so everything on it will be erased. Fake sticks claim")
    say("  more space than they have. Some are caught within seconds; the full test of a big, slow stick takes hours.")
    for p in disk.parts: say(f"  will be erased: {p['name']} {p.get('fs') or ''} {('label ' + repr(p['label'])) if p.get('label') else ''}".rstrip())
    countdown("the test")
    release_disk(disk)
    block, unit = 4 * MB, MB
    seed = os.urandom(8); base = os.urandom(block)
    try:
        with RawDev(disk, write=True) as r:
            size = r.size // r.disk.sector * r.disk.sector
            if size <= 0: raise Stop(f"{disk.name} reports no size, so it can't be tested.")
            begin_writing(disk)
            fake = quick_fake_check(r, size, seed, base)
            if fake:
                say(""); say(f"  Found out early, so the full test isn't needed: {fake[1]}.")
                return fake_verdict(disk, size, fake[0], quick=True)
            nunits = (size + unit - 1) // unit
            bad = bytearray(nunits)        # 1 = that megabyte didn't hold its data
            step(2, 3, f"Writing test data over all {hsize(size)}")
            tell, werr, streak, off = Progress("written", size), 0, 0, 0
            while off < size:
                n = min(block, size - off)
                try:
                    r.write(off, pattern_block(base[:n], seed, off)); streak = 0
                except OSError as e:
                    if off == 0 and e.errno in REFUSED: raise Stop(f"{disk.name} {NOWRITE}")
                    werr += 1; streak += 1
                    if streak in (1, 8, 64): blame_the_drive(disk, "the test", erased=True)
                    for u in range(off // unit, (off + n + unit - 1) // unit): bad[u] = 1
                    if streak >= 64:
                        say(f"  The drive stopped accepting data at about {hsize(off)}, so the rest counts as unusable.")
                        for u in range(off // unit, nunits): bad[u] = 1
                        break
                off += n; tell.at(off)
            r.sync()
            step(3, 3, "Reading it all back to see what the drive really kept")
            tell, off, end = Progress("checked", size), 0, size if streak < 64 else max(block, off - 63 * block)
            kinds = {"moved": 0, "blank": 0, "garbage": 0, "unreadable": 0}
            while off < end:
                n = min(block, size - off)
                try:
                    got = r.read(off, n)
                except OSError:
                    got = None
                    if not kinds["unreadable"]: blame_the_drive(disk, "the test", erased=True)
                exp = pattern_block(base[:n], seed, off)
                for u0 in range(0, n, unit):
                    u = (off + u0) // unit
                    if got is None or len(got) < u0 + min(unit, n - u0):
                        bad[u] = 1; kinds["unreadable"] += 1; continue
                    g = got[u0:u0 + unit]
                    if g != exp[u0:u0 + unit]:
                        if not bad[u]:
                            if g[:8] == seed: kinds["moved"] += 1
                            elif g.count(g[:1]) == len(g): kinds["blank"] += 1
                            else: kinds["garbage"] += 1
                        bad[u] = 1
                off += n; tell.at(off)
            if kinds["unreadable"] or werr: blame_the_drive(disk, "the test", erased=True)
    finally:
        give_back_disk(disk)
    nbad = sum(bad)
    good = (nunits - nbad) * unit
    first_bad = bad.find(1)
    tail = first_bad >= 0 and bad.count(0, first_bad) <= max(1, (nunits - first_bad) // 100)
    say("")
    if nbad == 0:
        say(f"  {disk.name} is genuine: all {hsize(size)} stored data and gave it back correctly. It's blank now, so format it before using it.")
        return 0
    if kinds["moved"]: say(f"   - {kinds['moved']} MB came back holding data written somewhere else")
    if kinds["blank"]: say(f"   - {kinds['blank']} MB came back blank")
    if kinds["garbage"]: say(f"   - {kinds['garbage']} MB came back scrambled")
    if kinds["unreadable"]: say(f"   - {kinds['unreadable']} MB couldn't be read at all")
    if werr: say(f"   - {werr} writes failed")
    if not good: alert(f"{disk.name} didn't keep anything that was written to it. It's worn out, broken or write-protected: don't use it.")
    elif kinds["moved"] or tail and kinds["blank"] + kinds["garbage"]: return fake_verdict(disk, size, good)
    elif tail: alert(f"Only about the first {hsize(good)} of {hsize(size)} on {disk.name} works, so it's fake or failing. Return it if you can, and don't keep files on it.")
    else: alert(f"{disk.name} lost data in {hsize(nbad * unit)} of {hsize(size)}: it's failing. Don't keep anything important on it.")
    return 1


# ---------------------------------------------------------------- inspect (unknown drive)

EXEC_EXT = {"exe", "scr", "com", "pif", "bat", "cmd", "vbs", "vbe", "js", "jse", "wsf", "wsh", "ps1", "psm1", "hta", "msi",
            "msp", "jar", "cpl", "dll", "sys", "reg", "inf", "lnk", "sh", "command", "tool", "app", "pkg", "dmg", "py", "pl",
            "rb", "elf", "bin", "run", "appimage", "deb", "rpm", "apk", "iso", "img", "vhd", "vhdx", "docm", "xlsm", "pptm",
            "scpt", "applescript", "url", "desktop", "chm", "gadget", "msc", "action", "workflow"}
DOC_EXT = {"jpg", "jpeg", "png", "gif", "bmp", "pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "rtf", "mp3",
           "mp4", "avi", "mov", "mkv", "wav", "zip", "rar", "7z", "csv", "odt", "heic", "webp"}
RISKY_EXT = {"exe", "scr", "com", "pif", "bat", "cmd", "vbs", "vbe", "js", "jse", "wsf", "hta", "lnk", "ps1", "jar",
             "msi", "cpl", "app", "command", "sh"}
LNK_BAD = [b"cmd.exe", b"powershell", b"wscript", b"cscript", b"rundll32", b"mshta", b"regsvr32", b"bitsadmin", b"certutil",
           b".vbs", b".js\x00", b"%comspec%"]
SYSTEM_JUNK = {".spotlight-v100", ".fseventsd", ".trashes", "system volume information", ".ds_store", "$recycle.bin",
               ".temporaryitems", ".documentrevisions-v100", "lost+found", "desktop.ini", "thumbs.db"}

def is_hidden(path, name, st):
    if name.startswith("."): return True
    if OS == "windows": return bool(getattr(st, "st_file_attributes", 0) & 2)
    if OS == "mac": return bool(getattr(st, "st_flags", 0) & getattr(stat, "UF_HIDDEN", 0x8000))
    if st.st_dev in NOT_FAT or not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)): return False
    try:   # Linux FAT: ask the driver for the DOS 'hidden' attribute
        import fcntl
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        try:
            buf = bytearray(4); fcntl.ioctl(fd, 0x80047210, buf)
            return bool(u32(buf, 0) & 2)
        finally:
            os.close(fd)
    except (OSError, ImportError) as e:
        if getattr(e, "errno", 0) in (errno.ENOTTY, errno.EINVAL): NOT_FAT.add(st.st_dev)     # other formats have no such mark: don't open every file to ask
        return False

def magic_kind(path, size):
    if size < 4: return ""
    try:
        with open(path, "rb") as f: h = f.read(4)
    except OSError:
        return ""
    if h[:2] == b"MZ": return "Windows program"
    if h == b"\x7fELF": return "Linux program"
    if h in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xfe\xed\xfa\xcf"): return "Mac program"
    if h[:2] == b"#!": return "script"
    return ""

def lnk_bad(path):
    try:
        with open(path, "rb") as f: b = f.read(65536)
    except OSError:
        return ""
    low = b.lower(); low16 = low.replace(b"\x00", b"")
    for s in LNK_BAD:
        if s in low or s.replace(b"\x00", b"") in low16: return s.decode(errors="replace").strip("\x00")
    return ""

LIMITED = []    # volumes with more files than were looked at
NOT_FAT = set()

def walk_volume(root, label, lines, flags_out, limit=100000):
    """List everything (hidden too) and flag what's risky. Paths are shown relative to the volume."""
    files = dirs = hidden = 0
    progs = []
    root_dirs_hidden, root_lnks = set(), {}
    last = time.time()

    def onerr(e): lines.append(f"  (couldn't open {clean(getattr(e, 'filename', '') or '')[len(root):] or 'a folder'})")
    for cur, dnames, fnames in os.walk(root, onerror=onerr, followlinks=False):
        if files >= limit: break
        rel_dir = os.path.relpath(cur, root)
        at_root = rel_dir == "."
        dnames.sort(); fnames.sort()
        for dn in list(dnames):
            p = os.path.join(cur, dn)
            try: st = os.lstat(p)
            except OSError: continue
            h = is_hidden(p, dn, st); dirs += 1; hidden += h
            rel = dn if at_root else os.path.join(rel_dir, dn)
            lines.append(f"  [folder] {clean(rel)}{' (hidden)' if h else ''}")
            if h and at_root and dn.lower() not in SYSTEM_JUNK: root_dirs_hidden.add(dn.lower())
            if dn.lower().endswith(".app"): progs.append((rel, "Mac app")); dnames.remove(dn)
        for fn in fnames:
            if files >= limit: lines.append("  (stopped listing here: too many files)"); LIMITED.append(label); break
            p = os.path.join(cur, fn)
            try: st = os.lstat(p)
            except OSError: continue
            files += 1
            if time.time() - last > 15: last = time.time(); say(f"  looked at {files} files so far")
            rel = fn if at_root else os.path.join(rel_dir, fn)
            crel = clean(rel)
            h = is_hidden(p, fn, st); hidden += h
            if stat.S_ISLNK(st.st_mode):
                lines.append(f"  {crel} (link){' (hidden)' if h else ''}"); continue
            if not stat.S_ISREG(st.st_mode): lines.append(f"  {crel} (not an ordinary file)"); continue     # opening a pipe would wait for ever
            lines.append(f"  {crel}  {hsize(st.st_size)}{' (hidden)' if h else ''}")
            low = fn.lower(); ext = low.rsplit(".", 1)[-1] if "." in low else ""
            junk = low in SYSTEM_JUNK or low.startswith("._") or any(part.lower() in SYSTEM_JUNK for part in rel.split(os.sep)[:-1])
            kind = magic_kind(p, st.st_size) if not junk else ""
            if at_root and low == "autorun.inf":
                cmds = []
                try:
                    with open(p, "rb") as f:
                        for line in f.read(8192).decode("latin-1").splitlines():
                            if re.match(r"\s*(open|shellexecute|shell\\.*\\command|action|icon)\s*=", line, re.I): cmds.append(clean(line)[:100])
                except OSError:
                    pass
                flags_out.append(("found", f"autorun.inf on {label}: tries to start something when plugged in" + (f" ({'; '.join(cmds[:3])})" if cmds else "")))
            if "\u202e" in fn:
                flags_out.append(("found", f"{crel} on {label}: the name hides its real ending with a backwards-text character"))
            m = re.search(r"\.(" + "|".join(sorted(DOC_EXT)) + r")[\s._-]*\.(" + "|".join(sorted(RISKY_EXT)) + r")$", low)
            if m or re.search(r"\s{5,}\.(" + "|".join(sorted(RISKY_EXT)) + r")$", low):
                flags_out.append(("found", f"{crel} on {label}: a program pretending to be a {m.group(1) if m else 'document'} file (double extension)"))
            elif kind.endswith("program") and ext in DOC_EXT:
                flags_out.append(("found", f"{crel} on {label}: named like a .{ext} file but it's really a {kind}"))
            if ext == "lnk":
                bad = lnk_bad(p)
                if at_root: root_lnks[low[:-4]] = crel
                if bad: flags_out.append(("found", f"{crel} on {label}: a shortcut that runs {bad} (a common USB virus trick)"))
            if junk: continue
            if ext in EXEC_EXT or kind:
                progs.append((rel, kind or ("." + ext + " file")))
                if h and (ext in RISKY_EXT or kind.endswith("program")):
                    flags_out.append(("found", f"{crel} on {label}: a hidden {kind or ('.' + ext + ' file')}"))
    for name in sorted(root_dirs_hidden):
        if name in root_lnks:
            flags_out.append(("found", f"{clean(root_lnks[name])} on {label}: the real folder '{name}' was hidden and replaced by a "
                                       "shortcut with the same name (the classic USB shortcut virus)"))
    return files, dirs, hidden, progs

def find_clam():
    env = dict(os.environ); c = shutil.which("clamscan") or ""
    if not c:
        if OS == "linux":
            pc = os.path.join(STICK, "Tools", "Linux", "clamav-" + platform.machine())
            if os.path.isfile(os.path.join(pc, "bin", "clamscan")):
                c = os.path.join(pc, "bin", "clamscan")
                env["LD_LIBRARY_PATH"] = os.path.join(pc, "lib") + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
                env["CVD_CERTS_DIR"] = os.path.join(pc, "etc", "certs")
        elif OS == "mac":
            pc = os.path.join(STICK, "Tools", "Mac", "clamav")
            if os.path.isfile(os.path.join(pc, "bin", "clamscan")): c = os.path.join(pc, "bin", "clamscan")
            if os.path.isdir(os.path.join(pc, "etc", "certs")): env["CVD_CERTS_DIR"] = os.path.join(pc, "etc", "certs")
        else:
            pc = os.path.join(STICK, "Tools", "Windows", "clamav", "clamscan.exe")
            if os.path.isfile(pc): c = pc
    db = os.path.join(STICK, "Tools", "clamav-db")
    if not (os.path.isdir(db) and any(glob.glob(os.path.join(db, "*." + e)) for e in ("cvd", "cld", "cud", "hdb", "hsb", "ndb", "ldb"))): db = ""
    return c, env, db

def clam_scan(roots, labels):
    c, env, db = find_clam()
    if not c:
        say("  The virus scanner (ClamAV) isn't on the stick or this computer, so no virus scan was done.")
        return None
    cmd = [c, "-r", "-i", "--no-summary"] + (["--database=" + db] if db else []) + list(roots)
    say("  Scanning with ClamAV" + (" (definitions from the stick)" if db else "") + ". Big drives take a while.")
    hits = []; errf = tempfile.TemporaryFile()       # a file, not a pipe: thousands of warnings would block a pipe for ever
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errf, stdin=subprocess.DEVNULL, env=env,
                             universal_newlines=True, errors="replace", **({"creationflags": 0x08000000} if OS == "windows" else {}))
    except OSError:
        say("  The virus scanner couldn't start on this computer, so no virus scan was done.")
        return None
    import threading
    done, t0 = threading.Event(), time.time()
    def still_busy():
        while not done.wait(max(60, (time.time() - t0) / 5)): say(f"  still scanning, {hdur(time.time() - t0)} so far")
    threading.Thread(target=still_busy, daemon=True).start()
    try:
        for line in p.stdout:
            line = line.rstrip("\n")
            if not line.endswith(" FOUND") or ": " not in line: continue
            path, sig = line[:-6].rsplit(": ", 1)
            where = path
            for rt, lab in zip(roots, labels):
                if path.startswith(rt): where = f"{clean(os.path.relpath(path, rt))} on {lab}"; break
            hits.append(where)
            if len(hits) <= 10: found(f"{clean(sig)} in {where}")
            elif REPORT is not None: REPORT.append(f"FOUND: {clean(sig)} in {where}")
        p.wait()
        if len(hits) > 10: say(f"  ... and {len(hits) - 10} more (all of them are in the report)")
        errf.seek(0); err = errf.read(65536).decode("utf-8", "replace")
    except KeyboardInterrupt:
        p.kill(); raise
    finally:
        done.set()
    if p.returncode not in (0, 1) and not hits:      # 2 = error, negative = killed (often: out of memory)
        if re.search(r"(No supported database|cvd|database)", err or "", re.I):
            say("  The virus scan couldn't run: no virus definitions found. Run Prepare (or freshclam) while online, then try again.")
        else:
            say("  The virus scan couldn't finish (ClamAV reported an error). The file checks above still apply.")
        return None
    return hits

def lx_hid_check(disk):
    """BadUSB / Rubber Ducky: a 'stick' that is also a keyboard can type commands by itself."""
    u = disk.usb or {}
    d = u.get("path", "")
    if not d:
        say("  Not a USB device, so it can't pretend to be a keyboard.")
        return []
    def hid_ifaces(dev):
        out = []
        b = os.path.basename(dev)
        for iface in glob.glob(os.path.join(dev, b + ":*")):
            if readf(iface + "/bInterfaceClass").lower() == "03":
                proto = readf(iface + "/bInterfaceProtocol")
                drv = os.path.basename(os.path.realpath(iface + "/driver")) if os.path.exists(iface + "/driver") else ""
                out.append((os.path.basename(iface), {"01": "keyboard", "02": "mouse"}.get(proto, "input device that may be able to type"), drv))
        return out
    mine = hid_ifaces(d)
    sib = []
    hub = os.path.dirname(d)
    if os.path.basename(hub).count("-") and not re.match(r"usb\d+$", os.path.basename(hub)) and os.path.exists(hub + "/idVendor"):
        for other in glob.glob(os.path.join(hub, os.path.basename(hub) + ".*")):
            if other != d and ":" not in os.path.basename(other): sib += [(i, k, dr, other) for i, k, dr in hid_ifaces(other)]
    if not mine and not sib:
        say("  Good: this drive is only storage. It doesn't also pretend to be a keyboard.")
        return []
    def a(k): return ("an " if k[0] in "aeiou" else "a ") + k
    for i, k, drv in mine:
        if k == "mouse":
            warn(f"{disk.name} is also a mouse ({i}). A drive has no reason to be one: it could click things by itself.")
        else:
            alert(f"{disk.name} is also {a(k)} ({i}). Sticks like this (BadUSB / 'Rubber Ducky') can type commands by themselves.")
    for i, k, drv, other in sib:
        warn(f"{a(k)} ({i}) is plugged in through the same small hub as {disk.name}. If you didn't plug one in, it may be part of this stick.")
    targets = [(i, k) for i, k, drv in mine if drv == "usbhid" or not drv]
    if mine and targets:
        if ask(f"Switch off the {targets[0][1].split(' that ')[0]} part of {disk.name}? (Its files stay readable. Unplugging undoes it.)", auto_ok=True):
            for i, k in targets:
                try:
                    with open("/sys/bus/usb/drivers/usbhid/unbind", "w") as f: f.write(i)
                    fixed(f"{k.split(' that ')[0]} part of {disk.name} switched off ({i}). Unplug the stick when you're done to undo it.")
                except OSError:
                    warn(f"couldn't switch off {i}. Unplug {disk.name} now if something starts typing on its own.")
        else:
            say("  Left it on. Unplug the stick at once if windows open or text appears by itself.")
    return mine

def mount_ro(disk, p):
    """(mountpoint, we_mounted, note). Uses what's already open; otherwise opens read-only where the system can."""
    if p.get("mount"): return p["mount"], False, "already open on this computer, looked at without changing anything"
    if OS == "linux":
        d = tempfile.mkdtemp(prefix="unbrick-ro-")
        node = "/dev/" + p["name"]; fs = (p.get("fs") or "").lower(); opts = "ro,nosuid,nodev,noexec"
        tries = []
        if fs in ("ext2", "ext3", "ext4"): tries.append(["mount", "-o", opts + ",noload", node, d])
        if fs == "ntfs": tries += [["mount", "-t", "ntfs3", "-o", opts, node, d], ["mount", "-t", "ntfs-3g", "-o", opts, node, d]]
        tries.append(["mount", "-o", opts, node, d])
        for t in tries:
            if run(t, 60)[0] == 0: return d, True, "opened read-only"
        try: os.rmdir(d)
        except OSError: pass
        return "", False, "couldn't be opened (locked with a password, damaged, or a format this computer can't read)"
    if OS == "mac":
        rc, _, _ = run(["diskutil", "mount", "readOnly", "/dev/" + p["name"]], 60)
        if rc == 0:
            mp = plist(["diskutil", "info", "-plist", p["name"]]).get("MountPoint", "")
            if mp: return mp, True, "opened read-only"
        return "", False, "couldn't be opened (locked with a password, damaged, or a format this Mac can't read)"
    return "", False, "has no drive letter, so Windows hasn't opened it"

def unmount(disk, p, mp):
    if OS == "linux":
        if run(["umount", mp], 60)[0] == 0:
            try: os.rmdir(mp)
            except OSError: pass
        else: say(f"  note: {p['name']} is still open read-only; it closes when you unplug the drive.")
    elif OS == "mac":
        run(["diskutil", "unmount", "/dev/" + p["name"]], 60)

def cmd_inspect(args, flags):
    global REPORT
    disk, part = find_disk(args[0] if args else "")
    if disk.system: raise Stop(f"{disk.name} is the system disk. To check this computer itself, use Scan and Fix.")
    if disk.stick: raise Stop(f"{disk.name} is the Unbrick stick itself.")
    if OS == "linux": need_admin("Opening an unknown drive read-only")
    REPORT = []
    say(f"=== Unbrick drive inspection: {disk.name}, {disk.desc()}, {time.strftime('%Y-%m-%d %H:%M')} ===")
    step(1, 5, "Does the drive pretend to be a keyboard? (BadUSB)")
    if OS == "linux": lx_hid_check(disk)
    else: say("  This check needs Linux. If windows open or text types itself after plugging it in, unplug it at once.")

    step(2, 5, "Opening it without changing anything")
    vols = open_up([part]) if part else (open_up(disk.parts) or ([{"name": disk.name, "fs": disk.whole_fs, "label": disk.whole_label, "mount": disk.whole_mount}] if disk.whole_fs else []))
    opened = []
    if OS == "windows" and not part:
        for p in disk.parts:
            if not p.get("letter") and p.get("fs"): say(f"  {p['name']}: {mount_ro(disk, p)[2]}")
    for p in vols:
        if (p.get("fs") or "").lower() in ("swap", "linux_raid_member", "lvm2_member", "crypto_luks", "linux swap"):
            say(f"  {p['name']}: {p['fs']} (no files to look at)"); continue
        if not p.get("fs") and OS != "windows":
            say(f"  {p['name']}: no file system found"); continue
        mp, ours, note = mount_ro(disk, p)
        label = f"{p['name']}" + (f" '{p['label']}'" if p.get("label") else "")
        say(f"  {label}: {note}")
        if mp: opened.append((p, mp, ours, label))
    if not opened:
        say("  Nothing on this drive could be opened.")
    flagged, all_progs, roots, labels, listing = [], [], [], [], []
    try:
        step(3, 5, "Files on it, hidden ones included")
        for p, mp, ours, label in opened:
            lines = []
            files, dirs, hidden, progs = walk_volume(mp, label, lines, flagged)
            say(f"  {label}: {files} files in {dirs} folders, {hidden} hidden")
            listing.append((label, lines))
            all_progs += [(clean(r), k, label) for r, k in progs]
            roots.append(mp); labels.append(label)
        for kind, msg in flagged[:10]: found(msg)
        if len(flagged) > 10: say(f"  ... and {len(flagged) - 10} more (all of them are in the report)"); REPORT.extend("FOUND: " + m for _, m in flagged[10:])
        if opened and not flagged: say("  No tricks found (no autorun, disguised programs or shortcut viruses).")
        if all_progs:
            say(""); say(f"  Programs and scripts ({len(all_progs)}). Don't open these unless you know where they came from:")
            for r, k, lab in all_progs[:10]: say(f"    {r} ({k}) on {lab}")
            if len(all_progs) > 10: say(f"    ... and {len(all_progs) - 10} more (all of them are in the report)"); REPORT.extend(f"    {r} ({k}) on {lab}" for r, k, lab in all_progs[10:])
        for label, lines in listing:
            say(""); say(f"  What's on {label}:")
            for l in lines[:20]: say("  " + l)
            if len(lines) > 20: say(f"    ... and {len(lines) - 20} more (all of them are in the report)"); REPORT.extend("  " + l for l in lines[20:])

        step(4, 5, "Virus scan")
        hits = clam_scan(roots, labels) if roots else None
        if hits == []: say("  ClamAV: nothing found.")
        elif hits: say(f"  ClamAV flagged {len(hits)} file(s). Don't open them. Scan and Fix can lock them away in Quarantine.")
    finally:
        for p, mp, ours, label in opened:
            if ours: unmount(disk, p, mp)

    step(5, 5, "Summary")
    bad = len(flagged) + len(hits or [])
    missed = len(opened) < len([p for p in vols if p.get("fs") or p.get("mount")])
    if OS == "windows": say("  Windows had already opened this drive in the usual way. Nothing was run or changed by this check.")
    rep = save_report("drive-inspect")
    if rep: say(f"  Full report saved on the stick: {rep}")
    if bad: warn(f"{disk.name} has {bad} thing(s) that look dangerous (listed above). Don't open anything on it.")
    elif not opened: say(f"  Nothing on {disk.name} could be opened, so Unbrick can't say what's on it. " + ("If it should have files on it, use Recover files." if vols else
                         "If the computer calls it unreadable, next: " + how("fixunreadable", disk.name)))
    elif hits is None or LIMITED or missed:
        what = " and ".join(x for x in ("no virus scan could be done" if hits is None else "", "it has too many files to look at them all" if LIMITED else "",
                            "part of it couldn't be opened" if missed else "") if x)
        warn(f"no tricks were found on {disk.name}, but {what}, so Unbrick can't call it safe. Be careful with anything on it.")
    else: say(f"  Nothing dangerous was found on {disk.name}." + (f" It has {len(all_progs)} program(s) or script(s): only run them if you trust where they came from." if all_progs else ""))
    return 1 if bad else 0

def save_report(prefix):
    if not REPORT: return ""
    d = os.path.join(STICK, "Reports")
    try:
        os.makedirs(d, exist_ok=True)
        name = f"{prefix}-{time.strftime('%Y-%m-%d_%H%M%S')}.txt"
        n = 2
        while os.path.exists(os.path.join(d, name)):
            name = f"{prefix}-{time.strftime('%Y-%m-%d_%H%M%S')}-{n}.txt"; n += 1
        with open(os.path.join(d, name), "w", encoding="utf-8", errors="replace") as f: f.write("\n".join(REPORT) + "\n")
        return os.path.join("Reports", name)
    except OSError:
        return ""


# ---------------------------------------------------------------- fixunreadable (empty partition table)

def probe_bytes(b, at):
    """What file system starts at byte 'at' of buffer b (needs 2 KB): dict(fs, type, size, label) or None."""
    if len(b) < at + 2048: return None
    bs = b[at:at + 512]; sig = bs[510:512] == b"\x55\xaa"
    def lab(raw):
        t = raw.rstrip(b" \x00").decode("latin-1", "replace").strip()
        return "" if t.upper() in ("NO NAME", "") else clean(t)
    if sig and bs[3:11] == b"NTFS    ":
        bps = u16(bs, 11); total = u64(bs, 0x28)
        if bps in (512, 1024, 2048, 4096) and total: return {"fs": "NTFS", "type": 0x07, "size": (total + 1) * bps, "label": ""}
    if sig and bs[3:11] == b"EXFAT   ":
        shift = bs[0x6C]; length = u64(bs, 0x48)
        if 9 <= shift <= 12 and length: return {"fs": "exFAT", "type": 0x07, "size": length << shift, "label": ""}
    if sig and bs[0] in (0xEB, 0xE9):
        bps, spc, res, nf = u16(bs, 11), bs[13], u16(bs, 14), bs[16]
        total = u16(bs, 19) or u32(bs, 32); fat16 = u16(bs, 22)
        if bps in (512, 1024, 2048, 4096) and spc and not spc & (spc - 1) and res >= 1 and nf in (1, 2) and total:
            if fat16 == 0 and u32(bs, 36) and bs[0x52:0x57] == b"FAT32":
                return {"fs": "FAT32", "type": 0x0C, "size": total * bps, "label": lab(bs[0x47:0x52])}
            if fat16 and bs[0x36:0x39] == b"FAT":
                rootsec = (u16(bs, 17) * 32 + bps - 1) // bps
                clusters = (total - res - nf * fat16 - rootsec) // spc
                fs = "FAT12" if clusters < 4085 else "FAT16"
                return {"fs": fs, "type": 0x01 if fs == "FAT12" else 0x0E, "size": total * bps, "label": lab(bs[0x2B:0x36])}
    sb = b[at + 1024:at + 2048]
    if u16(sb, 0x38) == 0xEF53:
        lg = u32(sb, 0x18)
        if lg <= 6:
            blocks = u32(sb, 4); inc = u32(sb, 0x60)
            if inc & 0x80: blocks |= u32(sb, 0x150) << 32
            fs = "ext4" if inc & 0x40 else "ext3" if u32(sb, 0x5C) & 0x4 else "ext2"
            if blocks: return {"fs": fs, "type": 0x83, "size": blocks * (1024 << lg), "label": lab(sb[0x78:0x88])}
    return None

SURGEON = "Disk surgeon" + (" (start this computer from the Unbrick stick first, as it can't repair drives from Windows)" if OS == "windows" else "")

def mbr_empty(s0):
    return all(s0[446 + 16 * i + 4] == 0 for i in range(4))

def chs(lba):
    c = lba // (255 * 63)
    if c > 1023: return b"\xfe\xff\xff"
    h = (lba // 63) % 255; s = lba % 63 + 1
    return bytes([h, ((c >> 2) & 0xC0) | s, c & 0xFF])

def cmd_fixunreadable(args, flags):
    disk, part = find_disk(args[0] if args else "")
    whole_disk_only(disk, part, "fixunreadable")
    refuse_if_protected(disk, "change")
    need_admin("Repairing the partition table")
    ss = disk.sector if disk.sector in (512, 1024, 2048, 4096) else 512
    step(1, 4, f"Reading the start of {disk.name}")
    with RawDev(disk) as r:
        size = r.size
        try: head = r.read(0, max(ss, 4096))
        except OSError: raise Stop(f"{disk.name} can't be read at all, even its first sector. That's a hardware fault; the partition table isn't the problem.")
        if len(head) < 2048: raise Stop(f"{disk.name} gave back too little data to check.")
        s0 = head[:ss]
        if probe_bytes(head, 0):
            say(f"  {disk.name} has no partition table, but its {probe_bytes(head, 0)['fs']} file system starts at the very beginning.")
            say("  That's normal for some sticks, so there's nothing for this fix to do. If it won't open, use Recover files to get your files off it.")
            return 0
        if b"EFI PART" in (head[512:520], head[4096:4104]) or r.read(ss, 4096)[:8] == b"EFI PART":
            say(f"  {disk.name} uses the newer GPT layout, which this fix isn't for. Nothing was changed. Next: {SURGEON}, which can repair it.")
            return 1
        try: end = r.read(size // ss * ss - ss, ss)
        except OSError: end = b""
        if end[:8] == b"EFI PART":      # the start was wiped but its copy at the end survives: that one lists every partition, not just the first
            say(f"  The start of {disk.name} is damaged, but the drive keeps a spare copy of its partition list. Nothing was changed. Next: {SURGEON}, which can restore it.")
            return 1
        sig = s0[510:512] == b"\x55\xaa"
        blank = not any(s0[:512])
        if sig and any(s0[446 + 16 * i + 4] == 0xEE for i in range(4)):
            say(f"  {disk.name} uses the newer GPT layout, which this fix isn't for. Nothing was changed. Next: {SURGEON}, which can repair it.")
            return 1
        if sig and not mbr_empty(s0):
            n = sum(1 for i in range(4) if s0[446 + 16 * i + 4])
            say(f"  The partition table has {n} entr{'y' if n == 1 else 'ies'}, so it isn't empty and this fix isn't for it. Nothing was changed.")
            say("  If the drive won't open, use Recover files to get your files off it before trying anything else.")
            return 0
        if not sig and not blank:
            say("  The start of the drive holds something Unbrick doesn't recognise, so it won't write over it. It may be an encrypted drive. Nothing was changed.")
            return 1
        say("  " + ("The first sector is completely blank." if blank else "There's a partition table, but it's empty: no partitions listed.")
            + " That's why computers call the drive unreadable or empty.")

        step(2, 4, "Looking for the file system where it usually starts")
        lbas = [1, 32, 63, 64, 128, 256, 512, 1024] + list(range(2048, 131073, 2048))
        found_fs = None
        for lba in lbas:
            off = lba * ss
            if off + 4096 > size: break
            try: b = r.read(off, 4096)
            except OSError: continue
            f = probe_bytes(b, 0)
            if f: found_fs = dict(f, lba=lba); break
    if not found_fs:
        say("  Couldn't find where the files start, so nothing was changed. Next: Recover files, which copies files out without changing the drive.")
        return 1
    start = found_fs["lba"]
    count = (found_fs["size"] + ss - 1) // ss
    room = size // ss - start
    if count > room:
        warn(f"the file system says it is {hsize(found_fs['size'])}, but only {hsize(room * ss)} is left on the drive. "
             "The partition will stop at the end of the drive; the drive may be fake or the file system may be damaged.")
        count = room
    if start > 0xFFFFFFFF or count > 0xFFFFFFFF:
        raise Stop("This drive is too big for an MBR partition table (over 2 TB). TestDisk on the stick can rebuild a GPT one instead.")
    lab = f" labelled '{found_fs['label']}'" if found_fs.get("label") else ""
    say(f"  Found a {found_fs['fs']} file system{lab} at sector {start}, {hsize(count * ss)}.")
    if count * ss < size // 2:
        warn(f"that is only {hsize(count * ss)} of a {hsize(size)} drive, so your files may be in another part. If they aren't there after the fix, use Recover files. Don't format it.")
    say(f"  The fix: add one partition entry pointing at it. Nothing else on the drive changes.")
    if MODE == "scan" or not ("--yes-fix-" + disk.name.lower() in flags or ask(f"Write that one entry to {disk.name}'s partition table?")):
        say(f"  Nothing was changed. (To do it without being asked, add --yes-fix-{disk.name.lower()})")
        return 0

    step(3, 4, "Backing up the first sector to the stick")
    bdir = os.path.join(STICK, "Reports", "drive-backups")
    bname = f"first-sector-{disk.name}-{time.strftime('%Y-%m-%d_%H%M%S')}.bin"
    try:
        os.makedirs(bdir, exist_ok=True)
        with open(os.path.join(bdir, bname), "wb") as f:
            f.write(s0); f.flush(); os.fsync(f.fileno())
        with open(os.path.join(bdir, bname), "rb") as f:
            if f.read() != s0: raise OSError(errno.EIO, "backup differs")
    except OSError:
        raise Stop("Couldn't save a backup of the first sector on the stick (is it full or write-protected?), so nothing was changed.")
    say(f"  saved: Reports/drive-backups/{bname}")
    if OS != "windows": say(f"  to undo later:  sudo dd if=\"{os.path.join(bdir, bname)}\" of={disk.raw} bs={ss} count=1")

    new = bytearray(s0)
    if blank: new[510:512] = b"\x55\xaa"
    new[446:462] = bytes([0x00]) + chs(start) + bytes([found_fs["type"]]) + chs(start + count - 1) + struct.pack("<II", start, count)
    release_disk(disk)
    try:
        with RawDev(disk, write=True) as w:
            try:
                w.write(0, bytes(new)); w.sync()
                check = w.read(0, ss)
            except OSError:
                raise Stop(f"Writing to {disk.name} failed. It may be write-protected or failing. The backup is on the stick.")
            if check[:ss] != bytes(new):
                raise Stop(f"{disk.name} didn't keep the change (it reads back the old data). Drives that ignore writes are usually worn out or fake.")
        fixed(f"partition table on {disk.name} repaired: one {found_fs['fs']} partition at sector {start}")
    finally:
        step(4, 4, "Letting the computer look again")
        give_back_disk(disk)
    time.sleep(1)
    try:
        d2, _ = find_disk(disk.name)
        for p in d2.parts: say(f"  now visible: {p['name']}, {hsize(p.get('size'))}, {p.get('fs') or 'file system not recognised yet'}" + (f", '{p['label']}'" if p.get("label") else ""))
        if not d2.parts: say("  The computer hasn't noticed yet. Unplug the drive and plug it back in.")
    except Stop:
        say("  Unplug the drive and plug it back in; it should open now.")
    say("  Next: open the drive and copy your files off it before you use it for anything else.")
    return 0


# ---------------------------------------------------------------- wipe

def sample_hashes(r, size, block, idx):
    out = {}
    for i in idx:
        off = i * block
        n = min(block, size - off)
        try: out[i] = hashlib.sha256(r.read(off, n)).digest()
        except OSError: out[i] = None
    return out

def builtin_erase(disk):
    """The drive's own erase command, where there is a safe way to give it. Returns a description, or '' if none."""
    if OS != "linux": return ""
    if disk.bus == "nvme" and shutil.which("nvme"):
        if len(glob.glob("/sys/block/" + re.sub(r"n\d+$", "n*", disk.name))) > 1: return ""     # its erase could take the other drives on the same SSD too
        say("  This is an NVMe SSD: asking it to erase itself. This can take a while, with nothing shown until it's done.")
        for cmd in (["nvme", "format", disk.node, "--ses=1", "--force"], ["nvme", "format", disk.node, "--ses=1"]):
            rc, out, err = run(cmd, 3600)
            if rc == 0: return "the SSD's own NVMe erase"
            if "unrecognized" not in (err or "") and "invalid option" not in (err or ""): break
        say("  The SSD refused its built-in erase. Falling back to overwriting it.")
        return ""
    if disk.bus in ("sata", "ata") and disk.ssd and shutil.which("hdparm"):
        rc, out, _ = run(["hdparm", "-I", disk.node], 60)
        if "supported: enhanced erase" not in out and not re.search(r"^\s*supported\s*$", out, re.M):
            return ""
        if re.search(r"^\s*frozen\s*$", out, re.M):
            say("  The SSD's built-in erase is 'frozen' by the computer. Putting the computer to sleep and waking it often")
            say("  unfreezes it; then run this again. Overwriting it instead for now.")
            return ""
        if re.search(r"^\s*enabled\s*$", out, re.M):
            say("  The SSD already has a security password set, so its built-in erase can't be used safely. Overwriting instead.")
            return ""
        pw = "unbrick"      # the erase command needs one. Fixed and shown, so a power cut can't leave the SSD locked with a word nobody knows
        enh = "supported: enhanced erase" in out
        say("  This is a SATA SSD: asking it to erase itself. This can take minutes to hours, with nothing shown until it's done.")
        say(f"  Don't switch off. If the power fails and the SSD then asks for a password, it is: {pw}")
        if run(["hdparm", "--user-master", "u", "--security-set-pass", pw, disk.node], 60)[0] != 0:
            say("  The SSD wouldn't start its built-in erase. Overwriting it instead."); return ""
        rc, _, _ = run(["hdparm", "--user-master", "u", "--security-erase-enhanced" if enh else "--security-erase", pw, disk.node], 6 * 3600)
        if rc == 0: return "the SSD's own ATA Secure Erase"
        if run(["hdparm", "--user-master", "u", "--security-disable", pw, disk.node], 60)[0] != 0:
            warn(f"the SSD's built-in erase failed and it may now be locked with the password: {pw}   "
                 f"To unlock it: sudo hdparm --user-master u --security-disable {pw} {disk.node}")
        say("  The built-in erase failed. Overwriting it instead.")
        return ""
    return ""

def cmd_wipe(args, flags):
    disk, part = find_disk(args[0] if args else "")
    whole_disk_only(disk, part, "wipe")
    refuse_if_protected(disk, "erase")
    need_erase_flag(disk, flags, "wipe")
    need_admin("Wiping a drive")
    step(1, 4, f"About to wipe {disk.name}")
    say(f"  {disk.name}: {disk.about()}")
    for p in disk.parts: say(f"  will be erased for good: {p['name']} {p.get('fs') or ''} {('label ' + repr(p['label'])) if p.get('label') else ''}".rstrip())
    step(2, 4, "What 'wiped' really means")
    say("  Afterwards no one can get your files back with normal tools. USB sticks, SD cards and SSDs do keep hidden spare areas that can")
    say("  hold scraps of old files, and only a lab could read those. For very sensitive files, destroy the drive as well.")
    countdown("the wipe")
    release_disk(disk)
    block = 4 * MB
    method = ""
    try:
        with RawDev(disk, write=True) as r:
            size = r.size // r.disk.sector * r.disk.sector
            if size <= 0: raise Stop(f"{disk.name} reports no size, so it can't be wiped. It may be a card reader with no card in it.")
            nb = (size + block - 1) // block
            import random
            rnd = random.SystemRandom()
            idx = sorted(set([0, nb - 1] + [rnd.randrange(nb) for _ in range(min(nb, 62))]))
            step(3, 4, "Erasing")
            before = sample_hashes(r, size, block, idx) if disk.ssd else {}
        begin_writing(disk)
        method = builtin_erase(disk)
        with RawDev(disk, write=True) as r:
            if method:
                after = sample_hashes(r, size, block, idx)
                blank = hashlib.sha256(bytes(block)).digest()
                same = [i for i in idx if not after.get(i) or before.get(i) == after[i] and before[i] != blank]
                if same:
                    warn(f"the built-in erase left {len(same)} sampled areas unchanged or unreadable. Overwriting everything as well.")
                    method = ""
                else:
                    say(f"  Done with {method}.")
            if not method:
                want = {}
                tell, off, errs, streak = Progress("overwritten", size), 0, 0, 0
                while off < size:
                    n = min(block, size - off)
                    data = os.urandom(n)
                    i = off // block
                    if i in idx: want[i] = hashlib.sha256(data).digest()
                    try: r.write(off, data); streak = 0
                    except OSError as e:
                        if off == 0 and e.errno in REFUSED: raise Stop(f"{disk.name} {NOWRITE}")
                        errs += 1; streak += 1
                        if streak in (1, 8, 64): blame_the_drive(disk, "the wipe", erased=True)
                    off += n; tell.at(off)
                r.sync()
                step(4, 4, "Checking samples from across the drive")
                got = sample_hashes(r, size, block, idx)
                badv = [i for i in idx if got.get(i) != want.get(i)]
                say(f"  checked {len(idx)} areas spread over the drive: {len(idx) - len(badv)} hold the new random data")
                if errs or badv:
                    blame_the_drive(disk, "the wipe", erased=True)
                    alert(f"{disk.name} didn't take the overwrite everywhere ({errs} write errors, {len(badv)} areas unchanged). "
                          "It's failing or fake: don't give it away with data on it. Physically destroy it instead.")
                    return 1
                method = "one pass of random data, checked"
            else:
                step(4, 4, "Checking samples from across the drive")
                say(f"  {len(idx)} sampled areas no longer hold their old contents.")
    finally:
        give_back_disk(disk)
    say("")
    say(f"  {disk.name} is wiped ({method}). It's blank now, so format it before using it again.")
    return 0


# ---------------------------------------------------------------- main

COMMANDS = {"list": cmd_list, "info": cmd_info, "health": cmd_health, "speed": cmd_speed, "capacity": cmd_capacity,
            "inspect": cmd_inspect, "fixunreadable": cmd_fixunreadable, "wipe": cmd_wipe}

def usage():
    for line in __doc__.strip().splitlines()[2:15]: say(line)

def main(argv):
    if not argv or argv[0] in ("-h", "--help", "help"):
        usage(); return 0 if argv else 2
    cmd = argv[0].lower().lstrip("-")
    pos = [a for a in argv[1:] if not a.startswith("--")]
    flags = [a.lower() for a in argv[1:] if a.startswith("--")]
    if cmd not in COMMANDS:
        say(f"'{clean(argv[0])[:30]}' isn't something drivetools knows. It knows: {', '.join(COMMANDS)}.")
        return 2
    known = ("--yes-erase-", "--yes-fix-")
    for f in flags:
        if not f.startswith(known): say(f"  (ignoring '{clean(f)[:30]}', which drivetools doesn't use)")
    if cmd != "list" and not pos:
        raise Stop(f"Say which drive, for example:  drivetools.py {cmd} sdb   ('drivetools.py list' shows the names).")
    if cmd != "list": say(f"Looking at {clean(pos[0])[:40]}...")
    return COMMANDS[cmd](pos, flags)

def entry():
    def stopped(*a): raise KeyboardInterrupt      # the app's Stop button: end as tidily as Ctrl+C does
    try: signal.signal(signal.SIGTERM, stopped)
    except (ValueError, OSError): pass
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    try:
        rc = main(sys.argv[1:])
    except Stop as e:
        say(str(e)); rc = 1
    except KeyboardInterrupt:
        say("")
        if WRITING: say(f"Stopped part-way: {WRITING[0]} is only partly erased, so some old files may still be on it. Run this again to finish, or format it before use.")
        else: say("Stopped. No drive was erased.")
        rc = 130
    except BrokenPipeError:
        rc = 0
    except MemoryError:
        say("This computer ran out of memory during the check. Close other programs and try again."); rc = 1
    except Exception as e:
        say(f"Something unexpected went wrong ({type(e).__name__}). Nothing more was changed. Check the drive is still "
            "plugged in, then try again.")
        rc = 1
    try: sys.stdout.flush()
    except Exception: pass
    sys.exit(rc)

if __name__ == "__main__":
    entry()
