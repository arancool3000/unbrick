"""Shared helpers for the "unbrick a device with a USB stick" tools (tvrescue, consolerescue, biosrescue).

Rules every tool follows:
  - official downloads only; a download is checked to be a real binary (never an HTML error page) before it is kept
  - the default is to prepare a FOLDER you copy onto a stick; nothing is written to a drive unless asked
  - a drive is only offered if it is external and removable, and never the Unbrick drive itself
  - formatting needs the drive's name and size typed back exactly (--confirm "NAME SIZE")
"""
import json, os, platform, plistlib, re, shutil, subprocess, sys, time, urllib.request, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
OS = platform.system()
MODE = (os.environ.get("MODE") or "scan").lower()
MB, GB = 1024 * 1024, 1024 ** 3
UA = "Mozilla/5.0 (Unbrick repair stick) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
FSNAME = {"vfat": "FAT32", "exfat": "exFAT", "ntfs": "NTFS"}


class Stop(Exception):
    """A plain-English reason to stop."""


def say(s=""):
    try: print(s, flush=True)
    except UnicodeEncodeError: print(s.encode("ascii", "replace").decode(), flush=True)
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
def hsize(n): return f"{n / GB:.1f} GB" if n >= GB else f"{max(n, 0) / MB:.0f} MB"
def run(cmd, t=60):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace"); return r.returncode, r.stdout
    except Exception:
        return 1, ""


def home_dir():
    """The person's own home folder, also when this runs with admin rights (then "~" is someone else's)."""
    if os.environ.get("UNBRICK_HOME"): return os.environ["UNBRICK_HOME"]
    if OS == "Windows": return os.environ.get("USERPROFILE") or os.path.expanduser("~")
    alt = os.path.expanduser("~" + os.environ["SUDO_USER"]) if os.environ.get("SUDO_USER") else ""
    return alt if alt and os.path.isdir(alt) else os.path.expanduser("~")

def give_back(top):
    """What was made in the person's home with admin rights belongs to them, not to the administrator."""
    if OS == "Windows" or os.geteuid() != 0: return
    home = os.path.realpath(home_dir()); top = os.path.realpath(top)
    if not top.startswith(home + os.sep): return
    st = os.stat(home)
    for r, ds, fs in os.walk(top):
        for p in [r] + [os.path.join(r, x) for x in ds + fs]:
            try: os.lchown(p, st.st_uid, st.st_gid)
            except OSError: pass

def downloads_dirs():
    home = home_dir()
    return [os.path.join(home or "", d) for d in ("Downloads", "Desktop") if os.path.isdir(os.path.join(home or "", d))]


def find_download(pattern):
    """Newest file in Downloads/Desktop whose name matches the regex (case-insensitive)."""
    hits = []
    for d in downloads_dirs():
        try:
            for n in os.listdir(d):
                if re.search(pattern, n, re.I) and not n.endswith((".part", ".crdownload", ".download")):
                    hits.append(os.path.join(d, n))
        except OSError: pass
    hits.sort(key=lambda p: -os.path.getmtime(p))
    return hits[0] if hits else None


def default_out(tool, model):
    base = (downloads_dirs() or [home_dir()])[0]
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", model or "device").strip("-")[:60] or "device"
    return os.path.join(base, f"Unbrick-{tool}-{safe}")


# ---------------------------------------------------------------- web
def fetch_text(url, t=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=t) as r:
        return r.read(4 * MB).decode("utf-8", "replace")


def probe(url, magic=None, t=30):
    """Ask for the first bytes only. Returns (total_size, first_bytes). Raises Stop if it is a web page, not a file."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Range": "bytes=0-15"})
    try:
        with urllib.request.urlopen(req, timeout=t) as r:
            head = r.read(16); ctype = r.headers.get("Content-Type", ""); cr = r.headers.get("Content-Range", "")
            total = int(cr.rsplit("/", 1)[1]) if "/" in cr and cr.rsplit("/", 1)[1].isdigit() else int(r.headers.get("Content-Length") or 0)
    except Exception as e:
        raise Stop(f"Couldn't reach the official download ({e}). Check the internet connection and try again.")
    if head.lstrip().lower().startswith((b"<!doc", b"<html", b"<?xml")) or "text/html" in ctype:
        raise Stop("The maker's server sent a web page instead of the file (the link has probably changed). Use the official page below instead.")
    if magic and not any(head.startswith(m) for m in magic):
        raise Stop("The file the maker's server sent doesn't start the way this kind of file should, so it wasn't used.")
    return total, head


def download(url, dest, magic=None, min_size=0):
    """Download with resume to dest, checking the first bytes and the size. Returns dest."""
    total, _ = probe(url, magic)
    if total and min_size and total < min_size: raise Stop(f"The official file is only {hsize(total)}, smaller than expected. Not used.")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if os.path.isfile(dest) and total and os.path.getsize(dest) == total:
        say(f"  Already downloaded: {dest}"); return dest
    part = dest + ".part"; have = os.path.getsize(part) if os.path.isfile(part) else 0
    if total and have >= total: have = 0   # left over from another version: start again
    hdr = {"User-Agent": UA}
    if have: hdr["Range"] = f"bytes={have}-"
    say(f"  Downloading {hsize(total)} from {url.split('/')[2]} (the maker's own server)...")
    with urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=60) as r, open(part, "ab" if have and r.status == 206 else "wb") as f:
        got = have if r.status == 206 else 0; last = time.time()
        while True:
            b = r.read(4 * MB)
            if not b: break
            f.write(b); got += len(b)
            if time.time() - last > 5: say(f"    {hsize(got)} of {hsize(total)}"); last = time.time()
    if total and os.path.getsize(part) != total: raise Stop("The download stopped part way. Run it again: it carries on where it stopped.")
    os.replace(part, dest); fixed(f"downloaded {os.path.basename(dest)} ({hsize(os.path.getsize(dest))})")
    return dest


# ---------------------------------------------------------------- files
def safe_extract(zpath, dest, only=None):
    """Unzip, refusing unsafe paths. only: regex of member names to keep. Returns list of written paths."""
    out = []
    with zipfile.ZipFile(zpath) as z:
        for i in z.infolist():
            n = i.filename
            if n.startswith(("/", "\\")) or ".." in re.split(r"[\\/]", n) or ":" in n: raise Stop("The zip has unsafe paths inside, so it wasn't used.")
            if i.is_dir() or (only and not re.search(only, n, re.I)) or "__MACOSX" in n: continue
            p = os.path.join(dest, *n.split("/")); os.makedirs(os.path.dirname(p), exist_ok=True)
            with z.open(i) as s, open(p, "wb") as d: shutil.copyfileobj(s, d, 4 * MB)
            out.append(p)
    return out


def zip_members(zpath, rx):
    try:
        with zipfile.ZipFile(zpath) as z: return [n for n in z.namelist() if re.search(rx, n, re.I) and "__MACOSX" not in n]
    except Exception: return []


def place(src, out, rel):
    """Copy src to out/rel (rel uses /), checking the copy reads back the same size."""
    dst = os.path.join(out, *rel.split("/")); os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(src, dst)
    if os.path.getsize(dst) != os.path.getsize(src): raise Stop(f"The copy of {rel} doesn't match the original. Try another stick or folder.")
    fixed(f"placed {rel} ({hsize(os.path.getsize(dst))})"); return dst


def show_tree(out):
    give_back(out)
    say(f"\nPrepared folder: {out}")
    for r, ds, fs in os.walk(out):
        ds.sort()
        for f in sorted(fs):
            p = os.path.join(r, f); say(f"  {os.path.relpath(p, out).replace(os.sep, '/')}  ({hsize(os.path.getsize(p))})")


# ---------------------------------------------------------------- drives (external only, never the Unbrick drive)
def _stick_mount():
    p = os.path.realpath(STICK)
    while p and not os.path.ismount(p):
        q = os.path.dirname(p)
        if q == p: break
        p = q
    return p


def list_drives(wait=25):
    """Like _list_drives, but gives up after `wait` seconds if a drive doesn't answer (a hung stick can freeze diskutil)."""
    import threading
    box = []
    t = threading.Thread(target=lambda: box.append(_list_drives()), daemon=True); t.start(); t.join(wait)
    if not box: raise Stop("The plugged-in drives didn't answer in time (a stuck drive can freeze this). Unplug and replug the stick, or copy the folder by hand.")
    return box[0]


def _list_drives():
    """External removable drives: [{mount, name, size, fs, whole}]. Internal disks and the Unbrick drive are left out."""
    out, me = [], _stick_mount()
    never = set()   # whole disks never offered: a stick often has several partitions, and formatting erases them all
    if OS == "Darwin":
        for n in (os.listdir("/Volumes") if os.path.isdir("/Volumes") else []):
            m = os.path.join("/Volumes", n)
            rc, o = run(["diskutil", "info", "-plist", m], 20)
            try: i = plistlib.loads(o.encode())
            except Exception: continue
            if os.path.realpath(m) == me: never.add("/dev/" + (i.get("ParentWholeDisk") or ""))
            if i.get("Internal", True) or not (i.get("Removable") or i.get("RemovableMedia") or i.get("Ejectable")): continue
            out.append(dict(mount=m, name=n, size=int(i.get("TotalSize") or 0), fs={"msdos": "vfat"}.get(i.get("FilesystemType", ""), i.get("FilesystemType", "")),
                            whole="/dev/" + (i.get("ParentWholeDisk") or "")))
    elif OS == "Linux":
        rc, o = run(["lsblk", "-J", "-b", "-o", "NAME,PKNAME,MOUNTPOINT,LABEL,SIZE,FSTYPE,RM,TRAN,TYPE"], 20)
        try: devs = json.loads(o).get("blockdevices", [])
        except Exception: devs = []
        def walk(ds, top=None):
            for d in ds:
                yield d, top
                yield from walk(d.get("children") or [], top or d)
        for d, par in walk(devs):
            top = par or d
            m = d.get("mountpoint") or ""
            if m and (os.path.realpath(m) == me or m in ("/", "/usr", "/home", "/boot", "/boot/efi", "/boot/firmware", "/cdrom", "/run/live/medium")): never.add("/dev/" + top["name"])
            if d.get("type") != "part" or not d.get("mountpoint"): continue
            if not (str(top.get("rm")) in ("1", "True", "true") or top.get("tran") == "usb"): continue
            out.append(dict(mount=d["mountpoint"], name=d.get("label") or d["name"], size=int(d.get("size") or 0),
                            fs={"ntfs3": "ntfs", "fuseblk": "ntfs"}.get(d.get("fstype") or "", d.get("fstype") or ""), whole="/dev/" + top["name"]))
    elif OS == "Windows":
        rc, o = run(["powershell", "-NoProfile", "-Command",
                     "Get-Disk | ? { $_.BusType -eq 'USB' -and -not $_.IsBoot -and -not $_.IsSystem } | % { $n=$_.Number; "
                     "Get-Partition -DiskNumber $n | ? DriveLetter | % { $v=Get-Volume -DriveLetter $_.DriveLetter; "
                     "[pscustomobject]@{mount=\"$($_.DriveLetter):\\\";name=$v.FileSystemLabel;size=$v.Size;fs=$v.FileSystem;whole=\"$n\"} } } | ConvertTo-Json -Compress"], 60)
        try: j = json.loads(o or "[]"); j = j if isinstance(j, list) else [j]
        except Exception: j = []
        for d in j:
            if os.path.realpath(d["mount"]) == me: never.add(str(d["whole"]))
            out.append(dict(mount=d["mount"], name=d.get("name") or d["mount"], size=int(d.get("size") or 0),
                            fs={"fat32": "vfat"}.get((d.get("fs") or "").lower(), (d.get("fs") or "").lower()), whole=str(d["whole"])))
    for d in out:   # any Unbrick stick, whatever it's called
        if any(os.path.isfile(os.path.join(d["mount"], *f)) for f in (("ScanAndFix", "selfcheck.py"), ("System files", "ScanAndFix", "selfcheck.py"), ("Unbrick-USB", "ScanAndFix", "selfcheck.py"), ("unbrick", "unbrick-stick.txt"))): never.add(d["whole"])
    return [d for d in out if d["whole"] not in never and os.path.realpath(d["mount"]) != me and not os.path.realpath(me).startswith(os.path.realpath(d["mount"]) + os.sep)
            and d["mount"] not in ("/", "C:\\")]


def drive_tag(d): return f"{d['name']} {hsize(d['size'])}"


def show_drives(fs_needed):
    try: ds = list_drives()
    except Stop as e: say(f"  {e}"); return []
    if not ds:
        say("  No USB stick is plugged in (the computer's own disk and the Unbrick drive are never offered)."); return ds
    say("  USB sticks you could use (the computer's own disk and the Unbrick drive are never listed):")
    for d in ds:
        okfs = d["fs"] in fs_needed
        say(f"   - {d['mount']}  \"{drive_tag(d)}\"  {FSNAME.get(d['fs'], d['fs'] or 'unknown')}" + ("  ready" if okfs else f"  needs formatting as {' or '.join(FSNAME[f] for f in fs_needed)}"))
    return ds


def pick_drive(mount):
    for d in list_drives():
        if os.path.realpath(d["mount"]) == os.path.realpath(mount): return d
    raise Stop(f"{mount} isn't a USB stick Unbrick may write to (the computer's own disk and the Unbrick drive are never used).")


def format_drive(d, fs, confirm):
    """Erase a whole external stick as one MBR partition. Needs confirm == 'NAME SIZE' exactly."""
    if (confirm or "").strip() != drive_tag(d):
        raise Stop(f"Not formatted. To erase this stick, type its name and size exactly: --confirm \"{drive_tag(d)}\". Everything on it will be lost.")
    whole, label = d["whole"], "UNBRICK"
    if OS == "Darwin":
        if fs == "ntfs": raise Stop("A Mac can't make NTFS sticks. Format it on a Windows PC (right-click the drive > Format > NTFS), then run Prepare again.")
        rc, _ = run(["diskutil", "eraseDisk", {"vfat": "FAT32", "exfat": "ExFAT"}[fs], label, "MBRFormat", whole], 600)
        _, o = run(["diskutil", "info", "-plist", whole + "s1"], 30)   # ask where it went: another drive may already be called UNBRICK
        try: mnt = plistlib.loads(o.encode()).get("MountPoint") or ""
        except Exception: mnt = ""
    elif OS == "Windows":
        f = {"vfat": "FAT32", "exfat": "exFAT", "ntfs": "NTFS"}[fs]
        # Windows won't format a FAT32 part over 32 GB, and that only showed after the stick had been erased: use the first 32 GB
        room = "-Size 32000MB" if fs == "vfat" and d["size"] > 32000 * MB else "-UseMaximumSize"
        rc, o = run(["powershell", "-NoProfile", "-Command",
                     f"$ErrorActionPreference='Stop'; $d=Get-Disk -Number {int(whole)}; if($d.BusType -ne 'USB' -or $d.IsBoot -or $d.IsSystem){{throw 'not usb'}}; "
                     f"Clear-Disk -Number {int(whole)} -RemoveData -RemoveOEM -Confirm:$false; "
                     f"if((Get-Disk -Number {int(whole)}).PartitionStyle -eq 'RAW'){{Initialize-Disk -Number {int(whole)} -PartitionStyle MBR}}; "   # an already initialised disk refuses a second time
                     f"if((Get-Disk -Number {int(whole)}).PartitionStyle -ne 'MBR'){{Set-Disk -Number {int(whole)} -PartitionStyle MBR}}; "
                     f"$p=New-Partition -DiskNumber {int(whole)} {room} -AssignDriveLetter; "
                     f"Format-Volume -Partition $p -FileSystem {f} -NewFileSystemLabel {label} -Confirm:$false | Out-Null; $p.DriveLetter + ':\\'"], 900)
        mnt = o.strip().splitlines()[-1] if o.strip() else ""
    else:
        if os.geteuid() != 0: raise Stop("Formatting on Linux needs Unbrick started with sudo. Nothing was erased.")
        mk = {"vfat": ["mkfs.vfat", "-F", "32", "-n", label], "exfat": ["mkfs.exfat", "-L", label], "ntfs": ["mkfs.ntfs", "-f", "-L", label]}[fs]
        if not shutil.which(mk[0]): raise Stop(f"This computer is missing {mk[0]}, needed to make {FSNAME[fs]}. Nothing was erased.")
        run(["umount", d["mount"]])
        if os.path.ismount(d["mount"]): raise Stop("The stick is in use, so nothing was erased. Close any window or program using it and try again.")
        if run(["parted", "-s", whole, "mklabel", "msdos", "mkpart", "primary", "1MiB", "100%"], 120)[0]: raise Stop("The stick couldn't be prepared (it may be in use, locked or failing). Unplug and replug it and try again.")
        run(["partprobe", whole]); run(["udevadm", "settle"]); time.sleep(1)
        part = whole + ("p1" if whole[-1].isdigit() else "1")
        run(["sfdisk", "--part-type", whole, "1", {"vfat": "c", "exfat": "7", "ntfs": "7"}[fs]])
        rc, _ = run(mk + [part], 600); mnt = d["mount"]
        if not rc:
            os.makedirs(mnt, exist_ok=True); run(["mount", part, mnt])
            # without this check the files would go into an empty folder on this computer
            if os.path.realpath(run(["findmnt", "-n", "-o", "SOURCE", "--mountpoint", mnt])[1].strip() or "-") != os.path.realpath(part):
                raise Stop("The stick was formatted but couldn't be opened, so nothing was copied. Unplug and replug it, then run this again without --format.")
    if rc or not mnt or not os.path.isdir(mnt): raise Stop("Formatting didn't finish. Unplug and replug the stick and try again.")
    fixed(f"formatted the stick as {FSNAME[fs]} (MBR)")
    if OS == "Windows" and "32000MB" in room: say("  (Windows can only make FAT32 up to 32 GB, so the stick now shows as 32 GB. That's enough here; formatting it again as exFAT gives the full size back.)")
    return mnt


def copy_to_drive(out, mount, fs_needed, fmt=None, confirm=None):
    """Copy the prepared folder onto a stick. Formats first only with fmt + the typed confirmation."""
    d = pick_drive(mount)
    # every reason to stop comes before the stick is erased
    sizes = [os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(out) for f in fs]
    if sizes and max(sizes) >= 4 * GB - 1 and (fmt or d["fs"]) == "vfat": raise Stop("A file is 4 GB or bigger, which FAT32 can't hold. Use exFAT if the device allows it.")
    if fmt and sum(sizes) > d["size"] * 0.95: raise Stop(f"The files need {hsize(sum(sizes))}, more than this stick holds ({hsize(d['size'])}). Nothing was erased. Use a bigger stick.")
    if fmt:
        mount = format_drive(d, fmt, confirm)
    elif d["fs"] not in fs_needed:
        raise Stop(f"{mount} is {FSNAME.get(d['fs'], d['fs'] or 'an unknown format')}, but the device reads only {' or '.join(FSNAME[f] for f in fs_needed)}. "
                   f"Add --format {fs_needed[0]} --confirm \"{drive_tag(d)}\" to erase and format it (everything on it is lost).")
    for r, _, fs in os.walk(out):
        for f in fs:
            src = os.path.join(r, f); place(src, mount, os.path.relpath(src, out).replace(os.sep, "/"))
    say(f"  Copied onto {mount}. Eject it safely before unplugging.")
