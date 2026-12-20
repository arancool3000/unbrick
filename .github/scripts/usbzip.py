#!/usr/bin/env python3
"""Package the drag-and-drop stick as Unbrick-USB.zip, the file people download on their phone.

  python3 usbzip.py prepare STICKDIR [--need-boot]   make the folder safe to copy from a phone onto a FAT32 stick
  python3 usbzip.py zip STICKDIR OUT.zip             zip it with one top folder, Unbrick-USB/
  python3 usbzip.py check OUT.zip [--need-boot]      check a finished zip the way a phone would see it

Why the layout is what it is (Guide/Phone.md has the research):
  * iPhone Files makes a folder when it unzips, and Android phones either unzip next to the zip or into a folder named
    after it. So the zip holds exactly ONE folder, Unbrick-USB/, and people end up with that folder on every phone.
  * A PC only starts from the stick if EFI/BOOT/BOOTX64.EFI is at the TOP of the stick. The steps say "copy what's
    inside the folder"; if someone copies the whole folder instead, moving just the EFI folder to the top fixes it,
    because the boot menu and the Start Here files find the rest by UNBRICK-USB.txt (top level, or one or two folders
    down).
  * Phones can't keep symlinks: Android's unzip writes them out as small text files, and FAT32 can't store them at all.
    A Mac app bundle is full of them, so each *.app is packed into its own zip (macOS unpacks it correctly).
  * FAT32 can't hold a file of 4 GB or more, or names with < > : " \\ | ? *, and Windows can't open paths over 260
    characters.
Only the Python 3 standard library. Messages are plain English; the exit code is 0 (fine), 1 (problems found).
"""
import os, stat, sys, time, zipfile

TOP = "Unbrick-USB"
MARKER = "UNBRICK-USB.txt"
BOOT = "EFI/BOOT/BOOTX64.EFI"
FAT_MAX = (4 << 30) - 1                      # FAT32: largest possible file is 4 GiB minus one byte
PATH_ROOM = 200                              # leaves room for "E:\" and the folder being copied two levels down
BAD_CHARS = set('<>:"\\|?*') | {chr(c) for c in range(32)}
RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}
JUNK = {".DS_Store", "Thumbs.db", "desktop.ini", "__MACOSX", ".Spotlight-V100", ".fseventsd", ".Trashes", "__pycache__"}
STORE = (".zip", ".iso", ".img", ".xz", ".gz", ".bz2", ".7z", ".cvd", ".cld", ".gguf", ".png", ".jpg", ".icns", ".exe",
         ".efi", ".sfs", ".squashfs", ".dmg", ".pkg", ".deb")   # already compressed (or boot files): stored, so phones unzip fast

MARKER_TEXT = """This is an Unbrick repair stick.

If this computer still starts:
  Windows: open Unbrick.exe (or ScanAndFix > Start Here (Windows).bat)
  Mac:     open Unbrick-Mac.zip, then the Unbrick app it unpacks (right-click > Open the first time)
  Linux:   run ScanAndFix/Start Here (Linux and Pi).sh

If this computer won't start:
  Plug the stick in, switch the computer on and press the boot menu key straight away
  (Dell F12, HP F9, Lenovo F12, Asus F8, Acer F12, MSI F11; Surface: hold Volume Down; Intel Mac: hold Option).
  Choose the USB stick.

For the computer to start from the stick, the EFI folder must be at the top of the stick
(next to this file, or moved there if this file is inside a folder). The stick must be FAT32
(called "MS-DOS (FAT)" on an iPhone or Mac). Guide/Phone.md explains it step by step.

This file also tells Unbrick where its files are, so please leave it here.
"""


def say(s=""):
    print(s, flush=True)


def is_junk(name):
    return name in JUNK or name.startswith("._")


def mb(n):
    return f"{max(1, round(n / (1 << 20)))} MB" if n < (1 << 30) else f"{n / (1 << 30):.1f} GB"


# ---------------------------------------------------------------- checks shared by prepare and check

def name_problem(name):
    if any(c in BAD_CHARS for c in name): return "has a character FAT32 sticks can't store (< > : \" \\ | ? *)"
    if name != name.rstrip(" ."): return "ends with a space or a dot, which Windows can't open"
    if name.split(".")[0].upper() in RESERVED: return "uses a name Windows reserves for devices"
    if len(name) > 255: return "has a name longer than 255 characters"
    return ""


def problems_in(entries, need_boot):
    """entries: list of (relative path inside the stick, size, is_link). Returns (problems, warnings)."""
    problems, warnings, seen = [], [], {}
    paths = {p for p, _, _ in entries}
    for p, size, link in entries:
        if link: problems.append(f"{p} is a shortcut (symlink); phones and FAT32 sticks can't keep those")
        if size > FAT_MAX: problems.append(f"{p} is {mb(size)}; FAT32 sticks can't hold a file of 4 GB or more")
        for part in p.split("/"):
            why = name_problem(part)
            if why: problems.append(f"{p} {why}"); break
        if len(f"{TOP}/{TOP}/{p}") > PATH_ROOM:
            problems.append(f"{p} has a path too long for Windows once copied from a phone")
        k = p.lower()
        if k in seen and seen[k] != p: problems.append(f"{p} and {seen[k]} differ only in capital letters; FAT32 treats them as one")
        seen[k] = p
    if MARKER not in paths: problems.append(f"{MARKER} is missing, so the boot menu couldn't find the files")
    if BOOT not in paths:
        (problems if need_boot else warnings).append(
            f"{BOOT} is missing: the stick will work inside a running computer, but a dead computer can't start from it")
    if not any(p.startswith("ScanAndFix/") for p in paths): problems.append("ScanAndFix/ is missing")
    return problems, warnings


def scan_dir(stick):
    out = []
    for d, dirs, files in os.walk(stick, followlinks=False):
        dirs[:] = sorted(x for x in dirs if not is_junk(x))
        rel = os.path.relpath(d, stick).replace(os.sep, "/")
        rel = "" if rel == "." else rel + "/"
        for x in list(dirs):
            if os.path.islink(os.path.join(d, x)): out.append((rel + x, 0, True)); dirs.remove(x)
        for f in sorted(files):
            if is_junk(f): continue
            a = os.path.join(d, f)
            st = os.lstat(a)
            out.append((rel + f, st.st_size, stat.S_ISLNK(st.st_mode)))
    return out


# ---------------------------------------------------------------- prepare

def pack_app(stick, app):
    """Unbrick.app -> Unbrick-Mac.zip (symlinks kept), then the .app folder is removed."""
    base = app[:-4]
    out = os.path.join(stick, f"{base}-Mac.zip" if not base.endswith("-Mac") else f"{base}.zip")
    if os.path.exists(out): out = os.path.join(stick, f"{base}.app.zip")
    root = os.path.join(stick, app)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as z:
        for d, dirs, files in os.walk(root, followlinks=False):
            dirs.sort()
            for n in sorted(dirs + files):
                a = os.path.join(d, n)
                arc = os.path.relpath(a, stick).replace(os.sep, "/")
                st = os.lstat(a)
                if stat.S_ISLNK(st.st_mode):
                    zi = zipfile.ZipInfo(arc, time.localtime(st.st_mtime)[:6])
                    zi.create_system = 3; zi.external_attr = (stat.S_IFLNK | 0o755) << 16
                    z.writestr(zi, os.readlink(a))
                elif stat.S_ISDIR(st.st_mode):
                    if n in dirs: z.write(a, arc + "/")
                else:
                    z.write(a, arc)
    for d, dirs, files in os.walk(root, topdown=False):
        for n in files + dirs:
            a = os.path.join(d, n)
            if os.path.islink(a) or not os.path.isdir(a): os.remove(a)
            else: os.rmdir(a)
    os.rmdir(root)
    return os.path.basename(out)


def cmd_prepare(stick, need_boot):
    if not os.path.isdir(os.path.join(stick, "ScanAndFix")):
        say(f"  {stick} doesn't look like an Unbrick stick folder (no ScanAndFix inside)."); return 1
    for n in sorted(os.listdir(stick)):
        if n.endswith(".app") and os.path.isdir(os.path.join(stick, n)):
            say(f"  Packed {n} into {pack_app(stick, n)} (phones can't copy a Mac app's shortcuts).")
    with open(os.path.join(stick, MARKER), "w", newline="\r\n") as f: f.write(MARKER_TEXT)
    problems, warnings = problems_in(scan_dir(stick), need_boot)
    return report(problems, warnings, "The folder is ready to zip.")


def report(problems, warnings, ok_line):
    for w in warnings: say(f"  Note: {w}.")
    for p in problems[:40]: say(f"  Problem: {p}.")
    if len(problems) > 40: say(f"  ...and {len(problems) - 40} more problems.")
    if problems: return 1
    say(f"  {ok_line}"); return 0


# ---------------------------------------------------------------- zip and check

def cmd_zip(stick, out):
    entries = scan_dir(stick)
    problems, warnings = problems_in(entries, False)
    if problems: return report(problems, warnings, "")
    tmp = out + ".part"
    total = 0
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, allowZip64=True, compresslevel=6, strict_timestamps=False) as z:
        z.write(stick, TOP + "/")
        for d, dirs, files in os.walk(stick):
            dirs[:] = sorted(x for x in dirs if not is_junk(x))
            for n in dirs: z.write(os.path.join(d, n), f"{TOP}/{os.path.relpath(os.path.join(d, n), stick).replace(os.sep, '/')}/")
            for n in sorted(files):
                if is_junk(n): continue
                a = os.path.join(d, n); arc = f"{TOP}/{os.path.relpath(a, stick).replace(os.sep, '/')}"
                kind = zipfile.ZIP_STORED if n.lower().endswith(STORE) else zipfile.ZIP_DEFLATED
                z.write(a, arc, compress_type=kind); total += os.path.getsize(a)
    os.replace(tmp, out)
    size = os.path.getsize(out)
    say(f"  {out}: {mb(size)} to download, {mb(total)} once unzipped ({len(entries)} files).")
    say(f"  A phone needs about {mb(size + total)} free to download and unzip it, and the stick needs {mb(total)}.")
    return 0


def cmd_check(zpath, need_boot):
    try: z = zipfile.ZipFile(zpath)
    except (OSError, zipfile.BadZipFile): say(f"  {zpath} can't be opened as a zip file."); return 1
    with z:
        infos = z.infolist()
    tops = {i.filename.split("/")[0] for i in infos}
    problems = []
    if tops != {TOP}: problems.append(f"the zip must hold exactly one folder, {TOP}/, but its top level is: {', '.join(sorted(tops))}")
    entries = []
    for i in infos:
        if i.is_dir(): continue
        rel = i.filename[len(TOP) + 1:] if i.filename.startswith(TOP + "/") else i.filename
        link = stat.S_ISLNK(i.external_attr >> 16)
        if is_junk(rel.split("/")[-1]) or "__MACOSX/" in i.filename: problems.append(f"{rel} is a computer's junk file")
        entries.append((rel, i.file_size, link))
    more, warnings = problems_in(entries, need_boot)
    problems += more
    unz = sum(s for _, s, _ in entries)
    rc = report(problems, warnings, f"{os.path.basename(zpath)} is phone-safe: {mb(os.path.getsize(zpath))} download, "
                                    f"{mb(unz)} unzipped, {len(entries)} files.")
    return rc


def main(argv):
    need_boot = "--need-boot" in argv
    a = [x for x in argv if not x.startswith("--")]
    try:
        if len(a) == 2 and a[0] == "prepare": return cmd_prepare(a[1], need_boot)
        if len(a) == 3 and a[0] == "zip": return cmd_zip(a[1], a[2])
        if len(a) == 2 and a[0] == "check": return cmd_check(a[1], need_boot)
    except OSError as e:
        say(f"  Couldn't finish: {e.strerror or 'a file could not be read or written'} ({getattr(e, 'filename', '') or 'unknown file'}).")
        return 1
    say(__doc__.split("\n\n")[1]); return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
