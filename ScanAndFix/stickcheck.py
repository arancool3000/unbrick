#!/usr/bin/env python3
"""Is this stick ready to start a computer that won't start? Checks, in plain English, and fixes the one thing a
phone copy often gets wrong.

  python3 stickcheck.py check [--stick DIR] [--json]   what's right and what's missing
  python3 stickcheck.py fix [--stick DIR] [--yes]      move Unbrick's files to the top of the stick, so a PC can start from it

A stick made on a phone (unzip Unbrick-USB.zip, copy the files across) works inside any running Windows, Mac or Linux
wherever the files are. To START a computer from it, three things must be true:
  1. the stick is FAT32 (or FAT16): PC firmware reads only FAT. exFAT and NTFS work inside Windows and Mac, not for starting.
  2. EFI/BOOT/BOOTX64.EFI is at the top of the stick, not inside the Unbrick-USB folder.
  3. unbrick/ (the rescue system) is at the top too: EFI/debian/grub.cfg looks for /unbrick/unbrick-stick.txt and nowhere
     else. The rescue system then needs ScanAndFix/ at the top, or in "System files" (the beginner layout).
The full edition (build.sh) is different: its start menu (Ventoy) is on a small hidden partition of its own, so the big
one may be exFAT and needs no EFI folder.

Exit codes: 0 ready to start a PC, 1 works only inside a running computer (the reason is printed), 2 couldn't check.
Only the Python 3 standard library.
"""
import hashlib, json, os, platform, plistlib, re, subprocess, sys

MARKER = "UNBRICK-USB.txt"
BOOT = ("EFI", "BOOT", "BOOTX64.EFI")
OS = platform.system()


def say(s=""):
    print(s, flush=True)


def stick_dir(arg):
    if arg: return os.path.realpath(arg)
    return os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


def drive_root(path):
    """The top of the drive (mount point) that holds path."""
    if OS == "Windows":
        d = os.path.splitdrive(os.path.abspath(path))[0]
        return d + "\\" if d else os.path.abspath(path)
    p = os.path.realpath(path)
    while not os.path.ismount(p):
        up = os.path.dirname(p)
        if up == p: break
        p = up
    return p


def _run(cmd):
    try: return subprocess.run(cmd, capture_output=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError): return b""


def fs_type(root):
    """'fat32', 'fat', 'exfat', 'ntfs', 'apfs', 'hfs', 'ext' ... or '' if it can't be told."""
    raw = ""
    if OS == "Windows":
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(64)
            if ctypes.windll.kernel32.GetVolumeInformationW(ctypes.c_wchar_p(root), None, 0, None, None, None, buf, 64):
                raw = buf.value
        except (OSError, AttributeError, ValueError): raw = ""
    elif OS == "Darwin":
        out = _run(["diskutil", "info", "-plist", root])
        try: info = plistlib.loads(out) if out else {}
        except Exception: info = {}
        raw = " ".join(str(info.get(k, "")) for k in ("FilesystemName", "FilesystemType", "FilesystemUserVisibleName"))
    else:
        best = ""
        try:
            with open("/proc/self/mounts") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) > 2 and parts[1].replace("\\040", " ") == root: best = parts[2]
        except OSError: best = ""
        raw = best
    r = raw.lower()
    if "exfat" in r: return "exfat"
    if "fat32" in r or "fat 32" in r: return "fat32"
    if "msdos" in r or "ms-dos" in r or "vfat" in r or r.strip() in ("fat", "fat16", "fat12") or "fat16" in r: return "fat"
    if "ntfs" in r or "fuseblk" in r: return "ntfs"
    if "apfs" in r: return "apfs"
    if "hfs" in r: return "hfs"
    if r.startswith("ext") or " ext" in r: return "ext"
    return r.strip()


def internal_disk(root):
    """True when the drive is plainly part of this computer (so it must never be called 'the stick' or erased),
    False when it's plainly removable, None when it can't be told."""
    try:
        if OS == "Windows":
            sysdrive = (os.environ.get("SystemDrive") or "C:").rstrip("\\") + "\\"
            return True if root.lower() == sysdrive.lower() else None
        if OS == "Darwin":
            out = _run(["diskutil", "info", "-plist", root])
            info = plistlib.loads(out) if out else {}
            if "Internal" not in info: return None
            return bool(info.get("Internal")) and not info.get("RemovableMedia") and not info.get("Ejectable")
        dev = ""
        with open("/proc/self/mounts") as f:
            for line in f:
                parts = line.split()
                if len(parts) > 2 and parts[1].replace("\\040", " ") == root: dev = parts[0]
        if not dev.startswith("/dev/"): return None
        name = os.path.basename(os.path.realpath(dev))
        sysp = os.path.realpath(os.path.join("/sys/class/block", name))
        if not os.path.exists(sysp) or name.startswith(("loop", "mmcblk", "sr")): return None
        if "/usb" in sysp: return False
        disk = sysp if os.path.exists(os.path.join(sysp, "removable")) else os.path.dirname(sysp)
        try:
            with open(os.path.join(disk, "removable")) as f:
                if f.read().strip() == "1": return False
        except OSError: pass
        return True if name.startswith(("nvme", "sd", "vd", "xvd", "hd", "dm-")) else None
    except Exception:
        return None


def boot_fingerprint(stick):
    """The sha256 of Unbrick's own BOOTX64.EFI, as recorded in UNBRICK-USB.txt when the zip was made ('' if not)."""
    try:
        with open(os.path.join(stick, MARKER), encoding="utf-8", errors="replace") as f:
            m = re.search(r"Start-up file fingerprint: sha256 ([0-9a-f]{64})", f.read())
        return m.group(1) if m else ""
    except OSError:
        return ""


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()


def extra_efi_folders(root):
    """'EFI 2', 'EFI (1)', 'EFI copy'...: what a phone makes when the stick already had an EFI folder."""
    try: names = os.listdir(root)
    except OSError: return []
    return sorted(n for n in names if re.fullmatch(r"efi[ _-]*(\(?\d+\)?|copy.*|kopie.*)", n, re.I)
                  and os.path.isdir(os.path.join(root, n)))


FS_WORDS = {"fat32": "FAT32", "fat": "FAT", "exfat": "exFAT", "ntfs": "NTFS", "apfs": "APFS (Mac only)",
            "hfs": "Mac OS Extended", "ext": "Linux (ext)"}


def find(base, *parts):
    """base/parts whatever the capitals, or ''."""
    p = base
    for part in parts:
        try: names = {n.lower(): n for n in os.listdir(p)}
        except OSError: return ""
        if part.lower() not in names: return ""
        p = os.path.join(p, names[part.lower()])
    return p


def rescue_missing(base):
    """What the start menu (rescue/grub.cfg) needs under base and can't find: [] when it can start the rescue system."""
    return [f for f in ("unbrick/unbrick-stick.txt", "unbrick/live/vmlinuz", "unbrick/live/initrd.img", "unbrick/live/filesystem.squashfs")
            if not find(base, *f.split("/")) or not os.path.getsize(find(base, *f.split("/")))]


def find_efi(root, stick):
    """Where BOOTX64.EFI is: 'top', 'folder' (inside the Unbrick files), or ''. Names on FAT are not case-sensitive."""
    def has(base): return find(base, *BOOT)
    top = has(root)
    if top: return "top", top
    inner = has(stick) if os.path.realpath(stick) != os.path.realpath(root) else ""
    return ("folder", inner) if inner else ("", "")


def ventoy(root, stick):
    """The full edition's start menu. -> None: this isn't a full edition. "yes": its hidden start-up partition is on the
    same drive. "no": it isn't. "unknown": this computer can't tell."""
    if not find(root, "ventoy", "ventoy.json"): return None
    try:
        if not any(n.lower().endswith(".iso") for d in {root, stick, find(root, "System files") or root} for n in os.listdir(d)): return None
    except OSError: return None
    try:
        if OS == "Darwin":
            disk = plistlib.loads(_run(["diskutil", "info", "-plist", root])).get("ParentWholeDisk")
            parts = plistlib.loads(_run(["diskutil", "list", "-plist", "/dev/" + disk]))["AllDisksAndPartitions"][0]["Partitions"]
            return "yes" if any(x.get("VolumeName") == "VTOYEFI" for x in parts) else "no"
        if OS == "Linux":
            with open("/proc/self/mounts") as f:
                dev = next(p[0] for p in map(str.split, f) if len(p) > 2 and p[1].replace("\\040", " ") == root)
            disk = lambda d: os.path.dirname(os.path.realpath(os.path.join("/sys/class/block", os.path.basename(os.path.realpath(d)))))
            if os.path.isdir("/dev/disk/by-label"): return "yes" if os.path.exists("/dev/disk/by-label/VTOYEFI") and disk("/dev/disk/by-label/VTOYEFI") == disk(dev) else "no"
    except Exception: pass
    return "unknown"


def check(stick):
    root = drive_root(stick)
    fs = fs_type(root)
    where, efi_file = find_efi(root, stick)
    rel = os.path.relpath(stick, root)
    res = {"stick": stick, "drive": root, "filesystem": fs, "files_in": "" if rel == "." else rel.replace(os.sep, "/"),
           "efi": where, "marker": os.path.isfile(os.path.join(stick, MARKER))}
    reasons = []
    if root in ("/", "C:\\") or (OS == "Darwin" and root == "/System/Volumes/Data") or internal_disk(root) is True:
        res.update(ready=False, fixable=False, own_disk=True,
                   reasons=["these files are on this computer's own disk, not on a USB stick"])
        return res
    full = ventoy(root, stick)
    if full:
        if full == "no": reasons = ["it was made with the full start menu, but the hidden start-up part of it isn't on the drive"]
        res.update(full_edition=full, ready=full == "yes", fixable=False, reasons=reasons); return res
    if fs in ("exfat", "ntfs", "apfs", "hfs", "ext"):
        reasons.append(f"the stick is {FS_WORDS[fs]}, and a computer can only start from a FAT32 stick")
    want = boot_fingerprint(stick)
    if where == "top" and want:
        try: theirs = file_sha256(efi_file)
        except OSError: theirs = ""
        if theirs and theirs != want:
            res["foreign_efi"] = True
            reasons.append("the EFI folder at the top of the stick isn't Unbrick's: it was left there by whatever was on "
                           "the stick before, so the computer would start that instead")
    dup = extra_efi_folders(root)
    if dup:
        res["extra_efi"] = dup
        reasons.append(f"there is a second EFI folder at the top (\"{dup[0]}\"): the phone kept the stick's old EFI folder "
                       "and gave Unbrick's another name")
    if where == "folder":
        reasons.append(f"the EFI folder is inside \"{res['files_in']}\" instead of at the top of the stick")
    elif not where and os.path.isdir(os.path.join(root, "unbrick", "live-pi")): res["for_pi"] = True      # a Raspberry Pi doesn't use an EFI folder
    elif not where:
        reasons.append("the EFI folder (the start-up files) isn't on the stick")
    inner = os.path.realpath(stick) != os.path.realpath(root)
    movable = where == "folder" and not dup
    if where and not res.get("foreign_efi"):   # the start menu opens, but would it find the rest?
        gap = rescue_missing(root)
        if gap and inner and not rescue_missing(stick):
            reasons.append(f"the unbrick folder (the rescue system) is inside \"{res['files_in']}\" instead of at the top of the stick"); movable = not dup
        elif gap:
            reasons.append(f"part of the rescue system isn't on the stick ({gap[0]}{f' and {len(gap) - 1} more' if len(gap) > 1 else ''}): copy all of Unbrick's files across again"); movable = False
        elif not find(root, "ScanAndFix", "gui.py") and not find(root, "System files", "ScanAndFix", "gui.py"):
            if inner and find(stick, "ScanAndFix", "gui.py"):
                reasons.append(f"the ScanAndFix folder (the repair tools) is inside \"{res['files_in']}\", where the rescue system doesn't look"); movable = not dup
            else: reasons.append("the ScanAndFix folder (the repair tools) isn't on the stick"); movable = False
    res["ready"] = not reasons and fs in ("fat32", "fat")
    res["reasons"] = reasons
    res["fixable"] = movable and fs in ("fat32", "fat")
    return res


def explain(res):
    fsw = FS_WORDS.get(res["filesystem"], res["filesystem"] or "a format that couldn't be read")
    say(f"  Stick: {res['drive']} ({fsw})")
    say(f"  Unbrick's files: {'at the top of the stick' if not res['files_in'] else 'in the folder ' + res['files_in']}")
    if res["ready"]:
        say("  Ready: a Raspberry Pi 4, 400, 5, 500 or 500+ that won't start can start from this. (PCs and Macs need Unbrick's other download.)" if res.get("for_pi") else
            "  Ready: a computer that won't start can start from this stick.")
        return 0
    if res.get("full_edition") == "unknown":
        say("  Probably ready: this is the full stick with its own start menu. This computer can't see the hidden start-up part, so that couldn't be confirmed.")
        return 2
    if not res["reasons"]:
        say("  Probably ready, but the stick's format couldn't be read, so this couldn't be confirmed.")
        return 2
    say("  Works on this computer: yes. Starting a computer that won't start: not yet, because")
    for r in res["reasons"]: say(f"    - {r}.")
    if res.get("own_disk"):
        say("  Fix it: copy Unbrick onto a USB stick (Guide/Phone.md shows how, even from a phone)."); return 1
    if res.get("full_edition"): say("  Fix it: copy your own files off the stick, then make it again with Unbrick's stick builder."); return 1
    if res.get("foreign_efi") or res.get("extra_efi"):
        say("  Fix it: on the stick, delete every EFI folder at the top, then copy Unbrick's files across again.")
        say("  (Or erase the stick as FAT32 first, so only Unbrick is on it.)")
    elif res["fixable"]: say(f"  Fix it: run stickcheck.py fix, or move everything inside \"{res['files_in']}\" to the top of the stick yourself.")
    elif res["filesystem"] in ("exfat", "ntfs", "apfs", "hfs", "ext"):
        say("  Fix it: copy the files off the stick, erase the USB stick as FAT32 (\"MS-DOS (FAT)\" on a Mac or iPhone),")
        say("  and copy them back. Erase only the USB stick, never a disk inside the computer.")
        say("  Guide/Phone.md has the steps for phones, Windows and Macs.")
    return 1


def fix(res, yes):
    if res["ready"]:
        say("  Nothing to fix: the stick is already ready to start a computer."); return 0
    if not res["fixable"]:
        explain(res); say("  This can't be fixed by moving files, so nothing was changed."); return 1
    src, root = res["stick"], res["drive"]
    names = sorted(n for n in os.listdir(src) if n not in (".DS_Store", "System Volume Information") and not n.startswith("._"))
    if res["files_in"].lower() == "system files": names = [n for n in names if n.lower() in ("efi", "unbrick")]   # the beginner layout keeps the rest there
    if res["efi"] == "top": names = [n for n in names if n.lower() != "efi"]
    clash = [n for n in names if find(root, n)]
    if clash:
        say(f"  There is already {'an EFI folder' if clash[0].lower() == 'efi' else chr(34) + clash[0] + chr(34)} at the top of the stick, so nothing was moved.")
        say(f"  If that stick is only for Unbrick, erase it as FAT32 and copy what's inside \"{res['files_in']}\" to it again."); return 1
    if not yes:
        try: a = input(f"  Move Unbrick's files from \"{res['files_in']}\" to the top of the stick ({root})? [y/N] ").strip().lower()
        except EOFError: a = ""
        if a not in ("y", "yes"): say("  Nothing was changed."); return 1
    names.sort(key=lambda n: n.lower() == "efi")   # EFI last: the stick never offers to start before the rest is there
    moved = []
    try:
        for n in names: os.rename(os.path.join(src, n), os.path.join(root, n)); moved.append(n)
    except OSError:
        stuck = []
        for n in reversed(moved):
            try: os.rename(os.path.join(root, n), os.path.join(src, n))
            except OSError: stuck.append(n)
        if stuck: say(f"  The files couldn't all be moved. Move everything inside \"{res['files_in']}\" to the top of the stick yourself.")
        else: say("  The files couldn't be moved (is the stick locked or full, or Unbrick open?). Everything is back where it was.")
        return 1
    try: os.rmdir(src)
    except OSError: pass
    after = check(moved_to(res))
    if after["ready"]: say("  Done: Unbrick's files are at the top. A computer that won't start can now start from this stick."); return 0
    return explain(after)


def moved_to(res):
    """Where Unbrick's files are after fix: at the top, or still in their folder."""
    return res["stick"] if os.path.isdir(os.path.join(res["stick"], "ScanAndFix")) else res["drive"]


def main(argv):
    args = {"stick": None, "json": "--json" in argv, "yes": "--yes" in argv}
    if "--stick" in argv:
        i = argv.index("--stick")
        if i + 1 < len(argv): args["stick"] = argv[i + 1]
    cmd = next((a for a in argv if a in ("check", "fix")), "check")
    stick = stick_dir(args["stick"])
    if not os.path.isdir(stick):
        say("  That stick folder couldn't be found."); return 2
    try: res = check(stick)
    except OSError:
        say("  The stick couldn't be read. Unplug it, plug it back in and try again."); return 2
    if args["json"]:
        if cmd == "fix" and res["fixable"] and args["yes"]:
            import io, contextlib
            with contextlib.redirect_stdout(io.StringIO()): fix(res, True)
            res = check(moved_to(res))
        say(json.dumps(res)); return 0 if res["ready"] else 1
    say("Can this stick start a computer?")
    return fix(res, args["yes"]) if cmd == "fix" else explain(res)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
