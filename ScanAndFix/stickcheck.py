#!/usr/bin/env python3
"""Is this stick ready to start a computer that won't start? Checks, in plain English, and fixes the one thing a
phone copy often gets wrong.

  python3 stickcheck.py check [--stick DIR] [--json]   what's right and what's missing
  python3 stickcheck.py fix [--stick DIR] [--yes]      move the EFI folder to the top of the stick, so a PC can start from it

A stick made on a phone (unzip Unbrick-USB.zip, copy the files across) works inside any running Windows, Mac or Linux
wherever the files are. To START a computer from it, two things must be true:
  1. the stick is FAT32 (or FAT16): PC firmware reads only FAT. exFAT and NTFS work inside Windows and Mac, not for starting.
  2. EFI/BOOT/BOOTX64.EFI is at the top of the stick, not inside the Unbrick-USB folder.
The rest of the files may sit at the top or in a folder: the boot menu finds them by UNBRICK-USB.txt.

Exit codes: 0 ready to start a PC, 1 works only inside a running computer (the reason is printed), 2 couldn't check.
Only the Python 3 standard library.
"""
import hashlib, json, os, platform, plistlib, re, shutil, subprocess, sys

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


def find_efi(root, stick):
    """Where BOOTX64.EFI is: 'top', 'folder' (inside the Unbrick files), or ''. Names on FAT are not case-sensitive."""
    def has(base):
        p = base
        for part in BOOT:
            try: names = {n.lower(): n for n in os.listdir(p)}
            except OSError: return ""
            if part.lower() not in names: return ""
            p = os.path.join(p, names[part.lower()])
        return p
    top = has(root)
    if top: return "top", top
    inner = has(stick) if os.path.realpath(stick) != os.path.realpath(root) else ""
    return ("folder", inner) if inner else ("", "")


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
    elif not where:
        reasons.append("the EFI folder (the start-up files) isn't on the stick")
    res["ready"] = not reasons and fs in ("fat32", "fat")
    res["reasons"] = reasons
    res["fixable"] = where == "folder" and fs in ("fat32", "fat") and not dup
    return res


def explain(res):
    fsw = FS_WORDS.get(res["filesystem"], res["filesystem"] or "a format that couldn't be read")
    say(f"  Stick: {res['drive']} ({fsw})")
    say(f"  Unbrick's files: {'at the top of the stick' if not res['files_in'] else 'in the folder ' + res['files_in']}")
    if res["ready"]:
        say("  Ready: a computer that won't start can start from this stick.")
        return 0
    if not res["reasons"]:
        say("  Probably ready, but the stick's format couldn't be read, so this couldn't be confirmed.")
        return 2
    say("  Works on this computer: yes. Starting a computer that won't start: not yet, because")
    for r in res["reasons"]: say(f"    - {r}.")
    if res.get("own_disk"):
        say("  Fix it: copy Unbrick onto a USB stick (Guide/Phone.md shows how, even from a phone)."); return 1
    if res.get("foreign_efi") or res.get("extra_efi"):
        say("  Fix it: on the stick, delete every EFI folder at the top, then copy Unbrick's files across again.")
        say("  (Or erase the stick as FAT32 first, so only Unbrick is on it.)")
    elif res["fixable"]: say("  Fix it: choose \"Make it start PCs\" (stickcheck.py fix), or move the EFI folder to the top of the stick yourself.")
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
    src = os.path.join(res["stick"], "EFI"); dst = os.path.join(res["drive"], "EFI")
    if os.path.exists(dst):
        say("  There is already an EFI folder at the top of the stick that isn't Unbrick's, so nothing was moved.")
        say("  If that stick is only for Unbrick, delete that EFI folder and run this again."); return 1
    if not yes:
        try: a = input(f"  Move the EFI folder to the top of the stick ({res['drive']})? [y/N] ").strip().lower()
        except EOFError: a = ""
        if a not in ("y", "yes"): say("  Nothing was changed."); return 1
    try: shutil.move(src, dst)
    except OSError:
        say("  The EFI folder couldn't be moved (is the stick locked or full?). Nothing else was changed."); return 1
    after = check(res["stick"])
    if after["ready"]: say("  Done: the EFI folder is at the top. A computer that won't start can now start from this stick."); return 0
    return explain(after)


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
            res = check(stick)
        say(json.dumps(res)); return 0 if res["ready"] else 1
    say("Can this stick start a computer?")
    return fix(res, args["yes"]) if cmd == "fix" else explain(res)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
