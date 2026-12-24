"""Shared helpers for the broken-file repairers. Python 3.6+ standard library only.

Every repairer returns an Outcome. Nothing here ever writes to the damaged original: repairers get the
original's path to READ and a separate output path to WRITE.
"""
import errno, mmap, os, platform, shutil, subprocess, sys, tempfile, zlib

SYSTEM = platform.system()          # Windows / Darwin / Linux
HERE = os.path.dirname(os.path.abspath(__file__))


def find_stick():
    """The folder that holds ScanAndFix/ (the stick, or the repo when testing)."""
    if os.environ.get("UNBRICK_STICK"):
        return os.environ["UNBRICK_STICK"]
    p = HERE
    for _ in range(6):
        if os.path.isdir(os.path.join(p, "ScanAndFix")):
            return p
        p = os.path.dirname(p)
    return os.path.dirname(os.path.dirname(os.path.dirname(HERE)))


STICK = find_stick()


REST = "The rest is not in this file, so copy or download it again if you can."


class Outcome(object):
    """What a repair achieved.

    status: repaired   the whole file was saved
            partial    some of it was saved (saved = fraction 0..1 when known)
            failed     nothing usable could be made
            hopeless   the file holds no data at all (0 bytes / all zeros)
            fine       nothing was wrong
    """
    def __init__(self, status, message, saved=None, outputs=None, notes=None):
        self.status = status
        self.message = message
        self.saved = saved
        self.outputs = list(outputs or [])
        self.notes = list(notes or [])

    def as_dict(self):
        return {"status": self.status, "message": self.message, "saved": self.saved,
                "outputs": self.outputs, "notes": self.notes}


class Plain(Exception):
    """A failure whose text is one plain-English sentence, safe to show to anyone."""


class NeedsTool(Plain):
    """This file can't be checked here because a helper program is missing (not a failure of the file)."""


class Fine(Plain):
    """Raised by a check: nothing to repair, but one sentence is worth saying."""


def home():
    """The person's own folder. With administrator rights "~" is the administrator's, so the app says whose it is."""
    return os.environ.get("UNBRICK_HOME") or os.path.expanduser("~")


def give_back(path, like):
    """A new file made with administrator rights belongs to the owner of the file it was made from, and the copy of a
    private file stays private."""
    if SYSTEM == "Windows":
        return
    try:
        st = os.stat(like); private = not st.st_mode & 0o077
        root = os.geteuid() == 0
        for p in [path] + [os.path.join(r, n) for r, ds, fs in os.walk(path) for n in ds + fs]:
            if root:
                os.lchown(p, st.st_uid, st.st_gid)
        if private and not os.path.islink(path):
            os.chmod(path, 0o700 if os.path.isdir(path) else 0o600)
    except OSError:
        pass


def cloud_only(path):
    """True for a OneDrive / iCloud file whose contents are only online: reading it would download it."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    # Windows: offline, recall on open, recall on data access.  Mac: the "dataless" flag.
    return bool(getattr(st, "st_file_attributes", 0) & 0x441000 or
                (SYSTEM == "Darwin" and getattr(st, "st_flags", 0) & 0x40000000))


def human(n):
    n = float(n)
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return ("%d %s" % (n, unit)) if unit == "bytes" else ("%.1f %s" % (n, unit))
        n /= 1024.0


def pct(x):
    if x is None:
        return "?"
    x = max(0.0, min(1.0, x))
    if 0.995 <= x < 1.0:
        return "over 99%"
    if 0 < x < 0.01:
        return "under 1%"
    return "%d%%" % round(x * 100)


def duration(sec):
    sec = int(round(sec))
    if sec < 60:
        return "%d s" % sec
    if sec < 3600:
        return "%d min %d s" % (sec // 60, sec % 60)
    return "%d h %d min" % (sec // 3600, (sec % 3600) // 60)


def plain_error(e):
    """Turn any exception into one calm sentence. Never a traceback."""
    if isinstance(e, Plain):
        return str(e)
    if isinstance(e, MemoryError):
        return "the file is too big to repair with this computer's memory"
    if isinstance(e, PermissionError):
        return "this computer didn't allow reading or writing here"
    if isinstance(e, FileNotFoundError):
        return "the file disappeared while it was being repaired"
    if isinstance(e, OSError):
        if e.errno == errno.ENOSPC:
            return "the disk is full: free some space, then try again"
        if e.errno in (errno.EIO,):
            return "the disk could not read part of the file (the drive itself may be failing: copy what you can first)"
        if e.errno == errno.EROFS:
            return "this disk is read-only: copy the file to another drive, then try again"
        return "the computer could not read or write the file"
    return "something unexpected went wrong with this file (it was left untouched)"


def debug_trace():
    """Developers only: set UNBRICK_DEBUG=1 to see the details. Users never see them."""
    if os.environ.get("UNBRICK_DEBUG"):
        import traceback
        traceback.print_exc()


class Data(object):
    """Read-only view of a file: memory-mapped when possible, so multi-GB videos don't need the RAM."""
    def __init__(self, path):
        self.path = path
        self.f = open(path, "rb")
        self.size = os.fstat(self.f.fileno()).st_size
        self.mm = None
        if self.size:
            try:
                self.mm = mmap.mmap(self.f.fileno(), 0, access=mmap.ACCESS_READ)
            except (OSError, ValueError):
                self.mm = None
        if self.mm is None:
            self.f.seek(0)
            self.mm = self.f.read()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def close(self):
        try:
            if isinstance(self.mm, mmap.mmap):
                self.mm.close()
        except Exception:
            pass
        try:
            self.f.close()
        except Exception:
            pass


def read_all(path, limit=1 << 31):
    size = os.path.getsize(path)
    if size > limit:
        raise Plain("the file is too big for this kind of repair (%s)" % human(size))
    with open(path, "rb") as f:
        return f.read()


def run(cmd, timeout=600, cwd=None, stdin_data=None):
    """Run a tool quietly. Returns (returncode, stdout bytes, stderr bytes); returncode None if it can't run."""
    kw = {}
    if SYSTEM == "Windows":
        kw["creationflags"] = 0x08000000      # no console window flashing up
    try:
        p = subprocess.run(cmd, input=stdin_data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           stdin=None if stdin_data is not None else subprocess.DEVNULL,
                           timeout=timeout, cwd=cwd, **kw)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return None, b"", b"timed out"
    except (OSError, ValueError, subprocess.SubprocessError):
        return None, b"", b""


def arch():
    m = platform.machine().lower()
    if m in ("x86_64", "amd64"):
        return "x86_64"
    if m in ("aarch64", "arm64"):
        return "arm64"
    if m.startswith("armv7") or m == "armv6l":
        return "armhf"
    return m


def find_tool(names):
    """A helper program: first the stick's own copy (Tools/<OS>/...), then the computer's.
    names: list of program names, e.g. ["qpdf"]. Returns a path or None.
    UNBRICK_NO_TOOLS=1 pretends none are there (to test the standard-library repairs)."""
    if os.environ.get("UNBRICK_NO_TOOLS"):
        return None
    osdir = {"Windows": "Windows", "Darwin": "Mac", "Linux": "Linux"}.get(SYSTEM, SYSTEM)
    exe = ".exe" if SYSTEM == "Windows" else ""
    roots = [os.path.join(STICK, "Tools", osdir), os.path.join(STICK, "Tools", osdir, arch())]
    for root in roots:
        if not os.path.isdir(root):
            continue
        for name in names:
            for cand in (os.path.join(root, name + exe), os.path.join(root, name, name + exe),
                         os.path.join(root, name, arch(), name + exe), os.path.join(root, name, "bin", name + exe)):
                if os.path.isfile(cand) and (SYSTEM == "Windows" or os.access(cand, os.X_OK)):
                    return cand
    for name in names:
        p = shutil.which(name)
        if p:
            return p
    return None


def scratch_dir():
    """A private temporary folder for work copies (removed by the caller)."""
    return tempfile.mkdtemp(prefix="unbrick-fix-")


def rmtree_quiet(path):
    """Only for OUR OWN temporary work folders (never user data)."""
    try:
        shutil.rmtree(path, ignore_errors=True)
    except Exception:
        pass


def write_atomic(path, data_or_writer):
    """Write a new output file: to <path>.part first, then rename, so a half-written result never sits there
    looking finished. data_or_writer: bytes, or a function taking an open binary file."""
    tmp = path + ".part"
    try:
        with open(tmp, "wb") as f:
            if callable(data_or_writer):
                data_or_writer(f)
            else:
                f.write(data_or_writer)
        os.replace(tmp, path)
    except BaseException:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)          # our own unfinished temp file, never user data
        except OSError:
            pass
        raise
    return path


def copy_range(src_f, dst_f, start, length, bufsize=1 << 20):
    src_f.seek(start)
    left = length
    while left > 0:
        b = src_f.read(min(bufsize, left))
        if not b:
            break
        dst_f.write(b)
        left -= len(b)
    return length - left


def inflate_salvage(data, wbits=15, limit=None):
    """Unpack zlib/deflate data as far as it is readable. Returns (bytes, complete).
    At damage, the last good piece is re-fed in small steps so nothing readable is lost."""
    d = zlib.decompressobj(wbits)
    out = []; got = 0; n = len(data); pos = 0; step = 1 << 16
    limit = limit or (1 << 62)
    while pos < n and got < limit:
        chunk = data[pos:pos + step]
        snap = d.copy()
        try:
            x = d.decompress(chunk)
        except zlib.error:
            d = snap
            for i in range(0, len(chunk), 64):
                try:
                    x = d.decompress(chunk[i:i + 64])
                except zlib.error:
                    break
                out.append(x); got += len(x)
            return b"".join(out)[:limit], False
        out.append(x); got += len(x); pos += len(chunk)
        if d.eof:
            return b"".join(out)[:limit], True
    if got < limit:
        try:
            out.append(d.flush())
        except zlib.error:
            pass
    return b"".join(out)[:limit], d.eof or got >= limit
