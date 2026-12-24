#!/usr/bin/env python3
"""Unbrick consoles and TVs: get a PlayStation, Xbox, Switch, smart TV or streaming stick working again.

Most of these can't run Unbrick themselves, so the job on this computer is to prepare the USB stick or card
they need and say exactly what to press on the device. Steps:
  1 device   which console or TV: worked out from the official update file in Downloads (or --device)
  2 file     is the update file the real thing? name and size pattern checked; nothing is ever downloaded
  3 stick    which USB stick or card, and is it formatted the way the device reads (FAT32/exFAT/NTFS, MBR)?
  4 layout   copy the file into the exact folder the device looks in, then read it back to prove the copy
  5 steps    the exact button presses on the device: safe mode, startup troubleshooter, reset combos, no signal
MODE=scan explains only. MODE=auto also lays the file out (anything already in the way is moved aside, not
deleted). Formatting a stick erases it, so it needs --format plus --yes-format and an empty stick.
'consoles.py undo' puts the stick back the way it was.

  consoles.py [--device ps5|ps4|xbox|switch|samsung|lg|sony|firetv|chromecast|roku] [--file F] [--target FOLDER]
              [--format] [--yes-format] [undo]
"""
import errno, hashlib, json, os, platform, plistlib, re, shutil, struct, subprocess, sys, time, traceback, zipfile, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
OS = platform.system()
MODE = (os.environ.get("MODE") or "scan").lower()
MB, GB = 1024 * 1024, 1024 ** 3
sys.path.insert(0, os.path.join(HERE, "fixers", "gadgets"))
try:
    import cardcore  # reuse: finding memory cards / USB sticks
except Exception:
    cardcore = None


def home():
    """The person's own folder. Under an administrator prompt "~" is the administrator's, so the app says whose it is."""
    h = os.environ.get("UNBRICK_HOME")
    if h and os.path.isdir(h): return h
    if OS == "Windows": return os.environ.get("USERPROFILE") or os.path.expanduser("~")
    alt = os.path.expanduser("~" + os.environ["SUDO_USER"]) if os.environ.get("SUDO_USER") else ""
    return alt if os.path.isdir(alt) else os.path.expanduser("~")


def _writable(d):
    try:
        os.makedirs(d, exist_ok=True); t = os.path.join(d, ".w"); open(t, "w").close(); os.remove(t); return True
    except OSError:
        return False


REPORTS = os.path.join(STICK, "Reports") if _writable(os.path.join(STICK, "Reports")) else os.path.join(home(), ".unbrick", "Reports")
QUAR = os.path.join(STICK, "Quarantine", "consoles") if _writable(os.path.join(STICK, "Quarantine", "consoles")) \
    else os.path.join(home(), ".unbrick", "Quarantine", "consoles")
LOG = os.path.join(REPORTS, "consoles.log")


class Stop(Exception):
    """A plain-English reason to stop."""


def say(s=""):
    try: print(s, flush=True)
    except UnicodeEncodeError: print(s.encode("ascii", "replace").decode(), flush=True)
def found(s): say(f"FOUND: {s}")
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
def nxt(s): say(f"\nNext: {s}")
def log(s):
    try:
        os.makedirs(REPORTS, exist_ok=True)
        with open(LOG, "a") as f: f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + s + "\n")
    except OSError: pass
def run(cmd, t=60):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace")
        log(f"run {cmd} -> {r.returncode} {r.stderr.strip()[:300]}"); return r.returncode, r.stdout
    except Exception as e:
        log(f"run {cmd} failed: {e}"); return 1, ""
def hsize(n): return f"{n / GB:.1f} GB" if n >= GB else f"{n / MB:.0f} MB" if n >= MB else f"{n / 1024:.0f} KB"


# ---------------------------------------------------------------- what each device needs
# fs: file systems the device reads from USB; dest: where the file goes; pages: the maker's own download page
DEV = {
 "ps5": dict(name="PlayStation 5", fs=("vfat", "exfat"), dest="PS5/UPDATE/PS5UPDATE.PUP", min=300 * MB, max=6 * GB,
             pat=r"^PS5UPDATE( ?\(\d+\))?\.PUP$", page="https://www.playstation.com/support/hardware/reinstall-ps5-system-software/"),
 "ps4": dict(name="PlayStation 4", fs=("vfat", "exfat"), dest="PS4/UPDATE/PS4UPDATE.PUP", min=300 * MB, max=4 * GB,
             pat=r"^PS4UPDATE( ?\(\d+\))?\.PUP$", page="https://www.playstation.com/support/hardware/ps4-install-system-software/"),
 "xbox": dict(name="Xbox One / Series X|S", fs=("ntfs",), dest="$SystemUpdate/", min=1 * GB, max=12 * GB,
              pat=r"^\$?OSU[123]( ?\(\d+\))?(\.zip)?$", page="https://support.xbox.com/help/hardware-network/console/offline-system-update-diagnostic-tool"),
 "samsung": dict(name="Samsung smart TV", fs=("vfat",), dest="T-*/", min=50 * MB, max=6 * GB,
                 pat=r"^T-[A-Z0-9]{7,}[^ ]*\.(zip|exe)$|^T-[A-Z0-9]{7,}$", page="https://www.samsung.com/support/ (search your TV's model, Manuals & Software)"),
 "lg": dict(name="LG smart TV", fs=("vfat", "ntfs"), dest="LG_DTV/", min=50 * MB, max=6 * GB,
            pat=r".*\.epk$|^LG.*\.zip$", page="https://www.lg.com/support/software-firmware-drivers"),
 "sony": dict(name="Sony Android TV / Google TV", fs=("vfat",), dest="(root)", min=50 * MB, max=6 * GB,
              pat=r"^(update|sony[-_].*)\.(zip|pkg)$", page="https://www.sony.com/electronics/support (search your TV's model, Software & Downloads)"),
 "switch": dict(name="Nintendo Switch", fs=("vfat", "exfat"), dest=None, page="https://en-americas-support.nintendo.com/"),
 "firetv": dict(name="Amazon Fire TV", fs=(), dest=None, page="https://www.amazon.com/fire-tv-help"),
 "chromecast": dict(name="Google Chromecast", fs=(), dest=None, page="https://support.google.com/chromecast"),
 "roku": dict(name="Roku", fs=(), dest=None, page="https://support.roku.com/"),
}
FSNAME = {"vfat": "FAT32", "exfat": "exFAT", "ntfs": "NTFS"}


def guess_device(path):
    b = os.path.basename(path).rstrip("/\\")
    for k in ("ps5", "ps4", "xbox", "samsung", "lg", "sony"):
        if re.match(DEV[k]["pat"], b, re.I): return k
    return None


def downloads():
    return [os.path.join(home(), d) for d in ("Downloads", "Desktop") if os.path.isdir(os.path.join(home(), d))]


def find_files():
    out = []
    for d in downloads():
        try:
            for n in os.listdir(d):
                k = guess_device(n)
                if k: out.append((k, os.path.join(d, n)))
        except OSError: pass
    # newest first, but names only one maker uses come before ones like update.zip or LG photos.zip, which can be anything
    vague = lambda k, p: k == "sony" or (k == "lg" and not p.lower().endswith(".epk"))
    out.sort(key=lambda kp: (vague(*kp), -os.path.getmtime(kp[1])))
    return [(k, p) for k, p in out if not vague(k, p) or could_be(k, p)]


def could_be(dev, path):
    """A quick look, so an ordinary download with a similar name isn't called TV firmware."""
    try:
        if os.path.getsize(path) < DEV[dev]["min"]: return False
        if dev == "sony": return True
        with zipfile.ZipFile(path) as z: return any(n.lower().endswith(".epk") for n in z.namelist())
    except (OSError, zipfile.BadZipFile): return False


def ps_small(dev, path):
    """True for Sony's small update file, False for the reinstall file, None if unsure. Same name and start; the reinstall
    file holds more parts (PS5 2 not 1, PS4 4 not 2)."""
    with open(path, "rb") as f: h = f.read(16)
    return struct.unpack("<I", h[12:16])[0] < {"ps5": 2, "ps4": 4}[dev] if len(h) == 16 else None


def check_file(dev, path):
    """Plain problems with the file, or [] if it looks like the official one."""
    d, b, bad = DEV[dev], os.path.basename(path.rstrip("/\\")), []
    if not re.match(d["pat"], b, re.I): bad.append(f"its name ({b}) isn't the name {d['name']} files have")
    if os.path.isdir(path):
        size = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(path) for f in fs)
    else:
        size = os.path.getsize(path)
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as z: size = sum(i.file_size for i in z.infolist())
    if size < d["min"]: bad.append(f"it is only {hsize(size)}: the download probably stopped part way (expected at least {hsize(d['min'])})")
    if size > d["max"]: bad.append(f"it is {hsize(size)}, far bigger than any official file")
    if dev in ("ps4", "ps5") and os.path.isfile(path):
        with open(path, "rb") as f: head = f.read(4)
        # checked on Sony's own PS4 and PS5 files: they start "SLB2" (4F 15 3D 1D only appears deeper inside)
        if head != b"SLB2": bad.append("its first bytes aren't a PlayStation update file's (it may be an error page saved with the wrong name)")
    if path.lower().endswith(".zip"):
        try:
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
                if any(n.startswith("/") or ":" in n or ".." in n.split("/") for n in names): bad.append("the zip has unsafe paths inside")
                if dev == "xbox" and not any(n.lower().startswith("$systemupdate/") for n in names):
                    bad.append("the zip has no $SystemUpdate folder inside, so it isn't Microsoft's OSU file")
                if dev == "samsung" and not any(re.match(r"T-[A-Z0-9]+", n.split("/")[0]) for n in names):
                    bad.append("the zip has no T-xxxx folder inside, so it isn't a Samsung firmware download")
                if dev == "lg" and sum(n.lower().endswith(".epk") for n in names) != 1:
                    bad.append("the zip doesn't have exactly one .epk file inside, so it isn't an LG firmware download")
                if size > GB: say("  Reading the whole download to check it is complete. This can take a minute or two...")
                if not bad and z.testzip() is not None: bad.append("the zip is damaged (download it again)")
        except zipfile.BadZipFile:
            bad.append("it isn't a complete zip file (download it again)")
    elif dev == "xbox" and os.path.isdir(path) and not os.path.isdir(os.path.join(path, "$SystemUpdate")) and b.lower() != "$systemupdate":
        bad.append("the folder has no $SystemUpdate inside")
    if path.lower().endswith(".exe"):
        bad.append("it is Samsung's self-extracting .exe: open it on a Windows PC first, then point Unbrick at the T-xxxx folder it makes")
    return bad, size


# ---------------------------------------------------------------- the stick: file system and partition table
def vol_info(folder):
    """(fs, scheme, whole_device) for the volume a folder is on. fs: vfat/exfat/ntfs/..; scheme: mbr/gpt/''."""
    fs = scheme = whole = ""
    if OS == "Linux":
        _, o = run(["findmnt", "-n", "-o", "SOURCE,FSTYPE", "--target", folder])
        p = o.split()
        if len(p) >= 2:
            src, fs = p[0], p[1].lower()
            fs = {"ntfs3": "ntfs", "fuseblk": "ntfs", "msdos": "vfat"}.get(fs, fs)
            _, pk = run(["lsblk", "-n", "-o", "PKNAME", src]); whole = "/dev/" + pk.strip() if pk.strip() else src
            _, pt = run(["lsblk", "-n", "-d", "-o", "PTTYPE", whole]); scheme = {"dos": "mbr"}.get(pt.strip(), pt.strip())
    elif OS == "Darwin":
        _, o = run(["diskutil", "info", "-plist", folder])
        try: i = plistlib.loads(o.encode())
        except Exception: i = {}
        fs = {"msdos": "vfat"}.get((i.get("FilesystemType") or "").lower(), (i.get("FilesystemType") or "").lower())
        whole = "/dev/" + (i.get("ParentWholeDisk") or "")
        _, o2 = run(["diskutil", "info", "-plist", whole])
        try: c = plistlib.loads(o2.encode()).get("Content", "")
        except Exception: c = ""
        scheme = "mbr" if "FDisk" in c else "gpt" if "GUID" in c else ""
    else:
        L = os.path.splitdrive(os.path.abspath(folder))[0][:1]
        _, o = run(["powershell", "-NoProfile", "-Command",
                    f"$v=Get-Volume -DriveLetter {L}; $d=Get-Partition -DriveLetter {L} | Get-Disk; "
                    "\"$($v.FileSystem)|$($d.PartitionStyle)|$($d.Number)\""])
        p = o.strip().split("|")
        if len(p) == 3:
            fs = {"fat32": "vfat", "fat": "vfat"}.get(p[0].lower(), p[0].lower()); scheme = p[1].lower(); whole = p[2]
    return fs, scheme, whole


def is_unbrick(t):
    """The Unbrick stick itself, in any of its layouts (its files can sit in a folder such as "System files")."""
    r, me = os.path.realpath(t), os.path.realpath(STICK)
    if me == r or (os.path.ismount(r) and me.startswith(r.rstrip(os.sep) + os.sep)): return True
    return any(os.path.isfile(os.path.join(t, *d, "ScanAndFix", "consoles.py")) for d in ((), ("System files",), ("Unbrick-USB",)))


def find_targets():
    out = []
    if cardcore:
        try:
            for c in cardcore.find_cards():
                if c.mount and (OS != "Windows" or c.removable): out.append(c.mount)
        except Exception as e: log(f"find_cards: {e}")
    if OS == "Linux":   # NTFS sticks (Xbox) aren't memory cards, so look for them too
        _, o = run(["lsblk", "-n", "-r", "-o", "FSTYPE,MOUNTPOINT,RM,TRAN"])
        for line in o.splitlines():
            p = line.split(" ")
            if len(p) >= 4 and p[0] == "ntfs" and p[1] and (p[2] == "1" or p[3] == "usb") and p[1] not in out: out.append(p[1].replace("\\x20", " "))
    elif OS == "Darwin" and os.path.isdir("/Volumes"):
        for n in os.listdir("/Volumes"):
            m = os.path.join("/Volumes", n)
            if m not in out and os.path.ismount(m) and vol_info(m)[0] == "ntfs": out.append(m)
    elif OS == "Windows":   # the card finder leaves out NTFS (an Xbox needs it), and calls inside disks and big USB sticks the same
        _, o = run(["powershell", "-NoProfile", "-Command", "Get-Disk | ? { $_.BusType -eq 'USB' -and -not $_.IsBoot -and -not $_.IsSystem } | "
                    "Get-Partition | ? DriveLetter | % { \"$($_.DriveLetter):\\\" }"])
        out += [m for m in o.split() if re.fullmatch(r"[A-Z]:\\", m) and m not in out and os.path.splitdrive(os.path.abspath(STICK))[0].upper() != m[:2]]
    return [t for t in out if not is_unbrick(t)]


def user_files(folder):
    junk = {"System Volume Information", ".Spotlight-V100", ".fseventsd", ".Trashes", "$RECYCLE.BIN", ".DS_Store", "lost+found", "LOST.DIR"}
    try: return [n for n in os.listdir(folder) if n not in junk and not n.startswith("._")]
    except OSError: return []


def fat32_limit_ok(dev, fs, size):
    return not (fs == "vfat" and size >= 4 * GB - 1 and dev in ("ps5", "ps4"))


def check_erasable(folder, whole):
    """Erasing takes the WHOLE drive, not just this folder: refuse the computer's own disks, the Unbrick stick, a plain
    folder, and a drive with other partitions (their files wouldn't show up in the 'is it empty' look)."""
    import rescuekit
    try: d = rescuekit.pick_drive(folder)
    except rescuekit.Stop as e: raise Stop(f"Not formatted: {e}")
    if d["whole"] != whole: raise Stop("Not formatted: Unbrick couldn't be sure which drive that is.")
    if OS == "Linux": n = run(["lsblk", "-n", "-r", "-o", "TYPE", whole])[1].split().count("part")
    elif OS == "Darwin":
        try: ps = plistlib.loads(run(["diskutil", "list", "-plist", whole])[1].encode())["AllDisksAndPartitions"][0].get("Partitions", [])
        except Exception: ps = None
        n = 99 if ps is None else len([p for p in ps if p.get("Content") != "EFI"])
    else:
        o = run(["powershell", "-NoProfile", "-Command", f"@(Get-Partition -DiskNumber {int(whole)} | ? Type -notin 'Reserved','System').Count"])[1].strip()
        n = int(o) if o.isdigit() else 99
    if n > 1: raise Stop("Not formatted: that drive has more than one part (partition), and formatting would erase them all. Use a plain, empty USB stick.")


def format_stick(dev, folder, fs):
    """Erase the stick and make one MBR partition of the right kind. Only called on an empty stick."""
    _, scheme, whole = vol_info(folder)
    label = "UNBRICK"
    if not whole: raise Stop("Couldn't tell which device that stick is, so it wasn't formatted.")
    check_erasable(folder, whole)
    if OS == "Windows" and fs == "vfat" and shutil.disk_usage(folder).total > 32 * GB:
        if "exfat" not in DEV[dev]["fs"]: raise Stop("Windows can't make a FAT32 stick bigger than 32 GB. Use a stick of 32 GB or less. Nothing was erased.")
        fs = "exfat"
    say(f"  ERASING the whole stick at {folder} now...")
    log(f"format {whole} as {fs} (mbr) for {dev}")
    if OS == "Darwin":
        if fs == "ntfs": raise Stop("A Mac can't make NTFS sticks. Format it on a Windows PC (Unbrick does it there), or let the Xbox Startup Troubleshooter tell you it can't read it.")
        rc, _ = run(["diskutil", "eraseDisk", {"vfat": "FAT32", "exfat": "ExFAT"}[fs], label, "MBRFormat", whole], 600)
        # by device, not by name: another stick called UNBRICK (this one!) may already be open under that name
        try: mnt = plistlib.loads(run(["diskutil", "info", "-plist", whole + "s1"])[1].encode()).get("MountPoint") or ""
        except Exception: mnt = ""
    elif OS == "Linux":
        if os.geteuid() != 0: raise Stop("Formatting on Linux needs Unbrick started with sudo. Nothing was erased.")
        mk = {"vfat": ["mkfs.vfat", "-F", "32", "-n", label], "exfat": ["mkfs.exfat", "-L", label] if shutil.which("mkfs.exfat") else ["mkexfatfs", "-n", label],
              "ntfs": ["mkfs.ntfs", "-f", "-L", label]}[fs]
        for need in (mk[0], "parted", "sfdisk"):
            if not shutil.which(need): raise Stop(f"This computer is missing a tool needed to make {FSNAME[fs]} ({need}). Nothing was erased.")
        run(["umount", folder])
        if os.path.ismount(folder): raise Stop("The stick is in use. Close any window or program showing its files and try again. Nothing was erased.")
        if run(["parted", "-s", whole, "mklabel", "msdos", "mkpart", "primary", "1MiB", "100%"], 120)[0]:
            raise Stop(f"The stick couldn't be prepared (it may be locked or failing). Details are in {LOG}.")
        run(["parted", "-s", whole, "set", "1", "lba", "on"]); run(["partprobe", whole]); run(["udevadm", "settle"]); time.sleep(1)
        part = whole + ("p1" if whole[-1].isdigit() else "1")
        run(["sfdisk", "--part-type", whole, "1", {"vfat": "c", "exfat": "7", "ntfs": "7"}[fs]])
        rc, _ = run(mk + [part], 600)
        os.makedirs(folder, exist_ok=True); run(["mount", part, folder]); mnt = folder if os.path.ismount(folder) else ""   # never copy into the empty folder left behind
    else:
        f = {"vfat": "FAT32", "exfat": "exFAT", "ntfs": "NTFS"}[fs]
        rc, o = run(["powershell", "-NoProfile", "-Command",
                     f"$ErrorActionPreference='Stop'; Clear-Disk -Number {int(whole)} -RemoveData -RemoveOEM -Confirm:$false; "
                     f"Initialize-Disk -Number {int(whole)} -PartitionStyle MBR; "
                     f"$p=New-Partition -DiskNumber {int(whole)} -UseMaximumSize -AssignDriveLetter; "
                     f"Format-Volume -Partition $p -FileSystem {f} -NewFileSystemLabel {label} -Confirm:$false | Out-Null; $p.DriveLetter + ':\\'"], 900)
        mnt = o.strip().splitlines()[-1] if o.strip() else ""
    if rc or not mnt or not os.path.isdir(mnt): raise Stop(f"Formatting didn't finish ({FSNAME[fs]}). Details are in {LOG}. Unplug and replug the stick, then try again.")
    fixed(f"formatted the stick as {FSNAME[fs]} with an MBR partition table")
    return mnt


# ---------------------------------------------------------------- laying the file out, with undo
class Session:
    def __init__(self):
        self.id = time.strftime("%Y%m%d-%H%M%S"); self.dir = os.path.join(QUAR, self.id)
        self.acts = []; self.root = None
    def save(self):
        os.makedirs(self.dir, exist_ok=True)
        with open(os.path.join(self.dir, "undo.json"), "w") as f: json.dump(self.acts, f, indent=1)
        give_back(self.dir)
    def add(self, **a):
        if self.root: a.update(root=self.root, mounted=os.path.ismount(self.root))
        self.acts.append(a); self.save()
    def move_aside(self, path, target):
        dst = os.path.join(self.dir, "aside", os.path.relpath(path, target))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        self.add(kind="aside", orig=path, saved=dst)
        say(f"  Moving the old {os.path.relpath(path, target)} off the stick first (kept in {dst})...")
        shutil.move(path, dst)


def give_back(path):
    """Anything made in the person's own folder while running as administrator belongs to them."""
    if OS == "Windows" or os.geteuid() != 0 or not os.path.realpath(path).startswith(os.path.realpath(home()) + os.sep): return
    try:
        st = os.stat(home())
        for r, ds, fs in os.walk(path):
            for n in ds + fs: os.lchown(os.path.join(r, n), st.st_uid, st.st_gid)
        path, top = os.path.realpath(path), os.path.realpath(home())
        while path.startswith(top + os.sep): os.lchown(path, st.st_uid, st.st_gid); path = os.path.dirname(path)
    except OSError as e: log(f"give_back: {e}")


def uncached(f):
    """Make the computer read and write the stick itself, not its own memory of it, so a bad stick can't pass the check."""
    try:
        if OS == "Darwin": import fcntl; fcntl.fcntl(f.fileno(), 48, 1)     # F_NOCACHE
        elif hasattr(os, "posix_fadvise"): os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
    except OSError: pass


class Progress:
    """A line every few seconds: a console file takes many minutes to reach a stick."""
    def __init__(self, what, total): self.what, self.total, self.n, self.last = what, total, 0, time.time()
    def add(self, k):
        self.n += k
        if time.time() - self.last > 5: say(f"    {self.what}: {hsize(self.n)} of {hsize(self.total)}"); self.last = time.time()


def sha(path, prog=None):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        uncached(f)
        for b in iter(lambda: f.read(4 * MB), b""):
            h.update(b)
            if prog: prog.add(len(b))
    return h.hexdigest()


BAD_COPY = "What arrived on the stick doesn't match the download, so the stick may be failing. Try another stick."


def copy_checked(src, dst, prog, back):
    """Copy a file (or an open file inside a zip), then read it back from the stick and compare."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    h = hashlib.sha256()
    with (open(src, "rb") if isinstance(src, str) else src) as a, open(dst, "wb") as b:
        if OS == "Darwin": uncached(b)
        for x in iter(lambda: a.read(4 * MB), b""): b.write(x); h.update(x); prog.add(len(x))
        b.flush(); os.fsync(b.fileno()); uncached(b)
    if sha(dst, back) != h.hexdigest(): raise Stop(BAD_COPY)


def already_there(todo, tops):
    """The very same files are on the stick from an earlier Fix, and nothing else is in those folders."""
    have = {p for t in tops for p in ([t] if os.path.isfile(t) else [os.path.join(r, f) for r, _, fs in os.walk(t) for f in fs])}
    if have != {t for _, t, _ in todo} or any(os.path.getsize(t) != n for _, t, n in todo): return False
    say("  The same files seem to be on the stick already. Reading them to make sure...")
    back = Progress("checked", sum(n for _, _, n in todo))
    for x, t, _ in todo:
        if isinstance(x, str):
            if sha(x) != sha(t, back): return False
        else:
            c = 0
            with open(t, "rb") as f:
                for b in iter(lambda: f.read(4 * MB), b""): c = zlib.crc32(b, c); back.add(len(b))
            if c != x.CRC: return False
    return True


def layout(dev, src, target, s):
    """Put the file where the device looks for it. Anything already there is moved aside first."""
    d = DEV[dev]; s.root = target; todo = []; z = None     # todo: (file or zip member, place on the stick, size)
    zipped = src.lower().endswith(".zip")
    def clear(p):
        if os.path.lexists(p): s.move_aside(p, target)
    if zipped and dev != "sony":
        z = zipfile.ZipFile(src); want = {"xbox": r"\$SystemUpdate/", "samsung": r"T-[A-Z0-9]+/", "lg": r".*\.epk$"}[dev]
        ms = [i for i in z.infolist() if not i.is_dir() and re.match(want, i.filename, re.I) and "__MACOSX" not in i.filename]
        for i in ms:
            rel = ["LG_DTV", i.filename.split("/")[-1]] if dev == "lg" else i.filename.split("/")
            todo.append((i, os.path.join(target, *rel), i.file_size))
    elif os.path.isdir(src):
        top = os.path.basename(src.rstrip("/\\"))
        if dev == "xbox" and top.lower() != "$systemupdate": src = os.path.join(src, "$SystemUpdate"); top = "$SystemUpdate"
        for r, _, fs in os.walk(src):
            for f in fs: x = os.path.join(r, f); todo.append((x, os.path.join(target, top, os.path.relpath(x, src)), os.path.getsize(x)))
    else:
        rel = d["dest"].split("/") if dev in ("ps4", "ps5") else ["LG_DTV", os.path.basename(src)] if dev == "lg" else [os.path.basename(src)]
        todo.append((src, os.path.join(target, *rel), os.path.getsize(src)))
    # a whole folder where the device reads a folder: another model's file must not stay beside this one
    tops = [todo[0][1]] if dev in ("ps4", "ps5", "sony") else sorted({os.path.join(target, os.path.relpath(t, target).split(os.sep)[0]) for _, t, _ in todo})
    others = [os.path.join(target, n) for n in os.listdir(target) if dev == "samsung" and re.match(r"T-[A-Z0-9]{7,}$", n) and os.path.isdir(os.path.join(target, n)) and os.path.join(target, n) not in tops]
    if not others and already_there(todo, tops):
        if z: z.close()
        return []
    size_on = lambda p: os.path.getsize(p) if os.path.isfile(p) else sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(p) for f in fs)
    total = sum(n for _, _, n in todo); room = shutil.disk_usage(target).free + sum(size_on(p) for p in others + tops)
    if room < total * 1.02 + 20 * MB:
        if z: z.close()
        raise Stop(f"The stick has room for only {hsize(room)} and the file needs {hsize(total)}. Delete something from it or use a bigger stick. Nothing was changed.")
    for t in others + tops: clear(t)
    for t in tops:
        made, up = [], os.path.dirname(t)      # folders that aren't there yet: undo takes them away again
        while up != target and not os.path.isdir(up): made.append(up); up = os.path.dirname(up)
        s.add(kind="new", path=t, made=made)
    put, back = Progress("copied", total), Progress("checked", total)
    say(f"  Copying {hsize(total)} to the stick, then reading it back..." + (" This can take several minutes. Leave the stick in." if total > 200 * MB else ""))
    try:
        for x, dst, _ in todo: copy_checked(z.open(x) if z else x, dst, put, back)
    finally:
        if z: z.close()
    return [os.path.relpath(t, target).replace(os.sep, "/") for t in tops]


def no_empty(a):
    for d in a.get("made", []):
        try: os.rmdir(d)      # only ever removes an empty folder
        except OSError: return


def put_back(a):
    """Return something that was moved aside. If the move was cut short, only what is missing from the stick goes back."""
    src, dst = a["saved"], a["orig"]
    if not os.path.lexists(src): return False
    if not os.path.lexists(dst): os.makedirs(os.path.dirname(dst), exist_ok=True); shutil.move(src, dst); return True
    if os.path.isdir(src) and os.path.isdir(dst):
        for r, _, fs in os.walk(src):
            for f in fs:
                to = os.path.join(dst, os.path.relpath(os.path.join(r, f), src))
                if not os.path.lexists(to): os.makedirs(os.path.dirname(to), exist_ok=True); shutil.copy2(os.path.join(r, f), to)
    return False


def take_back(s):
    """The copy failed: take the half-made copy (made a moment ago, the download is still on the computer) off the stick
    and put back what was there before."""
    try:
        for a in reversed(s.acts):
            if a["kind"] == "new" and os.path.isdir(a["path"]): shutil.rmtree(a["path"])
            elif a["kind"] == "new" and os.path.lexists(a["path"]): os.remove(a["path"])
            if a["kind"] == "new": no_empty(a)
            elif a["kind"] == "aside": put_back(a)
        if s.acts: open(os.path.join(s.dir, "undone"), "w").close()
        return True
    except OSError as e: log(f"take_back: {e}"); return False


def undo():
    if not os.path.isdir(QUAR): say("Nothing to undo: the consoles tool hasn't changed anything."); return
    runs = sorted(d for d in os.listdir(QUAR) if os.path.isfile(os.path.join(QUAR, d, "undo.json")) and not os.path.exists(os.path.join(QUAR, d, "undone")))
    if not runs: say("Nothing to undo: every change was already undone."); return
    sd = os.path.join(QUAR, runs[-1])
    with open(os.path.join(sd, "undo.json")) as f: acts = json.load(f)
    root = next((a["root"] for a in acts if a.get("root")), None); news = [a["path"] for a in acts if a["kind"] == "new"]
    gone = not os.path.isdir(root) or (acts[0].get("mounted") and not os.path.ismount(root)) if root else news and not any(map(os.path.lexists, news))
    if gone: raise Stop(f"The stick that was changed isn't plugged in{f' at {root}' if root else ''}. Plug it in and press Undo again. Nothing was changed.")
    say(f"Undoing the stick layout from {runs[-1]}..."); bad = 0
    for a in reversed(acts):
        keep = os.path.join(sd, "removed", os.path.basename(a.get("path", "")) + "-" + str(len(os.listdir(sd))))
        try:
            if a["kind"] == "new" and os.path.lexists(a["path"]):
                say(f"  Taking {os.path.basename(a['path'])} off the stick, and keeping a copy on this side...")
                os.makedirs(os.path.dirname(keep), exist_ok=True); shutil.move(a["path"], keep)
                say(f"  took {a['path']} off the stick (kept in {keep})")
            elif a["kind"] == "aside" and put_back(a): say(f"  put back {a['orig']}")
            if a["kind"] == "new": no_empty(a)
        except OSError as e:
            bad += 1; log(f"undo: {e}"); p = a.get("path") or a.get("orig")
            if a["kind"] == "new" and (e.errno in (errno.ENOSPC, errno.EFBIG) or re.search("No space|too large|not enough space", str(e), re.I)):
                (shutil.rmtree if os.path.isdir(keep) else os.remove)(keep)      # only the part copy: the whole thing is still on the stick
                say(f"  There is no room to keep a copy of {p}. It is only a copy of your download, so delete it yourself, then press Undo again.")
            else: say(f"  Couldn't undo {p}. Is the stick still plugged in, and not locked?")
    give_back(sd)
    if bad: raise Stop(f"{bad} thing(s) couldn't be put back. The old files are still safe in {sd}. Press Undo again to retry.")
    open(os.path.join(sd, "undone"), "w").close()
    fixed("the stick is back the way it was")


# ---------------------------------------------------------------- what to do on the device
STEPS = {
 "ps5": """  PlayStation 5, reinstall or repair from the stick:
   1 Turn the PS5 fully off (power light off, not orange rest mode).
   2 Plug the stick into a front USB port. Hold the power button; let go after the SECOND beep (about 7 seconds).
     That is Safe Mode. Connect the controller with a USB cable and press the PS button.
   3 Try in this order, gentlest first: "Restart PS5"; "Clear Cache and Rebuild Database" > "Clear System Software Cache";
     then "Rebuild Database"; then "Update System Software" > "Update from USB Storage Device".
   4 Only if nothing else works: "Reset PS5 (Reinstall System Software)". This erases the console; it needs Sony's
     REINSTALLATION file, not the update file. "Console system reinstall" in Unbrick fetches it.""",
 "ps4": """  PlayStation 4, reinstall or repair from the stick:
   1 Turn the PS4 fully off. Plug the stick in. Hold the power button; let go after the SECOND beep (about 7 seconds).
   2 Safe Mode: connect the controller with a USB cable and press the PS button.
   3 Gentlest first: 1 "Restart PS4"; 5 "Rebuild Database" (keeps your games and saves);
     3 "Update System Software" > "Update from USB Storage Device".
   4 Last resort, erases everything: 7 "Initialize PS4 (Reinstall System Software)", with Sony's REINSTALLATION file
     ("Console system reinstall" in Unbrick fetches it).""",
 "xbox": """  Xbox, offline system update from the stick:
   1 Unplug the power cable for 30 seconds, plug it back in.
   2 Hold PAIR (side/front) and EJECT (front; consoles without a disc drive: just PAIR), then press the Xbox button.
     Keep holding PAIR and EJECT for 10-15 seconds until you hear two power-up tones. That is the Startup Troubleshooter.
   3 Plug in the stick. "Offline System Update" lights up: choose it with the controller and wait (the console restarts).
   Also in the Troubleshooter: "Reset this Xbox" > "Keep games and apps" fixes most start-up trouble without losing games.""",
 "samsung": """  Samsung TV, update from the stick:
   1 Plug the stick into the TV's USB port while the TV is on.
   2 Settings > Support > Software Update > Update Now. The TV finds the T-xxxx folder and asks; choose Yes.
   3 Don't switch the TV off until it restarts by itself.
   Reset: Settings > General > Reset (PIN 0000). Frozen TV: hold the remote's power button until it restarts.""",
 "lg": """  LG TV, update from the stick:
   1 Plug the stick in with the TV on. A "USB update" message appears after a few seconds: choose Install.
   2 Don't switch the TV off until it restarts.
   Reset: Settings > General > System > Reset to Initial Settings. Frozen: unplug the TV for 60 seconds.""",
 "sony": """  Sony Android TV / Google TV, update from the stick:
   1 Follow the numbered steps on the download page for your model exactly (some need the file at the top of the stick,
     which Unbrick did). Plug the stick into the TV's USB port (on some models only the port marked for it).
   2 Accept the update prompt, or Settings > System > About > System software update.
   Frozen or stuck on the logo: unplug the TV for 2 minutes. Factory reset from the logo screen: on the TV itself hold
   POWER + VOLUME DOWN while plugging the power back in, until the green light comes on, then pick "Wipe data/factory reset".""",
 "switch": """  Nintendo Switch:
   - Frozen: hold POWER for 12 seconds, then press it once to start again.
   - Maintenance Mode (keeps saves): with the Switch off, hold VOLUME UP + VOLUME DOWN and press POWER. Try
     "Update System" first, then "Initialize Console Without Deleting Save Data".
   - "The microSD card could not be read" / "an error has occurred with the microSD card": use Unbrick's
     "Gadget memory cards" tool on this computer; it checks and repairs the card (exFAT or FAT32) with a backup first.
   - No picture on the TV: try the dock's power cable first (the dock needs the official adapter), then: unplug the dock
     for 30 seconds, plug power, then HDMI, then put the Switch in.""",
 "firetv": """  Fire TV (no USB update offered by Amazon; it updates itself over Wi-Fi):
   - Restart: hold SELECT + PLAY/PAUSE on the remote for 5 seconds.
   - Factory reset: hold BACK + RIGHT on the navigation ring for 10 seconds, then confirm.
   - Remote not working: hold HOME for 10 seconds to pair it again.""",
 "chromecast": """  Chromecast (no USB update offered by Google):
   - Restart: unplug the power for 1 minute (use the original power adapter, not a TV USB port).
   - Factory reset: hold the button on the device for about 25 seconds until the light blinks, with it plugged in
     (Chromecast with Google TV: hold the button on the back until the light flashes yellow, then white).""",
 "roku": """  Roku (updates itself over the internet):
   - Restart: Home x5, Up, Rewind x2, Fast Forward x2 on the remote, or Settings > System > Power > System restart.
   - Factory reset: hold the small RESET button on the device for about 20 seconds until the light flashes.""",
}
# with no update file and no device named: the one or two things worth trying first, per device. None of them erase anything
FIRST = """First things to try. None of these erase anything:
  PlayStation 5 or 4: switch it fully off. Hold the power button until the SECOND beep (about 7 seconds), plug the
    controller in by cable, press the PS button. Choose Restart first, then Rebuild Database.
  Xbox: unplug the power for 30 seconds, plug it back in and start it.
  Nintendo Switch: hold POWER for 12 seconds, then press it once.
  Any TV: unplug it at the wall for 60 seconds. Standby is not enough.
  Fire TV: hold SELECT and PLAY on the remote for 5 seconds.   Chromecast or Roku: unplug the power for 1 minute.
  "No signal": choose the HDMI number the cable is in, then try another cable, then unplug both for 60 seconds."""
NO_SIGNAL = """  "No signal" on a TV, or the console/stick won't show up:
   1 Pick the right input on the TV (the HDMI number printed next to the port the cable is in).
   2 Power everything off; unplug the TV and the device for 60 seconds; plug the TV in first, then the device.
   3 Try another HDMI port and another cable (4K/120 needs a cable marked Ultra High Speed). Skip adapters and splitters.
   4 HDMI-CEC (Anynet+ on Samsung, SimpLink on LG, BRAVIA Sync on Sony) sometimes flips the TV to the wrong input
     or wakes things up: turn it off on the TV to test, and back on once the picture is back.
   5 PS5/PS4: hold power until the SECOND beep and choose "Change Video Output" > resolution, or on PS4 "Safe Mode" > "Change Resolution".
     Xbox: with the console off and no disc, hold Xbox + EJECT until the second beep: it starts in 640x480 low-resolution mode."""


def format_help(dev, want, scheme):
    """How to format the stick with the computer's own tool, in words. Unbrick only does it itself with two typed flags."""
    f = FSNAME[want]
    if OS == "Darwin":
        if want == "ntfs": return "A Mac can't make an NTFS stick. On a Windows PC: right-click the stick, choose Format, pick NTFS, press Start."
        return (f"Open Disk Utility, choose View > Show All Devices, click the stick's top line, press Erase. Format: "
                f"{'MS-DOS (FAT)' if want == 'vfat' else 'ExFAT'}. Scheme: Master Boot Record.")
    if OS == "Windows": return f"In File Explorer, right-click the stick, choose Format, pick {f}, press Start." + (" If FAT32 isn't offered, use a stick of 32 GB or less." if want == "vfat" and "exfat" not in DEV[dev]["fs"] else "")
    return f"Open the Disks app, pick the stick, choose Format Disk (MBR / DOS), then add one partition of type {'NTFS' if want == 'ntfs' else 'exFAT' if want == 'exfat' else 'FAT'}."


def expert(dev):
    me = os.path.join(HERE, "consoles.py")
    return "  Or, in a terminal: " + ('set "MODE=auto" && python' if OS == "Windows" else "sudo MODE=auto python3" if OS == "Linux" else "MODE=auto python3") + f' "{me}" --device {dev} --format --yes-format'


# ---------------------------------------------------------------- the doctor
def main(argv):
    a = {"device": None, "file": None, "target": None, "format": False, "yesformat": False}
    it = iter(argv)
    for x in it:
        if x == "undo": return undo()
        if x in ("--device", "--file", "--target"): a[x[2:]] = next(it, None)
        elif x == "--format": a["format"] = True
        elif x == "--yes-format": a["yesformat"] = True
    if a["device"] and a["device"].lower() not in DEV:
        raise Stop("Pick one of: " + ", ".join(DEV) + ".")
    say(f"Unbrick consoles and TVs ({'check only, nothing is changed' if MODE != 'auto' else 'fix'})")

    files = find_files() if not a["file"] else []
    dev = a["device"].lower() if a["device"] else (guess_device(a["file"]) if a["file"] else (files[0][0] if files else None))
    if not dev:
        if a["file"]: raise Stop(f"{os.path.basename(a['file'])} doesn't have the name of any console or TV update file, so it wasn't used.")
        say("There is no console or TV update file in your Downloads folder, so there is nothing to put on a stick yet.\n")
        say(FIRST)
        nxt('if that didn\'t help, open "Console system reinstall" (PlayStation, Xbox, Switch) or "TV firmware rescue" in\n'
            "  Unbrick and type what you have. They show the full steps and get you the right file."); return
    d = DEV[dev]
    if d["dest"] is None:
        say(f"{d['name']} gets its updates over the internet. The maker offers no file for a USB stick.\n")
        say(STEPS[dev]); say(""); say(NO_SIGNAL); nxt(f"start with the first line above. The maker's own help: {d['page']}"); return

    say(f"\n[1/4] The update file for {d['name']}")
    src = a["file"] or next((p for k, p in files if k == dev), None)
    if not src or not os.path.exists(src):
        found(f"no {d['name']} update file in your Downloads folder.")
        say(""); say(STEPS[dev])
        nxt(f"get the file ONLY from the maker's own page, leave it in Downloads, then press Check again.\n  {d['page']}"); return
    bad, size = check_file(dev, src)
    if bad:
        for b in bad: found(f"{os.path.basename(src)}: {b}.")
        nxt(f"nothing was copied. Delete that file, download it again from the maker's own page, then press Check again.\n  {d['page']}"); return
    say(f"  {src} ({hsize(size)}) looks like the official file.")
    if dev in ("ps4", "ps5") and os.path.isfile(src):
        small = ps_small(dev, src)
        if small: say('  It is Sony\'s UPDATE file: right for "Update System Software", but not for "Reinstall System Software".')
        elif small is False: say('  It is Sony\'s REINSTALLATION file: the one "Reinstall System Software" needs. That choice erases the console.')
    if dev in ("samsung", "lg", "sony"):
        say(f"  CHECK THIS YOURSELF: it must be the file for your exact TV model (the sticker on the back, every letter). Unbrick can't")
        say("  tell the model from the file, and firmware for another model can stop the TV working for good.")

    say("\n[2/4] The USB stick")
    if a["target"] and (not os.path.isdir(a["target"]) or is_unbrick(a["target"])): raise Stop(f"{a['target']} can't be used: it isn't there, or it is the Unbrick stick itself.")
    if not a["target"]: say("  Looking for a USB stick...")
    targets = [a["target"]] if a["target"] else find_targets()
    if not targets or not os.path.isdir(targets[0]):
        found("no USB stick is plugged in (Unbrick's own stick doesn't count).")
        nxt(f"plug in an empty stick of {next(g for g in (8, 16, 32, 64) if size * 1.05 < g * 1000 ** 3)} GB or more, then press {'Fix' if MODE == 'auto' else 'Check'} again."); return
    if len(targets) > 1:
        found("more than one stick or card is plugged in: " + ", ".join(targets) + ".")
        nxt("unplug the ones you don't want to use, then try again. Nothing was changed."); return
    target = targets[0]
    fs, scheme, whole = vol_info(target)
    free = shutil.disk_usage(target).free
    say(f"  {target}: {FSNAME.get(fs, fs or 'unknown format')}, {hsize(free)} free.")
    want = d["fs"][0]
    problems = []
    if fs not in d["fs"]: problems.append(f"{d['name']} reads only {' or '.join(FSNAME[f] for f in d['fs'])} sticks, and this one is {FSNAME.get(fs, fs or 'in an unknown format')}")
    if scheme == "gpt" and dev in ("ps4", "samsung", "lg", "sony"): problems.append(f"the stick is set up the newer way (GPT); {d['name']} expects the older one (MBR)")
    if not fat32_limit_ok(dev, fs, size): problems.append("the file is 4 GB or more, which FAT32 can't hold: the stick must be exFAT")
    if problems:
        for p in problems: found(p + ".")
        mine = user_files(target)
        if dev in ("ps4", "ps5") and not fat32_limit_ok(dev, "vfat", size): want = "exfat"
        if MODE == "auto" and a["format"] and a["yesformat"] and not mine:
            target = format_stick(dev, target, want)
        else:
            if mine: say(f"  The stick has {len(mine)} of your files on it. Formatting erases them, so copy them off first or use an empty stick.")
            nxt(f"format the stick as {FSNAME[want]}. This erases everything on it.\n  {format_help(dev, want, scheme)}\n  Then press {'Fix' if MODE == 'auto' else 'Check'} again.")
            if not mine and not (OS == "Darwin" and want == "ntfs"): say(expert(dev))
            return
    if not os.access(target, os.W_OK):
        found("this computer can read the stick but not write to it.")
        nxt("use a Windows PC for this one: a Mac can't write to the NTFS sticks an Xbox needs." if OS == "Darwin" and fs == "ntfs" else
            "slide the lock switch on the stick or card to unlocked, or use another stick."); return

    if MODE != "auto":
        if free < size * 1.02 + 20 * MB: say(f"  It has only {hsize(free)} free and the file needs {hsize(size)}. Free some space first, unless the file is already on it.")
        nxt(f"everything is ready. Press Fix to put the file on the stick at {target}.\n  Then it shows which buttons to press on the device."); return
    say("\n[3/4] Put the file where the device looks")
    s = Session()
    try:
        put = layout(dev, src, target, s)
    except (Stop, OSError, zipfile.BadZipFile, KeyboardInterrupt) as e:
        log("layout: " + traceback.format_exc()); tidy = take_back(s)
        if isinstance(e, KeyboardInterrupt) and tidy: raise Stop("Stopped. The half-made copy was taken off the stick again.")
        why = str(e) if isinstance(e, Stop) else "the download is damaged, so get it again" if isinstance(e, zipfile.BadZipFile) else \
              "the stick is full" if getattr(e, "errno", 0) == errno.ENOSPC else "the stick may be locked, failing or unplugged"
        raise Stop((why if isinstance(e, Stop) else f"Copying to the stick didn't work: {why}.") + ("" if not s.acts else
                   " The half-made copy was taken off again." if tidy else " Plug the stick back in and press Undo to tidy it up."))
    for p in put: fixed(f"put {p} on the stick, and read it back to check it")
    if not put: say("  The right files are already on the stick and match the download. Nothing needed changing.")
    if dev != "xbox" and OS == "Darwin": run(["dot_clean", "-m", target])
    if not check_ready(dev, target)[0]: raise Stop(f"The files didn't end up where the device looks. Press Undo, then try another stick. Details are in {LOG}.")

    say("\n[4/4] On the device")
    say(STEPS[dev])
    nxt("eject the stick properly, plug it into the device, and follow the steps above from number 1." + (" Undo takes the file off the stick again." if put else ""))


def check_ready(dev, target):
    d = DEV[dev]
    if dev in ("ps4", "ps5"): ok = os.path.isfile(os.path.join(target, *d["dest"].split("/")))
    elif dev == "xbox": ok = os.path.isdir(os.path.join(target, "$SystemUpdate"))
    elif dev == "samsung": ok = any(re.match(r"T-[A-Z0-9]+", n) for n in os.listdir(target))
    elif dev == "lg": ok = os.path.isdir(os.path.join(target, "LG_DTV")) and any(n.lower().endswith(".epk") for n in os.listdir(os.path.join(target, "LG_DTV")))
    else: ok = True
    return ok, ""


if __name__ == "__main__":
    rc = 1
    try:
        main(sys.argv[1:]); rc = 0
    except Stop as e:
        say(f"\nSTOPPED: {e}")
    except KeyboardInterrupt:
        say("\nStopped. Press Undo to take anything half-copied off the stick.")
    except Exception:
        log(traceback.format_exc())
        say(f"\nSTOPPED: something unexpected went wrong, and nothing more was changed. Details for a helper are in {LOG}.")
    sys.exit(rc)
