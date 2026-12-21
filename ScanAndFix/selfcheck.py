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
  python3 selfcheck.py definitions         refresh the virus definitions with the stick's own freshclam

Options: --stick PATH (default: the folder above ScanAndFix), --api URL (release metadata, for testing),
--no-definitions (update only: skip the virus definitions).

What is fingerprinted: everything under ScanAndFix/, Tools/ (not Tools/clamav-db, which changes daily),
brand/, and the apps at the top of the stick (Unbrick.exe, Unbrick.app, Unbrick.desktop).
MANIFEST.sha256 uses the same layout as `sha256sum`, so `sha256sum -c MANIFEST.sha256` works too.

verify exit codes: 0 all good, 1 something outside the repair scripts differs (warning), 2 can't check
(no fingerprint list on a developer copy), 3 the repair scripts were altered (repairs are refused).
Uses only the Python 3 standard library.
"""
import hashlib, json, os, platform, re, shutil, subprocess, sys, tempfile, time, urllib.error, urllib.parse, urllib.request, zipfile

API = "https://api.github.com/repos/arancool3000/unbrick/releases/latest"
MANIFEST = "MANIFEST.sha256"
# Updates are only installed if the release's fingerprint list is signed by one of these keys (Ed25519, hex).
UPDATE_PUBLIC_KEYS = ["ecb26bb0cf2e11ca9c5b7161da8623c108b38d6ba72eb84ad6a131a87283485d"]
SCOPE_DIRS = ("ScanAndFix", "Tools", "brand", "Unbrick.app")
ROOT_FILES = ("Unbrick.exe", "Unbrick.desktop", "Unbrick-Mac.zip")   # the phone edition ships the Mac app zipped
SKIP_DIRS = {"Tools/clamav-db"}                       # virus definitions change every day
JUNK_DIRS = {"__pycache__", ".Spotlight-V100", ".fseventsd", ".Trashes", "System Volume Information"}
JUNK_FILES = {".DS_Store", "Thumbs.db", "desktop.ini"}
STAGING = ".unbrick-update"
UA = "Unbrick-selfcheck"
EXIT_OK, EXIT_WARN, EXIT_CANT, EXIT_TAMPERED = 0, 1, 2, 3


class Stop(Exception):
    """A failure the person should read as one plain sentence."""


def say(s=""):
    print(s, flush=True)


def default_stick():
    if os.environ.get("UNBRICK_STICK"): return os.environ["UNBRICK_STICK"]
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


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
    return rel in ROOT_FILES or (parts[0] in SCOPE_DIRS and len(parts) > 1)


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
    os.replace(tmp, path)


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


def compare(stick, expected, only=None):
    """-> (altered, gone, unexpected, unreadable), each a sorted list of paths."""
    def wanted(r): return not only or r.split("/")[0] in only
    exp = {r: h for r, h in expected.items() if wanted(r)}
    have = set(walk(stick, only))
    altered, gone, unreadable = [], [], []
    for r, h in sorted(exp.items()):
        p = os.path.join(stick, r)
        if not os.path.isfile(p): gone.append(r); continue
        try:
            if sha256(p) != h: altered.append(r)
        except OSError: unreadable.append(r)
    extra = [r for r in have - set(exp)]
    owned = extras_owned(stick) if extra else {}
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
    altered, gone, unexpected, unreadable = compare(stick, expected, only)
    core = [r for r in altered + gone + unexpected + unreadable if r.startswith("ScanAndFix/")]
    if not (altered or gone or unexpected or unreadable):
        if not quiet: say(f"  All {len(expected) if not only else 'repair-script'} files match. The stick is as it was built.")
        return EXIT_OK
    if altered: say(f"  {len(altered)} file(s) have different contents from when the stick was built:"); listing("altered", altered)
    if gone: say(f"  {len(gone)} file(s) are missing:"); listing("gone", gone)
    if unexpected: say(f"  {len(unexpected)} file(s) were added that the stick never had:"); listing("added", unexpected)
    if unreadable: say(f"  {len(unreadable)} file(s) couldn't be read (the stick may be failing):"); listing("unreadable", unreadable)
    if core:
        say("  ALERT: the repair scripts on this stick have been changed. That is a security problem: a changed "
            "script runs with admin rights and could harm this computer.")
        if force:
            say("  WARNING: running anyway because --force was given. Only do this if you changed them yourself.")
            return EXIT_WARN
        say("  Repairs are blocked. Run the update to restore the genuine files, or rebuild the stick from a trusted copy.")
        return EXIT_TAMPERED
    say("  WARNING: some of the stick's tools or app files differ from when it was built. The repair scripts are fine, "
        "so repairs can run. Run the update to put the genuine files back.")
    return EXIT_WARN


def cmd_verify(stick, args):
    say("[1/1] Checking the stick's own files")
    return check(stick, force=args["force"])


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
    req = urllib.request.Request(url, headers={"User-Agent": UA, **({"Accept": accept} if accept else {})})
    with urllib.request.urlopen(req, timeout=60) as r:
        if dest is None:
            data = r.read((limit or 10 << 20) + 1)
            if len(data) > (limit or 10 << 20): raise Stop("the release information is unexpectedly large, so it wasn't trusted")
            return data
        n = 0
        with open(dest, "wb") as f:
            for chunk in iter(lambda: r.read(1 << 20), b""):
                f.write(chunk); n += len(chunk)
        return n


def net_reason(e):
    if isinstance(e, urllib.error.HTTPError):
        if e.code == 404: return "GitHub has no published release yet"
        if e.code in (403, 429): return "GitHub is limiting how often it can be asked. Try again in an hour"
        return f"GitHub answered with an error ({e.code}). Try again later"
    if isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError)) or "timed out" in str(e):
        return "couldn't reach GitHub. Check the internet connection and try again"
    return "the download failed. Try again later"


def vtuple(v):
    m = re.match(r"^\s*v?(\d+(?:\.\d+)*)", v or "")
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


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
    if not os.path.isdir(os.path.join(stick, "ScanAndFix")):
        raise Stop(f"there's no ScanAndFix folder in {stick}, so this doesn't look like an Unbrick stick")
    try:
        rel = json.loads(fetch(api, accept="application/vnd.github+json").decode("utf-8"))
    except Stop: raise
    except (ValueError, UnicodeDecodeError): raise Stop("the release information from GitHub couldn't be understood. Try again later")
    except Exception as e: raise Stop(net_reason(e))
    if not isinstance(rel, dict) or not isinstance(rel.get("assets"), list):
        raise Stop("the release information from GitHub couldn't be understood. Try again later")
    tag = str(rel.get("tag_name") or "").strip()
    try: here = open(os.path.join(stick, "VERSION"), encoding="utf-8").read().strip()
    except OSError: here = ""
    say(f"  This stick: {here or 'unknown version'}. Latest release: {tag or 'unnamed'}.")
    newer = vtuple(tag) and vtuple(here) and vtuple(tag) < vtuple(here)
    if args.get("check"):
        if tag and tag != here and not newer: say(f"UPDATE AVAILABLE {tag}"); return 10
        say("  This stick is up to date."); return EXIT_OK
    if newer:
        say("  This stick is newer than the latest release, so nothing was replaced.")
        return finish_definitions(stick, args, steps)

    assets = {}
    for a in rel["assets"]:
        if not isinstance(a, dict): continue
        name, url = str(a.get("name") or ""), str(a.get("browser_download_url") or "")
        if not name or not url: continue
        if remote and urllib.parse.urlparse(url).scheme != "https": continue   # never fall back to plain http
        assets[norm_asset(name)] = {"name": name, "url": url, "size": int(a.get("size") or 0)}

    say(f"[2/{steps}] Getting the release's fingerprint list")
    work = os.path.join(stick, STAGING)
    shutil.rmtree(work, ignore_errors=True)
    try: os.makedirs(work)
    except OSError: raise Stop("couldn't write to the stick. Check it isn't full or locked (read-only switch)")
    try:
        return update_from(stick, args, steps, assets, work, tag, here)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def update_from(stick, args, steps, assets, work, tag, here):
    zip_asset = assets.get(norm_asset("Unbrick-USB.zip")) or assets.get(norm_asset("Unbrick-Stick.zip"))
    zip_name = zip_asset["name"] if zip_asset else "Unbrick-USB.zip"
    zpath, zf, prefix, znames = os.path.join(work, "stick.zip"), None, "", set()

    def open_zip():
        nonlocal zf, prefix, znames
        if zf: return zf
        if not zip_asset: return None
        mb = max(1, zip_asset["size"] >> 20)
        free = shutil.disk_usage(stick).free
        if zip_asset["size"] and free < zip_asset["size"] * 2 + (50 << 20):
            raise Stop(f"the stick needs about {mb * 2 + 50} MB free for the update and has {free >> 20} MB. Free some space and try again")
        say(f"  Downloading {zip_name} ({mb} MB)...")
        try: fetch(zip_asset["url"], dest=zpath)
        except Exception as e: raise Stop(net_reason(e))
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
    except Exception as e: raise Stop(net_reason(e))
    # the fingerprint list must be signed by Unbrick's update key: a hacked GitHub account can't push a fake update
    sig = assets.get(norm_asset(MANIFEST + ".sig"))
    if UPDATE_PUBLIC_KEYS:
        if not sig: raise Stop("this release isn't signed, so it can't be trusted and nothing was changed")
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import ed25519verify
            sbytes = bytes.fromhex(fetch(sig["url"]).decode("ascii").strip())
            ok = any(ed25519verify.verify(bytes.fromhex(k), text.encode("utf-8"), sbytes) for k in UPDATE_PUBLIC_KEYS)
        except Stop: raise
        except Exception: ok = False
        if not ok: raise Stop("this release's signature doesn't match Unbrick's key, so nothing was changed")
        say("  Signature checked: this update really comes from Unbrick.")
    say(f"  {len(new)} files listed.")

    say(f"[3/{steps}] Comparing with this stick")
    old = {}
    try: old = read_manifest(stick) or {}
    except Stop: pass   # a damaged local list doesn't matter: the release's list is what we trust now
    need = []
    for r, h in sorted(new.items()):
        p = os.path.join(stick, r)
        try:
            if os.path.isfile(p) and sha256(p) == h: continue
        except OSError: pass
        need.append(r)
    retired = [r for r in sorted(old) if r not in new and os.path.isfile(os.path.join(stick, r))]
    if not need and not retired:
        say("  Every file already matches the latest release.")
        if old != new or (tag and here != tag):
            write_atomic(os.path.join(stick, MANIFEST), manifest_text(new))
            if tag: write_atomic(os.path.join(stick, "VERSION"), tag + "\n")
        return finish_definitions(stick, args, steps)
    say(f"  {len(need)} file(s) to download" + (f", {len(retired)} old file(s) no longer used" if retired else "") + ":")
    listing("new or changed", need, 10)
    listing("no longer used", retired, 10)
    if not confirm(f"Update {len(need) + len(retired)} file(s)? The current ones are kept in a backup."):
        return EXIT_OK

    say(f"[4/{steps}] Downloading and checking the new files")
    names = [r.rsplit("/", 1)[-1] for r in new]
    unique = {b for b in names if names.count(b) == 1}
    staged, modes = {}, {}
    for r in need:
        dst = os.path.join(work, "files", *r.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        a = asset_for(r, assets, unique)
        ok = False
        if a:
            try: fetch(a["url"], dest=dst); ok = sha256(dst) == new[r]
            except Exception: ok = False
        if not ok:
            z = open_zip()
            if not z or (prefix + r) not in znames:
                if a: raise Stop(f"the downloaded copy of {r} doesn't match its fingerprint, so nothing was changed. "
                                 "Try again later; if it keeps happening, the download is being tampered with")
                raise Stop(f"the release doesn't contain {r}, so nothing was changed. Try again later")
            try:
                with z.open(prefix + r) as src, open(dst, "wb") as out: shutil.copyfileobj(src, out, 1 << 20)
            except (OSError, zipfile.BadZipFile, RuntimeError):
                raise Stop(f"the downloaded {zip_name} is damaged, so nothing was changed. Try again later")
            modes[r] = z.getinfo(prefix + r)
        try: good = sha256(dst) == new[r]
        except OSError: good = False
        if not good:
            raise Stop(f"the downloaded copy of {r} doesn't match its fingerprint. Nothing was changed. "
                       "Try again later; if it keeps happening, the download is being tampered with")
        staged[r] = dst
    say(f"  All {len(staged)} downloaded file(s) match their fingerprints.")

    say(f"[5/{steps}] Backing up and replacing")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    bdir = os.path.join(stick, "Backups", f"update-{stamp}")
    moved, placed = [], []   # (target, backup) pairs and new targets, for putting things back on failure
    try:
        os.makedirs(bdir, exist_ok=True)
        for r in sorted(set(need) | set(retired) | {MANIFEST, "VERSION"}):
            t = os.path.join(stick, *r.split("/"))
            if not os.path.isfile(t): continue
            b = os.path.join(bdir, *r.split("/"))
            os.makedirs(os.path.dirname(b), exist_ok=True)
            if r in (MANIFEST, "VERSION"): shutil.copy2(t, b)
            else: os.replace(t, b); moved.append((t, b))   # a move works even for a running app on Windows
        for r in need:
            t = os.path.join(stick, *r.split("/"))
            os.makedirs(os.path.dirname(t), exist_ok=True)
            b = os.path.join(bdir, *r.split("/"))
            old_mode = os.stat(b).st_mode & 0o777 if os.path.isfile(b) else None
            os.replace(staged[r], t); placed.append(t)
            if os.name == "posix":
                try: os.chmod(t, file_mode(r, modes.get(r), old_mode))
                except OSError: pass   # exFAT/FAT sticks don't keep permissions
        write_atomic(os.path.join(stick, MANIFEST), manifest_text(new))
        if tag: write_atomic(os.path.join(stick, "VERSION"), tag + "\n")
    except (OSError, KeyboardInterrupt):
        for t in placed:
            try: os.remove(t)   # our own new copy, not user data
            except OSError: pass
        for t, b in moved:
            try: os.replace(b, t)
            except OSError: pass
        for f in (MANIFEST, "VERSION"):
            b = os.path.join(bdir, f)
            if os.path.isfile(b):
                try: shutil.copy2(b, os.path.join(stick, f))
                except OSError: pass
        raise Stop("a file on the stick couldn't be replaced (it may be in use, or the stick is full or locked). "
                   "Everything was put back as it was. Close the Unbrick app and try again")
    rel_b = os.path.relpath(bdir, stick)
    say(f"  Updated {len(need)} file(s); {len(retired)} old file(s) moved aside. The previous files are kept in {rel_b}.")
    altered, gone, _, unreadable = compare(stick, {r: new[r] for r in need})
    if altered or gone or unreadable:
        say("  WARNING: some updated files don't read back correctly. The stick may be failing; copy it to a new one.")
    else:
        say(f"  Checked again: the updated files match. This stick is now {tag or 'the latest release'}.")
    return finish_definitions(stick, args, steps)


def confirm(question):
    if os.environ.get("MODE") == "auto" or ARGS.get("yes"): return True
    if os.environ.get("MODE") == "scan": return False
    if not sys.stdin or not sys.stdin.isatty():
        say("  Nothing was changed: run again with --yes to update.")
        return False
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


def finish_definitions(stick, args, steps):
    if args["no_definitions"]: return EXIT_OK
    say(f"[{steps}/{steps}] Refreshing virus definitions")
    return refresh_definitions(stick)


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
    say(f"  Spare copies ready ({n} new).")
    return EXIT_OK

def other_drives(stick):
    """Other Unbrick drives plugged in (stick, memory card, its boot partition): places to borrow a good file from."""
    roots = []
    if platform.system() == "Windows":
        roots = [f"{c}:\\" for c in "DEFGHIJKLMNOPQRSTUVWXYZ"]
    else:
        for base in ("/Volumes", "/media", "/run/media", "/mnt"):
            try:
                for d in os.listdir(base):
                    p = os.path.join(base, d); roots.append(p)
                    if base in ("/media", "/run/media"): roots += [os.path.join(p, x) for x in os.listdir(p)] if os.path.isdir(p) else []
            except OSError: pass
    out = []
    for r in roots:
        for c in (os.path.join(r, "System files"), r):
            if os.path.isfile(os.path.join(c, "ScanAndFix", "selfcheck.py")) and os.path.realpath(c) != os.path.realpath(stick):
                out.append(c); break
    return out

def cmd_heal(stick, args):
    """Find damaged or missing files and put back good copies: from the spare store, then any other Unbrick drive
    plugged in, then (if online) the latest signed release. Every copy is checked against its fingerprint first."""
    quiet = args.get("quiet")
    expected = read_manifest(stick)
    if not expected:
        if not quiet: say(f"  Not checked: there's no {MANIFEST} here.")
        return EXIT_CANT
    altered, gone, _unexpected, unreadable = compare(stick, expected)
    bad = altered + gone + unreadable
    if not bad:
        if not quiet: say(f"  All {len(expected)} files are healthy.")
        cmd_spare(stick, args) if not os.path.isdir(os.path.join(stick, SPARE)) else None
        return EXIT_OK
    say(f"  {len(bad)} file(s) need mending.")
    others = other_drives(stick); fixed, left = [], []
    for rel in bad:
        h = expected[rel]; dst = os.path.join(stick, rel)
        cands = [spare_path(stick, h)] + [os.path.join(o, rel) for o in others] + [spare_path(o, h) for o in others]
        for c in cands:
            try:
                if os.path.isfile(c) and sha256(c) == h:
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copyfile(c, dst + ".heal"); os.replace(dst + ".heal", dst)
                    if sha256(dst) == h: fixed.append(rel); break
            except OSError: continue
        else: left.append(rel)
    for r in fixed: say(f"    FIXED: {r}")
    if left:
        say(f"  {len(left)} file(s) had no good copy nearby.")
        if args.get("yes"):
            say("  Fetching genuine copies from the latest signed release...")
            try: return cmd_update(stick, args)
            except Stop as e: say(f"  Couldn't download them: {e}.")
        else:
            say("  Connect to the internet and run: selfcheck.py heal --yes  (or plug in another Unbrick drive).")
        listing("still damaged", left)
        if unreadable: say("  Some files couldn't even be read: this drive may be wearing out. Copy it to a new one (Card keeper).")
        return EXIT_WARN
    say("  Everything mended. The drive is as it was built.")
    return EXIT_OK

COMMANDS = {"heal": cmd_heal, "spare": cmd_spare, "manifest": cmd_manifest, "verify": cmd_verify, "guard": cmd_guard, "update": cmd_update, "definitions": cmd_definitions}
USAGE = "Use: selfcheck.py heal [--yes] [--quiet] | spare | manifest | verify [--force] | guard [--force] -- COMMAND | update [--yes] | definitions  (options: --stick PATH)"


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
        stick = os.path.abspath(os.path.expanduser(ARGS["stick"] or default_stick()))
        if not os.path.isdir(stick): raise Stop(f"the folder {stick} doesn't exist. Check the stick is plugged in")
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
