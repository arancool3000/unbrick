#!/usr/bin/env python3
"""Unbrick self-check: is this stick still exactly what was built, and is it up to date?

  python3 selfcheck.py heal [--yes]        mend damaged/missing files from the spare store, another Unbrick drive
                                           plugged in, or (with --yes, online) the latest signed release
  python3 selfcheck.py spare               keep spare copies of the vital files on the drive (for offline mending)
  python3 selfcheck.py manifest            write MANIFEST.sha256 (fingerprints of the stick's own files)
  python3 selfcheck.py verify [--force]    compare the stick with MANIFEST.sha256
  python3 selfcheck.py guard [--force] -- COMMAND ...
                                           run COMMAND only if the repair scripts are untouched
  python3 selfcheck.py update [--yes]      fetch the latest release, replace only the files that changed
  python3 selfcheck.py update --check      only say whether there is a newer release
  python3 selfcheck.py definitions         refresh the virus definitions with the stick's own freshclam

Options: --stick PATH (the stick, or the folder on it with Unbrick's files; default: the folder above ScanAndFix, or
else an Unbrick stick that is plugged in), --api URL (release metadata, for testing), --no-definitions (update only:
skip the virus definitions).
This one file works on its own, so a copy kept on a computer can mend a stick whose own copy is damaged.

What is fingerprinted: everything under ScanAndFix/, Tools/ (not Tools/clamav-db, which changes daily),
brand/, and the apps at the top of the stick (Unbrick.exe, Unbrick.app, Unbrick.desktop).
MANIFEST.sha256 uses the same layout as `sha256sum`, so `sha256sum -c MANIFEST.sha256` works too.

verify exit codes: 0 all good, 1 something outside the repair scripts differs (warning), 2 can't check
(no fingerprint list on a developer copy), 3 the repair scripts were altered (repairs are refused).
Uses only the Python 3 standard library.
"""
import errno, hashlib, http.client, json, os, platform, re, shutil, subprocess, sys, tempfile, time, urllib.error, urllib.parse, urllib.request, zipfile, zlib

API = "https://api.github.com/repos/arancool3000/unbrick/releases/latest"
MANIFEST = "MANIFEST.sha256"
# Updates are only installed if the release's fingerprint list is signed by one of these keys (Ed25519, hex).
UPDATE_PUBLIC_KEYS = ["ecb26bb0cf2e11ca9c5b7161da8623c108b38d6ba72eb84ad6a131a87283485d"]
SCOPE_DIRS = ("ScanAndFix", "Tools", "brand", "Unbrick.app")
ROOT_FILES = ("Unbrick.exe", "Unbrick.desktop", "Unbrick-Mac.zip")   # the phone edition ships the Mac app zipped
LATER_FILES = ("Unbrick-mac-intel.zip",)   # understood in a release's list, not listed yet: updaters up to v0.2.72 refuse a list that names it
SKIP_DIRS = {"Tools/clamav-db"}                       # virus definitions change every day
# What the person's own tools download onto the stick (tool shop, driver packs, AI models...): never "added", never moved aside
OWN_DIRS = tuple("Tools/" + d + "/" for d in ("3rdparty", "netdrivers", "community-db", "AI", "ChromeOS", "MCU", "Drivers"))
JUNK_DIRS = {"__pycache__", ".Spotlight-V100", ".fseventsd", ".Trashes", "System Volume Information"}
JUNK_FILES = {".DS_Store", "Thumbs.db", "desktop.ini"}
STAGING = ".unbrick-update"
READY = "ready.json"                                  # in STAGING: everything is downloaded and checked, the swap has begun
PAUSED = "paused"                                     # in STAGING: only downloads kept for the next try; no file on the stick was touched
DISK_ERRORS = {errno.ENOSPC, errno.EDQUOT, errno.EIO, errno.EROFS, errno.ENOENT, errno.ENODEV, errno.ENXIO, errno.EACCES, errno.EPERM, errno.EINVAL, errno.EBADF}
UA = "Unbrick-selfcheck"
EXIT_OK, EXIT_WARN, EXIT_CANT, EXIT_TAMPERED = 0, 1, 2, 3


class Stop(Exception):
    """A failure the person should read as one plain sentence."""

class Offline(Stop):
    """The internet dropped out: what was already downloaded and checked is kept for the next try."""


def say(s=""):
    print(s, flush=True)


def default_stick():
    if os.environ.get("UNBRICK_STICK"): return os.environ["UNBRICK_STICK"]
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def stick_at(path):
    """The folder with Unbrick's files on a drive ('System files' in the beginner layout), also when an update was cut
    short and much of it is missing. '' when this isn't an Unbrick stick."""
    for c in (os.path.join(path, "System files"), path, os.path.join(path, "Unbrick-USB")):
        if os.path.isdir(os.path.join(c, "ScanAndFix")) or os.path.isfile(os.path.join(c, MANIFEST)) or os.path.isdir(os.path.join(c, STAGING)): return c
    return ""


def choose_stick(given):
    path = os.path.abspath(os.path.expanduser(given or default_stick()))
    if os.path.isdir(os.path.join(path, "ScanAndFix")): return path
    if given or os.environ.get("UNBRICK_STICK"):
        if not os.path.isdir(path): raise Stop(f"the folder {path} doesn't exist. Check the stick is plugged in")
        return stick_at(path) or path
    found = [s for s in map(stick_at, drive_roots()) if s]
    if len(found) == 1: say(f"  Using the Unbrick stick at {found[0]}."); return found[0]
    if found: raise Stop("more than one Unbrick stick is plugged in. Say which one with --stick, for example --stick \"" + found[0] + "\"")
    return path


# ---------------------------------------------------------------- fingerprints

def is_junk(name):
    return name in JUNK_FILES or name.startswith("._") or name.endswith(".pyc")


def safe_rel(rel):
    """A manifest path we are willing to read or write: relative, no '..', inside the fingerprinted areas."""
    if not rel or "\\" in rel or "\n" in rel or "\r" in rel or rel.startswith("/") or ":" in rel.split("/")[0]:
        return False
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts): return False
    if any(rel == d or rel.startswith(d + "/") for d in SKIP_DIRS): return False
    return rel in ROOT_FILES + LATER_FILES or (parts[0] in SCOPE_DIRS and len(parts) > 1)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""): h.update(chunk)
    return h.hexdigest()


def walk(stick, only=None):
    """Every fingerprinted file as a sorted list of 'a/b/c' paths. Symlinks are followed (as `zip -r` does)."""
    out = []
    def rec(abs_dir, rel_dir, seen, depth):
        if depth > 40: return
        try: names = sorted(os.listdir(abs_dir))
        except OSError: return
        for n in names:
            a = os.path.join(abs_dir, n); r = rel_dir + "/" + n
            if os.path.isdir(a):
                if n in JUNK_DIRS or r in SKIP_DIRS: continue
                real = os.path.realpath(a)
                if real in seen: continue                     # a link that loops back on itself
                rec(a, r, seen | {real}, depth + 1)
            elif os.path.isfile(a) and not is_junk(n):
                if safe_rel(r): out.append(r)
    for d in (only or SCOPE_DIRS):
        a = os.path.join(stick, d)
        if os.path.isdir(a): rec(a, d, {os.path.realpath(a)}, 0)
    if not only:
        out += [f for f in ROOT_FILES if os.path.isfile(os.path.join(stick, f))]
    return sorted(set(out))


def parse_manifest(text):
    """'hash  path' lines -> {path: hash}. Raises Stop if the list is damaged."""
    m = {}
    for i, line in enumerate(text.splitlines(), 1):
        if not line.strip(): continue
        g = re.match(r"^([0-9a-fA-F]{64}) [ *](.+)$", line)
        if not g or not safe_rel(g.group(2)):
            raise Stop(f"the fingerprint list ({MANIFEST}) is damaged at line {i}")
        m[g.group(2)] = g.group(1).lower()
    if not m: raise Stop(f"the fingerprint list ({MANIFEST}) is empty")
    return m


def read_manifest(stick):
    p = os.path.join(stick, MANIFEST)
    if not os.path.isfile(p): return None
    try:
        with open(p, encoding="utf-8") as f: return parse_manifest(f.read())
    except (OSError, UnicodeDecodeError):
        raise Stop(f"the fingerprint list ({MANIFEST}) can't be read")


def manifest_text(entries):
    return "".join(f"{h}  {r}\n" for r, h in sorted(entries.items()))


def write_atomic(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f: f.write(data)
    durable(tmp)
    os.replace(tmp, path)


def durable(path):
    """Wait until a file has really reached the stick: one pulled out too soon otherwise keeps empty files."""
    try:
        fd = os.open(path, os.O_RDWR | getattr(os, "O_BINARY", 0))
        try: os.fsync(fd)
        finally: os.close(fd)
    except OSError: pass


def cmd_manifest(stick, args):
    say("[1/1] Fingerprinting the stick's own files")
    if not os.path.isdir(os.path.join(stick, "ScanAndFix")):
        raise Stop(f"there's no ScanAndFix folder in {stick}, so this doesn't look like an Unbrick stick")
    entries, unreadable = {}, []
    for r in walk(stick):
        try: entries[r] = sha256(os.path.join(stick, r))
        except OSError: unreadable.append(r)
    if unreadable:
        for r in unreadable[:10]: say(f"  can't read: {r}")
        raise Stop(f"{len(unreadable)} file(s) couldn't be read, so no fingerprint list was written. The stick may be failing")
    write_atomic(os.path.join(stick, MANIFEST), manifest_text(entries))
    say(f"  Wrote {MANIFEST}: {len(entries)} files fingerprinted.")
    return EXIT_OK


def extras_owned(stick):
    """Files the stick fetched for itself (ScanAndFix/components.json, by finish-stick) that the fingerprint list
    doesn't know. -> {relative path: True if it checks out}. A file only counts as a downloaded extra if it still
    matches what was downloaded: the list's SHA-256 for a single file (size only for files over 64 MB, which are data
    such as AI models), the total size for one stored in pieces, and the fingerprints finish-stick recorded when it
    unpacked an archive. Anything else in those places is reported as "added", like any other unknown file."""
    out, singles, pieces = {}, {}, {}
    try:
        with open(os.path.join(stick, "ScanAndFix", "components.json"), encoding="utf-8") as f: comps = json.load(f).get("components") or []
    except (OSError, ValueError, AttributeError):
        return out
    for c in comps if isinstance(comps, list) else []:
        for x in (c.get("files") or []) if isinstance(c, dict) else []:
            if not isinstance(x, dict) or x.get("unpack"): continue
            rel, size, h = x.get("save_as"), x.get("size"), str(x.get("sha256") or "").lower()
            if not isinstance(rel, str) or not safe_extra(rel) or not isinstance(size, int): continue
            singles[rel] = (size, h)
            pieces[rel] = size
    for rel, (size, h) in singles.items():
        p = os.path.join(stick, rel)
        if os.path.isfile(p):
            try: out[rel] = os.path.getsize(p) == size and (size > (64 << 20) or sha256(p) == h)
            except OSError: out[rel] = False
    for rel, size in pieces.items():   # name.001, name.002, ... (too big for FAT32 in one piece) and name.pieces.txt
        names = []
        for i in range(1, 1000):
            q = f"{rel}.{i:03d}"
            if not os.path.isfile(os.path.join(stick, q)): break
            names.append(q)
        if not names: continue
        try: whole = sum(os.path.getsize(os.path.join(stick, q)) for q in names) == size
        except OSError: whole = False
        for q in names: out[q] = whole
        out[rel + ".pieces.txt"] = whole
    rec = os.path.join(stick, ".unbrick-finish", "unpacked")
    try: lists = [n for n in os.listdir(rec) if n.endswith(".sha256")]
    except OSError: lists = []
    for n in lists:
        try:
            with open(os.path.join(rec, n), encoding="utf-8") as f: lines = f.read().splitlines()
        except (OSError, ValueError): continue
        for line in lines:
            m = re.match(r"^([0-9a-f]{64})  (.+)$", line)
            if not m or not safe_extra(m.group(2)) or "/" not in m.group(2): continue
            rel = m.group(2)
            try: out[rel] = sha256(os.path.join(stick, rel)) == m.group(1)
            except OSError: out[rel] = False
    return out


def safe_extra(rel):
    """Where finish-stick may put an extra: under Tools/ (not the virus definitions), or an app at the top."""
    if not rel or "\\" in rel or rel.startswith("/") or ":" in rel or any(p in ("", ".", "..") for p in rel.split("/")): return False
    if rel.startswith("Tools/"): return safe_rel(rel)
    return "/" not in rel and rel.endswith((".exe", ".zip"))


class Progress:
    """A line every 10 seconds, so a slow stick doesn't look stuck."""
    def __init__(self, total, what="files checked", quiet=False): self.n, self.total, self.what, self.at = 0, total, what, float("inf") if quiet else time.time() + 10
    def step(self):
        self.n += 1
        if time.time() > self.at: self.at = time.time() + 10; say(f"    {self.n} of {self.total} {self.what}...")


def compare(stick, expected, only=None, quiet=True, seen=None):
    """-> (altered, gone, unexpected, unreadable), each a sorted list of paths. seen: the Tools files
    found good lately (see good_lately); one that hasn't changed in the week since isn't read again."""
    def wanted(r): return (not only or r.split("/")[0] in only) and not r.startswith(OWN_DIRS)
    exp = {r: h for r, h in expected.items() if wanted(r)}
    have = set(walk(stick, only))
    altered, gone, unreadable = [], [], []
    tick = Progress(len(exp), quiet=quiet)
    for r, h in sorted(exp.items()):
        p = os.path.join(stick, r); tick.step()
        if not os.path.isfile(p): gone.append(r); continue
        try:
            st = os.stat(p); mark = [st.st_size, int(st.st_mtime), h]
            if seen is not None and st.st_size and seen.get(r, [])[:3] == mark and 0 <= time.time() - seen[r][3] < 7 * 86400: continue
            if sha256(p) != h: altered.append(r)
            elif seen is not None and r.startswith("Tools/"): seen[r] = mark + [int(time.time())]
        except OSError: unreadable.append(r)
    extra = [r for r in have - set(exp) if wanted(r)]
    owned = extras_owned(stick) if seen is None and any(not r.startswith("ScanAndFix/") for r in extra) else {}   # nothing in ScanAndFix is ever the stick's own download
    unexpected = sorted(r for r in extra if not owned.get(r))
    return altered, gone, unexpected, unreadable


def listing(label, paths, limit=15):
    for r in paths[:limit]: say(f"    {label}: {r}")
    if len(paths) > limit: say(f"    ...and {len(paths) - limit} more")


def check(stick, only=None, force=False, quiet=False):
    """The shared check behind verify and guard. Returns an exit code (see the module help)."""
    has_version = os.path.isfile(os.path.join(stick, "VERSION"))
    try:
        expected = read_manifest(stick)
    except Stop as e:
        say(f"  ALERT: {e}. Someone may have tampered with this stick. Rebuild it from a trusted copy.")
        return EXIT_TAMPERED if not force else EXIT_WARN
    if expected is None:
        if has_version:   # a released stick always ships its list: a missing one is suspicious
            say(f"  ALERT: this stick's fingerprint list ({MANIFEST}) is missing, so its repair scripts can't be trusted. "
                "Run the update, or rebuild the stick from a trusted copy.")
            return EXIT_TAMPERED if not force else EXIT_WARN
        if not quiet: say(f"  Not checked: there's no {MANIFEST} here (a developer copy). Create one with: selfcheck.py manifest")
        return EXIT_CANT
    altered, gone, unexpected, unreadable = compare(stick, expected, only, quiet=quiet)
    core = [r for r in altered + gone + unexpected + unreadable if r.startswith("ScanAndFix/")]
    start = None if only else start_file(stick, expected)
    if not (altered or gone or unexpected or unreadable):
        if start:
            say(f"  All {len(expected)} files match, but \"{START_EXE}\" at the top of the stick isn't this version's app.")
            say("  WARNING: don't open that one. Run the update to put the genuine app there."); return EXIT_WARN
        if not quiet: say(f"  All {len(expected) if not only else 'repair-script'} files match. The stick is as it was built.")
        return EXIT_OK
    if altered: say(f"  {len(altered)} file(s) have different contents from when the stick was built:"); listing("altered", altered)
    if gone: say(f"  {len(gone)} file(s) are missing:"); listing("gone", gone)
    if unexpected: say(f"  {len(unexpected)} file(s) were added that the stick never had:"); listing("added", unexpected)
    if unreadable: say(f"  {len(unreadable)} file(s) couldn't be read (the stick may be failing):"); listing("unreadable", unreadable)
    if start: say(f"    altered: \"{START_EXE}\" at the top of the stick")
    if core and cut_short(stick) and not force:
        say("  An update of this stick was cut short (it may have been unplugged), so its repair scripts are a mix of old and new.")
        say("  Don't repair anything with it until that is finished: connect to the internet and run the update again.")
        return EXIT_TAMPERED
    if core:
        say("  ALERT: the repair scripts on this stick have been changed. That is a security problem: a changed "
            "script runs with admin rights and could harm this computer.")
        if force:
            say("  WARNING: running anyway because --force was given. Only do this if you changed them yourself.")
            return EXIT_WARN
        say("  Don't repair anything with it until it is put right: run the update to get the genuine files back, or rebuild the stick from a trusted copy.")
        return EXIT_TAMPERED
    if not (altered or gone or unreadable or start):
        say("  WARNING: these files aren't Unbrick's. The repair scripts are fine, so repairs can run. If you didn't put them there, delete them.")
        return EXIT_WARN
    say("  WARNING: some of the stick's tools or app files differ from when it was built. The repair scripts are fine, "
        "so repairs can run. Run the update to put the genuine files back.")
    return EXIT_WARN


def cut_short(stick):
    """The updater's folder is only there while it runs, or when it was cut short (or as downloads kept for the next try)."""
    return os.path.isdir(os.path.join(stick, STAGING)) and not os.path.isfile(os.path.join(stick, STAGING, PAUSED))


START_EXE = "Start Unbrick (Windows).exe"

def start_file(stick, expected):
    """Beginner layout: the top of the stick has its own copy of Unbrick.exe, which the fingerprint list doesn't name.
    -> its path when it's missing or isn't this version's app, None when it's fine (or this stick has no such layout)."""
    top, want = os.path.dirname(os.path.abspath(stick)), expected.get("Unbrick.exe")
    p = os.path.join(top, START_EXE)
    if not want or os.path.basename(os.path.abspath(stick)).lower() != "system files": return None
    try:
        if os.path.isfile(p): return None if sha256(p) == want else p
        return p if any(n.startswith("Start Unbrick (") for n in os.listdir(top)) else None
    except OSError: return p


def renew_start_file(stick, expected):
    """Put this version's app at the top of the stick. Only ever copies a Unbrick.exe that matches the list. -> True if it's right now."""
    p = start_file(stick, expected)
    if not p: return True
    src, tmp = os.path.join(stick, "Unbrick.exe"), p + ".new"
    try:
        if not os.path.isfile(src) or sha256(src) != expected["Unbrick.exe"]: return False
        shutil.copyfile(src, tmp); durable(tmp)
        try: os.replace(tmp, p)
        except OSError:   # Windows won't replace a program that's running, but it can be moved out of the way
            old = os.path.join(stick, "Backups", "update-" + time.strftime("%Y%m%d-%H%M%S")); os.makedirs(old, exist_ok=True)
            os.replace(p, os.path.join(old, START_EXE))
            try: os.replace(tmp, p)
            except OSError: os.replace(os.path.join(old, START_EXE), p); raise
        return start_file(stick, expected) is None
    except OSError:
        try: os.remove(tmp)
        except OSError: pass
        return False


def cmd_verify(stick, args):
    say("[1/1] Checking the stick's own files")
    rc = check(stick, force=args["force"]); say_starts(stick); return rc


def say_starts(stick):
    """The fingerprints don't cover the start-up files (updates can't replace them), so say whether they are there."""
    try:
        sys.path.insert(0, os.path.join(stick, "ScanAndFix")); import stickcheck
        r = stickcheck.check(stick)
    except Exception: return
    if r.get("own_disk"): return
    if r.get("ready"): say("  A computer that won't start can also start from this stick.")
    elif r.get("reasons"):
        say(f"  A computer that won't start can NOT start from this stick yet: {'; '.join(r['reasons'][:2])}.")
        say("  Next step: " + ("open the Tiny rescue card and press Fix to move them into place." if r.get("fixable") else
                               "download Unbrick again and copy everything in it to the top of the stick. An update can't add these files."))


def cmd_guard(stick, args):
    """Run a repair command only if ScanAndFix/ matches its fingerprints (or --force)."""
    cmd = args["rest"]
    if not cmd: raise Stop("guard needs a command to run after '--'")
    rc = check(stick, only=("ScanAndFix",), force=args["force"], quiet=True)
    if rc == EXIT_TAMPERED: return rc
    try:
        return subprocess.call(cmd)
    except OSError:
        raise Stop(f"couldn't start {os.path.basename(cmd[0])}. Check the stick is still plugged in")


def repairs_allowed(stick=None, force=False):
    """For the app: True if repairs may run. Prints the plain-English reason when they may not."""
    try: return check(stick or default_stick(), only=("ScanAndFix",), force=force, quiet=True) != EXIT_TAMPERED
    except Exception:
        say("  WARNING: the stick's self-check couldn't finish. Repairs will run, but check the stick with selfcheck.py verify.")
        return True


# ---------------------------------------------------------------- downloads

def fetch(url, dest=None, limit=None, accept=None):
    """Download url (https, or file/plain path for tests). Returns bytes, or writes to dest and returns its size."""
    if "://" not in url: url = "file://" + urllib.request.pathname2url(os.path.abspath(url))
    n = tries = 0; last = time.time()
    while True:
        head = {"User-Agent": UA, **({"Accept": accept} if accept else {}), **({"Range": f"bytes={n}-"} if n else {})}
        start = n
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=head), timeout=60) as r:
                size = int(r.headers.get("Content-Length") or 0)
                if dest is None:
                    data = r.read((limit or 10 << 20) + 1)
                    if len(data) > (limit or 10 << 20): raise Stop("the release information is unexpectedly large, so it wasn't trusted")
                    if len(data) < size: raise ConnectionError("cut off")
                    return data
                if n and getattr(r, "status", None) != 206: n = start = 0   # this server can't carry on part-way
                total = n + size
                with open(dest, "ab" if n else "wb") as f:
                    for chunk in iter(lambda: r.read(1 << 20), b""):
                        f.write(chunk); n += len(chunk)
                        if time.time() - last > 15: last = time.time(); say(f"    {n >> 20} of {max(total, n) >> 20} MB")
            if n < total: raise ConnectionError("cut off")
            return n
        except (OSError, http.client.HTTPException) as e:
            if dest is None or isinstance(e, urllib.error.HTTPError) or getattr(e, "errno", None) in DISK_ERRORS: raise
            tries = 1 if n > start > 0 else tries + 1                # as long as it moves forward it may carry on
            if not n or tries > 4: raise
            say(f"    The connection dropped. Carrying on from {n >> 20} MB..."); time.sleep(2 * tries)


def lost(e):
    """True when the internet dropped out (not a refusal, and not the stick)."""
    if isinstance(e, urllib.error.HTTPError): return e.code in (408, 429) or e.code >= 500
    return getattr(e, "errno", None) not in DISK_ERRORS and (isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException)) or "timed out" in str(e))


def stop_for(e):
    return (Offline if lost(e) else Stop)(net_reason(e))


class RemoteZip:
    """The release's zip, read over the internet a few MB at a time. It is over 1 GB (it holds the whole rescue system)
    and an update needs about 30 MB of it. Every file taken from it is still checked against the signed list."""
    STEP = 2 << 20
    def __init__(self, url):
        self.url = self.now = url; self.pos = self.got = self.want = 0; self.blocks = {}; self.at = time.time() + 15; self.size = None
        self.size = self.ask(0, 0)[1]
    def seekable(self): return True
    def tell(self): return self.pos
    def seek(self, o, whence=0):
        self.pos = o + (0 if whence == 0 else self.pos if whence == 1 else self.size); return self.pos
    def ask(self, a, b):
        for n in range(1, 6):
            try:
                with urllib.request.urlopen(urllib.request.Request(self.now, headers={"User-Agent": UA, "Range": f"bytes={a}-{b}"}), timeout=60) as r:
                    size = re.match(r"bytes \d+-\d+/(\d+)$", r.headers.get("Content-Range") or "")
                    if getattr(r, "status", None) != 206 or not size or (self.size or int(size.group(1))) != int(size.group(1)): raise zipfile.BadZipFile("not sent in parts")
                    data = r.read(b - a + 2); self.now = r.geturl()
                if len(data) != b - a + 1: raise ConnectionError("cut off")
                return data, int(size.group(1))
            except (OSError, http.client.HTTPException) as e:
                if isinstance(e, urllib.error.HTTPError) and self.now != self.url: self.now = self.url; continue   # GitHub's direct links run out after a few minutes
                if n == 5 or not lost(e): raise
                time.sleep(2 * n)
        raise ConnectionError("cut off")
    def read(self, n=-1):
        end = self.size if n is None or n < 0 else min(self.size, self.pos + n); out = []
        while self.pos < end:
            k = self.pos // self.STEP; a = k * self.STEP
            if k not in self.blocks:
                if len(self.blocks) > 7: self.blocks.pop(next(iter(self.blocks)))
                self.blocks[k] = self.ask(a, min(self.size, a + self.STEP) - 1)[0]; self.got += len(self.blocks[k])
                if self.want and time.time() > self.at: self.at = time.time() + 15; say(f"    {min(self.got, self.want) >> 20} of about {max(1, self.want >> 20)} MB")
            out.append(self.blocks[k][self.pos - a:end - a]); self.pos += len(out[-1])
        return b"".join(out)


FULL = "the stick is full. Nothing was changed. Free some space (old folders in Backups on the stick can go) and try again"

def net_reason(e):
    if isinstance(e, urllib.error.HTTPError):
        if e.code == 404: return "GitHub has no published release yet"
        if e.code in (403, 429): return "GitHub is limiting how often it can be asked. Try again in an hour"
        return f"GitHub answered with an error ({e.code}). Try again later"
    if getattr(e, "errno", None) in (errno.ENOSPC, errno.EDQUOT): return FULL
    if getattr(e, "errno", None) in DISK_ERRORS: return "the stick couldn't be written to. Check it's still plugged in and not locked, then try again"
    if isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException)) or "timed out" in str(e):
        return "couldn't reach GitHub. Check the internet connection and try again"
    return "the download failed. Try again later"


def vtuple(v):
    m = re.match(r"^\s*v?(\d+(?:\.\d+)*)", v or "")
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def version_of(stick):
    try:
        with open(os.path.join(stick, "VERSION"), encoding="utf-8", errors="replace") as f: return f.read().strip().strip("\0")
    except OSError: return ""


def norm_asset(name):
    return re.sub(r"[^a-z0-9]", ".", name.lower())


def asset_for(rel, assets, unique_basenames):
    """Find a per-file release asset for a stick path (GitHub flattens names and turns spaces into dots)."""
    want = [norm_asset(rel.replace("/", "__")), norm_asset(rel.replace("/", "."))]
    base = rel.rsplit("/", 1)[-1]
    if base in unique_basenames: want.append(norm_asset(base))
    for w in want:
        if w in assets: return assets[w]
    return None


def file_mode(rel, zinfo=None, old=None):
    if zinfo is not None:
        m = (zinfo.external_attr >> 16) & 0o777
        if m: return m
    if old is not None: return old
    if rel.endswith((".sh", ".command", ".py")) or "/bin/" in rel or "/Contents/MacOS/" in rel: return 0o755
    return 0o644


def cmd_update(stick, args):
    api = args["api"] or os.environ.get("UNBRICK_RELEASE_API") or API
    remote = urllib.parse.urlparse(api).scheme == "https"
    steps = 6 if not args["no_definitions"] else 5

    say(f"[1/{steps}] Looking for a newer version")
    if not stick_at(stick):
        raise Stop(f"there's no ScanAndFix folder in {stick}, so this doesn't look like an Unbrick stick")
    resumed = not args.get("check") and os.environ.get("MODE") != "scan" and resume(stick)
    try:
        rel = json.loads(fetch(api, accept="application/vnd.github+json").decode("utf-8"))
    except Stop: raise
    except (ValueError, UnicodeDecodeError): raise Stop("the release information from GitHub couldn't be understood. Try again later")
    except Exception as e:
        if resumed:
            say("  Couldn't look for anything newer: " + net_reason(e) + ".")
            say(f"  Done: the update that was cut short is finished. {REOPEN}"); return EXIT_OK
        raise Stop(net_reason(e))
    if not isinstance(rel, dict) or not isinstance(rel.get("assets"), list):
        raise Stop("the release information from GitHub couldn't be understood. Try again later")
    tag = str(rel.get("tag_name") or "").strip()
    here = version_of(stick)
    say(f"  This stick: {here or 'unknown version'}. Latest release: {tag or 'unnamed'}.")
    newer = vtuple(tag) and vtuple(here) and vtuple(tag) < vtuple(here)
    if args.get("check"):
        if tag and tag != here and not newer: say(f"UPDATE AVAILABLE {tag}"); return 10
        say("  This stick is up to date."); return EXIT_OK
    if newer:
        say("  This stick is newer than the latest release, so nothing was replaced.")
        return finish_definitions(stick, args, steps, f"this stick is up to date ({here})")

    assets = {}
    for a in rel["assets"]:
        if not isinstance(a, dict): continue
        name, url = str(a.get("name") or ""), str(a.get("browser_download_url") or "")
        if not name or not url: continue
        if remote and urllib.parse.urlparse(url).scheme != "https": continue   # never fall back to plain http
        assets[norm_asset(name)] = {"name": name, "url": url, "size": int(a.get("size") or 0)}

    say(f"[2/{steps}] Getting the release's fingerprint list")
    work = os.path.join(stick, STAGING)
    try:   # what a cut-short update had already downloaded ("files") is checked again and used
        os.makedirs(work, exist_ok=True)
        for n in os.listdir(work):
            if n != "files": os.remove(os.path.join(work, n))
    except OSError: raise Stop("couldn't write to the stick. Check it isn't full or locked (read-only switch)")
    keep = False
    try:
        return update_from(stick, args, steps, assets, work, tag, here)
    except Offline:
        keep = True
        try: write_atomic(os.path.join(work, PAUSED), "")
        except OSError: pass
        raise
    except OSError as e: raise Stop(net_reason(e))
    finally:
        if not keep and not os.path.isfile(os.path.join(work, READY)): shutil.rmtree(work, ignore_errors=True)


def update_from(stick, args, steps, assets, work, tag, here):
    zip_asset = assets.get(norm_asset("Unbrick-USB.zip")) or assets.get(norm_asset("Unbrick-Stick.zip"))
    zip_name = zip_asset["name"] if zip_asset else "Unbrick-USB.zip"
    zpath, zf, prefix, znames = os.path.join(work, "stick.zip"), None, "", set()

    def room(need):
        free = shutil.disk_usage(stick).free
        if free < need + (50 << 20): raise Stop(f"the stick needs about {(need >> 20) + 50} MB free for the update and has {free >> 20} MB. Free some space (old folders in Backups on the stick can go) and try again")

    def open_zip():
        nonlocal zf, prefix, znames
        if zf: return zf
        if not zip_asset: return None
        if urllib.parse.urlparse(zip_asset["url"]).scheme in ("http", "https"):
            try: zf = zipfile.ZipFile(RemoteZip(zip_asset["url"]))
            except (zipfile.BadZipFile, ValueError): pass         # this server only sends whole files
            except (OSError, http.client.HTTPException) as e: raise stop_for(e)
        if not zf:
            room(zip_asset["size"] * 2); say(f"  Downloading {zip_name} ({max(1, zip_asset['size'] >> 20)} MB)...")
            try: fetch(zip_asset["url"], dest=zpath)
            except Exception as e: raise stop_for(e)
            try: zf = zipfile.ZipFile(zpath)
            except (zipfile.BadZipFile, OSError): raise Stop(f"the downloaded {zip_name} is damaged. Try again later")
        znames = set(zf.namelist())
        tops = sorted((n for n in znames if n.rsplit("/", 1)[-1] == MANIFEST), key=lambda n: n.count("/"))
        prefix = tops[0][:-len(MANIFEST)] if tops else ""
        return zf

    mf = assets.get(norm_asset(MANIFEST))
    try:
        if mf: text = fetch(mf["url"]).decode("utf-8")
        elif open_zip() and (prefix + MANIFEST) in znames: text = zf.read(prefix + MANIFEST).decode("utf-8")
        else: raise Stop("this release has no fingerprint list, so it can't be checked and nothing was changed")
        new = parse_manifest(text)
    except Stop: raise
    except UnicodeDecodeError: raise Stop("the release's fingerprint list is damaged, so nothing was changed")
    except Exception as e: raise stop_for(e)
    # the fingerprint list must be signed by Unbrick's update key: a hacked GitHub account can't push a fake update
    sig = assets.get(norm_asset(MANIFEST + ".sig")); sigtext = ""
    if UPDATE_PUBLIC_KEYS:
        if not sig: raise Stop("this release isn't signed, so it can't be trusted and nothing was changed")
        try:
            sigtext = fetch(sig["url"]).decode("ascii").strip()
            ok = signed(text, sigtext)
        except Stop: raise
        except (OSError, http.client.HTTPException) as e: raise stop_for(e)
        except Exception: ok = False
        if not ok: raise Stop("this release's signature doesn't match Unbrick's key, so nothing was changed")
        say("  Signature checked: this update really comes from Unbrick.")
    say(f"  {len(new)} files listed.")

    say(f"[3/{steps}] Comparing with this stick")
    old = {}
    try: old = read_manifest(stick) or {}
    except Stop: pass   # a damaged local list doesn't matter: the release's list is what we trust now
    need = []; tick = Progress(len(new))
    for r, h in sorted(new.items()):
        p = os.path.join(stick, r); tick.step()
        try:
            if os.path.isfile(p) and sha256(p) == h: continue
        except OSError: pass
        need.append(r)
    retired = retired_files(stick, old, new); full = {**new, **kept_tools(stick, old, new)}
    if not need and not retired:
        say("  Every file already matches the latest release.")
        if os.environ.get("MODE") == "scan": return EXIT_OK
        if old != full: write_atomic(os.path.join(stick, MANIFEST), manifest_text(full))
        if tag and here != tag: write_atomic(os.path.join(stick, "VERSION"), tag + "\n")
        fresh = renewed(stick, full)
        return finish_definitions(stick, args, steps, f"this stick is up to date ({tag or 'the latest release'})") or fresh
    say(f"  {len(need)} file(s) to download" + (f", {len(retired)} file(s) to move aside" if retired else "") + ":")
    listing("new or changed", need, 3)
    listing("not part of this version", retired, 3)
    if not confirm(f"Update {len(need) + len(retired)} file(s)? The current ones are kept in a backup."):
        return EXIT_OK

    say(f"[4/{steps}] Downloading and checking the new files")
    names = [r.rsplit("/", 1)[-1] for r in new]
    unique = {b for b in names if names.count(b) == 1}
    modes, src_of, todo = {}, {}, []
    for r in need:
        dst = os.path.join(work, "files", *r.split("/")); src_of[r] = asset_for(r, assets, unique)
        try:
            if os.path.isfile(dst) and sha256(dst) == new[r]: continue   # from an update that was cut short
        except OSError: pass
        todo.append(r)
    inzip = {}
    if any(not src_of[r] for r in todo) and open_zip(): inzip = {r: zf.getinfo(prefix + r) for r in todo if (prefix + r) in znames}
    plain = sum(src_of[r]["size"] for r in todo if src_of[r])
    packed = [i for r, i in inzip.items() if not src_of[r]]
    room(plain + sum(i.file_size for i in packed))
    if zf and isinstance(zf.fp, RemoteZip): zf.fp.want = sum(i.compress_size for i in packed)
    if todo: say(f"  Downloading about {max(1, (plain + sum(i.compress_size for i in packed)) >> 20)} MB...")
    for r in sorted(todo, key=lambda r: (src_of[r] is None, inzip[r].header_offset if r in inzip else 0)):   # in the zip's own order, so nothing is asked for twice
        dst = os.path.join(work, "files", *r.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        a = src_of[r]
        ok = False
        if a:
            try: fetch(a["url"], dest=dst); ok = sha256(dst) == new[r]
            except Exception as e:
                if getattr(e, "errno", None) in DISK_ERRORS and not isinstance(e, urllib.error.URLError): raise Stop(net_reason(e))
                ok = False
        if not ok:
            z = open_zip()
            if not z or (prefix + r) not in znames:
                if a: raise Stop(f"the downloaded copy of {r} doesn't match its fingerprint, so nothing was changed. "
                                 "Try again later; if it keeps happening, the download is being tampered with")
                raise Stop(f"the release doesn't contain {r}, so nothing was changed. Try again later")
            try:
                with z.open(prefix + r) as src, open(dst, "wb") as out: shutil.copyfileobj(src, out, 1 << 20)
            except (OSError, zipfile.BadZipFile, RuntimeError, EOFError, NotImplementedError, zlib.error, http.client.HTTPException) as e:
                if lost(e): raise stop_for(e)
                if getattr(e, "errno", None) in DISK_ERRORS: raise Stop(net_reason(e))
                raise Stop(f"the downloaded {zip_name} is damaged, so nothing was changed. Try again later")
            modes[r] = z.getinfo(prefix + r)
        try: good = sha256(dst) == new[r]
        except OSError: good = False
        if not good:
            raise Stop(f"the downloaded copy of {r} doesn't match its fingerprint. Nothing was changed. "
                       "Try again later; if it keeps happening, the download is being tampered with")
        durable(dst)
    say(f"  All {len(need)} downloaded file(s) match their fingerprints.")

    say(f"[5/{steps}] Backing up and replacing")
    write_atomic(os.path.join(work, MANIFEST), text); write_atomic(os.path.join(work, MANIFEST + ".sig"), sigtext)
    write_atomic(os.path.join(work, READY), json.dumps({"tag": tag, "modes": {r: file_mode(r, z) & 0o777 for r, z in modes.items()}}))
    rel_b = swap(stick, work, full, need, retired, tag, {r: file_mode(r, z) for r, z in modes.items()})
    shutil.rmtree(work, ignore_errors=True)
    say(f"  Updated {len(need)} file(s)" + (f", moved {len(retired)} old one(s) aside" if retired else "") + f". The previous files are kept in {rel_b}.")
    if any(r.startswith("Unbrick.app/") for r in retired): say("  The Mac app on this stick is now Unbrick-Mac.zip: open that on a Mac to get the app.")
    altered, gone, _, unreadable = compare(stick, {r: new[r] for r in need})
    if altered or gone or unreadable:
        finish_definitions(stick, args, steps)
        say("  WARNING: some updated files don't read back correctly. The stick may be failing; copy it to a new one.")
        return EXIT_CANT   # never "done", and not "only the definitions"
    cmd_spare(stick, args)   # so heal can mend the new files without internet
    fresh = renewed(stick, full)
    return finish_definitions(stick, args, steps, f"this stick is now {tag or 'the latest release'}. {REOPEN}") or fresh


REOPEN = "Close Unbrick and open it again to use the new version"

def renewed(stick, expected):
    if renew_start_file(stick, expected): return EXIT_OK
    say(f"  WARNING: \"{START_EXE}\" at the top of the stick is still the old app: it couldn't be replaced. Close Unbrick and run the update once more.")
    return EXIT_CANT


def ed25519_ok(public, msg, sig):
    """RFC 8032 signature check. Also in ed25519verify.py; kept here because this file must work alone, on a stick where
    other files are missing or empty. It can only check signatures, not make them."""
    P, L = 2 ** 255 - 19, 2 ** 252 + 27742317777372353535851937790883648493
    D = -121665 * pow(121666, P - 2, P) % P
    def add(p, q):
        a, b, c, d = (p[1] - p[0]) * (q[1] - q[0]), (p[1] + p[0]) * (q[1] + q[0]), 2 * p[3] * q[3] * D, 2 * p[2] * q[2]
        e, f, g, h = b - a, d - c, d + c, b + a
        return e * f % P, g * h % P, f * g % P, e * h % P
    def mul(n, p):
        q = (0, 1, 1, 0)
        while n:
            if n & 1: q = add(q, p)
            p = add(p, p); n >>= 1
        return q
    def point(b):
        y = int.from_bytes(b, "little"); sign = y >> 255; y &= (1 << 255) - 1
        x2 = (y * y - 1) * pow(D * y * y + 1, P - 2, P) % P; x = pow(x2, (P + 3) // 8, P)
        if (x * x - x2) % P: x = x * pow(2, (P - 1) // 4, P) % P
        if y >= P or (x * x - x2) % P or (not x and sign): raise ValueError
        x = P - x if x & 1 != sign else x
        return x, y, 1, x * y % P
    try:
        if len(public) != 32 or len(sig) != 64: return False
        s = int.from_bytes(sig[32:], "little")
        if s >= L: return False
        x, y, _, xy = point(public); k = int.from_bytes(hashlib.sha512(sig[:32] + public + msg).digest(), "little") % L
        r = add(mul(s, point(bytes([0x58]) + b"\x66" * 31)), mul(k, (P - x, y, 1, P - xy)))   # [S]B - [k]A must be R exactly
        z = pow(r[2], P - 2, P)
        return int.to_bytes(r[1] * z % P | (r[0] * z % P & 1) << 255, 32, "little") == sig[:32]
    except ValueError: return False


def signed(text, sigtext):
    if not UPDATE_PUBLIC_KEYS: return True
    try: return any(ed25519_ok(bytes.fromhex(k), text.encode("utf-8"), bytes.fromhex(sigtext.strip())) for k in UPDATE_PUBLIC_KEYS)
    except ValueError: return False


def tool_of(rel): return "/".join(rel.split("/")[:3])   # Tools/Windows/clamav/x.dll -> Tools/Windows/clamav


def kept_tools(stick, old, new):
    """Tools the full edition of the stick was built with (Python for Windows, TestDisk, phone tools...) that the download
    doesn't carry: they stay where they are, and stay on the list. -> {path: fingerprint}"""
    ours = {tool_of(r) for r in new}
    return {r: h for r, h in old.items() if r not in new and r.startswith("Tools/") and tool_of(r) not in ours and not r.startswith(OWN_DIRS)
            and os.path.isfile(os.path.join(stick, r))}


def retired_files(stick, old, new):
    """What an update moves to Backups: files only the old version had, and anything in ScanAndFix, or among the tools the
    new version brings, that isn't part of it (left by an update that was cut short, say: verify warns while it's there)."""
    stay = kept_tools(stick, old, new)
    out = {r for r in old if r not in new and r not in stay and not r.startswith(OWN_DIRS) and os.path.isfile(os.path.join(stick, r))}
    if any(r.startswith("Tools/") or "/" not in r for r in out): out -= set(extras_owned(stick))   # downloaded by the stick itself
    ours = {tool_of(r) for r in new}
    out |= {r for r in walk(stick, ("ScanAndFix", "Tools")) if r not in new and (r.startswith("ScanAndFix/") or tool_of(r) in ours)}
    low = {r.lower(): r for r in new}
    def same(r):   # only the capitals changed, and FAT/exFAT/Mac sticks see one file
        try: return r.lower() in low and os.path.samefile(os.path.join(stick, r), os.path.join(stick, low[r.lower()]))
        except OSError: return False
    return sorted(r for r in out if not same(r))


def swap(stick, work, new, need, retired, tag, modes, undo=True):
    """Put the downloaded, checked files in place, one at a time. A file is always either the old one or the new one, so
    a stick pulled out half-way still starts; READY stays until the end, so the next run finishes the job (resume)."""
    bdir = os.path.join(stick, "Backups", "update-" + time.strftime("%Y%m%d-%H%M%S"))
    moved, placed = [], []   # (target, backup) pairs and brand-new files, for putting things back on failure
    try:
        os.makedirs(bdir, exist_ok=True)
        for r in (MANIFEST, "VERSION"):
            if os.path.isfile(os.path.join(stick, r)): shutil.copy2(os.path.join(stick, r), os.path.join(bdir, r))
        for r in need:
            t, b, src = os.path.join(stick, *r.split("/")), os.path.join(bdir, *r.split("/")), os.path.join(work, "files", *r.split("/"))
            os.makedirs(os.path.dirname(t), exist_ok=True); os.makedirs(os.path.dirname(b), exist_ok=True)
            old_mode, done = None, False
            if os.path.isfile(t):
                old_mode = os.stat(t).st_mode & 0o777
                try:
                    if os.path.getsize(t) <= SPARE_MAX: shutil.copy2(t, b); os.replace(src, t); done = True
                except OSError: pass   # no room for a copy, or a program that's running (Windows): move it instead
                if not done: os.replace(t, b)
                moved.append((t, b))
            if not done:
                if old_mode is None: placed.append(t)
                os.replace(src, t)
            if os.name == "posix":
                try: os.chmod(t, modes.get(r) or file_mode(r, None, old_mode))
                except OSError: pass   # exFAT/FAT sticks don't keep permissions
        for r in retired:
            t, b = os.path.join(stick, *r.split("/")), os.path.join(bdir, *r.split("/"))
            os.makedirs(os.path.dirname(b), exist_ok=True); os.replace(t, b); moved.append((t, b))
        write_atomic(os.path.join(stick, MANIFEST), manifest_text(new))
        if tag: write_atomic(os.path.join(stick, "VERSION"), tag + "\n")
        if hasattr(os, "sync"): os.sync()   # everything on the stick before the spare downloads go
        return os.path.relpath(bdir, stick)
    except (OSError, KeyboardInterrupt):
        if not undo: raise Stop("the update couldn't be finished (the stick may be full, locked or unplugged, or a file is in use). Close the Unbrick app and run the update again: it carries on")
        stuck = 0
        for t in placed:
            try: os.remove(t)   # our own new copy, not user data
            except FileNotFoundError: pass
            except OSError: stuck += 1
        for t, b in moved:
            try: os.replace(b, t)
            except OSError: stuck += 1
        for f in (MANIFEST, "VERSION"):
            b = os.path.join(bdir, f)
            if os.path.isfile(b):
                try: shutil.copy2(b, os.path.join(stick, f))
                except OSError: stuck += 1
        if stuck or not os.path.isdir(os.path.join(stick, "ScanAndFix")):
            raise Stop("the stick stopped answering part-way (was it unplugged?). Plug it back in and run the update again: it finishes the job")
        shutil.rmtree(work, ignore_errors=True)
        raise Stop("a file on the stick couldn't be replaced (it may be in use, or the stick is full or locked). "
                   "Everything was put back as it was. Close the Unbrick app and try again")


def resume(stick):
    """Finish an update that was cut short while files were being swapped (stick unplugged, power cut). No internet needed:
    the new files are still on the stick, and they are checked again first. -> True if the update is now complete."""
    work = os.path.join(stick, STAGING)
    if not os.path.isfile(os.path.join(work, READY)): return False
    try:
        with open(os.path.join(work, READY), encoding="utf-8") as f: info = json.load(f)
        tag = str(info.get("tag") or "")
        with open(os.path.join(work, MANIFEST), encoding="utf-8", newline="") as f: text = f.read()
        with open(os.path.join(work, MANIFEST + ".sig"), encoding="ascii") as f:
            if not signed(text, f.read()): return False
        new = parse_manifest(text)
        here = version_of(stick)
        if vtuple(tag) and vtuple(here) and vtuple(tag) < vtuple(here): return False   # a newer version was copied on since
        def matches(p, h):
            try: return os.path.isfile(p) and sha256(p) == h
            except OSError: return False
        need = [r for r, h in sorted(new.items()) if not matches(os.path.join(stick, r), h)]
        if not all(matches(os.path.join(work, "files", *r.split("/")), new[r]) for r in need): return False
        try: old = read_manifest(stick) or {}
        except Stop: old = {}
        modes = {r: m for r, m in (info.get("modes") or {}).items() if isinstance(m, int)}
    except (OSError, ValueError, AttributeError, Stop): return False
    say("  The last update was cut short. Finishing it now with the files already on the stick...")
    full = {**new, **kept_tools(stick, old, new)}
    rel_b = swap(stick, work, full, need, retired_files(stick, old, new), tag, modes, undo=False)   # half of it is in place already: only forwards from here
    shutil.rmtree(work, ignore_errors=True); renew_start_file(stick, full)
    say(f"  Finished: this stick is now {tag or 'up to date'}. The previous files are kept in {rel_b}.")
    return True


def confirm(question):
    if os.environ.get("MODE") == "auto" or ARGS.get("yes"): return True
    if os.environ.get("MODE") == "scan": return False
    if not sys.stdin or not sys.stdin.isatty(): return True   # the app's Update button: pressing it was the answer
    try: yes = input(f"  {question} [y/N] ").strip().lower().startswith("y")
    except EOFError: yes = False
    if not yes: say("  Nothing was changed.")
    return yes


# ---------------------------------------------------------------- virus definitions

def find_freshclam(stick):
    """The stick's own freshclam for this system, else an installed one. -> (path, extra environment) or (None, None)."""
    if os.environ.get("UNBRICK_FRESHCLAM"): return os.environ["UNBRICK_FRESHCLAM"], {}
    s, m = platform.system(), platform.machine().lower()
    m = {"arm64": "aarch64", "amd64": "x86_64"}.get(m, m)
    if s == "Darwin": home = os.path.join(stick, "Tools", "Mac", "clamav"); exe = os.path.join(home, "bin", "freshclam")
    elif s == "Linux": home = os.path.join(stick, "Tools", "Linux", f"clamav-{m}"); exe = os.path.join(home, "bin", "freshclam")
    elif s == "Windows": home = os.path.join(stick, "Tools", "Windows", "clamav"); exe = os.path.join(home, "freshclam.exe")
    else: home = exe = ""
    env = {}
    if exe and os.path.isfile(exe):
        for c in (os.path.join(home, "etc", "certs"), os.path.join(home, "certs")):
            if os.path.isdir(c): env["CVD_CERTS_DIR"] = c; break
        lib = os.path.join(home, "lib")
        if s == "Linux" and os.path.isdir(lib): env["LD_LIBRARY_PATH"] = lib + os.pathsep + os.environ.get("LD_LIBRARY_PATH", "")
        if s == "Darwin" and os.path.isdir(lib): env["DYLD_FALLBACK_LIBRARY_PATH"] = lib
        return exe, env
    w = shutil.which("freshclam")
    return (w, {}) if w else (None, None)


def refresh_definitions(stick):
    exe, env = find_freshclam(stick)
    if not exe:
        say("  WARNING: there's no virus definition updater on this stick for this computer. Rebuild the stick to add one.")
        return EXIT_WARN
    db = os.path.join(stick, "Tools", "clamav-db")
    try: os.makedirs(db, exist_ok=True)
    except OSError:
        say("  WARNING: couldn't write the virus definitions folder. Check the stick isn't full or locked.")
        return EXIT_WARN
    tmp = tempfile.mkdtemp(prefix="unbrick-fc-")
    conf = os.path.join(tmp, "freshclam.conf")
    lines = [f"DatabaseDirectory {db}", "DatabaseMirror database.clamav.net"]
    if hasattr(os, "geteuid") and os.geteuid() == 0: lines.append("DatabaseOwner root")   # no 'clamav' user needed
    try:
        with open(conf, "w") as f: f.write("\n".join(lines) + "\n")
        p = subprocess.run([exe, f"--config-file={conf}", "--stdout"], env=dict(os.environ, **env),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                           timeout=1800, text=True, errors="replace")
        out, rc = p.stdout or "", p.returncode
    except subprocess.TimeoutExpired:
        say("  WARNING: the virus definition download took too long and was stopped. Try again on a faster connection.")
        return EXIT_WARN
    except OSError:
        say("  WARNING: the virus definition updater couldn't start on this computer. Rebuild the stick or try another computer.")
        return EXIT_WARN
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if rc in (0, 1):   # 0 updated, 1 already up to date
        say("  Virus definitions are up to date.")
        return EXIT_OK
    low = out.lower()
    if "cool-down" in low or "cooldown" in low or "429" in low:
        say("  WARNING: the virus definition server asked us to wait. Try again in a few hours.")
    elif any(w in low for w in ("can't connect", "connection", "resolve", "timeout", "timed out", "network")):
        say("  WARNING: couldn't reach the virus definition server. Check the internet connection and try again.")
    elif any(w in low for w in ("space", "write", "permission", "lock")):
        say("  WARNING: couldn't save the virus definitions. Check the stick isn't full or locked.")
    else:
        say("  WARNING: the virus definitions couldn't be updated. Try again later.")
    return EXIT_WARN


def finish_definitions(stick, args, steps, done=""):
    rc = EXIT_OK
    if not args["no_definitions"]:
        say(f"[{steps}/{steps}] Refreshing virus definitions")
        rc = refresh_definitions(stick)
    if done: say(f"  Done{', apart from the virus definitions' if rc else ''}: {done}.")
    return rc


def cmd_definitions(stick, args):
    say("[1/1] Refreshing virus definitions")
    return refresh_definitions(stick)


# ---------------------------------------------------------------- command line

ARGS = {}

# ---------------------------------------------------------------- self-repair

SPARE = ".unbrick-spare"
SPARE_DIRS = ("ScanAndFix", "brand")        # small and vital: kept twice on the drive so it can mend itself offline
SPARE_MAX = 20 << 20

def spare_path(stick, h): return os.path.join(stick, SPARE, h[:2], h)

def cmd_spare(stick, args):
    """Keep a spare copy of every vital file (named by its fingerprint) so heal can fix the drive without internet."""
    expected = read_manifest(stick)
    if not expected: raise Stop(f"there's no {MANIFEST} to make spares from")
    n = 0
    for rel, h in expected.items():
        if rel.split("/")[0] not in SPARE_DIRS: continue
        src, dst = os.path.join(stick, rel), spare_path(stick, h)
        if os.path.isfile(dst) or not os.path.isfile(src) or os.path.getsize(src) > SPARE_MAX: continue
        try:
            if sha256(src) != h: continue          # never keep a spare of a file that's already damaged
            os.makedirs(os.path.dirname(dst), exist_ok=True); shutil.copyfile(src, dst + ".tmp"); os.replace(dst + ".tmp", dst); n += 1
        except OSError: pass
        try: os.remove(dst + ".tmp")
        except OSError: pass
    keep = set(expected.values())
    for d, _, fs in os.walk(os.path.join(stick, SPARE)):   # spares of older versions only take up room
        for f in fs:
            if f not in keep and f != SEEN:
                try: os.remove(os.path.join(d, f))
                except OSError: pass
    if args.get("cmd") == "spare": say(f"  Spare copies ready ({n} new).")
    return EXIT_OK

def drive_roots():
    """The top folder of every drive that is plugged in."""
    roots = []
    if platform.system() == "Windows":
        roots = [f"{c}:\\" for c in "DEFGHIJKLMNOPQRSTUVWXYZ"]
    else:
        def ls(d):
            try: return [os.path.join(d, n) for n in sorted(os.listdir(d))]
            except OSError: return []
        for base in ("/Volumes", "/media", "/run/media", "/mnt"):
            for p in ls(base): roots += [p] + (ls(p) if base in ("/media", "/run/media") else [])
    return roots

def other_drives(stick):
    """Other Unbrick drives plugged in (stick, memory card, its boot partition): places to borrow a good file from."""
    out = []
    for r in drive_roots():
        for c in (os.path.join(r, "System files"), r):
            if os.path.isfile(os.path.join(c, "ScanAndFix", "selfcheck.py")) and os.path.realpath(c) != os.path.realpath(stick):
                out.append(c); break
    return out

SEEN = "seen.json"

def good_lately(stick):
    """The app looks at the stick each time it opens, and reading over 200 MB of scanners off a slow stick every time
    would hold up everything else. So a Tools file that was found good, and hasn't changed in size or date since, is read
    again only after a week. The scripts are always read in full, and so is everything in "verify" and "update".
    -> {path: [size, date, fingerprint, when it was read]}"""
    try:
        with open(os.path.join(stick, SPARE, SEEN), encoding="utf-8") as f: d = json.load(f)
        return {r: v for r, v in d.items() if isinstance(v, list) and len(v) == 4 and isinstance(v[3], int)}
    except (OSError, ValueError, AttributeError): return {}


def cmd_heal(stick, args):
    """Find damaged or missing files and put back good copies: from the spare store, the copies an update keeps, then any
    other Unbrick drive plugged in, then (if online) the latest signed release. Every copy is checked against its
    fingerprint first. An update that was cut short is finished instead, when there is internet."""
    quiet = args.get("quiet")
    if not quiet: say("[1/1] Checking the stick's own files and mending damaged ones")
    resume(stick)
    cut = cut_short(stick)
    try: expected = read_manifest(stick)
    except Stop as e:
        if not cut:
            say("  The stick's list of its own files is still damaged. Connect to the internet and run the update to get a good one.")   # the app looks for "still damaged"
            return EXIT_WARN
        expected = {}
    if expected is None:
        if not quiet: say(f"  Not checked: there's no {MANIFEST} here.")
        return EXIT_CANT
    seen = good_lately(stick) if quiet else None; known = dict(seen or {})
    altered, gone, unexpected, unreadable = compare(stick, expected, quiet=quiet, seen=seen)
    bad = altered + gone + unreadable
    if seen != known:
        try: os.makedirs(os.path.join(stick, SPARE), exist_ok=True); write_atomic(os.path.join(stick, SPARE, SEEN), json.dumps(seen))
        except OSError: pass
    if expected and not bad:
        cmd_spare(stick, args); fresh = renewed(stick, expected)
        big = os.path.join(stick, STAGING, "stick.zip")   # over 1 GB, left by an update that was stopped while downloading
        try:
            if time.time() - os.path.getmtime(big) > 3600: os.remove(big)
        except OSError: pass
        extra = [r for r in unexpected if r.startswith("ScanAndFix/")]
        if extra:
            say(f"  {len(extra)} file(s) in ScanAndFix aren't part of Unbrick. Run the update to move them aside (they are kept in Backups):"); listing("added", extra, 10)
            return EXIT_WARN
        if fresh: return EXIT_WARN
        if not quiet: say(f"  All {len(expected)} files are healthy.")
        return EXIT_OK
    online = dict(args, no_definitions=True)
    if cut:
        say("  The last update was cut short, so some files are missing. Getting the rest...")
        try:
            cmd_update(stick, online); expected = read_manifest(stick) or {}; bad = compare(stick, expected); bad = bad[0] + bad[1] + bad[3]
            if expected and not bad: return EXIT_OK
        except Stop as e: say(f"  Couldn't get them: {e}.")
        if not expected: say("  The stick's files are still damaged. Connect to the internet and run the update."); return EXIT_WARN
    say(f"  {len(bad)} file(s) need mending.")
    others = other_drives(stick); fixed, left = [], []; tmp = os.path.join(stick, SPARE, "heal.tmp")
    backups = os.path.join(stick, "Backups")
    try: kept = [os.path.join(backups, d) for d in sorted(os.listdir(backups), reverse=True) if d.startswith("update-")]
    except OSError: kept = []
    kept.append(os.path.join(stick, STAGING, "files"))
    for rel in bad:
        h = expected[rel]; dst = os.path.join(stick, rel)
        cands = [spare_path(stick, h)] + [os.path.join(o, rel) for o in kept + others] + [spare_path(o, h) for o in others]
        for c in cands:
            try:
                if os.path.isfile(c) and sha256(c) == h:
                    os.makedirs(os.path.dirname(dst), exist_ok=True); os.makedirs(os.path.dirname(tmp), exist_ok=True)
                    shutil.copyfile(c, tmp); durable(tmp); os.replace(tmp, dst)
                    if os.name == "posix":
                        try: os.chmod(dst, file_mode(rel))
                        except OSError: pass
                    if sha256(dst) == h: fixed.append(rel); break
            except OSError: continue
        else: left.append(rel)
    listing("FIXED", fixed, 10)
    if left:
        say(f"  {len(left)} file(s) had no good copy nearby.")
        if args.get("yes") and not cut:
            say("  Fetching genuine copies from the latest signed release...")
            try:
                rc = cmd_update(stick, online); now = read_manifest(stick) or {}; bad = compare(stick, now)
                left = bad[0] + bad[1] + bad[3]                 # an update that had nothing newer to give leaves them damaged
                if not left: return rc
            except Stop as e: say(f"  Couldn't download them: {e}.")
        listing("still damaged", left)
        if unreadable: say("  Some files couldn't even be read: this drive may be wearing out. Copy it to a new one (Card keeper).")
        say(f"  {len(left)} file(s) are still damaged. Connect to the internet and run the update to get good copies.")
        return EXIT_WARN
    if renewed(stick, expected): return EXIT_WARN
    say("  Everything mended. The drive is as it was built.")
    return EXIT_OK

COMMANDS = {"heal": cmd_heal, "spare": cmd_spare, "manifest": cmd_manifest, "verify": cmd_verify, "guard": cmd_guard, "update": cmd_update, "definitions": cmd_definitions}
USAGE = "Use: selfcheck.py heal [--yes] [--quiet] | spare | manifest | verify [--force] | guard [--force] -- COMMAND | update [--yes] [--check] | definitions  (options: --stick PATH)"


def parse(argv):
    a = {"cmd": None, "stick": None, "api": None, "force": False, "yes": False, "no_definitions": False, "check": False, "rest": []}
    i = 0
    while i < len(argv):
        x = argv[i]
        if x == "--": a["rest"] = argv[i + 1:]; break
        if x in ("--stick", "--api"):
            if i + 1 >= len(argv) or not argv[i + 1].strip(): raise Stop(f"{x} needs a value. {USAGE}")
            a[x[2:]] = argv[i + 1]; i += 2; continue
        if x == "--force": a["force"] = True
        elif x == "--yes": a["yes"] = True
        elif x == "--no-definitions": a["no_definitions"] = True
        elif x == "--check": a["check"] = True
        elif x == "--quiet": a["quiet"] = True
        elif x in ("-h", "--help", "help"): a["cmd"] = "help"
        elif x in COMMANDS and not a["cmd"]: a["cmd"] = x
        else: raise Stop(f"'{x}' isn't something selfcheck understands. {USAGE}")
        i += 1
    return a


def main(argv):
    global ARGS
    try:
        ARGS = parse(argv)
        if ARGS["cmd"] == "help": say(__doc__.strip()); return EXIT_OK
        if not ARGS["cmd"]: raise Stop(f"no task was given. {USAGE}")
        try: sys.stdout.reconfigure(errors="replace")   # a stick or folder name this screen can't show must not stop the check
        except (AttributeError, ValueError): pass
        stick = choose_stick(ARGS["stick"])
        return COMMANDS[ARGS["cmd"]](stick, ARGS)
    except Stop as e:
        say(f"  Couldn't finish: {e}.")
        return EXIT_CANT
    except KeyboardInterrupt:
        say("  Stopped. Anything half-downloaded was thrown away; the stick's files were not changed.")
        return 130
    except MemoryError:
        say("  Couldn't finish: this computer ran out of memory. Close other programs and try again.")
        return EXIT_CANT
    except Exception:
        say("  Couldn't finish: something unexpected went wrong. Nothing on the stick was deleted; try again, "
            "and if it keeps happening rebuild the stick.")
        return EXIT_CANT


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
