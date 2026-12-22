#!/usr/bin/env python3
"""Unbrick safety library: the guard rails every Scan & Fix script shares.

    python3 safety.py precheck [--json] [--no-ask]   battery, updates installing, failing disk
    python3 safety.py undo [--stick DIR] [--json]     make an undo point before any repair
    python3 safety.py names <dir> [--json]            look for disguised or dangerous file names
    python3 safety.py limits [clamscan]               ClamAV options that stop zip bombs (one line)
    python3 safety.py lock <dir>                      make a quarantine folder unable to run anything
    python3 safety.py zip <file> [--json]             check one zip file for zip-bomb tricks

Library (import safety): clamav_limits, clam_hit_kind, safe_walk, name_risks, scan_names, safe_read,
safe_move, safe_delete, precheck, undo_point, lock_quarantine, unlock_quarantine, zip_risks.
Every refusal is a SafetyError whose text is one plain-English line saying what to do next.
Windows, Mac and Linux. Python 3.6+ standard library only.
"""
import os, sys, io, re, json, stat, time, shutil, hashlib, platform, subprocess, tarfile, unicodedata, zipfile
from collections import namedtuple

SYSTEM = platform.system()            # "Windows", "Darwin", "Linux"
HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.path.dirname(HERE)         # the stick (or repo) root: ScanAndFix/..
MiB = 1024 * 1024


class SafetyError(Exception):
    """A refusal. str(e) is one plain-English line that is safe to show to anyone."""


Finding = namedtuple("Finding", "check level message")      # level: ok | warn | stop
Risk = namedtuple("Risk", "code level message")             # level: danger | warn
Item = namedtuple("Item", "path kind depth size")           # kind: file | dir | link | other
Result = namedtuple("Result", "ok message path")


# ---------------------------------------------------------------- helpers

def _run(cmd, timeout=30, env=None):
    """Run a command quietly. Returns (returncode, stdout, stderr); (None, "", "") if it can't run."""
    kw = {}
    if SYSTEM == "Windows":
        kw["creationflags"] = 0x08000000      # CREATE_NO_WINDOW: no console flashing up
    try:
        p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=timeout, env=env, **kw)
        return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
    except (OSError, ValueError, subprocess.SubprocessError):
        return None, "", ""


def _ps(script, timeout=60):
    """Run a PowerShell 5.1 snippet. Returns (returncode, stdout)."""
    rc, out, _ = _run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                       "-Command", script], timeout=timeout)
    return rc, out


def _size(n):
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return ("%d %s" % (n, unit)) if unit == "bytes" else ("%.1f %s" % (n, unit))
        n /= 1024.0


def _is_link(st):
    """True for symlinks and, on Windows, junctions and other reparse points."""
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def printable(text):
    """Text safe to print: invisible, control and right-to-left characters shown as <U+202E> etc."""
    out = []
    for ch in str(text):
        if ch in _BIDI or ch in _INVISIBLE or unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Zl", "Zp"):
            out.append("<U+%04X>" % ord(ch))
        else:
            out.append(ch)
    return "".join(out)


# ---------------------------------------------------------------- (a) ClamAV limits

CLAMAV_LIMITS = [
    ("--max-filesize", "200M"),      # bigger files are not scanned (and reported, see --alert-exceeds-max)
    ("--max-scansize", "400M"),      # most data unpacked from one archive
    ("--max-recursion", "12"),       # archive inside archive inside archive ...
    ("--max-files", "10000"),        # most files inside one archive
    ("--max-scantime", "120000"),    # 2 minutes per file at most
    ("--alert-exceeds-max", "yes"),  # say so when a limit is hit, instead of calling it clean
    ("--heuristic-alerts", "yes"),
]
CLAMAV_OPTIONAL = [                  # only used when the clamscan you pass says it supports them
    ("--follow-dir-symlinks", "0"),
    ("--follow-file-symlinks", "0"),
]


def clamav_limits(clamscan=None, env=None):
    """clamscan arguments for zip-bomb protection, as a list like ["--max-filesize=200M", ...].
    Pass the clamscan you will run to drop any option an old version doesn't know (a bad option
    would stop the whole scan) and to add the never-follow-symlinks options."""
    opts = list(CLAMAV_LIMITS)
    if clamscan:
        rc, out, err = _run([clamscan, "--help"], timeout=30, env=env)
        known = set(re.findall(r"--([a-z0-9][a-z0-9-]*)", out + err))
        if known:
            opts = [o for o in CLAMAV_LIMITS + CLAMAV_OPTIONAL if o[0][2:] in known]
    return ["%s=%s" % o for o in opts]


def clam_hit_kind(signature):
    """What a clamscan 'FOUND' line means.
    'too_big'  - a big ordinary file that was skipped (Heuristics.Limits.Exceeded.MaxFileSize): not a virus.
    'limit'    - an archive that hit a limit (too much data, too deep, too many files, too slow): possibly a
                 zip bomb. Don't quarantine on this alone; zip_risks() gives a verdict for zip files.
    'virus'    - anything else: a real detection."""
    s = signature or ""
    if "Limits.Exceeded" in s or "Heuristics.Limits" in s:
        return "too_big" if "MaxFileSize" in s else "limit"
    return "virus"


# ---------------------------------------------------------------- (b) safe_walk

class safe_walk(object):
    """Walk a folder without ever following symlinks, junctions or loops.
        w = safe_walk(root, max_depth=40, max_entries=500000, seconds=600)
        for item in w: ...        # Item(path, kind, depth, size); kind is file, dir, link or other
        for path in safe_walk(root).files(): ...
    Afterwards: w.stopped is None, "entries" or "time"; w.too_deep, w.links, w.unreadable are counts.
    same_device=True stays on the starting drive. skip is a list of folders not to enter.
    The root itself is not followed if it is a symlink."""

    def __init__(self, root, max_depth=40, max_entries=500000, seconds=600, same_device=False, skip=()):
        self.root = os.path.abspath(root)
        self.max_depth, self.max_entries, self.seconds = max_depth, max_entries, seconds
        self.same_device = same_device
        self.skip = set(os.path.normcase(os.path.abspath(s)) for s in skip)
        self.stopped = None
        self.count = self.too_deep = self.links = self.unreadable = 0

    def files(self):
        for it in self:
            if it.kind == "file":
                yield it.path

    def __iter__(self):
        deadline = time.monotonic() + self.seconds
        try:
            st = os.lstat(self.root)
        except OSError:
            self.unreadable += 1
            return
        if _is_link(st):
            self.links += 1
            yield Item(self.root, "link", 0, st.st_size)
            return
        if not stat.S_ISDIR(st.st_mode):
            yield Item(self.root, "file" if stat.S_ISREG(st.st_mode) else "other", 0, st.st_size)
            return
        root_dev = st.st_dev
        seen = set([(st.st_dev, st.st_ino)]) if st.st_ino else set()
        stack = [(self.root, 0)]
        while stack:
            folder, depth = stack.pop()
            try:
                it = os.scandir(folder)
            except OSError:
                self.unreadable += 1
                continue
            with it:
                for e in it:
                    if time.monotonic() > deadline:
                        self.stopped = "time"
                        return
                    self.count += 1
                    if self.count > self.max_entries:
                        self.stopped = "entries"
                        return
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        self.unreadable += 1
                        continue
                    if _is_link(st):
                        kind = "link"
                        self.links += 1
                    elif stat.S_ISDIR(st.st_mode):
                        kind = "dir"
                    elif stat.S_ISREG(st.st_mode):
                        kind = "file"
                    else:
                        kind = "other"
                    yield Item(e.path, kind, depth + 1, st.st_size)
                    if kind != "dir" or os.path.normcase(e.path) in self.skip:
                        continue
                    if depth + 1 >= self.max_depth:
                        self.too_deep += 1
                        continue
                    if self.same_device and st.st_dev and st.st_dev != root_dev:
                        continue
                    if st.st_ino:              # Windows scandir gives no inode numbers; junctions are links anyway
                        key = (st.st_dev, st.st_ino)
                        if key in seen:
                            continue
                        seen.add(key)
                    stack.append((e.path, depth + 1))


# ---------------------------------------------------------------- (c) name_risks

_BIDI = set("‪‫‬‭‮⁦⁧⁨⁩‎‏؜")
_INVISIBLE = set("​‌‍⁠⁡⁢⁣⁤﻿­᠎ㅤᅟᅠ⠀")
EXEC_EXT = set("""exe scr com pif bat cmd vbs vbe js jse wsf wsh hta msi msp msc cpl lnk url scf reg inf ps1 psm1
    jar dll sys iso img vhd vhdx app command tool pkg dmg scpt applescript workflow terminal sh bash zsh csh
    run bin desktop apk appimage elf py pyw pl rb""".split())
DOC_EXT = set("""pdf doc docx docm xls xlsx xlsm ppt pptx odt ods odp rtf txt csv md jpg jpeg png gif bmp heic
    webp tif tiff svg mp3 mp4 m4a mov avi mkv wav flac zip rar 7z gz html htm eml msg pages numbers key""".split())
_CONFUSABLE = {   # letters from other alphabets that look exactly like Latin ones
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x",
    "і": "i", "ј": "j", "ѕ": "s", "ԁ": "d", "ԛ": "q", "ԝ": "w", "к": "k",
    "м": "m", "н": "h", "т": "t", "в": "b", "һ": "h", "ӏ": "l", "ѵ": "v",
    "ο": "o", "α": "a", "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ρ": "p",
    "τ": "t", "υ": "u", "χ": "x", "ɑ": "a", "ɡ": "g", "ո": "n", "ս": "u",
}
_LOOKALIKE_SCRIPTS = set(["CYRILLIC", "GREEK", "ARMENIAN", "CHEROKEE", "COPTIC"])
_RESERVED = set(["con", "prn", "aux", "nul"] + ["com%d" % i for i in range(1, 10)] + ["lpt%d" % i for i in range(1, 10)])


def _script(ch):
    name = unicodedata.name(ch, "")
    if name.startswith("FULLWIDTH LATIN") or name.startswith("MATHEMATICAL"):
        return "LOOKALIKE"
    return name.split(" ")[0] if name else ""


def _skeleton(text):
    return "".join(_CONFUSABLE.get(c, c) for c in unicodedata.normalize("NFKC", text)).lower()


def name_risks(path, member=False, full_path=None):
    """Dangerous tricks in a file name. Returns a list of Risk(code, level, message), empty if none.
    member=True for names that came from inside an archive or a download (relative names expected):
    then absolute paths and drive letters also count as escaping the folder. full_path, if given, is used
    for the too-long-path check (so a relative name can be checked against where it really is)."""
    p = os.fsdecode(path) if isinstance(path, bytes) else str(path or "")
    risks = []
    add = lambda code, level, msg: risks.append(Risk(code, level, msg))
    parts = re.split(r"[\\/]+", p)
    base = parts[-1] if parts[-1] else (parts[-2] if len(parts) > 1 else "")

    if ".." in parts or (member and (p.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", p) or "\x00" in p)):
        add("traversal", "danger", "Name tries to escape its folder (../ or a full path): never unpack it as-is.")
    bidi = sorted(set(c for c in p if c in _BIDI))
    if bidi:
        add("bidi", "danger", "Name contains a hidden backwards-text character (%s), used to disguise a program as a "
            "document. Don't open it." % ", ".join("U+%04X" % ord(c) for c in bidi))
    if any(c in _INVISIBLE for c in p):
        add("invisible", "warn", "Name contains invisible characters; it may be pretending to be another file.")
    if any(unicodedata.category(c) == "Cc" for c in p):
        add("control", "warn", "Name contains control characters (such as a line break) that confuse scripts and lists.")

    dotted = base.split(".")
    ext = dotted[-1].strip().lower() if len(dotted) > 1 else ""
    if len(dotted) >= 3 and ext in EXEC_EXT and dotted[-2].strip().lower() in DOC_EXT:
        add("double_ext", "danger", "Name has a fake ending (.%s.%s): it is really a program, not a %s."
            % (dotted[-2].strip(), dotted[-1].strip(), dotted[-2].strip()))
    elif len(dotted) >= 2 and ext in EXEC_EXT and re.search(r"[ \t　_]{6,}\.[^.]*$", base):
        add("padding", "danger", "Name is padded with spaces to push its real ending (.%s) out of view." % ext)
    skel = _skeleton(base).split(".")
    if len(skel) > 1 and skel[-1].strip() in EXEC_EXT and skel[-1].strip() != ext:
        add("lookalike_ext", "danger", "Name ends in letters from another alphabet that look like .%s."
            % skel[-1].strip())

    mixed = lookalike = False
    for token in re.split(r"[\W\d_]+", base):
        scripts = set(_script(c) for c in token if c.isalpha())
        if "LATIN" in scripts and scripts & _LOOKALIKE_SCRIPTS:
            mixed = True
        if "LOOKALIKE" in scripts:
            lookalike = True
    if mixed:
        add("mixed_script", "warn", "Name mixes look-alike letters from different alphabets (like Cyrillic 'a' in "
            "a Latin word), a trick used to imitate trusted names.")
    if lookalike:
        add("lookalike", "warn", "Name uses decorative look-alike letters (full-width or maths letters).")

    if len(base) > 200 or len(base.encode("utf-8", "surrogatepass")) > 255:
        add("long_name", "warn", "Name is extremely long (%d characters); many programs can't open or delete it." % len(base))
    full = str(full_path or p)
    if len(full) > (259 if SYSTEM == "Windows" else 1000):
        add("long_path", "warn", "Full path is extremely long (%d characters); some programs can't reach it." % len(full))
    if base.split(".")[0].strip().lower() in _RESERVED:
        add("reserved", "warn", "Name is reserved on Windows (%s); Windows can't open or delete it normally."
            % base.split(".")[0])
    if base and base != base.rstrip(" ."):
        add("trailing", "warn", "Name ends in a space or dot, which Windows hides and can't handle normally.")
    if base.startswith("-"):
        add("dash", "warn", "Name starts with a dash, which command-line tools can mistake for an option.")
    return risks


def scan_names(root, **walk_args):
    """Check every name under root. Returns (findings, walk) where findings is [(path, [Risk...]), ...]."""
    w = safe_walk(root, **walk_args)
    found = []
    for it in w:
        r = name_risks(os.path.relpath(it.path, w.root), full_path=it.path)
        if r:
            found.append((it.path, r))
    return found, w


# ---------------------------------------------------------------- (d) safe_read

def _hole_bytes(fd, size):
    """How many bytes of an open file are holes (never written). None if the system can't tell."""
    if not hasattr(os, "SEEK_DATA") or size <= 0:
        return None
    holes, pos = 0, 0
    try:
        for _ in range(100000):
            try:
                data = os.lseek(fd, pos, os.SEEK_DATA)
            except OSError as e:
                if e.errno == 6:          # ENXIO: nothing but a hole from here to the end
                    holes += size - pos
                    break
                return None
            holes += data - pos
            pos = os.lseek(fd, data, os.SEEK_HOLE)
            if pos >= size:
                break
        return holes
    finally:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
        except OSError:
            pass


def is_sparse(fd, st):
    """True if an open file is mostly empty space: it claims a size it doesn't really take up."""
    if st.st_size < MiB:
        return False
    holes = _hole_bytes(fd, st.st_size)
    if holes is not None:
        return holes > st.st_size // 2
    blocks = getattr(st, "st_blocks", None)
    if blocks is None or getattr(st, "st_flags", 0) & 0x20:     # UF_COMPRESSED: small on disk, but real
        return False
    return blocks * 512 < st.st_size // 8


def _open_no_follow(path):
    """Open a regular file for reading without following a symlink at its end. Returns (fd, stat)."""
    try:
        lst = os.lstat(path)
    except OSError:
        raise SafetyError("Can't find or open %s; check it still exists." % printable(os.path.basename(path)))
    if _is_link(lst):
        raise SafetyError("%s is a shortcut (symlink) to somewhere else, so it was left alone." % printable(os.path.basename(path)))
    if not stat.S_ISREG(lst.st_mode):       # never open devices: opening some (tape, watchdog) changes things
        raise SafetyError("%s is not an ordinary file (a device, pipe or folder), so it wasn't read."
                          % printable(os.path.basename(path)))
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) \
        | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOCTTY", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        raise SafetyError("Can't open %s (no permission, or it changed); skip it or run as administrator."
                          % printable(os.path.basename(path)))
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        raise SafetyError("%s is not an ordinary file (a device, pipe or folder), so it wasn't read."
                          % printable(os.path.basename(path)))
    return fd, st


def safe_read(path, max_bytes=50 * MiB):
    """Read a whole file, but refuse symlinks, devices, pipes, files over max_bytes and sparse files that
    pretend to be huge. Returns bytes; raises SafetyError with a plain message otherwise."""
    fd, st = _open_no_follow(path)
    name = printable(os.path.basename(path))
    try:
        if st.st_size > max_bytes:
            raise SafetyError("%s is %s, more than the %s limit; it was skipped." % (name, _size(st.st_size), _size(max_bytes)))
        if is_sparse(fd, st):
            raise SafetyError("%s claims to be %s but is mostly empty space (a fake-huge file); it was skipped."
                              % (name, _size(st.st_size)))
        chunks, got = [], 0
        while got <= max_bytes:
            try:
                b = os.read(fd, min(MiB, max_bytes + 1 - got))
            except BlockingIOError:
                break
            if not b:
                break
            chunks.append(b)
            got += len(b)
        if got > max_bytes:
            raise SafetyError("%s kept growing while it was read; it was skipped." % name)
        return b"".join(chunks)
    finally:
        os.close(fd)


# ---------------------------------------------------------------- (e) safe_move / safe_delete

def _roots(roots):
    if roots is None or isinstance(roots, (str, bytes)) or hasattr(roots, "__fspath__"):
        roots = [roots]
    out = [os.path.realpath(os.path.abspath(r)) for r in roots if r]
    if not out:
        raise SafetyError("No safe folder was given, so nothing was changed.")
    return out


def _inside(path, roots):
    real = os.path.normcase(os.path.realpath(path))
    for r in roots:
        r = os.path.normcase(r)
        try:
            if os.path.commonpath([real, r]) == r:
                return True
        except ValueError:            # different drives on Windows
            pass
    return False


def _check_target(path, roots, what):
    """The path itself must not be a link; its real parent must be inside one of the roots."""
    path = os.path.abspath(path)
    name = printable(os.path.basename(path))
    try:
        st = os.lstat(path)
    except OSError:
        raise SafetyError("Can't find %s any more; nothing was %s." % (name, what))
    if _is_link(st):
        raise SafetyError("%s is a shortcut (symlink) to somewhere else, so it was not %s." % (name, what))
    if not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)):
        raise SafetyError("%s is not an ordinary file or folder, so it was not %s." % (name, what))
    parent = os.path.dirname(path)
    if not _inside(parent, roots) or not _inside(path, roots):
        raise SafetyError("%s is outside the folder Unbrick is allowed to change, so it was not %s." % (name, what))
    real = os.path.normcase(os.path.realpath(path))
    if real in [os.path.normcase(r) for r in roots] or os.path.ismount(path):
        raise SafetyError("%s is a whole folder Unbrick was told to look after, so it was not %s." % (name, what))
    return path, st


def _same_tree(a, b):
    """Every file under a has an identical copy under b, and all of a could be looked at."""
    w = safe_walk(a, max_depth=10 ** 4, seconds=24 * 3600, max_entries=10 ** 8)
    for it in w:
        twin = os.path.join(b, os.path.relpath(it.path, a))
        try:
            if it.kind == "file" and (os.lstat(twin).st_size != it.size or _sha256(it.path) != _sha256(twin)):
                return False
            if it.kind != "file" and not os.path.lexists(twin):
                return False
        except (OSError, SafetyError):
            return False
    return not (w.stopped or w.too_deep or w.unreadable)


def _sha256(path):
    h = hashlib.sha256()
    fd, _ = _open_no_follow(path)
    with os.fdopen(fd, "rb") as f:
        for b in iter(lambda: f.read(MiB), b""):
            h.update(b)
    return h.hexdigest()


def safe_move(src, dst, root, dst_root=None):
    """Move a file or folder from inside root to dst inside dst_root (default: root).
    Refuses symlinks, anything outside the allowed folders, and overwriting. Across drives it copies,
    checks the copy, and only then removes the original. Returns the new path."""
    roots = _roots(root)
    droots = _roots(dst_root) if dst_root else roots
    src, st = _check_target(src, roots, "moved")
    dst = os.path.abspath(dst)
    if os.path.lexists(dst):
        raise SafetyError("Something called %s is already there, so nothing was moved; pick another name."
                          % printable(os.path.basename(dst)))
    if not os.path.isdir(os.path.dirname(dst)) or not _inside(os.path.dirname(dst), droots):
        raise SafetyError("The destination is outside the folder Unbrick is allowed to use, so nothing was moved.")
    try:
        os.rename(src, dst)
        return dst
    except OSError as e:
        if e.errno != 18 and getattr(e, "winerror", None) != 17:     # EXDEV / ERROR_NOT_SAME_DEVICE
            raise SafetyError("Couldn't move %s (in use or no permission); close programs using it and try again."
                              % printable(os.path.basename(src)))
    try:
        if stat.S_ISDIR(st.st_mode):
            shutil.copytree(src, dst, symlinks=True)
            if not _same_tree(src, dst):
                raise OSError("copy differs")
        else:
            shutil.copy2(src, dst, follow_symlinks=False)
            if _sha256(src) != _sha256(dst):
                raise OSError("copy differs")
    except (OSError, shutil.Error, SafetyError):
        try:                                  # our own unfinished copy: it fills the drive and blocks a second try
            shutil.rmtree(dst) if os.path.isdir(dst) and not os.path.islink(dst) else os.unlink(dst)
        except OSError:
            pass
        raise SafetyError("Couldn't finish moving %s to the other drive; the original was kept. Check free space."
                          % printable(os.path.basename(src)))
    try:
        shutil.rmtree(src) if stat.S_ISDIR(st.st_mode) else os.unlink(src)
    except OSError:
        raise SafetyError("%s was copied to the other drive, but the original couldn't be fully removed (in use or no "
                          "permission). The complete copy is in %s." % (printable(os.path.basename(src)), printable(dst)))
    return dst


def safe_delete(path, root, confirmed=False, trash=None):
    """Delete a file or folder inside root, only after the person said yes (confirmed=True).
    Refuses symlinks and anything outside root. With trash=<folder> it moves it there instead (undoable)."""
    if confirmed is not True:                # a real yes only: not "no", 1, or any other truthy value
        raise SafetyError("Nothing was deleted: ask the person first, and only delete after they say yes.")
    roots = _roots(root)
    path, st = _check_target(path, roots, "deleted")
    if trash:
        os.makedirs(trash, exist_ok=True)
        dest = os.path.join(trash, "%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), os.path.basename(path)))
        return safe_move(path, dest, roots, dst_root=trash)
    try:
        if stat.S_ISDIR(st.st_mode):
            shutil.rmtree(path)       # never follows links inside; uses fd-based removal where available
        elif os.unlink in getattr(os, "supports_dir_fd", set()) and hasattr(os, "O_DIRECTORY"):
            parent, name = os.path.split(path)
            dfd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0))
            try:
                pst, rst = os.fstat(dfd), os.stat(os.path.realpath(parent))
                if (pst.st_dev, pst.st_ino) != (rst.st_dev, rst.st_ino) or \
                        _is_link(os.stat(name, dir_fd=dfd, follow_symlinks=False)):
                    raise OSError("changed underneath")
                os.unlink(name, dir_fd=dfd)
            finally:
                os.close(dfd)
        else:
            os.unlink(path)
    except OSError:
        raise SafetyError("Couldn't delete %s (in use, changed, or no permission); close programs using it and try again."
                          % printable(os.path.basename(path)))
    return path


# ---------------------------------------------------------------- (f) precheck

def parse_pmset(text):
    """pmset -g batt -> (percent or None, on_power)."""
    on_ac = "AC Power" in text
    m = re.search(r"(\d{1,3})%;\s*([A-Za-z ]+)", text)
    if not m:
        return None, on_ac
    state = m.group(2).strip().lower()
    return int(m.group(1)), on_ac or state in ("charging", "charged", "ac attached", "finishing charge")


def linux_battery(base="/sys/class/power_supply"):
    """-> (percent or None, on_power) from /sys."""
    caps, on_ac = [], False
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return None, False

    def rd(d, f):
        try:
            with open(os.path.join(base, d, f)) as fh:
                return fh.read().strip()
        except (OSError, UnicodeDecodeError):
            return ""
    for d in names:
        kind = rd(d, "type")
        if kind == "Battery" and rd(d, "scope") != "Device":       # skip mouse/keyboard batteries
            cap = rd(d, "capacity")
            if cap.isdigit():
                caps.append(int(cap))
            if rd(d, "status") in ("Charging", "Full"):
                on_ac = True
        elif kind in ("Mains", "USB", "USB_C", "USB_PD") and rd(d, "online") == "1":
            on_ac = True
    return (sum(caps) // len(caps) if caps else None), on_ac


def parse_win_precheck(text):
    """Output of the Windows PowerShell probe -> dict."""
    d = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            d[k.strip().upper()] = v.strip()
    return d


_WIN_PROBE = r"""
$ErrorActionPreference='SilentlyContinue'
$b=@(Get-CimInstance Win32_Battery)
if($b.Count){ "BATT=$($b[0].EstimatedChargeRemaining)|$($b[0].BatteryStatus)" }
"PROC=" + ((@(Get-Process -Name TrustedInstaller,TiWorker,wuauclt,MoUsoCoreWorker,UsoClient | Select-Object -ExpandProperty Name) | Sort-Object -Unique) -join ',')
if((Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired') -or (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending')){ 'REBOOT=1' }
$n=(Get-Partition -DriveLetter ($env:SystemDrive.Trim(':'))).DiskNumber
if($n -ne $null){
  $h=(Get-PhysicalDisk | Where-Object { $_.DeviceId -eq "$n" }).HealthStatus
  $e=@(Get-WinEvent -FilterHashtable @{LogName='System';ProviderName='disk';Id=7,51,153;StartTime=(Get-Date).AddDays(-14)} | Where-Object { $_.Message -match "Harddisk$n\\" }).Count
  $p=@(Get-CimInstance -Namespace root\wmi -ClassName MSStorageDriver_FailurePredictStatus | Where-Object { $_.PredictFailure }).Count
  "DISK=$h|$e|$p"
}
"""


def battery_finding(pct, on_ac):
    if pct is None:
        return Finding("battery", "ok", "No battery found (desktop computer or on mains power).")
    if pct < 20 and not on_ac:
        return Finding("battery", "warn", "Battery is at %d%%. Plug in the charger before repairs start, so a "
                       "repair can't be cut off halfway." % pct)
    return Finding("battery", "ok", "Battery is at %d%%%s." % (pct, " and charging" if on_ac else ""))


def parse_proc_locks(text):
    """/proc/locks -> set of (major, minor, inode) currently locked."""
    held = set()
    for line in text.splitlines():
        m = re.search(r"\s([0-9a-f]+):([0-9a-f]+):(\d+)\s", line)
        if m:
            held.add((int(m.group(1), 16), int(m.group(2), 16), int(m.group(3))))
    return held


LINUX_LOCKS = {"/var/lib/dpkg/lock-frontend": "dpkg", "/var/lib/dpkg/lock": "dpkg", "/var/lib/apt/lists/lock": "apt",
               "/var/cache/apt/archives/lock": "apt", "/var/lib/rpm/.rpm.lock": "rpm"}
LINUX_UPDATERS = set(["apt", "apt-get", "aptitude", "dpkg", "dnf", "yum", "rpm", "pacman", "zypper", "apk"])


_CHANGING = set("""install reinstall upgrade dist-upgrade full-upgrade dselect-upgrade remove purge autoremove autopurge
    update erase up in rm dup add del downgrade -i --install --unpack --configure -r --remove -P --purge -U --upgrade
    -F --freshen -e --erase""".split())


def _changes_software(args):
    """True if a package tool's arguments install, remove or update something."""
    return any(a in _CHANGING or re.match(r"^-[SUR][a-z]*$", a) for a in args)


def linux_updates(proc="/proc", locks=LINUX_LOCKS):
    """Names of package tools running or holding their locks right now."""
    busy = set()
    try:
        pids = [p for p in os.listdir(proc) if p.isdigit()]
    except OSError:
        pids = []
    for pid in pids:
        try:
            with open(os.path.join(proc, pid, "comm")) as f:
                comm = f.read().strip()
        except (OSError, UnicodeDecodeError):
            continue
        if comm not in LINUX_UPDATERS and comm != "unattended-upgr":
            continue
        try:
            with open(os.path.join(proc, pid, "cmdline"), "rb") as f:
                argv = [x for x in f.read().decode("utf-8", "replace").split("\x00") if x]
        except OSError:
            continue
        if comm == "unattended-upgr":       # the always-running shutdown helper shares this short name
            if any(os.path.basename(x) == "unattended-upgrade" for x in argv):
                busy.add("unattended-upgrade")
        elif _changes_software(argv[1:]):   # not 'apt-get download', 'dpkg --print-architecture', 'rpm -q' ...
            busy.add(comm)
    try:
        with open(os.path.join(proc, "locks")) as f:
            held = parse_proc_locks(f.read())
    except OSError:
        held = set()
    for lk, label in sorted(locks.items()):
        try:
            st = os.stat(lk)
        except OSError:
            continue
        if (os.major(st.st_dev), os.minor(st.st_dev), st.st_ino) in held:
            busy.add(label)
    if os.path.exists("/var/lib/pacman/db.lck"):
        busy.add("pacman")
    return sorted(busy)


def mac_updates(ps_text):
    """ps -axo command output -> names of macOS installers that are running."""
    busy = set()
    for line in ps_text.splitlines():
        argv0 = line.strip().split(" ")[0]
        base = argv0.rsplit("/", 1)[-1]
        if base in ("softwareupdate", "installer", "startosinstall", "osinstallersetupd"):
            busy.add(base)
    return sorted(busy)


def smart_level(rc):
    """smartctl exit status -> 'stop', 'warn', 'ok' or None (couldn't check)."""
    if rc is None or rc & 0b11:              # bits 0-1: bad command line / couldn't open the disk
        return None
    if rc & 0b11000:                          # bit 3: DISK FAILING; bit 4: pre-fail attribute at threshold
        return "stop"
    if rc & 0b11100000:                       # bits 5-7: past problems, errors in the logs
        return "warn"
    return "ok"


_IO_ERR = re.compile(r"I/O error|critical medium error|Medium Error|Unrecovered read error|UNC\b|"
                     r"failed command: (READ|WRITE)|blk_update_request: (I/O|critical)|end_request: I/O error|"
                     r"mmc\d+: (Timeout|error)|nvme\d+: .*(I/O \d+ QID|controller is down)", re.I)


def count_io_errors(text, disk=None):
    """Kernel log lines that report disk read/write errors; only those mentioning disk, if given."""
    n = 0
    for line in text.splitlines():
        if not _IO_ERR.search(line) or re.search(r"\b(loop\d+|sr\d+|fd\d+|zram\d+)\b", line):
            continue
        if disk and disk not in line and not (disk.startswith("sd") and re.search(r"\bata\d+", line)):
            continue
        n += 1
    return n


def _linux_root_disk():
    rc, out, _ = _run(["findmnt", "-no", "SOURCE", "/"], timeout=10)
    dev = out.strip()
    if not dev.startswith("/dev/"):
        return None
    rc, out, _ = _run(["lsblk", "-no", "PKNAME", dev], timeout=10)
    return (out.strip().splitlines() or [""])[0] or os.path.basename(dev)


DISK_STOP = "Copy your important files off first, before any repair."


def _disk_findings_linux():
    disk = _linux_root_disk()
    smartctl = shutil.which("smartctl")
    if smartctl and disk and not disk.startswith(("mmcblk", "zram", "loop")):
        rc, out, _ = _run([smartctl, "-H", "/dev/" + disk], timeout=60)
        lvl = smart_level(rc)
        if lvl == "stop":
            return [Finding("disk", "stop", "The main disk reports it is failing. " + DISK_STOP)]
        if lvl == "warn":
            return [Finding("disk", "warn", "The main disk has logged errors in the past. Back up your files soon.")]
    rc, out, _ = _run(["dmesg", "--level=err,crit,alert,emerg"], timeout=20)
    if rc != 0:
        rc, out, _ = _run(["journalctl", "-k", "-b", "-p", "3", "-q", "--no-pager"], timeout=30)
    if rc != 0 or not (out.strip() or getattr(os, "geteuid", lambda: 0)() == 0):
        return [Finding("disk", "ok", "Disk health couldn't be checked (needs administrator rights).")]
    n = count_io_errors(out, disk)
    if n:
        return [Finding("disk", "stop", "The disk has had %d read/write error%s since it was switched on. %s"
                        % (n, "" if n == 1 else "s", DISK_STOP))]
    return [Finding("disk", "ok", "No disk errors found.")]


def precheck():
    """Is it safe to start repairs now? Returns a list of Finding(check, level, message), level ok/warn/stop."""
    found = []
    if SYSTEM == "Darwin":
        rc, out, _ = _run(["/usr/bin/pmset", "-g", "batt"], timeout=10)
        found.append(battery_finding(*parse_pmset(out)) if rc == 0 else
                     Finding("battery", "ok", "Battery level couldn't be checked; keep the charger plugged in."))
        rc, out, _ = _run(["/bin/ps", "-axo", "command"], timeout=10)
        busy = mac_updates(out)
        found.append(Finding("updates", "warn", "A macOS update or installer is running (%s). Let it finish first, "
                             "then run Unbrick again." % ", ".join(busy)) if busy else
                     Finding("updates", "ok", "No updates are installing." if rc == 0 else
                             "Couldn't check for updates installing; make sure none is running."))
        rc, out, _ = _run(["/usr/sbin/diskutil", "info", "/"], timeout=20)
        m = re.search(r"SMART Status:\s*(.+)", out)
        smart = m.group(1).strip() if m else ""
        if smart.lower().startswith("failing"):
            found.append(Finding("disk", "stop", "The Mac's disk reports it is failing. " + DISK_STOP))
        else:
            found.append(Finding("disk", "ok", "Disk health: %s." % (smart or "not reported")))
    elif SYSTEM == "Windows":
        rc, out = _ps(_WIN_PROBE, timeout=90)
        d = parse_win_precheck(out)
        found.extend(windows_findings(d))
    else:
        found.append(battery_finding(*linux_battery()))
        busy = linux_updates()
        found.append(Finding("updates", "stop", "Software is being installed right now (%s). Wait for it to finish, "
                             "then run Unbrick again." % ", ".join(busy)) if busy else
                     Finding("updates", "ok", "No updates are installing."))
        found.extend(_disk_findings_linux())
    return found


def windows_findings(d):
    """Findings from the parsed Windows probe (see parse_win_precheck)."""
    found = []
    pct, on_ac = None, False
    if d.get("BATT"):
        a, _, b = d["BATT"].partition("|")
        pct = int(a) if a.isdigit() else None
        on_ac = b.strip() not in ("1", "4", "5")     # 1 discharging, 4 low, 5 critical
    found.append(battery_finding(pct, on_ac))
    procs = [p for p in d.get("PROC", "").split(",") if p]
    if "TiWorker" in procs:
        found.append(Finding("updates", "stop", "Windows is installing updates right now. Wait until it finishes "
                             "(restart if it seems stuck for over an hour), then run Unbrick again."))
    elif procs:
        found.append(Finding("updates", "warn", "Windows Update is busy (%s). Repairs may be slow or wait for it."
                             % ", ".join(procs)))
    if d.get("REBOOT") == "1":
        found.append(Finding("updates", "warn", "Windows is waiting to restart to finish updates. Restart first, "
                             "then run Unbrick again."))
    if not procs and d.get("REBOOT") != "1":
        found.append(Finding("updates", "ok", "No updates are installing."))
    if "DISK" in d:
        health, _, rest = d["DISK"].partition("|")
        events, _, predict = rest.partition("|")
        events = int(events) if events.strip().isdigit() else 0
        predict = int(predict) if predict.strip().isdigit() else 0
        if predict or health.strip().lower() == "unhealthy":
            found.append(Finding("disk", "stop", "Windows reports the main disk is failing. " + DISK_STOP))
        elif events or health.strip().lower() == "warning":
            found.append(Finding("disk", "stop", "The main disk logged %s read/write error%s in the last two weeks. %s"
                                 % (events or "some", "" if events == 1 else "s", DISK_STOP)))
        else:
            found.append(Finding("disk", "ok", "Disk health: %s." % (health.strip() or "not reported")))
    else:
        found.append(Finding("disk", "ok", "Disk health couldn't be checked (needs administrator rights)."))
    return found


def worst(findings):
    order = {"ok": 0, "warn": 1, "stop": 2}
    return max([f.level for f in findings] or ["ok"], key=lambda l: order.get(l, 0))


# ---------------------------------------------------------------- (g) undo_point

LINUX_SECRET_PATTERNS = [r"^etc/(g?shadow|security/opasswd)", r"^etc/ssh/ssh_host_.*_key$", r"^etc/ssl/private/",
                         r"^etc/NetworkManager/system-connections/", r"^etc/wpa_supplicant/", r"\.key$", r"\.pem$",
                         r"^etc/sudoers", r"^etc/krb5\.keytab", r"^etc/.*(secret|token|credentials)", r"^etc/pki/.*private",
                         r"^etc/netplan/", r"^etc/wireguard/", r"^etc/openvpn/", r"^etc/ppp/", r"^etc/iwd/",
                         r"^etc/mysql/debian\.cnf$", r"^etc/postfix/sasl", r"^etc/letsencrypt/", r"^etc/ssh/.*_key$",
                         r"\.(keytab|p12|pfx|jks|kdbx|psk)$", r"^etc/cloud/", r"^etc/smbcredentials", r"^etc/davfs2/secrets"]


def linux_undo(dest_root, etc="/etc", run=_run):
    """Save the package list and the settings folder (/etc) into dest_root/Undo/<time>/.
    Passwords, private keys and Wi-Fi keys are left out. Returns Result."""
    try:
        if shutil.disk_usage(dest_root).free < 200 * MiB:
            return Result(False, "The stick is too full to save an undo point; free up 200 MB on it.", None)
    except OSError:
        return Result(False, "Can't write to the stick; check it is plugged in and not read-only.", None)
    stamp = os.path.join(dest_root, "Undo", time.strftime("%Y%m%d-%H%M%S"))
    dest = None
    for n in range(1, 50):                   # two undo points in the same second get -2, -3 ...
        try:
            os.makedirs(stamp if n == 1 else "%s-%d" % (stamp, n))
            dest = stamp if n == 1 else "%s-%d" % (stamp, n)
            break
        except FileExistsError:
            continue
        except OSError:
            break
    if not dest:
        return Result(False, "Can't write to the stick; check it is plugged in and not read-only.", None)
    saved = []
    for name, cmd in (("dpkg-selections.txt", ["dpkg", "--get-selections"]), ("apt-manual.txt", ["apt-mark", "showmanual"]),
                      ("rpm-packages.txt", ["rpm", "-qa"]), ("pacman-explicit.txt", ["pacman", "-Qqe"])):
        if not shutil.which(cmd[0]) and run is _run:
            continue
        rc, out, _ = run(cmd, timeout=120)
        if rc == 0 and out.strip():
            try:
                with open(os.path.join(dest, name), "w") as f:
                    f.write(out)
                saved.append(name)
            except OSError:
                return Result(False, "Couldn't save the package list to the stick; check free space.", dest)
    secret = re.compile("|".join(LINUX_SECRET_PATTERNS))
    skipped = missed = files = 0
    etc = os.path.abspath(etc)
    try:
        with tarfile.open(os.path.join(dest, "etc.tar.gz"), "w:gz") as tar:
            w = safe_walk(etc, max_entries=200000, seconds=600)
            for it in [Item(etc, "dir", 0, 0)] + list(w):
                rel = os.path.relpath(it.path, etc)
                arc = "etc" if rel == "." else "etc/" + rel.replace(os.sep, "/")
                if secret.search(arc):
                    skipped += 1
                    continue
                try:                      # read each file first: one that can't be read must not damage the archive
                    ti = tar.gettarinfo(it.path, arcname=arc)
                    if ti is None:
                        continue
                    data = b""
                    if it.kind == "file":
                        ti.type, ti.linkname = tarfile.REGTYPE, ""       # a second name for one file is saved in full
                        with open(it.path, "rb") as f:
                            data = f.read()
                        ti.size = len(data)
                except (OSError, tarfile.TarError):
                    skipped += 1
                    missed += 1
                    continue
                tar.addfile(ti, io.BytesIO(data) if it.kind == "file" else None)      # a full stick stops it here
                files += it.kind == "file"
            missed += w.unreadable + w.too_deep
        if w.stopped or not files:
            return Result(False, "The settings folder couldn't be saved completely, so this undo point can't be relied on.", dest)
        saved.append("etc.tar.gz")
    except (OSError, tarfile.TarError):
        return Result(False, "Couldn't finish saving the settings folder to the stick; check free space.", dest)
    try:
        f = open(os.path.join(dest, "RESTORE.txt"), "w")
    except OSError:
        return Result(False, "Couldn't finish the undo point on the stick; check free space.", dest)
    with f:
        f.write("Unbrick undo point, made before repairs.\n\n"
                "Put one settings file back (example):  sudo tar -xzf etc.tar.gz -C / etc/fstab\n"
                "Put every settings file back:          sudo tar -xzf etc.tar.gz -C /\n"
                "Reinstall the same packages (Debian, Ubuntu, Raspberry Pi OS):\n"
                "  sudo dpkg --set-selections < dpkg-selections.txt && sudo apt-get dselect-upgrade\n"
                "  sudo apt-mark manual $(cat apt-manual.txt)\n\n"
                "Not saved, on purpose: password hashes, private keys, Wi-Fi passwords and other secrets "
                "(%d items skipped, including unreadable ones).\n" % skipped)
    return Result(True, "Undo point saved on the stick (%s)%s." % (
        "settings and package list" if len(saved) > 1 else "settings only",
        "; %d item%s couldn't be read and %s left out" % (missed, "" if missed == 1 else "s", "is" if missed == 1 else "are")
        if missed else ""), dest)


def undo_point(stick=None):
    """Make an undo point before repairs. Windows: a System Restore point. Mac: a local Time Machine
    snapshot. Linux: package list + /etc saved on the stick. Returns Result(ok, message, path)."""
    if SYSTEM == "Windows":
        rc, out = _ps("try { Checkpoint-Computer -Description 'Unbrick before repair' -RestorePointType MODIFY_SETTINGS "
                      "-ErrorAction Stop -WarningVariable w -WarningAction SilentlyContinue; "
                      "if ($w) { 'RECENT' } else { 'OK' } } catch { 'FAIL' }", timeout=600)
        out = out.strip()
        if out.endswith("OK"):
            return Result(True, "Restore point made: Windows can be put back to this moment from System Restore.", None)
        if out.endswith("RECENT"):
            return Result(True, "Windows already made a restore point in the last 24 hours; that one will be used.", None)
        return Result(False, "Couldn't make a restore point (System Restore may be off, or Unbrick isn't running as "
                      "administrator). Turn it on in Control Panel > Recovery, or continue without one.", None)
    if SYSTEM == "Darwin":
        rc, out, err = _run(["/usr/bin/tmutil", "localsnapshot"], timeout=300)
        m = re.search(r"(\d{4}-\d{2}-\d{2}-\d{6})", out)
        if rc == 0:
            return Result(True, "Time Machine snapshot made%s; macOS keeps it for about 24 hours."
                          % (" (" + m.group(1) + ")" if m else ""), m.group(1) if m else None)
        return Result(False, "Couldn't make a Time Machine snapshot (needs administrator rights and an APFS disk). "
                      "Back up with Time Machine first, or continue without one.", None)
    return linux_undo(stick or STICK)


# ---------------------------------------------------------------- (h) lock_quarantine

EVERYONE = "*S-1-1-0"     # the Everyone group, in any Windows language


def lock_quarantine(folder, run=_run):
    """Stop anything in folder from running: remove execute permission from every file (folders stay
    openable) and, on Windows, add a 'deny execute' rule for Everyone. Symlinks are never followed.
    Returns Result."""
    folder = os.path.abspath(folder)
    try:
        st = os.lstat(folder)
    except OSError:
        return Result(False, "The quarantine folder doesn't exist; nothing to lock.", folder)
    if _is_link(st) or not stat.S_ISDIR(st.st_mode):
        return Result(False, "The quarantine folder is a shortcut or not a folder, so it was left alone.", folder)
    if SYSTEM == "Windows":
        rc1, _, _ = run(["icacls", folder, "/deny", EVERYONE + ":(OI)(CI)(X)", "/C", "/Q"], timeout=120)
        try:
            with os.scandir(folder) as entries:
                has_children = any(True for _ in entries)
        except OSError:
            return Result(False, "Can't open the quarantine folder; run Unbrick as administrator.", folder)
        rc2 = 0
        if has_children:
            rc2, _, _ = run(["icacls", os.path.join(folder, "*"), "/deny", EVERYONE + ":(X)", "/T", "/C", "/Q"], timeout=600)
        if rc1 == 0 and rc2 == 0:
            return Result(True, "Quarantine locked: Windows will refuse to run anything in it.", folder)
        return Result(False, "This drive's format can't block programs from running; the quarantined files stay "
                      "inside their locked archive instead.", folder)
    changed = stuck = 0
    w = safe_walk(folder, seconds=600)
    for it in w:
        if it.kind != "file":
            continue
        try:
            mode = os.lstat(it.path).st_mode
            if mode & 0o111:
                if os.chmod in getattr(os, "supports_follow_symlinks", set()):
                    os.chmod(it.path, stat.S_IMODE(mode) & ~0o111, follow_symlinks=False)
                else:
                    os.chmod(it.path, stat.S_IMODE(mode) & ~0o111)
                changed += 1
                if os.lstat(it.path).st_mode & 0o111:
                    stuck += 1
        except OSError:
            stuck += 1
    if w.stopped or w.too_deep or w.unreadable:
        return Result(False, "Part of the quarantine folder couldn't be reached (too big, too deep or unreadable), so "
                      "it isn't fully locked; keep those files inside their locked archive.", folder)
    if stuck:
        return Result(False, "%d file%s couldn't be marked 'do not run' (this drive's format doesn't store it); they "
                      "stay inside their locked archive instead." % (stuck, "" if stuck == 1 else "s"), folder)
    return Result(True, "Quarantine locked: nothing in it can run (%d file%s changed)." % (changed, "" if changed == 1 else "s"), folder)


def unlock_quarantine(folder, run=_run):
    """Undo the Windows 'deny execute' rule (for restoring a file the person says is safe)."""
    if SYSTEM != "Windows":
        return Result(True, "Nothing to undo here; set execute permission on the one restored file if it needs it.", folder)
    rc, _, _ = run(["icacls", os.path.abspath(folder), "/remove:d", EVERYONE, "/T", "/C", "/Q"], timeout=600)
    return Result(rc == 0, "Quarantine unlocked." if rc == 0 else "Couldn't unlock the quarantine folder; run as administrator.", folder)


# ---------------------------------------------------------------- zip bombs without ClamAV

def zip_risks(path, max_depth=3, max_total=4 * 1024 * MiB, max_ratio=200, max_members=20000, seconds=30):
    """Look inside a zip (and zips inside it) for zip-bomb tricks without unpacking it to disk.
    Returns a list of Risk; empty means it looks like an ordinary zip."""
    risks, codes = [], set()
    state = {"members": 0, "deadline": time.monotonic() + seconds}

    def add(code, level, msg):
        if code not in codes:
            codes.add(code)
            risks.append(Risk(code, level, msg))

    def inspect(zf, depth):
        infos = zf.infolist()
        state["members"] += len(infos)
        if state["members"] > max_members:
            add("too_many", "danger", "Zip holds more than %d files in total; likely a zip bomb." % max_members)
            return 0
        def name_len(i):     # bytes the name takes in the local header: UTF-8 if flagged, else the old DOS code page
            try:
                return len(i.orig_filename.encode("utf-8" if i.flag_bits & 0x800 else "cp437"))
            except UnicodeError:
                return len(i.orig_filename)          # can't tell: assume the shortest, never a false alarm
        spans = sorted((i.header_offset, i.header_offset + 30 + name_len(i) + i.compress_size) for i in infos)
        for (a0, a1), (b0, b1) in zip(spans, spans[1:]):
            if b0 < a1:
                add("overlap", "danger", "Zip entries overlap each other, a trick used only by zip bombs.")
                break
        total = 0
        for i in infos:
            if time.monotonic() > state["deadline"]:
                add("slow", "warn", "Zip took too long to check; treat it with care.")
                return total
            if any(r.level == "danger" for r in name_risks(i.filename, member=True)):
                add("bad_name", "danger", "Zip contains a file whose name tries to escape the folder or hide what it is.")
            ratio = i.file_size / float(max(i.compress_size, 1))
            if i.file_size > 10 * MiB and ratio > max_ratio:
                add("ratio", "danger", "Zip squeezes %s into %s (%d to 1); likely a zip bomb."
                    % (_size(i.file_size), _size(i.compress_size), ratio))
            nested = i.filename.lower().endswith((".zip", ".jar", ".docx", ".xlsx", ".pptx", ".apk"))
            if nested and not i.is_dir():
                if depth + 1 > max_depth:
                    add("nested", "danger", "Zip contains zips nested more than %d deep; likely a zip bomb." % max_depth)
                    total += i.file_size
                    continue
                if i.file_size > 64 * MiB:
                    total += i.file_size
                    continue
                try:
                    with zf.open(i) as f:
                        data = f.read(i.file_size + 1)
                    if len(data) > i.file_size:
                        add("lies", "danger", "Zip lies about the size of what's inside; likely a zip bomb.")
                        continue
                    with zipfile.ZipFile(io.BytesIO(data)) as inner:
                        total += inspect(inner, depth + 1)
                except Exception:            # damaged, encrypted or odd inner zip: count it, don't open it
                    total += i.file_size
            else:
                total += i.file_size
            if total > max_total:
                add("expands", "danger", "Zip would unpack to more than %s; likely a zip bomb." % _size(max_total))
        return total

    fd, st = _open_no_follow(path)
    try:
        with os.fdopen(fd, "rb") as f:
            try:
                with zipfile.ZipFile(f) as zf:
                    total = inspect(zf, 0)
                    if total > max_total:
                        add("expands", "danger", "Zip would unpack to %s; likely a zip bomb." % _size(total))
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError, ValueError):
                add("damaged", "warn", "Zip is damaged or in an unusual format; open it with care.")
    except OSError:
        add("damaged", "warn", "Zip couldn't be read; open it with care.")
    return risks


# ---------------------------------------------------------------- command line

def _ask(prompt):
    try:
        with open("/dev/tty" if SYSTEM != "Windows" else "CON") as tty:
            sys.stdout.write(prompt)
            sys.stdout.flush()
            return tty.readline().strip().lower()
    except OSError:
        return "s"


def _cli_precheck(args):
    as_json, ask = "--json" in args, "--no-ask" not in args and "--json" not in args and sys.stdin.isatty()
    found = precheck()
    while ask and any(f.check == "battery" and f.level == "warn" for f in found):
        print([f.message for f in found if f.check == "battery"][0])
        if _ask("Plug in the charger, then press Enter to check again (or type s to skip): ") == "s":
            break
        found = precheck()
    if as_json:
        print(json.dumps({"level": worst(found), "findings": [f._asdict() for f in found]}))
    else:
        for f in found:
            print("%-5s %s" % ({"ok": "OK", "warn": "WARN", "stop": "STOP"}[f.level], f.message))
    return {"ok": 0, "warn": 1, "stop": 2}[worst(found)]


def _cli_names(args):
    paths = [a for a in args if not a.startswith("--")]
    if not paths or not os.path.isdir(paths[0]):
        raise SafetyError("Give a folder to check, like: python3 safety.py names ~/Downloads")
    found, w = scan_names(paths[0])
    if "--json" in args:
        print(json.dumps({"checked": w.count, "stopped": w.stopped, "found": [
            {"path": p, "risks": [r._asdict() for r in rs]} for p, rs in found]}))
    else:
        for p, rs in found:
            for r in rs:
                print("%-6s %s: %s" % ("DANGER" if r.level == "danger" else "WARN",
                                       printable(os.path.relpath(p, w.root)), r.message))
        note = {"time": " (stopped early: time limit)", "entries": " (stopped early: too many files)"}.get(w.stopped, "")
        print("Checked %d names, %d look risky%s." % (w.count, len(found), note))
    return 1 if any(r.level == "danger" for _, rs in found for r in rs) else 0


def main(argv):
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(errors="replace")
        except (ValueError, OSError):
            pass
    cmd, args = (argv[0] if argv else ""), argv[1:]
    if cmd == "precheck":
        return _cli_precheck(args)
    if cmd == "undo":
        stick = args[args.index("--stick") + 1] if "--stick" in args and args.index("--stick") + 1 < len(args) else None
        r = undo_point(stick)
        print(json.dumps(r._asdict()) if "--json" in args else r.message)
        return 0 if r.ok else 1
    if cmd == "names":
        return _cli_names(args)
    if cmd == "limits":
        print(" ".join(clamav_limits(args[0] if args else None)))
        return 0
    if cmd == "lock":
        if not args:
            raise SafetyError("Give the quarantine folder to lock, like: python3 safety.py lock Quarantine")
        r = lock_quarantine(args[0])
        print(r.message)
        return 0 if r.ok else 1
    if cmd == "zip":
        if not args:
            raise SafetyError("Give a zip file to check, like: python3 safety.py zip file.zip")
        files = [a for a in args if not a.startswith("--")]
        if not files:
            raise SafetyError("Give a zip file to check, like: python3 safety.py zip file.zip")
        rs = zip_risks(files[0])
        if "--json" in args:
            print(json.dumps([r._asdict() for r in rs]))
        else:
            for r in rs:
                print("%-6s %s" % ("DANGER" if r.level == "danger" else "WARN", r.message))
            if not rs:
                print("OK     No zip-bomb tricks found.")
        return 1 if any(r.level == "danger" for r in rs) else 0
    print("Use: python3 safety.py precheck | undo | names <folder> | limits [clamscan] | lock <folder> | zip <file>")
    return 3


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except SafetyError as e:
        print(str(e))
        sys.exit(3)
    except KeyboardInterrupt:
        print("Stopped.")
        sys.exit(130)
    except Exception:
        print("The safety check hit something unexpected and stopped; carry on carefully and run it again later.")
        sys.exit(3)
