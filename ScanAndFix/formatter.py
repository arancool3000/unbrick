#!/usr/bin/env python3
"""Unbrick "Format & fix drives": USB sticks, SD cards and external disks ONLY.
Never offers the computer's internal/system disk, nor the Unbrick drive it runs from.

  formatter.py list                          show removable/external disks (read-only)
  formatter.py plan DISK ACTION [LABEL]      dry-run: print exactly what would be done (default)
  formatter.py plan DISK ACTION [LABEL] --apply
                                             really do it, after you type the disk's name and size
ACTION is one of:
  fat32 exfat ntfs apfs hfs ext4   format the whole disk with one partition
  camera       FAT32 with the cluster size cameras, Nintendo consoles and car stereos expect
  unlock       clear the "write-protected" (read-only) flag (Windows diskpart / Linux blockdev)
  fixsize      stick shows a smaller size than it should: wipe the partition table and recreate it
  raw          "RAW / needs formatting": recover files FIRST, then format (exFAT)
  fakecheck    fake-capacity test (like f3): fill FREE space with test files, read them back, delete them.
               On a genuine stick your files are safe. A fake can overwrite them, so copy them off first
  erase        overwrite the whole disk with zeros once, then exFAT
Undo: formatting and erasing cannot be undone. That is why it asks you to type the disk's name and size.
"""
import os, re, sys, json, time, struct, shutil, hashlib, platform, plistlib, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # Windows' small Python does not look beside the script

OS = platform.system()
HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
GB = 1000 ** 3
FORMATS = ("fat32", "exfat", "ntfs", "apfs", "hfs", "ext4", "camera")
ACTIONS = FORMATS + ("unlock", "fixsize", "raw", "fakecheck", "erase")

def say(s=""): print(s, flush=True)
class Unsure(Exception): """Can't tell which drive is which, so nothing is offered."""
def run(cmd, t=30, inp=None, enc=None):
    try: return subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace", input=inp, encoding=enc).stdout
    except Exception: return ""
def ps(script, t=60): return run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "try{[Console]::OutputEncoding=[Text.Encoding]::UTF8}catch{};" + script], t, enc="utf-8").lstrip("\ufeff")
def me_again(*args):
    """The command to paste into a terminal, with the Python that is running this (a plain "python3" may not exist)."""
    return " ".join(f'"{x}"' if " " in x else x for x in [sys.executable or "python3", os.path.join(HERE, "formatter.py"), *args])
def human(b): return f"{b / GB:.1f} GB" if b >= GB else f"{b / 1000**2:.0f} MB"

# ---------- listing (read-only) ----------
def stick_mount():
    p = os.path.realpath(STICK)
    while not os.path.ismount(p) and p != os.path.dirname(p): p = os.path.dirname(p)
    return p

def mac_disks():
    raw = run(["diskutil", "list", "-plist", "physical"], 90)
    if not raw: say("  (diskutil did not answer in 90 seconds: the Mac's disk system is busy. Try again in a minute.)")
    try: pl = plistlib.loads(raw.encode())
    except Exception: return []
    inside = {}      # an APFS partition is a box: the names people know are those of the volumes inside it
    try:
        for c in plistlib.loads(run(["diskutil", "list", "-plist"], 90).encode()).get("AllDisksAndPartitions", []):
            for x in c.get("APFSPhysicalStores", []): inside[x.get("DeviceIdentifier")] = [v for v in c.get("APFSVolumes", []) if not v.get("OSInternal")]
    except Exception: pass
    try: from drivetools import MAC_FS
    except Exception: MAC_FS = {}
    me = stick_mount(); out = []; mine = set()
    try:   # the Unbrick drive's whole disk (APFS volumes sit on a synthesized disk, so ask for the physical store too)
        si = plistlib.loads(run(["diskutil", "info", "-plist", me], 20).encode())
        mine.add(si.get("ParentWholeDisk", "")); mine |= {re.sub(r"s\d+$", "", x.get("APFSPhysicalStore", "")) for x in si.get("APFSPhysicalStores", [])}
    except Exception: pass
    try:   # a Mac started from an external disk: that disk is the system disk
        si = plistlib.loads(run(["diskutil", "info", "-plist", "/"], 20).encode())
        root = {si.get("ParentWholeDisk", "")} | {re.sub(r"s\d+$", "", x.get("APFSPhysicalStore", "")) for x in si.get("APFSPhysicalStores", [])} - {""}
    except Exception: root = set()
    root.discard("")
    if not root or me.startswith("/Volumes/") and not mine - {""}: raise Unsure()
    hidden = not root & {d.get("DeviceIdentifier") for d in pl.get("AllDisksAndPartitions", [])}      # an old Mac that doesn't say which real disk it runs from
    for d in pl.get("AllDisksAndPartitions", []):
        dev = d.get("DeviceIdentifier", "")
        try: info = plistlib.loads(run(["diskutil", "info", "-plist", dev], 20).encode())
        except Exception: continue
        # a MacBook's own SD card slot counts as "internal": the card in it is not
        card = info.get("BusProtocol") == "Secure Digital" and any(info.get(k) for k in ("RemovableMedia", "Removable", "RemovableMediaOrExternalDevice"))
        if info.get("Internal", True) and not card or dev == "disk0" or dev in root: continue
        parts = d.get("Partitions", []) or []
        if hidden and any(p.get("Content") == "Apple_CoreStorage" for p in parts): continue
        vols = [v for p in parts for v in (inside.get(p.get("DeviceIdentifier")) or [p])]
        mounts = [v.get("MountPoint") for v in vols if v.get("MountPoint")] + ([d["MountPoint"]] if d.get("MountPoint") else [])
        fs = ", ".join(sorted({MAC_FS.get(p.get("Content"), p.get("Content")) or "?" for p in parts})) or d.get("Content", "?")
        labels = ", ".join(v.get("VolumeName") for v in vols if v.get("VolumeName")) or d.get("VolumeName", "")
        out.append(dict(dev=dev, size=d.get("Size", 0), fs=fs, label=labels, mounts=mounts,
                        model=info.get("MediaName", ""), bus=info.get("BusProtocol", ""),
                        readonly=not info.get("WritableMedia", True), is_stick=(me in mounts and me != "/") or dev in mine))
    return out

def win_disks():
    j = ps("Get-Disk | Where-Object { -not $_.IsSystem -and -not $_.IsBoot -and ($_.BusType -in 'USB','SD','1394') } | "
           "ForEach-Object { $v = Get-Partition -DiskNumber $_.Number -EA SilentlyContinue | Get-Volume -EA SilentlyContinue; "
           "[pscustomobject]@{N=$_.Number;Serial=[string]$_.SerialNumber;Size=$_.Size;Model=$_.FriendlyName;Bus=[string]$_.BusType;RO=$_.IsReadOnly;"
           "FS=($v.FileSystem -join ',');Label=($v.FileSystemLabel -join ',');Letters=(($v.DriveLetter|?{$_}) -join ',')} } | ConvertTo-Json -Compress")
    try: j = json.loads(j or "[]")
    except Exception: j = []
    j = j if isinstance(j, list) else [j]
    me = os.path.splitdrive(os.path.realpath(STICK))[0].rstrip(":").upper()
    return [dict(dev=f"disk{d['N']}", n=d["N"], size=d.get("Size") or 0, fs=d.get("FS") or "RAW/none", label=d.get("Label") or "",
                 mounts=[f"{x}:" for x in (d.get("Letters") or "").split(",") if x], model=d.get("Model") or "", bus=d.get("Bus") or "",
                 serial=(d.get("Serial") or "").strip(), readonly=bool(d.get("RO")), is_stick=bool(me) and me in (d.get("Letters") or "").upper().split(",")) for d in j]

def dev_of(path):
    """major:minor of the partition a path lives on (btrfs and others hide it: then from the mounted device)."""
    try: st = os.stat(path)
    except OSError: return ""
    n = f"{os.major(st.st_dev)}:{os.minor(st.st_dev)}"
    try:
        for line in open("/proc/self/mountinfo", errors="replace"):
            a, _, b = line.partition(" - "); f, g = a.split(), b.split()
            if n.startswith("0:") and f[2] == n and g[1].startswith("/dev/"):
                r = os.stat(g[1]).st_rdev; return f"{os.major(r)}:{os.minor(r)}"
    except (OSError, IndexError): pass
    return n

def is_emmc(name):
    m = re.match(r"mmcblk\d+", name); name = m.group(0) if m else name
    try: return open(f"/sys/block/{name}/device/type").read().strip() == "MMC"
    except OSError: return False

def linux_disks():
    try: j = json.loads(run(["lsblk", "-J", "-b", "-o", "NAME,SIZE,RM,HOTPLUG,TRAN,TYPE,MOUNTPOINT,FSTYPE,LABEL,MODEL,RO,MAJ:MIN,SERIAL"], 20))
    except Exception: return []
    me = stick_mount(); out = []; mine = dev_of(STICK); root = {dev_of(p) for p in ("/", "/boot", "/boot/efi", "/boot/firmware", "/home", "/usr", "/var")} - {""}
    def below(d):      # partitions, and what sits on them (encryption, LVM, RAID)
        for k in d.get("children") or []: yield k; yield from below(k)
    for d in j.get("blockdevices", []):
        if d.get("type") != "disk": continue
        kids = d.get("children") or []
        every = list(below(d)) + [d]; mounts = [k.get("mountpoint") for k in every if k.get("mountpoint")]; nums = {(k.get("maj:min") or "").strip() for k in every}
        if any(m in ("/", "/boot", "/boot/efi", "/home", "[SWAP]") for m in mounts) or nums & root: continue
        if d.get("tran") in ("sata", "ata", "nvme") or is_emmc(d["name"]): continue      # built in, even when it says "hotplug"
        rm = str(d.get("rm")) in ("1", "True", "true") or str(d.get("hotplug")) in ("1", "True", "true") or d.get("tran") in ("usb", "mmc")
        if not rm and not d["name"].startswith("mmcblk"): continue
        out.append(dict(dev=f"/dev/{d['name']}", size=int(d.get("size") or 0), fs=", ".join(k.get("fstype") or "?" for k in kids) or (d.get("fstype") or "none"),
                        label=", ".join(k.get("label") for k in kids if k.get("label")), mounts=mounts, model=(d.get("model") or "").strip(),
                        bus=d.get("tran") or "", parts=[f"/dev/{k['name']}" for k in kids if k.get("type") == "part"], readonly=str(d.get("ro")) in ("1", "True", "true"), is_stick=me in mounts or mine in nums, serial=(d.get("serial") or "").strip()))
    return out

def disks(): return win_disks() if OS == "Windows" else mac_disks() if OS == "Darwin" else linux_disks()

def show_list():
    say("USB sticks, SD cards and external disks (only looking, nothing is changed)")
    ds = disks()
    if not ds: say("  No USB stick, SD card or external disk found. Plug one in and press Check again."); return
    for d in ds:
        tag = "  <- this is the Unbrick drive, NOT offered" if d["is_stick"] else ""
        say(f"  {d['dev']:<10} {human(d['size']):>9}  {d['fs'] or '?':<22} label: {d['label'] or '-':<14} {d['model']} ({d['bus']}){' READ-ONLY' if d['readonly'] else ''}{tag}")
        if d["mounts"]: say(f"             open at: {', '.join(d['mounts'])}")
        if 0 < d["size"] < 1 * GB and re.search(r"(16|32|64|128|256|512)\s*G", d["model"], re.I):
            say("    PROBLEM: it says it is bigger than it shows. Try:  fixsize  (and then  fakecheck  if it is a cheap stick).")
        if d["readonly"]: say("    PROBLEM: it is write-protected. Look for a small lock switch on the side of SD cards / adapters, then try:  unlock")
    ds = [d for d in ds if not d["is_stick"]]
    if not ds: say(""); say("Nothing here can be formatted. Plug in the drive you mean and press Check again."); return
    say(""); say(f"Next: type the disk and what to do, for example  {ds[0]['dev'].split('/')[-1]} exfat  and press Plan. That only shows the plan.")
    say("What it can do: exfat (works everywhere), camera, fat32, ntfs, apfs, hfs, ext4, unlock, fixsize, raw, fakecheck, erase.")

# ---------- planning ----------
def fat32_cluster(size):   # what cameras / Switch / car stereos accept
    return 32768 if size > 32 * GB else 16384 if size > 16 * GB else 8192 if size > 8 * GB else 4096

def plan(d, action, label):
    dev, size, lab = d["dev"], d["size"], (label or "UNBRICK")[:11]
    lab = re.sub(r"[^A-Za-z0-9_ -]", "", lab) or "UNBRICK"
    fatlab = lab.upper()[:11]
    steps, notes = [], []
    big_fat = action in ("fat32", "camera") and size > 32 * GB
    if big_fat and size > 2000 * GB: return None, ["FAT32 can't fill a drive this big. Use exfat instead: it works on Windows, Mac, Linux and newer cameras and consoles."]
    # wipefs also clears the old partitions' marks, or the desktop opens them again half way through
    clear = [["sudo", "umount", f"{dev}*"], ["sudo", "wipefs", "-a", *d.get("parts", []), dev]]
    if action in ("fat32", "camera"):
        cl = fat32_cluster(size)
        if action == "camera": notes.append(f"Cameras, Nintendo Switch/3DS, car stereos: FAT32, MBR, {cl // 1024} KB clusters. A Switch also takes exFAT after an update; FAT32 always works.")
        if big_fat: notes.append("Over 32 GB: Windows' own Format button refuses FAT32, but it is allowed. Each file can still only be 4 GB.")
        if OS == "Darwin":
            steps += [["diskutil", "unmountDisk", dev], ["diskutil", "partitionDisk", dev, "MBR", "MS-DOS", fatlab, "R"],
                      ["diskutil", "unmountDisk", dev], ["sudo", "newfs_msdos", "-F", "32", "-c", str(cl // 512), "-v", fatlab, f"/dev/r{dev}s1"], ["diskutil", "mountDisk", dev]]
        elif OS == "Windows":
            n = d["n"]; dp = f"select disk {n}\nclean\nconvert mbr\ncreate partition primary{' id=0c' if big_fat else ''}\nassign\nexit"
            steps += [["diskpart", "/s", f"<script>\n{dp}"]]
            if big_fat: steps += [["(built-in)", "fat32", str(cl), fatlab]]
            else: steps += [["powershell", "-Command", f"Get-Partition -DiskNumber {n} | Format-Volume -FileSystem FAT32 -AllocationUnitSize {cl} -NewFileSystemLabel '{fatlab}' -Confirm:$false -ErrorAction Stop"]]
        else:
            steps += clear + [["sudo", "parted", "-s", dev, "mklabel", "msdos", "mkpart", "primary", "fat32", "1MiB", "100%"],
                      ["sudo", "mkfs.vfat", "-F", "32", "-s", str(cl // 512), "-n", fatlab, part1(dev)]]
    elif action in ("exfat", "ntfs", "ext4", "apfs", "hfs"):
        if OS == "Darwin":
            fsn = {"exfat": "ExFAT", "apfs": "APFS", "hfs": "JHFS+"}.get(action)
            if not fsn: return None, [f"{action} cannot be made on a Mac without extra tools. Use exFAT (works everywhere) or run this from the rescue Linux."]
            scheme = "GPT" if action in ("apfs", "hfs") or size > 2000 * GB else "MBR"
            steps += [["diskutil", "eraseDisk", fsn, lab, scheme, dev]]
            if action in ("apfs", "hfs"): notes.append("APFS / Mac OS Extended only works on Macs. Windows will say it needs formatting. Pick exFAT to share with Windows.")
        elif OS == "Windows":
            if action in ("ext4", "apfs", "hfs"): return None, [f"Windows cannot make {action}. Use exFAT/NTFS here, or the rescue Linux for ext4."]
            n = d["n"]; dp = f"select disk {n}\nclean\nconvert {'gpt' if size > 2000 * GB else 'mbr'}\ncreate partition primary\nformat fs={action} label=\"{lab}\" quick\nassign\nexit"
            steps += [["diskpart", "/s", f"<script>\n{dp}"]]
        else:
            if action in ("apfs", "hfs"): return None, ["Use a Mac for APFS / Mac OS Extended."]
            mk = {"exfat": ["mkfs.exfat", "-n", lab], "ntfs": ["mkfs.ntfs", "-Q", "-L", lab], "ext4": ["mkfs.ext4", "-F", "-L", lab]}[action]
            ptype = {"exfat": "ntfs", "ntfs": "ntfs", "ext4": "ext4"}[action]
            steps += clear + [["sudo", "parted", "-s", dev, "mklabel", "gpt" if size > 2000 * GB else "msdos", "mkpart", "primary", ptype, "1MiB", "100%"],
                      ["sudo"] + mk + [part1(dev)]]
        if action == "ext4": notes.append("ext4 is for Linux and Raspberry Pi. Windows and Macs cannot read it without extra software.")
        if action == "ntfs": notes.append("NTFS: Macs can read it but not write to it. Pick exFAT for a stick shared with Macs.")
    elif action == "unlock":
        notes.append("First the physical switch: SD cards and SD adapters have a small slider on the left side. Slide it UP (towards the contacts) = unlocked. Some USB sticks have one too.")
        notes.append("If the stick is still read-only after this, its memory chip has worn out and locked itself to protect your data: copy the files off now and replace it.")
        if OS == "Windows":
            dp = f"select disk {d['n']}\nattributes disk clear readonly\nexit"
            steps += [["diskpart", "/s", f"<script>\n{dp}"]]
            pol = r"HKLM\SYSTEM\CurrentControlSet\Control\StorageDevicePolicies"
            if re.search(r"WriteProtect\s+REG_DWORD\s+0x0*1\b", run(["reg", "query", pol, "/v", "WriteProtect"])):      # only if this PC really blocks USB writes
                steps += [["reg", "add", pol, "/v", "WriteProtect", "/t", "REG_DWORD", "/d", "0", "/f"]]
                notes.append("This PC is set to block writing to ALL USB drives, perhaps on purpose by an IT department: ask them first. This turns that off. "
                             f"To undo it: reg add {pol} /v WriteProtect /t REG_DWORD /d 1 /f")
        elif OS == "Darwin":
            notes.append("macOS has no software read-only flag for a whole stick: a write-protected stick here is the lock switch, or worn-out memory.")
            steps += [["diskutil", "info", dev]]
        else:
            steps += [["sudo", "blockdev", "--setrw", dev], ["sudo", "hdparm", "-r0", dev]]
    elif action == "fixsize":
        notes.append("This wipes the partition table (everything on the stick) and makes one partition the full size again. Common after the stick held a Raspberry Pi / Linux installer.")
        if OS == "Darwin": steps += [["diskutil", "eraseDisk", "ExFAT", lab, "MBR", dev]]
        elif OS == "Windows":
            dp = f"select disk {d['n']}\nattributes disk clear readonly\nclean\nconvert mbr\ncreate partition primary\nformat fs=exfat label=\"{lab}\" quick\nassign\nexit"
            steps += [["diskpart", "/s", f"<script>\n{dp}"]]
        else: steps += clear + [["sudo", "parted", "-s", dev, "mklabel", "msdos", "mkpart", "primary", "ntfs", "1MiB", "100%"], ["sudo", "mkfs.exfat", "-n", lab, part1(dev)]]
        notes.append("If it STILL shows a small size afterwards, it may be a fake-capacity stick: run  fakecheck.")
    elif action == "raw":
        notes.append("STOP: 'RAW' or 'You need to format the disk' usually means the files are still there. Do NOT format first.")
        notes.append(f"1) Get the files back: Unbrick > Deep Recovery, or Disk surgeon (rebuilds the lost table), or photorec:  photorec /d ~/Recovered {dev}")
        notes.append("2) Only when the files are safe somewhere else, format it (this plan formats exFAT).")
        d2, n2 = plan(d, "exfat", label); steps += d2 or []; notes += n2
    elif action == "erase":
        mins = max(1, int(size / (20 * 1000**2) / 60))
        notes.append("This writes zeros over the whole disk. No one can get your files back with normal tools, not even Unbrick. But USB sticks, SD cards and SSDs keep "
                     "hidden spare areas a lab might read: for very sensitive files, destroy the drive as well.")
        notes.append(f"It takes a while: roughly {f'{mins} minutes' if mins < 90 else f'{round(mins / 60)} hours'} for a typical USB stick, less for a fast disk.")
        if OS == "Darwin": steps += [["diskutil", "zeroDisk", dev], ["diskutil", "eraseDisk", "ExFAT", lab, "MBR", dev]]
        elif OS == "Windows":
            dp = f"select disk {d['n']}\nclean all\nconvert mbr\ncreate partition primary\nformat fs=exfat label=\"{lab}\" quick\nassign\nexit"
            steps += [["diskpart", "/s", f"<script>\n{dp}"]]
        else: steps += [["sudo", "umount", f"{dev}*"], ["sudo", "dd", "if=/dev/zero", f"of={dev}", "bs=4M", f"count={size}", "iflag=count_bytes", "status=progress", "conv=fsync"],
                        ["sudo", "parted", "-s", dev, "mklabel", "msdos", "mkpart", "primary", "ntfs", "1MiB", "100%"], ["sudo", "mkfs.exfat", "-n", lab, part1(dev)]]
    elif action == "fakecheck":
        notes.append("COPY YOUR FILES OFF IT FIRST. On a genuine stick this only uses the free space and your files are safe. But a fake one runs out of real space and can overwrite them.")
        notes.append("It fills the free space with test files, reads every one back, then deletes them. A big slow stick takes hours. Quicker, but it erases the stick: Drive tools > Real size.")
        mp = (d["mounts"] or [None])[0]
        if not mp: return None, notes + ["The stick has no mounted volume to test. Format it first (e.g. exfat), then run fakecheck."]
        steps += [["(built-in)", "fakecheck", mp]]
    return steps, notes

def part1(dev): return dev + ("p1" if re.search(r"\d$", dev) else "1")

def fat32_blocks(length, start, cluster, label):
    """An empty FAT32 file system as (offset, bytes) pieces; its first sector comes last, so a half-written one isn't taken for a good one.
    Only for Windows, whose own tools refuse FAT32 over 32 GB. length and start (of the partition) are in bytes, sectors are 512 bytes."""
    pk, total, spc, MB = struct.pack, length // 512, cluster // 512, 1 << 20
    fat = -(-((total // spc + 2) * 4) // 512); reserved = 32 + -(32 + 2 * fat) % 2048      # files then start on a whole MB
    clusters = (total - reserved - 2 * fat) // spc
    if not 65525 <= clusters < 0x0FFFFFF5 or total > 0xFFFFFFFF or start % 512: raise ValueError("size")
    name = label.ljust(11)[:11].encode("ascii")
    boot = b"\xeb\x58\x90MSDOS5.0" + pk("<HBHBHHBHHHII", 512, spc, reserved, 2, 0, 0, 0xF8, 0, 63, 255, start // 512, total) \
        + pk("<IHHIHH12xBBBI", fat, 0, 0, 2, 1, 6, 0x80, 0, 0x29, int(time.time()) & 0xFFFFFFFF) + name + b"FAT32   " + b"\xf4\xeb\xfd"
    boot = boot.ljust(510, b"\0") + b"\x55\xaa"
    info = pk("<I480xIII12xI", 0x41615252, 0x61417272, clusters - 1, 3, 0xAA550000)
    first = bytearray(MB); first[512:1024] = info; first[6 * 512:7 * 512] = boot; first[7 * 512:8 * 512] = info
    put = {reserved * 512: pk("<III", 0x0FFFFFF8, 0x0FFFFFFF, 0x0FFFFFFF), (reserved + fat) * 512: pk("<III", 0x0FFFFFF8, 0x0FFFFFFF, 0x0FFFFFFF),
           (reserved + 2 * fat) * 512: name + b"\x08" + bytes(20)}
    def piece(off):
        b = first if off == 0 else bytearray(MB)
        for at, data in put.items():
            for i, c in enumerate(data):
                if off <= at + i < off + MB: b[at + i - off] = c
        return b
    for off in range(MB, (reserved + 2 * fat) * 512 + max(cluster, MB), MB): yield off, bytes(piece(off))
    b = piece(0); yield 0, bytes(b); b[:512] = boot; yield 0, bytes(b)

def win_fat32(d, cluster, label):
    """Put that on the one partition diskpart just made. Every write is checked to lie inside it."""
    import drivetools as dt
    x = dt.Disk(); x.name = d["dev"]; x.node = f"disk {d['n']}"; x.raw = r"\\.\PhysicalDrive%d" % d["n"]; x.size = d["size"]; x.extra["number"] = d["n"]
    try:
        for _ in range(20):      # the new partition can take a moment to appear
            vols = dt.win_volumes(dt.win_api(), d["n"])
            if len(vols) == 1 and vols[0][2]: break
            time.sleep(0.5)
        else: say("  Stopped: Windows didn't show the new partition. Unplug the drive, plug it back in and run the same command again."); return False
        _, start, length = vols[0]
        if start < 512 or start + length > d["size"]: say("  Stopped: the new partition isn't where it should be. Unplug the drive, plug it back in and run the same command again."); return False
        dt.win_lock(x)
        try:
            with dt.RawDev(x, write=True) as r:
                for off, data in fat32_blocks(length, start, cluster, label):
                    if off + len(data) > length: raise ValueError("size")
                    r.write(start + off, data)
                r.sync()
                if r.read(start, len(data)) != data: raise OSError("it reads back wrong")
        finally: dt.win_unlock(x)
    except (dt.Stop, OSError, ValueError) as e:
        say(f"  Stopped: FAT32 couldn't be written ({e}). The drive is empty but not formatted: use exfat instead, or run this again."); return False
    return True

def show(cmd):
    if cmd[0] == "(built-in)": return f"fill the free space on {cmd[2]} with test files and read them back" if cmd[1] == "fakecheck" else "write an empty FAT32 file system (Unbrick does this itself)"
    if cmd[0] == "diskpart": return "diskpart with this script:\n        " + cmd[2].split("\n", 1)[1].replace("\n", "\n        ")
    return " ".join(f'"{c}"' if " " in c else c for c in cmd)

# ---------- doing (only with --apply and a typed confirmation) ----------
def gone_again(d):
    """An unplugged drive gives the same errors as a broken or fake one."""
    if not d or any(x["dev"] == d["dev"] and x["size"] == d["size"] for x in disks()): return False
    say("  NO RESULT: the drive disappeared during the test. It was unplugged, or it dropped out by itself. Plug it straight into the computer and run this again."); return True

def fakecheck(mp, drive=None):
    shutil.rmtree(os.path.join(mp, "UNBRICK-F3"), ignore_errors=True)      # test files left by a run that was cut off
    du = shutil.disk_usage(mp); free = du.free; chunk = 1 << 30; n = max(0, free // chunk - 1)
    d = os.path.join(mp, "UNBRICK-F3"); bad = 0
    try: os.makedirs(d, exist_ok=True)
    except OSError: say(f"  NOT TESTED: test files can't be written to {mp}. It may be write-protected."); return False
    if n < 1:
        shutil.rmtree(d, ignore_errors=True); say(f"  NOT TESTED: only {human(free)} is free and the test needs at least 2 GB of free space."); return False
    say(f"  Writing {n} test files (1 GB each) into free space at {mp} ...")
    try:
        for i in range(n):
            with open(os.path.join(d, f"{i}.h2w"), "wb") as f:
                for j in range(1024): f.write(hashlib.sha256(f"{i}:{j}".encode()).digest() * 32768)
                f.flush(); os.fsync(f.fileno())
                # drop the computer's own copy in memory, or a fake stick would seem to give everything back
                if hasattr(os, "posix_fadvise"): os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
            if (i + 1) % max(1, n // 20) == 0 or i + 1 == n: say(f"    wrote {i + 1} of {n} GB")
        say("  Reading them back ...")
        for i in range(n):
            with open(os.path.join(d, f"{i}.h2w"), "rb", buffering=0) as f:
                if OS == "Darwin": __import__("fcntl").fcntl(f, 48, 1)      # F_NOCACHE: read the stick, not memory
                for j in range(1024):
                    try: f.seek(j << 20); got = f.read(1 << 20)
                    except OSError: got = b""
                    if got != hashlib.sha256(f"{i}:{j}".encode()).digest() * 32768: bad += 1
            if (i + 1) % max(1, n // 20) == 0 or i + 1 == n: say(f"    checked {i + 1} of {n} GB")
    except OSError as e:
        if gone_again(drive): return False
        say(f"  PROBLEM: the test stopped because the stick gave an error ({e.strerror or 'unknown'}). It may be full, write-protected, failing or fake."); return False
    finally: shutil.rmtree(d, ignore_errors=True)
    if bad and gone_again(drive): return False
    if bad: say(f"  PROBLEM: {bad} MB came back wrong. This is a fake or failing stick; it really holds about {human(du.used + (n * 1024 - bad) * (1 << 20))}. Return it if you can, and don't keep files on it."); return False
    if OS == "Windows":      # Windows may answer from memory, so a pass here isn't proof
        say(f"  All {n} GB came back correctly, but Windows may have answered from its memory. For a sure answer use Drive tools > Real size (it erases the stick)."); return True
    say(f"  ok: all {n} GB of free space tested came back correctly. The capacity looks real."); return True

def same_drive(d):
    """Look again just before writing: names like sdb and disk4 move to another drive after replugging."""
    now = [x for x in disks() if x["dev"] == d["dev"]]
    return bool(now) and not now[0]["is_stick"] and all(now[0].get(k) == d.get(k) for k in ("size", "model", "bus", "label", "serial"))

def still_open(d):
    """Linux: partitions of this disk that are mounted right now."""
    name = d["dev"].split("/")[-1]; pat = re.compile(rf"/dev/{re.escape(name)}(p?\d+)?$")
    try: return [x.split()[0] for x in open("/proc/self/mounts", errors="replace") if pat.match(x.split()[0])]
    except OSError: return []

def apply(d, steps, action=""):
    if OS != "Windows" and hasattr(os, "geteuid") and os.geteuid() == 0: steps = [c[1:] if c[0] == "sudo" else c for c in steps]
    gone = sorted({x for c in steps for x in (c[0], c[1] if c[0] == "sudo" else c[0], "wipefs" if "umount" in c[:2] else c[0]) if x != "(built-in)" and x != "hdparm" and not shutil.which(x)})
    if OS == "Windows" and action != "fakecheck" and not __import__("drivetools").is_admin(): say("  Not done: Windows only allows this from a Command Prompt opened with 'Run as administrator'. Nothing was changed."); return 2
    if gone: say(f"  Not done: this computer doesn't have {', '.join(gone)}, which this needs. Nothing was changed."); return 2
    say(""); say(f"ABOUT TO CHANGE:  {d['dev']}  {human(d['size'])}  {d['model']}  label: {d['label'] or '-'}")
    want = f"{d['dev'].split('/')[-1]} {human(d['size'])}"
    if not sys.stdin.isatty(): say("  Not done: this needs you to type a confirmation in a terminal window."); return 2
    t = input(f"  Type exactly  {want}  to go ahead (anything else cancels): ").strip()
    if t != want: say("  Cancelled. Nothing was changed."); return 1
    if not same_drive(d): say(f"  Stopped: {d['dev']} is not the same drive any more (something was unplugged or changed). Nothing was changed. Press Check and start again."); return 1
    for c in steps:
        say(f"  running: {show(c)}")
        if c[0] == "(built-in)" and c[1] == "fakecheck": return 0 if fakecheck(c[2], d) else 1
        if c[0] == "(built-in)":
            if win_fat32(d, int(c[2]), c[3]): continue
            return 1
        if c[0] == "diskpart":
            p = os.path.join(os.environ.get("TEMP", "."), "unbrick-diskpart.txt"); open(p, "w").write(c[2].split("\n", 1)[1]); c = ["diskpart", "/s", p]
        prog = c[1] if c[0] == "sudo" else c[0]
        if prog == "umount":      # only what is really open, as often as it is open
            for p in still_open(d): subprocess.run(c[:-1] + [p])
            if still_open(d): say(f"  Stopped: {still_open(d)[0]} is still in use. Close programs and windows using it and try again. Nothing was changed."); return 1
            # wipefs only looks here (-n). It refuses a drive that's in use in ways mounts don't show: ZFS, Btrfs, RAID, encryption
            if subprocess.run(c[:-2] + ["wipefs", "-a", "-n", "-q", d["dev"]]).returncode: say(f"  Stopped: {d['dev']} is write-protected, or this computer is still using it (perhaps as part of a set of drives). Nothing was changed."); return 1
            continue
        if prog.startswith("mkfs."):      # the new partition can take a moment to appear
            for _ in range(20):
                if os.path.exists(c[-1]): break
                time.sleep(0.5)
        try: rc = subprocess.run(c, text=True).returncode
        except OSError: rc = 127
        if rc != 0 and prog != "hdparm": say(f"  Stopped: that step failed (code {rc}). The disk may be half done: run the same command again."); return 1
    if action == "unlock":
        now = [x for x in disks() if x["dev"] == d["dev"]]
        if now and OS != "Darwin" and not now[0]["readonly"]: say(f"  {time.strftime('%H:%M:%S')} FIXED {d['dev']} is no longer marked read-only."); return 0
        say("  Still write-protected, or it couldn't be checked. Try the lock switch; if that doesn't help, copy the files off and replace it."); return 1
    say(f"  {time.strftime('%H:%M:%S')} FIXED {d['dev']} is {'erased and ' if action == 'erase' else ''}formatted and empty, ready to use. If it doesn't show up, unplug it and plug it back in."); return 0

def main(a):
    if not a or a[0] == "list": show_list(); return 0
    if a[0] != "plan" or len(a) < 3:
        say(__doc__); return 2
    want, action = a[1].strip(), a[2].lower()
    label = next((x for x in a[3:] if not x.startswith("--")), "")
    if action not in ACTIONS: say(f"Unknown action {action}. Pick one of: {', '.join(ACTIONS)}"); return 2
    short = want.replace("/dev/", "")
    ds = [d for d in disks() if d["dev"].replace("/dev/", "") == short]
    if not ds:
        say(f"{want} is not a USB stick, SD card or external disk Unbrick can offer. Press Check for the list."); say("(The computer's own disk is never offered.)"); return 2
    d = ds[0]
    if d["is_stick"]: say("That is the Unbrick drive this is running from. Refusing."); return 2
    say(f"Unbrick Format & fix drives: {action} on {d['dev']}")
    say(f"  Disk: {d['dev']}  {human(d['size'])}  {d['model']} ({d['bus']})  now: {d['fs']}  label: {d['label'] or '-'}")
    if d["mounts"]: say(f"  Open at: {', '.join(d['mounts'])}")
    steps, notes = plan(d, action, label)
    if steps and action not in ("unlock", "fakecheck"): say(f"  WARNING: this ERASES everything on {d['dev']} ({human(d['size'])}). It cannot be undone.")
    for n in notes: say(f"  Note: {n}")
    if not steps: return 1
    say("  Exact commands:")
    for c in steps: say(f"    {show(c)}")
    if "--apply" not in a:
        say(""); say("This is only the plan: nothing was changed. To really do it, paste this into " + ("a Command Prompt opened with 'Run as administrator':" if OS == "Windows" else "a terminal:"))
        say("  " + me_again("plan", short, action, *([label] if label else []), "--apply")); return 0
    return apply(d, steps, action)

if __name__ == "__main__":
    try: sys.exit(main(sys.argv[1:]))
    except Unsure: say("  Unbrick can't tell which disk this Mac runs from just now, so no disk is offered. Try again in a minute."); sys.exit(2)
    except (KeyboardInterrupt, EOFError): say(""); say("  Stopped. If a step was running, the disk may be half done: run the same command again."); sys.exit(130)
