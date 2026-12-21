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
  fakecheck    fake-capacity test (like f3): fill FREE space with test files, read them back, delete them
  erase        secure erase: one pass of zeros over the whole disk, then exFAT
Undo: formatting and erasing cannot be undone. That is why it asks you to type the disk's name and size.
"""
import os, re, sys, json, time, shutil, hashlib, platform, plistlib, subprocess

OS = platform.system()
HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
GB = 1000 ** 3
FORMATS = ("fat32", "exfat", "ntfs", "apfs", "hfs", "ext4", "camera")
ACTIONS = FORMATS + ("unlock", "fixsize", "raw", "fakecheck", "erase")

def say(s=""): print(s, flush=True)
def run(cmd, t=30, inp=None):
    try: return subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace", input=inp).stdout
    except Exception: return ""
def ps(script, t=60): return run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], t)
def human(b): return f"{b / GB:.1f} GB" if b >= GB else f"{b / 1000**2:.0f} MB"

# ---------- listing (read-only) ----------
def stick_mount():
    p = os.path.realpath(STICK)
    while not os.path.ismount(p) and p != os.path.dirname(p): p = os.path.dirname(p)
    return p

def mac_disks():
    raw = run(["diskutil", "list", "-plist", "external", "physical"], 90)
    if not raw: say("  (diskutil did not answer in 90 seconds: the Mac's disk system is busy. Try again in a minute.)")
    try: pl = plistlib.loads(raw.encode())
    except Exception: return []
    me = stick_mount(); out = []; mine = set()
    try:   # the Unbrick drive's whole disk (APFS volumes sit on a synthesized disk, so ask for the physical store too)
        si = plistlib.loads(run(["diskutil", "info", "-plist", me], 20).encode())
        mine.add(si.get("ParentWholeDisk", "")); mine |= {re.sub(r"s\d+$", "", x.get("APFSPhysicalStore", "")) for x in si.get("APFSPhysicalStores", [])}
    except Exception: pass
    for d in pl.get("AllDisksAndPartitions", []):
        dev = d.get("DeviceIdentifier", "")
        try: info = plistlib.loads(run(["diskutil", "info", "-plist", dev], 20).encode())
        except Exception: continue
        if info.get("Internal") or dev == "disk0": continue
        parts = d.get("Partitions", []) or []
        mounts = [p.get("MountPoint") for p in parts if p.get("MountPoint")] + ([d["MountPoint"]] if d.get("MountPoint") else [])
        fs = ", ".join(sorted({(p.get("Content") or "?") for p in parts})) or d.get("Content", "?")
        labels = ", ".join(p.get("VolumeName") for p in parts if p.get("VolumeName")) or d.get("VolumeName", "")
        out.append(dict(dev=dev, size=d.get("Size", 0), fs=fs, label=labels, mounts=mounts,
                        model=info.get("MediaName", ""), bus=info.get("BusProtocol", ""),
                        readonly=not info.get("WritableMedia", True), is_stick=(me in mounts and me != "/") or dev in mine))
    return out

def win_disks():
    j = ps("Get-Disk | Where-Object { -not $_.IsSystem -and -not $_.IsBoot -and ($_.BusType -in 'USB','SD','MMC','1394') } | "
           "ForEach-Object { $v = Get-Partition -DiskNumber $_.Number -EA SilentlyContinue | Get-Volume -EA SilentlyContinue; "
           "[pscustomobject]@{N=$_.Number;Size=$_.Size;Model=$_.FriendlyName;Bus=[string]$_.BusType;RO=$_.IsReadOnly;"
           "FS=($v.FileSystem -join ',');Label=($v.FileSystemLabel -join ',');Letters=(($v.DriveLetter|?{$_}) -join ',')} } | ConvertTo-Json -Compress")
    try: j = json.loads(j or "[]")
    except Exception: j = []
    j = j if isinstance(j, list) else [j]
    me = os.path.splitdrive(os.path.realpath(STICK))[0].rstrip(":").upper()
    return [dict(dev=f"disk{d['N']}", n=d["N"], size=d.get("Size") or 0, fs=d.get("FS") or "RAW/none", label=d.get("Label") or "",
                 mounts=[f"{x}:" for x in (d.get("Letters") or "").split(",") if x], model=d.get("Model") or "", bus=d.get("Bus") or "",
                 readonly=bool(d.get("RO")), is_stick=bool(me) and me in (d.get("Letters") or "").upper().split(",")) for d in j]

def linux_disks():
    try: j = json.loads(run(["lsblk", "-J", "-b", "-o", "NAME,SIZE,RM,HOTPLUG,TRAN,TYPE,MOUNTPOINT,FSTYPE,LABEL,MODEL,RO"], 20))
    except Exception: return []
    me = stick_mount(); out = []
    for d in j.get("blockdevices", []):
        if d.get("type") != "disk": continue
        kids = d.get("children") or []
        mounts = [k.get("mountpoint") for k in kids + [d] if k.get("mountpoint")]
        if any(m in ("/", "/boot", "/boot/efi", "/home", "[SWAP]") for m in mounts): continue
        rm = str(d.get("rm")) in ("1", "True", "true") or str(d.get("hotplug")) in ("1", "True", "true") or d.get("tran") in ("usb", "mmc")
        if not rm and not d["name"].startswith("mmcblk"): continue
        out.append(dict(dev=f"/dev/{d['name']}", size=int(d.get("size") or 0), fs=", ".join(k.get("fstype") or "?" for k in kids) or (d.get("fstype") or "none"),
                        label=", ".join(k.get("label") for k in kids if k.get("label")), mounts=mounts, model=(d.get("model") or "").strip(),
                        bus=d.get("tran") or "", readonly=str(d.get("ro")) in ("1", "True", "true"), is_stick=me in mounts))
    return out

def disks(): return win_disks() if OS == "Windows" else mac_disks() if OS == "Darwin" else linux_disks()

def show_list():
    say("Unbrick Format & fix drives (list only, nothing is changed)")
    say("  (How it works: only USB / SD / external disks are listed. The computer's own disk and this Unbrick drive are never offered.)")
    ds = disks()
    if not ds: say("  No USB stick, SD card or external disk found. Plug one in and press Check again."); return
    for d in ds:
        tag = "  <- this is the Unbrick drive, NOT offered" if d["is_stick"] else ""
        say(f"  {d['dev']:<10} {human(d['size']):>9}  {d['fs'] or '?':<22} label: {d['label'] or '-':<14} {d['model']} ({d['bus']}){' READ-ONLY' if d['readonly'] else ''}{tag}")
        if d["mounts"]: say(f"             mounted at: {', '.join(d['mounts'])}")
        if 0 < d["size"] < 1 * GB and re.search(r"(16|32|64|128|256|512)\s*G", d["model"], re.I):
            say("    PROBLEM: it says it is bigger than it shows. Try:  fixsize  (and then  fakecheck  if it is a cheap stick).")
        if d["readonly"]: say("    PROBLEM: it is write-protected. Look for a small lock switch on the side of SD cards / adapters, then try:  unlock")
    say(""); say("Next: type e.g.  disk4 exfat  (or camera, fat32, ntfs, apfs, ext4, unlock, fixsize, raw, fakecheck, erase) and press Plan.")
    say("Plan only prints what would be done. To really do it, run in a terminal:  python3 formatter.py plan disk4 exfat --apply")

# ---------- planning ----------
def fat32_cluster(size):   # what cameras / Switch / car stereos accept
    return 32768 if size > 32 * GB else 16384 if size > 16 * GB else 8192 if size > 8 * GB else 4096

def plan(d, action, label):
    dev, size, lab = d["dev"], d["size"], (label or "UNBRICK")[:11]
    lab = re.sub(r"[^A-Za-z0-9_ -]", "", lab) or "UNBRICK"
    fatlab = lab.upper()[:11]
    steps, notes = [], []
    big_fat = action in ("fat32", "camera") and size > 32 * GB
    if action in ("fat32", "camera"):
        cl = fat32_cluster(size)
        if action == "camera": notes.append(f"Cameras, Nintendo Switch/3DS, car stereos: FAT32, MBR, {cl // 1024} KB clusters. A Switch also takes exFAT after an update; FAT32 always works.")
        if big_fat: notes.append("Over 32 GB: Windows' own Format button refuses FAT32. Unbrick does it anyway (it is allowed up to 2 TB); files can still only be 4 GB each.")
        if OS == "Darwin":
            steps += [["diskutil", "unmountDisk", dev], ["diskutil", "partitionDisk", dev, "MBR", "MS-DOS", fatlab, "R"],
                      ["diskutil", "unmountDisk", dev], ["sudo", "newfs_msdos", "-F", "32", "-c", str(cl // 512), "-v", fatlab, f"/dev/r{dev}s1"], ["diskutil", "mountDisk", dev]]
        elif OS == "Windows":
            n = d["n"]; dp = f"select disk {n}\nclean\nconvert mbr\ncreate partition primary\nassign\nexit"
            steps += [["diskpart", "/s", f"<script>\n{dp}"]]
            if big_fat: steps += [["powershell", "-Command", f"$l=(Get-Partition -DiskNumber {n} | Get-Volume).DriveLetter; format.com \"$l`:\" /FS:FAT32 /A:{cl} /V:{fatlab} /Q /Y"]]
            else: steps += [["powershell", "-Command", f"Get-Partition -DiskNumber {n} | Format-Volume -FileSystem FAT32 -AllocationUnitSize {cl} -NewFileSystemLabel {fatlab} -Confirm:$false"]]
            if big_fat: notes.append("If format.com still refuses (some Windows builds do), start the PC from the Unbrick stick's rescue Linux and use the same action there (mkfs.vfat has no limit).")
        else:
            steps += [["sudo", "umount", f"{dev}*"], ["sudo", "parted", "-s", dev, "mklabel", "msdos", "mkpart", "primary", "fat32", "1MiB", "100%"],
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
            steps += [["sudo", "umount", f"{dev}*"], ["sudo", "parted", "-s", dev, "mklabel", "gpt" if size > 2000 * GB else "msdos", "mkpart", "primary", ptype, "1MiB", "100%"],
                      ["sudo"] + mk + [part1(dev)]]
        if action == "ext4": notes.append("ext4 is for Linux and Raspberry Pi. Windows and Macs cannot read it without extra software.")
        if action == "ntfs": notes.append("NTFS: Macs can read it but not write to it. Pick exFAT for a stick shared with Macs.")
    elif action == "unlock":
        notes.append("First the physical switch: SD cards and SD adapters have a small slider on the left side. Slide it UP (towards the contacts) = unlocked. Some USB sticks have one too.")
        notes.append("If the stick is still read-only after this, its memory chip has worn out and locked itself to protect your data: copy the files off now and replace it.")
        if OS == "Windows":
            dp = f"select disk {d['n']}\nattributes disk clear readonly\nexit"
            steps += [["diskpart", "/s", f"<script>\n{dp}"],
                      ["reg", "add", r"HKLM\SYSTEM\CurrentControlSet\Control\StorageDevicePolicies", "/v", "WriteProtect", "/t", "REG_DWORD", "/d", "0", "/f"]]
            notes.append(r"Undo for the registry line: delete the WriteProtect value under HKLM\SYSTEM\CurrentControlSet\Control\StorageDevicePolicies (it was there to block all USB writes; your IT department may have set it on purpose).")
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
        else: steps += [["sudo", "umount", f"{dev}*"], ["sudo", "wipefs", "-a", dev], ["sudo", "parted", "-s", dev, "mklabel", "msdos", "mkpart", "primary", "ntfs", "1MiB", "100%"], ["sudo", "mkfs.exfat", "-n", lab, part1(dev)]]
        notes.append("If it STILL shows a small size afterwards, it may be a fake-capacity stick: run  fakecheck.")
    elif action == "raw":
        notes.append("STOP: 'RAW' or 'You need to format the disk' usually means the files are still there. Do NOT format first.")
        notes.append(f"1) Get the files back: Unbrick > Deep Recovery, or Disk surgeon (rebuilds the lost table), or photorec:  photorec /d ~/Recovered {dev}")
        notes.append("2) Only when the files are safe somewhere else, format it (this plan formats exFAT).")
        d2, n2 = plan(d, "exfat", label); steps += d2 or []; notes += n2
    elif action == "erase":
        notes.append("Secure erase writes zeros over EVERY byte (one pass is enough for flash and modern disks). Nothing can be recovered afterwards, not even by Unbrick.")
        notes.append(f"It takes a while: roughly {max(1, int(size / (20 * 1000**2) / 60))} minutes at 20 MB/s.")
        if OS == "Darwin": steps += [["diskutil", "zeroDisk", dev], ["diskutil", "eraseDisk", "ExFAT", lab, "MBR", dev]]
        elif OS == "Windows":
            dp = f"select disk {d['n']}\nclean all\nconvert mbr\ncreate partition primary\nformat fs=exfat label=\"{lab}\" quick\nassign\nexit"
            steps += [["diskpart", "/s", f"<script>\n{dp}"]]
        else: steps += [["sudo", "umount", f"{dev}*"], ["sudo", "dd", "if=/dev/zero", f"of={dev}", "bs=4M", "status=progress", "conv=fsync"],
                        ["sudo", "parted", "-s", dev, "mklabel", "msdos", "mkpart", "primary", "ntfs", "1MiB", "100%"], ["sudo", "mkfs.exfat", "-n", lab, part1(dev)]]
    elif action == "fakecheck":
        notes.append("Non-destructive: writes numbered 1 GB test files into the FREE space only, reads every one back and checks it, then deletes them. Your files are not touched.")
        notes.append("A fake stick claims e.g. 512 GB but only stores 8 GB; data past that point comes back as garbage. Then: ask for a refund and use  fixsize  to set the true size (h2testw / f3fix).")
        mp = (d["mounts"] or [None])[0]
        if not mp: return None, notes + ["The stick has no mounted volume to test. Format it first (e.g. exfat), then run fakecheck."]
        steps += [["(built-in)", "fakecheck", mp]]
    return steps, notes

def part1(dev): return dev + ("p1" if re.search(r"\d$", dev) else "1")

def show(cmd):
    if cmd[0] == "diskpart": return "diskpart with this script:\n        " + cmd[2].split("\n", 1)[1].replace("\n", "\n        ")
    return " ".join(f'"{c}"' if " " in c else c for c in cmd)

# ---------- doing (only with --apply and a typed confirmation) ----------
def fakecheck(mp):
    free = shutil.disk_usage(mp).free; chunk = 1 << 30; n = max(0, free // chunk - 1)
    d = os.path.join(mp, "UNBRICK-F3"); os.makedirs(d, exist_ok=True); bad = 0
    say(f"  Writing {n} test files (1 GB each) into free space at {mp} ...")
    try:
        for i in range(n):
            with open(os.path.join(d, f"{i}.h2w"), "wb") as f:
                for j in range(1024): f.write(hashlib.sha256(f"{i}:{j}".encode()).digest() * 32768)
            say(f"    wrote {i + 1}/{n} GB")
        say("  Reading them back ...")
        for i in range(n):
            with open(os.path.join(d, f"{i}.h2w"), "rb") as f:
                for j in range(1024):
                    if f.read(1 << 20) != hashlib.sha256(f"{i}:{j}".encode()).digest() * 32768: bad += 1
    finally: shutil.rmtree(d, ignore_errors=True)
    if bad: say(f"  PROBLEM: {bad} MB came back wrong. This is a fake or failing stick; it really holds about {human((n * 1024 - bad) * (1 << 20))}.")
    else: say(f"  ok: all {n} GB came back correctly. The capacity is real.")

def apply(d, steps):
    say(""); say(f"ABOUT TO CHANGE:  {d['dev']}  {human(d['size'])}  {d['model']}  label: {d['label'] or '-'}")
    want = f"{d['dev'].split('/')[-1]} {human(d['size'])}"
    if not sys.stdin.isatty(): say("  Not done: this needs you to type a confirmation in a terminal window."); return 2
    t = input(f"  Type exactly  {want}  to go ahead (anything else cancels): ").strip()
    if t != want: say("  Cancelled. Nothing was changed."); return 1
    for c in steps:
        say(f"  running: {show(c)}")
        if c[0] == "(built-in)": fakecheck(c[2]); continue
        if c[0] == "diskpart":
            p = os.path.join(os.environ.get("TEMP", "."), "unbrick-diskpart.txt"); open(p, "w").write(c[2].split("\n", 1)[1]); c = ["diskpart", "/s", p]
        if "*" in c[-1]: c = c[:-1] + [x for x in __import__("glob").glob(c[-1])]
        r = subprocess.run(c, text=True)
        if r.returncode != 0 and c[:2] != ["sudo", "umount"]: say(f"  Stopped: that step failed (code {r.returncode})."); return 1
    say(f"  {time.strftime('%H:%M:%S')} FIXED {d['dev']} done."); return 0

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
    if d["mounts"]: say(f"  Mounted at: {', '.join(d['mounts'])}")
    steps, notes = plan(d, action, label)
    for n in notes: say(f"  Note: {n}")
    if not steps: return 1
    destructive = action not in ("unlock", "fakecheck")
    if destructive: say(f"  WARNING: this ERASES everything on {d['dev']} ({human(d['size'])}). It cannot be undone.")
    say("  Exact commands:")
    for c in steps: say(f"    {show(c)}")
    if "--apply" not in a:
        say(""); say("DRY RUN: nothing was changed. To really do it, run in a terminal:")
        say(f"  python3 {os.path.join(HERE, 'formatter.py')} plan {short} {action}{' ' + label if label else ''} --apply"); return 0
    return apply(d, steps)

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
