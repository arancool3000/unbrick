"""Shared parts of the gadgets fixer: plain-English output, the undo log, finding memory cards, and
checking / repairing their file systems with a backup taken first.  Standard library only."""
import datetime, hashlib, json, os, re, secrets, shutil, stat, subprocess, sys, time

import fatfs

OS = "mac" if sys.platform == "darwin" else "windows" if os.name == "nt" else "linux"
MODE = (os.environ.get("MODE") or "ask").strip().lower()
MB = 1024 * 1024
HERE = os.path.dirname(os.path.abspath(__file__))
FLAGS = set()          # --yes-... options given on the command line


def _find_stick():
    if os.environ.get("UNBRICK_STICK"): return os.environ["UNBRICK_STICK"]
    p = HERE
    for _ in range(6):
        if os.path.isdir(os.path.join(p, "ScanAndFix")): return p
        p = os.path.dirname(p)
    return os.path.dirname(os.path.dirname(os.path.dirname(HERE)))


STICK = _find_stick()


UNDO_CMD = "ScanAndFix\\fixers\\gadgets\\gadgets.bat" if OS == "windows" else "bash ScanAndFix/fixers/gadgets/gadgets.sh"


class Stop(Exception):
    """A plain-English reason to stop. Printed as-is, never as a traceback."""


# ------------------------------------------------------------------ output (the same words the scanners print)

def say(msg=""):
    try: print(msg, flush=True)
    except UnicodeEncodeError: print(msg.encode("ascii", "replace").decode(), flush=True)

def ts(): return time.strftime("%H:%M:%S")
def step(title): say(""); say(f"[gadgets] {title}")
TALLY = {"found": [], "fixed": [], "warn": [], "unchecked": []}      # for the one closing line
def found(msg): TALLY["found"].append(msg); say(f"FOUND: {msg}")     # a live problem (the app counts these)
def fixed(msg): TALLY["fixed"].append(msg); say(f"{ts()} FIXED {msg}")
def warn(msg): TALLY["warn"].append(msg); say(f"{ts()} WARNING {msg}")
def note(msg): say(f"  {msg}")
def tip(msg): say(f"  TIP: {msg}")

def hsize(n):
    if n is None: return "unknown size"
    n = float(n)
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return f"{int(n)} bytes" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1000.0

def clean(s):
    if s is None: return ""
    if isinstance(s, bytes): s = s.decode("utf-8", "replace")
    return "".join(c if c.isprintable() else "?" for c in str(s)).strip()


def ask(question, auto_ok=False, flag=None):
    """MODE=scan: always no. MODE=auto: yes only when the step can be undone. Otherwise ask a person."""
    if flag and flag in FLAGS: say(f"  {question} -> yes ({flag})"); return True
    if MODE == "scan": say(f"  {question} -> skipped (scan only)"); return False
    if MODE == "auto":
        if auto_ok: say(f"  {question} -> yes (automatic, can be undone)"); return True
        say(f"  {question} -> skipped (a person has to say yes to this one)"); return False
    try:
        if sys.stdin and sys.stdin.isatty():
            a = input(f"  {question} [y/N] ")
        elif OS != "windows" and os.path.exists("/dev/tty"):
            with open("/dev/tty", "r+") as t:
                t.write(f"  {question} [y/N] "); t.flush(); a = t.readline()
        else:
            raise OSError
    except (OSError, EOFError):
        say(f"  {question} -> skipped (no one here to answer)"); return False
    return a.strip().lower() in ("y", "yes")


# ------------------------------------------------------------------ helpers that never raise

def run(cmd, timeout=3600, binary=False, env=None):
    kw = {} if binary else {"universal_newlines": True, "errors": "replace"}
    if OS == "windows": kw["creationflags"] = 0x08000000
    e = dict(os.environ, LC_ALL="C", LANG="C", **(env or {}))
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                           timeout=timeout, env=e, **kw)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, b"" if binary else "", b"" if binary else ""
    except (OSError, ValueError):
        return 127, b"" if binary else "", b"" if binary else ""

def which(*names):
    for n in names:
        p = shutil.which(n) or next((os.path.join(d, n) for d in ("/usr/sbin", "/sbin", "/usr/local/sbin")
                                     if os.path.isfile(os.path.join(d, n))), None)
        if p: return p
    return None

def ps_json(script, timeout=120):
    rc, out, _ = run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script], timeout)
    try: j = json.loads((out or "").strip() or "null")
    except ValueError: return []
    if j is None: return []
    return j if isinstance(j, list) else [j]

def plist(cmd):
    import plistlib
    rc, out, _ = run(cmd, binary=True, timeout=60)
    if rc != 0 or not out: return {}
    try: return plistlib.loads(out)
    except Exception: return {}

def is_admin():
    if OS == "windows":
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return os.geteuid() == 0

def sha256_file(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for b in iter(lambda: f.read(MB), b""): h.update(b)
        return h.hexdigest()
    except OSError:
        return None

def sha(b): return hashlib.sha256(b).hexdigest()

def jload(path, default=None):
    try:
        with open(path, encoding="utf-8") as f: return json.load(f)
    except (OSError, ValueError):
        return default

def jsave(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".new"
    # ensure_ascii: file names that aren't valid text (a card mounted with another character set) are kept exactly
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path)


FULL = "The stick (where backups are kept) is full or read-only, so nothing more was changed. Free some space and run it again."

def free_space(path):
    try: return shutil.disk_usage(path).free
    except OSError: return None

def user_home():
    """The real person's home folder, even when running as root through sudo or the app's administrator prompt."""
    h = os.environ.get("UNBRICK_HOME")
    if h and os.path.isdir(h): return h
    u = os.environ.get("SUDO_USER")
    if u and OS != "windows":
        try:
            import pwd
            return pwd.getpwnam(u).pw_dir
        except (ImportError, KeyError):
            pass
    return os.path.expanduser("~")

def chown_like_user(path):
    """Files made for the person while running as root should belong to them."""
    if OS == "windows" or os.geteuid() != 0: return
    try:
        st = os.stat(user_home())
        uid, gid = int(os.environ.get("SUDO_UID") or st.st_uid), int(os.environ.get("SUDO_GID") or st.st_gid)
        if uid > 0:
            for r, ds, fs in os.walk(path):
                for n in ds + fs: os.lchown(os.path.join(r, n), uid, gid)
            path, top = os.path.realpath(path), os.path.realpath(user_home())
            while path.startswith(top + os.sep): os.lchown(path, uid, gid); path = os.path.dirname(path)     # and the folders made on the way there
    except OSError:
        pass

def inside(root, rel):
    r = os.path.realpath(root)
    p = os.path.realpath(os.path.join(root, rel))
    return p if p == r or p.startswith(r.rstrip(os.sep) + os.sep) else None


# ------------------------------------------------------------------ the safety net: quarantine + undo log

def quarantine_base():
    for d in (os.path.join(STICK, "Quarantine", "gadgets"), os.path.join(user_home(), "Unbrick", "Quarantine", "gadgets")):
        try:
            os.makedirs(d, exist_ok=True)
            t = os.path.join(d, ".write-test")
            with open(t, "w") as f: f.write("ok")
            os.remove(t)
            return d
        except OSError:
            continue
    raise Stop("There's nowhere to keep a backup (the stick and this computer's home folder are read-only or full), "
               "so nothing was changed.")


class Session:
    """One run's undo log. Every change is recorded here *before* it is made; 'undo' replays it backwards."""

    def __init__(self, sid=None):
        base = quarantine_base()
        if sid is None:
            sid = time.strftime("%Y-%m-%d_%H%M%S") + f"{int(time.time() * 1000) % 1000:03d}-" + secrets.token_hex(2)
            self.dir = os.path.join(base, sid)
            os.makedirs(self.dir, exist_ok=True)
            self.data = {"id": sid, "created": datetime.datetime.now().isoformat(timespec="seconds"), "actions": []}
            self._save()
        else:
            self.dir = os.path.join(base, sid)
            self.data = jload(os.path.join(self.dir, "undo.json"))
            if not self.data: raise Stop(f"There's no undo record called {sid}.")
        self.id = sid
        self.announced = False

    def _save(self):
        try: jsave(os.path.join(self.dir, "undo.json"), self.data)
        except OSError: raise Stop(FULL)

    def add(self, action):
        self.data["actions"].append(action)
        try: self._save()
        except Stop:
            self.data["actions"].remove(action); raise
        if not self.announced:
            self.announced = True
            say(f"UNDO: everything this run changes can be put back with:  {UNDO_CMD} undo {self.id}")
        return action

    def update(self, action, **kw):
        action.update(kw); self._save()

    # --- files
    def move(self, path, reason):
        """Move a file or folder into this session's quarantine (never deleted) and log it."""
        rel = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(path))[:80] or "item"
        dst = os.path.join(self.dir, "files", f"{len(self.data['actions']):04d}-{rel}")
        try: os.makedirs(os.path.dirname(dst), exist_ok=True)
        except OSError: raise Stop(FULL)
        act = self.add({"t": "move", "src": os.path.abspath(path), "dst": dst, "why": reason, "done": False})
        try:
            shutil.move(path, dst)
        except (OSError, shutil.Error):
            if os.path.isdir(path) and os.path.lexists(dst):
                # a folder copied across only partly before the error: undo merges back whatever left the card
                self.update(act, partial=True)
                raise Stop("A folder on the card could not be moved completely; undo puts back anything that left it.")
            if os.path.lexists(path):     # nothing moved (the copy on the stick is extra): forget it
                _discard_copy(dst, self.dir)
                self.data["actions"].remove(act); self._save()
                raise Stop("A file on the card could not be moved (the card may be locked or read-only, or the stick is full).")
        self.update(act, done=True)
        return dst

    def backup_file(self, path):
        dst = os.path.join(self.dir, "files", f"{len(self.data['actions']):04d}-before-{os.path.basename(path)}")
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(path, dst)
        except OSError:
            raise Stop(FULL)
        if sha256_file(dst) != sha256_file(path): raise Stop("The backup copy didn't match, so nothing was changed.")
        return dst

    def replace(self, path, new_bytes):
        """Overwrite a file with new contents, keeping the old one for undo. A link (printer.cfg -> elsewhere)
        stays a link: the file it points to is the one changed."""
        path = os.path.realpath(path)
        bak = self.backup_file(path)
        act = self.add({"t": "replace", "path": os.path.abspath(path), "backup": bak, "done": False})
        st = os.stat(path)
        tmp = path + ".unbrick-new"
        try:
            with open(tmp, "wb") as f: f.write(new_bytes); f.flush(); os.fsync(f.fileno())
        except OSError:
            try: os.remove(tmp)          # only this tool's own half-written temporary file
            except OSError: pass
            raise
        try:
            os.chmod(tmp, stat.S_IMODE(st.st_mode))
            if OS != "windows": os.chown(tmp, st.st_uid, st.st_gid)
        except OSError:
            pass
        os.replace(tmp, path)
        self.update(act, done=True, sha_after=sha(new_bytes))

    def created(self, path):
        self.add({"t": "created", "path": os.path.abspath(path)})

    # --- raw sectors (file system repairs)
    def backup_sectors(self, raw, vol, extents):
        """Copy every byte range a repair may change to this session, with fingerprints, before the repair."""
        blob = os.path.join(self.dir, f"sectors-{len(self.data['actions']):04d}.bin")
        rows, pos = [], 0
        need = sum(l for _, l in extents)
        if (free_space(self.dir) or 0) < need + 8 * MB: raise Stop(FULL)
        try:
            with open(blob, "wb") as f:
                for off, ln in extents:
                    for o in range(off, off + ln, 4 * MB):
                        n = min(4 * MB, off + ln - o)
                        b = raw.read(o, n)
                        if len(b) != n: raise Stop("The card could not be read completely, so it was not repaired. Copy it first (see the guide).")
                        f.write(b); rows.append([o, n, pos, sha(b), None]); pos += n
                f.flush(); os.fsync(f.fileno())
        except OSError:
            raise Stop(FULL)
        return self.add({"t": "sectors", "dev": raw.path, "fs": vol.kind, "serial": vol.serial, "size": vol.size,
                         "voloff": vol.off, "blob": blob, "rows": rows, "done": False})

    def seal_sectors(self, act, raw):
        """After the repair: fingerprint what is there now, so undo can tell if the card changed again since."""
        changed = 0
        for r in act["rows"]:
            b = raw.read(r[0], r[1]); r[4] = sha(b)
            if r[4] != r[3]: changed += 1
        self.update(act, done=True)
        return changed

    def drop_if_unchanged(self, act, raw_path):
        """After a repair that failed before it changed anything (a locked card): forget its backup, so the run
        leaves no record of a change that never happened. Kept if any backed-up area reads differently now."""
        try:
            raw = fatfs.Raw(raw_path)
            try:
                for off, n, pos, before, after in act["rows"]:
                    if sha(raw.read(off, n)) != before: return False
            finally:
                raw.close()
        except fatfs.FsError:
            return False
        try: os.rename(act["blob"], act["blob"] + ".unused")     # a copy of bytes the card still holds
        except OSError: pass
        if act in self.data["actions"]:
            self.data["actions"].remove(act); self._save()
        return True

    def attr(self, path, old, new, how):
        return self.add({"t": "attr", "path": path, "old": old, "new": new, "how": how})

    def e2undo(self, dev, undo_file):
        return self.add({"t": "e2undo", "dev": dev, "file": undo_file})


def _discard_copy(dst, sdir):
    """An extra copy made on the stick by a move that then failed: the original is still on the card, so the copy
    is set aside inside the run's own folder (never deleted)."""
    try:
        if os.path.lexists(dst): os.rename(dst, os.path.join(sdir, "files", "unused-" + os.path.basename(dst)))
    except OSError:
        pass


def sessions():
    try: base = quarantine_base()
    except Stop: return []
    out = []
    for n in sorted(os.listdir(base)):
        if os.path.isfile(os.path.join(base, n, "undo.json")): out.append(n)
    return out


def undo(sid=None, device=None):
    """Put back everything one run changed, newest change first."""
    ids = sessions()
    if not ids: say("  Nothing to undo: no gadget repairs have been recorded on this stick."); return 0
    if sid is None:      # the newest run that still has something to put back
        sid = next((i for i in reversed(ids) if any(not a.get("undone") for a in
                    (jload(os.path.join(quarantine_base(), i, "undo.json"), {}) or {}).get("actions", []))), None)
        if sid is None: say("  Nothing left to undo: every recorded gadget repair has already been put back."); return 0
    if sid not in ids: raise Stop(f"There's no undo record called {clean(sid)}. Records here: {', '.join(ids[-5:])}")
    s = Session(sid)
    acts = list(reversed(s.data["actions"]))
    say(f"  Undoing run {sid}: {len(acts)} recorded change(s).")
    bad = 0
    final = any(a.get("t") == "note" and a.get("format") for a in acts)
    for a in acts:
        if a.get("undone"): continue
        try:
            ok = _undo_one(a, device)
        except Stop as e:
            warn(str(e)); ok = False
        except (OSError, fatfs.FsError, ValueError, KeyError, TypeError):
            warn("one change could not be put back (the card may be missing or read-only)"); ok = False
        if ok:
            a["undone"] = True; s._save()
        else:
            bad += 1
    if bad: warn(f"{bad} change(s) could not be put back. Plug the same card in and run undo again.")
    elif final: fixed(f"everything from run {sid} that can be put back was put back (formatting a card can't be reversed)")
    else: fixed(f"every change from run {sid} was put back")
    return 1 if bad else 0


def _undo_one(a, device):
    t = a["t"]
    if t == "move":
        if not a.get("done"):
            return _undo_partial_move(a)
        if not os.path.lexists(a["dst"]): raise Stop("a quarantined file is missing from the stick")
        dst = a["src"]
        if not os.path.isdir(os.path.dirname(dst)):
            raise Stop("a file's original folder isn't there (is the card plugged in and open?)")
        if os.path.exists(dst):
            base, ext = os.path.splitext(dst); dst = f"{base} (restored){ext}"
        shutil.move(a["dst"], dst)
        note("put back one moved file"); return True
    if t == "replace":
        if not a.get("done"): return True
        if not os.path.isfile(a["path"]): raise Stop("a changed file isn't there to put back (is the card open?)")
        if a.get("sha_after") and sha256_file(a["path"]) not in (a["sha_after"], sha256_file(a["backup"])):
            # edited again after the fix: that newer version is kept next to the backup, never lost
            keep = a["backup"] + ".changed-later"
            shutil.copy2(a["path"], keep)
            note(f"{os.path.basename(a['path'])} was edited after the fix; that version is kept in {keep}")
        shutil.copy2(a["backup"], a["path"])
        note("put back one file's earlier version"); return True
    if t == "created":
        p = a["path"]
        if os.path.exists(p):
            q = os.path.join(quarantine_base(), "undone-" + time.strftime("%Y%m%d%H%M%S-") + os.path.basename(p))
            shutil.move(p, q)
            note("moved a file this tool had added to the stick's Quarantine folder")
        return True
    if t == "attr":
        return set_attr_api(a["path"], a["old"], a["how"])
    if t == "note":
        if a.get("format"):
            note(f"the card was formatted on request, which can't be reversed; its files were copied back, and a copy stays in {a.get('where')}")
        return True
    if t == "e2undo":
        if not os.path.isfile(a["file"]): return True      # that pass never started, so it changed nothing
        dev = device or a["dev"]
        if not which("e2undo"): raise Stop("e2undo isn't available here; undo this on Linux")
        state = Mount.release(dev)
        rc, _, _ = run([which("e2undo"), a["file"], dev])
        Mount.restore(state)
        if rc != 0: raise Stop("the Linux card repair could not be undone (the card changed since?)")
        note("put back the card's file system as it was before the repair"); return True
    if t == "sectors":
        if not a.get("done") and not any(r[4] for r in a["rows"]):
            # the repair may have run halfway: still put the old bytes back
            pass
        dev = device or a["dev"]
        state = Mount.release(dev)
        try:
            raw = fatfs.Raw(dev, write=True)
            try:
                same = None
                try:
                    v = fatfs.Volume(raw, a.get("voloff", 0))
                    if a["serial"]: same = v.serial == a["serial"] and v.kind == a["fs"]
                except fatfs.FsError:
                    pass   # the repair may have damaged the start: the boot area is part of what gets put back
                if same is None:
                    # no volume serial to compare: some backed-up area must still be exactly as recorded
                    same = _rows_match(raw, a["rows"])
                if not same:
                    raise Stop("this isn't the same card that was repaired (or it was changed since), so nothing was written to it")
            except Stop:
                raw.close(); raise
            skipped = 0
            with open(a["blob"], "rb") as f:
                for off, n, pos, before, after in a["rows"]:
                    cur = sha(raw.read(off, n))
                    if cur == before: continue
                    if after and cur != after: skipped += 1; continue
                    f.seek(pos); raw.write(off, f.read(n))
            raw.close()
        finally:
            Mount.restore(state)
        if skipped: warn(f"{skipped} part(s) of the card changed again after the repair, so they were left as they are")
        note("put back the card's file system areas as they were before the repair")
        return True
    return True


# ------------------------------------------------------------------ archive flag through the computer's own API

def _rows_match(raw, rows):
    """True if at least one backed-up area (not an all-blank one) still reads exactly as before or after the repair."""
    blank = {}
    for off, n, pos, before, after in rows:
        z = blank.setdefault(n, sha(b"\0" * n))
        if before == z and after in (None, z): continue
        try: cur = sha(raw.read(off, n))
        except fatfs.FsError: return False
        if cur in (before, after) and cur != z: return True
    return False


def _undo_partial_move(a):
    """A move that was interrupted: put back whatever reached the stick and is missing from the card."""
    src, dst = a["src"], a["dst"]
    if not os.path.lexists(dst): return True                # nothing left the card
    if not os.path.lexists(src):
        if not os.path.isdir(os.path.dirname(src)): raise Stop("a file's original folder isn't there (is the card plugged in and open?)")
        shutil.move(dst, src); note("put back one moved file"); return True
    if os.path.isdir(dst) and os.path.isdir(src):
        for r, ds, fs in os.walk(dst):
            rel = os.path.relpath(r, dst)
            for n in fs:
                to = os.path.normpath(os.path.join(src, rel, n))
                if not os.path.lexists(to):
                    os.makedirs(os.path.dirname(to), exist_ok=True); shutil.copy2(os.path.join(r, n), to)
        note("put back the parts of a folder that had already been moved"); return True
    return True                                                # the copy finished but the original stayed: nothing to do


def get_attr_api(path):
    """(archive_set, how) using the operating system, or (None, None) if it can't tell."""
    try:
        st = os.stat(path)
    except OSError:
        return None, None
    if OS == "mac":
        return bool(st.st_flags & stat.SF_ARCHIVED), "chflags"
    if OS == "windows":
        return bool(getattr(st, "st_file_attributes", 0) & 0x20), "win"
    return None, None


def set_attr_api(path, archive, how):
    if how == "chflags":
        rc, _, _ = run(["chflags", "arch" if archive else "noarch", path])
        return rc == 0
    if how == "win":
        try:
            import ctypes
            k = ctypes.windll.kernel32
            a = k.GetFileAttributesW(path)
            if a == 0xFFFFFFFF: return False
            a = (a | 0x20) if archive else (a & ~0x20)
            return bool(k.SetFileAttributesW(path, a))
        except Exception:
            return False
    return False


# ------------------------------------------------------------------ cards: finding them

class Card:
    """A memory card's volume. mount: where it is open (or None); dev: its partition; raw: path for raw reading."""

    def __init__(self, dev=None, mount=None, fs="", label="", size=None, image=None, voloff=0, removable=True):
        self.dev, self.mount, self.fs, self.label, self.size = dev, mount, (fs or "").lower(), label or "", size
        self.image, self.voloff, self.removable = image, voloff, removable
        self.kind, self.why = "unknown", ""

    @property
    def raw_path(self):
        if self.image: return self.image
        if OS == "mac" and self.dev and self.dev.startswith("/dev/disk"): return self.dev.replace("/dev/disk", "/dev/rdisk")
        if OS == "windows" and self.mount: return "\\\\.\\" + self.mount[:2]
        return self.dev

    def name(self):
        bits = []
        if self.label: bits.append(f"'{clean(self.label)}'")
        if self.dev: bits.append(f"({os.path.basename(self.dev)})")
        elif self.mount and OS == "windows": bits.append(f"({self.mount[:2]})")
        elif self.image: bits.append("(image file)")
        return "card " + " ".join(bits) if bits else "card"

    def fs_word(self):
        return {"vfat": "FAT32", "msdos": "FAT32", "fat32": "FAT32", "fat": "FAT32", "fat16": "FAT16", "exfat": "exFAT",
                "ext4": "Linux (ext4)", "ext3": "Linux (ext3)", "ext2": "Linux (ext2)", "ntfs": "NTFS"}.get(self.fs, self.fs or "unknown")

    def is_fat(self): return self.fs in ("vfat", "msdos", "fat", "fat32", "fat16", "fat12", "exfat")
    def is_ext(self): return self.fs in ("ext2", "ext3", "ext4")


def _is_stick(path):
    """The Unbrick stick, in any of its layouts: its files can sit in a folder such as "System files"."""
    try:
        if not path: return False
        r, me = os.path.realpath(path), os.path.realpath(STICK)
        if r == me or (os.path.ismount(r) and me.startswith(r.rstrip(os.sep) + os.sep)): return True
        return any(os.path.isfile(os.path.join(path, *d, "ScanAndFix", "gui.py")) for d in ((), ("System files",), ("Unbrick-USB",)))
    except OSError:
        return False


SYSTEM_MOUNTS = {"/", "/boot", "/boot/efi", "/boot/firmware", "/home", "/usr", "/var", "/efi", "/System/Volumes/Data"}


def find_cards():
    out = []
    try:
        if OS == "linux": out = _linux_cards()
        elif OS == "mac": out = _mac_cards()
        else: out = _win_cards()
    except Exception:
        out = []
    return [c for c in out if not _is_stick(c.mount)]


def _linux_cards():
    rc, js, _ = run(["lsblk", "-J", "-b", "-o", "NAME,FSTYPE,LABEL,MOUNTPOINT,SIZE,RM,HOTPLUG,TRAN,TYPE"], timeout=30)
    try: tree = json.loads(js or "{}").get("blockdevices", [])
    except ValueError: tree = []
    out = []
    allow_loop = os.environ.get("UNBRICK_TEST_LOOP") == "1"

    def walk(nodes, parent_removable, parent_tran):
        for n in nodes:
            rm = str(n.get("rm")) in ("1", "True", "true") or str(n.get("hotplug")) in ("1", "True", "true") or parent_removable
            tran = n.get("tran") or parent_tran
            name = n.get("name", "")
            if n.get("type") == "loop" and not allow_loop: continue
            removable = rm or tran in ("usb", "mmc", "sd") or name.startswith("mmcblk") or (n.get("type") == "loop" and allow_loop)
            fs = (n.get("fstype") or "").lower()
            mp = n.get("mountpoint")
            if not fs and removable and not n.get("children") and which("blkid"):
                # udev may not have looked at a card that was just plugged in: ask the card itself
                rc, o, _ = run([which("blkid"), "-p", "-o", "value", "-s", "TYPE", "/dev/" + name], timeout=20)
                fs = (o or "").strip().lower()
            if fs in ("vfat", "exfat", "ext4", "ext3", "ext2") and removable and (mp or "") not in SYSTEM_MOUNTS:
                if not (mp and (mp.startswith("/boot") or mp == "/")):
                    out.append(Card(dev="/dev/" + name, mount=mp, fs=fs, label=n.get("label") or "", size=int(n.get("size") or 0)))
            walk(n.get("children") or [], removable, tran)
    walk(tree, False, None)
    return out


def _mac_cards():
    out = []
    lst = plist(["diskutil", "list", "-plist", "physical"])
    for d in lst.get("AllDisksAndPartitions", []):
        whole = "/dev/" + d.get("DeviceIdentifier", "")
        info = plist(["diskutil", "info", "-plist", whole])
        if info.get("Internal") and not info.get("RemovableMedia") and info.get("BusProtocol") not in ("Secure Digital", "USB"):
            continue
        parts = d.get("Partitions") or [d]
        for p in parts:
            dev = "/dev/" + p.get("DeviceIdentifier", "")
            pi = plist(["diskutil", "info", "-plist", dev])
            fs = (pi.get("FilesystemType") or "").lower()
            if fs not in ("msdos", "exfat") and "linux" not in (p.get("Content") or "").lower(): continue
            if not fs: fs = "ext4"
            out.append(Card(dev=dev, mount=pi.get("MountPoint") or None, fs=fs, label=pi.get("VolumeName") or "",
                            size=pi.get("TotalSize") or pi.get("Size")))
    return out


def _win_cards():
    ps = ("$sys=$env:SystemDrive.Substring(0,1); Get-Volume | Where-Object { $_.DriveLetter -and $_.DriveLetter -ne $sys -and "
          "$_.DriveType -in 'Removable','Fixed' -and $_.FileSystem -in 'FAT32','FAT','exFAT' } | "
          "Select-Object DriveLetter,FileSystem,FileSystemLabel,Size,DriveType | ConvertTo-Json -Compress")
    out = []
    for v in ps_json(ps):
        L = str(v.get("DriveLetter") or "")
        if not L: continue
        fs = {"FAT32": "vfat", "FAT": "vfat", "exFAT": "exfat"}.get(v.get("FileSystem"), "")
        out.append(Card(mount=L + ":\\", fs=fs, label=v.get("FileSystemLabel") or "", size=v.get("Size"),
                        removable=v.get("DriveType") == "Removable"))
    return out


def card_from_args(root=None, device=None, image=None):
    if image:
        raw = fatfs.Raw(image)
        try:
            offs = fatfs.partitions(raw)
            if not offs: raise Stop("That image has no FAT32 or exFAT card inside it.")
            v = fatfs.Volume(raw, offs[0])
            c = Card(image=image, fs="exfat" if v.kind == "exFAT" else "vfat", label=v.label, size=v.size, voloff=offs[0])
            if root: c.mount = root
            return c
        except fatfs.FsError as e:
            raise Stop(f"That image could not be read: {e}.")
        finally:
            raw.close()
    if device:
        for c in find_cards():
            if c.dev == device or (c.mount and c.mount[:2].lower() == device[:2].lower() and OS == "windows"): return c
        c = Card(dev=device, mount=Mount.where(device))
        c.fs = _probe_fs(device)
        return c
    if root:
        if not os.path.isdir(root): raise Stop("That folder doesn't exist.")
        for c in find_cards():
            if c.mount and os.path.realpath(c.mount) == os.path.realpath(root): return c
        return Card(dev=_dev_of_folder(root), mount=root, fs=_fs_of_folder(root), removable=False)
    return None


def _probe_fs(dev):
    if OS == "linux":
        rc, o, _ = run(["lsblk", "-n", "-o", "FSTYPE", dev], timeout=20)
        if (o or "").strip(): return o.split()[0].lower()
    try:
        raw = fatfs.Raw(dev if OS != "mac" else dev.replace("/dev/disk", "/dev/rdisk"))
        v = fatfs.Volume(raw); raw.close()
        return "exfat" if v.kind == "exFAT" else "vfat"
    except fatfs.FsError:
        return ""


def _dev_of_folder(root):
    """The partition behind a folder that is the top of a card, or None (then only file-level steps run)."""
    if OS == "linux":
        rc, o, _ = run(["findmnt", "-n", "-o", "SOURCE,TARGET", "-T", root], timeout=20)
        parts = (o or "").split()
        if len(parts) == 2 and os.path.realpath(parts[1]) == os.path.realpath(root) and parts[0].startswith("/dev/"): return parts[0]
    if OS == "mac":
        i = plist(["diskutil", "info", "-plist", root])
        if i.get("DeviceIdentifier") and i.get("MountPoint") and os.path.realpath(i["MountPoint"]) == os.path.realpath(root):
            return "/dev/" + i["DeviceIdentifier"]
    return None


def _fs_of_folder(root):
    if OS == "linux":
        rc, o, _ = run(["findmnt", "-n", "-o", "FSTYPE", "-T", root], timeout=20)
        return (o or "").strip().lower()
    if OS == "mac":
        i = plist(["diskutil", "info", "-plist", root])
        return (i.get("FilesystemType") or "").lower()
    return ""


class Mount:
    """Unmount a card for a raw repair and put it back where it was afterwards."""

    @staticmethod
    def where(dev):
        if OS == "linux":
            rc, o, _ = run(["findmnt", "-n", "-o", "TARGET", "--source", dev], timeout=20)
            return (o or "").splitlines()[0].strip() if (o or "").strip() else None
        if OS == "mac":
            return plist(["diskutil", "info", "-plist", dev]).get("MountPoint") or None
        return None

    @staticmethod
    def release(dev):
        """Returns what's needed to mount it again. Raises Stop in plain words if the card is busy."""
        if OS == "linux" and dev and dev.startswith("/dev/"):
            rc, o, _ = run(["findmnt", "-n", "-o", "TARGET,OPTIONS", "--source", dev], timeout=20)
            lines = [l.split() for l in (o or "").splitlines() if l.strip()]
            if not lines: return None
            run(["sync"], timeout=120)
            rc, _, _ = run(["umount", dev], timeout=120)
            if rc != 0: raise Stop("The card is in use. Close any program or window that has files from it open, then try again.")
            return ("linux", dev, lines[0][0], lines[0][1] if len(lines[0]) > 1 else "")
        if OS == "mac" and dev and dev.startswith("/dev/rdisk"): dev = "/dev/disk" + dev[len("/dev/rdisk"):]
        if OS == "mac" and dev and dev.startswith("/dev/disk"):
            if not Mount.where(dev): return None
            rc, _, _ = run(["diskutil", "unmount", dev], timeout=120)
            if rc != 0: raise Stop("The card is in use. Close any program or window that has files from it open, then try again.")
            return ("mac", dev)
        return None

    @staticmethod
    def restore(state, ro=False):
        if not state: return
        if state[0] == "linux":
            _, dev, mp, opts = state
            os.makedirs(mp, exist_ok=True)
            # noatime: looking at the files afterwards must not change the card, or undo couldn't tell it is safe
            o = [x for x in (opts or "defaults").split(",") if x not in ("relatime", "strictatime", "atime")]
            if ro: o = [x for x in o if x != "rw"] + ["ro"]
            rc, _, _ = run(["mount", "-o", ",".join(o + ["noatime"]), dev, mp], timeout=120)
            if rc != 0: run(["mount", dev, mp], timeout=120)
        elif state[0] == "mac":
            run(["diskutil", "mount", state[1]], timeout=120)


# ------------------------------------------------------------------ file system check and repair

PLAIN = [
    (r"dirty bit|not properly unmounted|volume was not properly|volume dirty|marked dirty|needs_recovery|was not cleanly unmounted",
     "the card was taken out without being ejected (it is marked 'in use')"),
    (r"free cluster summary|fsinfo|free space in fsinfo|free blocks count wrong|free inodes count wrong",
     "the free-space count was wrong"),
    (r"differences between boot sector and its backup|boot sector.*backup|backup boot", "the card's start and its backup copy differ"),
    (r"lost cluster|reclaimed|unused clusters|lost chain|unattached|orphan cluster|orphaned cluster", "some space belonged to no file (lost pieces)"),
    (r"long file name|\blfn\b|orphaned long", "some long file names were damaged"),
    (r"file size|truncat|cluster chain|clusters cover|size mismatch", "some files are recorded with the wrong length"),
    (r"bitmap|allocation", "the record of used space was wrong"),
    (r"checksum|invalid|bad (dir|entry)|corrupt|has a large number of bad entries|duplicate", "some folder entries were damaged"),
    (r"inode|block bitmap|journal|superblock|deleted/unused inode|multiply-claimed", "Linux file system records were damaged"),
]


def plain_issues(text):
    seen = []
    for line in (text or "").splitlines():
        l = line.lower().strip()
        if l.startswith("**") or not l: continue          # progress headings ("** Phase 3 - Checking for Orphan Clusters")
        for rx, words in PLAIN:
            if re.search(rx, l) and words not in seen: seen.append(words); break
    return seen


def _fsck_cmd(card, repair, undo_file=None):
    raw = card.raw_path
    fs = card.fs
    if OS == "windows":
        L = card.mount[:2]
        return ["chkdsk", L, "/f", "/x"] if repair else ["chkdsk", L]
    if card.is_ext():
        if OS != "linux": return None
        if repair:
            return [which("e2fsck"), "-f", "-y"] + (["-z", undo_file] if undo_file else []) + [card.dev] if which("e2fsck") else None
        return [which("e2fsck"), "-f", "-n", card.dev] if which("e2fsck") else None
    if fs == "exfat":
        tool = which("fsck.exfat", "exfatfsck") if OS == "linux" else which("fsck_exfat")
        if not tool: return None
        if OS == "linux" and os.path.basename(tool) == "exfatfsck":
            return [tool, "-r" if repair else "-n", raw]
        return [tool, "-y" if repair else "-n", raw]
    tool = which("fsck.fat", "fsck.vfat", "dosfsck") if OS == "linux" else which("fsck_msdos")
    if not tool: return None
    if OS == "linux": return [tool, "-a", "-w", raw] if repair else [tool, "-n", raw]
    return [tool, "-y" if repair else "-n", raw]


def check_fs(card):
    """('clean'|'problems'|'unknown', [plain issues]) without changing anything."""
    if card.image and not card.is_fat(): return "unknown", []
    if not card.raw_path: return "unknown", ["this is a folder, not a whole card"]
    # without the rights to read the card a checker only prints 'denied', which must not be reported as damage
    if not card.image and not is_admin() and (OS == "windows" or not (card.raw_path and os.access(card.raw_path, os.R_OK))):
        return "unknown", ["checking the card needs administrator rights; run Unbrick as administrator"]
    cmd = _fsck_cmd(card, False)
    if not cmd:
        return "unknown", ["this computer has no checker for a " + card.fs_word() + " card" +
                           (" (Linux cards can be checked on Linux or by booting the stick)" if card.is_ext() and OS != "linux" else "")]
    state = None
    # an open card is closed for the check: Linux and Mac mark an open card 'in use', which a checker reports as damage
    if OS in ("linux", "mac") and card.dev and not card.image:
        try:
            state = Mount.release(card.dev)
        except Stop:
            return "unknown", ["the card is in use by a program, so it could not be checked; close it and try again"]
    try:
        rc, out, err = run(cmd, timeout=3600)
    finally:
        Mount.restore(state)
    text = (out or "") + "\n" + (err or "")
    if rc == 127: return "unknown", ["the checker could not be started"]
    if rc == 124: return "unknown", ["the check took too long (the card may be very slow or failing)"]
    if OS == "windows":
        if rc == 0 and not re.search(r"found (errors|problems)", text, re.I): return "clean", []      # any language: chkdsk ends with 0
        return ("clean", []) if re.search(r"found no problems|no further action is required", text, re.I) else ("problems", plain_issues(text) or ["Windows found problems"])
    issues = plain_issues(text)
    if rc == 0 and not re.search(r"dirty bit is set", text, re.I): return "clean", []
    if card.is_ext() and rc == 0: return "clean", []
    if rc >= 8 and not issues: return "unknown", ["the card could not be read properly (it may be failing)"]
    return "problems", issues or ["the file system has errors"]


def repair_fs(card, session, backup_cap=1024 * MB):
    """Back up every area the repair can touch, repair, verify. Returns 'fixed', 'still', 'skipped' or 'failed'."""
    if card.is_ext():
        return _repair_ext(card, session)
    if not card.is_fat(): return "skipped"
    if not is_admin() and not card.image and not (card.raw_path and os.access(card.raw_path, os.R_OK | os.W_OK)):
        warn(f"repairing the {card.name()} needs administrator rights; run Unbrick as admin"); return "skipped"
    state, act = None, None
    try:
        if not card.image and OS != "windows": state = Mount.release(card.dev)
        raw = fatfs.Raw(card.raw_path)
        try:
            vol = fatfs.Volume(raw, card.voloff)
            ext = vol.metadata_extents()
            total = sum(l for _, l in ext)
            if total > backup_cap:
                warn(f"the backup before repair would be {hsize(total)}, more than the {hsize(backup_cap)} allowed; not repaired. "
                     "Use --backup-cap to allow more.")
                return "skipped"
            note(f"backing up the {hsize(total)} of the card a repair could change (boot area, FATs and {vol.kind} folders)")
            act = session.backup_sectors(raw, vol, ext)
        except fatfs.FsError as e:
            # the start of the card is too damaged to map: back up its first 64 MB so at least the boot area can come back
            note(f"the card's layout could not be read ({e}); backing up its first 64 MB instead")
            act = session.backup_sectors(raw, type("V", (), {"kind": card.fs, "serial": 0, "size": 0, "off": card.voloff})(),
                                         [(card.voloff, 64 * MB)])
        raw.close()
        cmd = _fsck_cmd(card, True)
        if not cmd:
            warn("there's no repair tool for this card on this computer"); return "skipped"
        rc, out, err = run(cmd, timeout=7200)
        if _backup_boot_differs(card):
            _sync_backup_boot(card)
            rc, out, err = run(cmd, timeout=7200)
        raw = fatfs.Raw(card.raw_path)
        changed = session.seal_sectors(act, raw)
        raw.close()
        note(f"the repair changed {changed} of {len(act['rows'])} backed-up area(s)")
        st, issues = check_fs(card)          # checked before the card is opened again
    except fatfs.FsError as e:
        if act: session.drop_if_unchanged(act, card.raw_path)
        warn(f"the {card.name()} could not be repaired: {e}"); return "failed"
    finally:
        Mount.restore(state)
    if st == "clean":
        fixed(f"the {card.name()} file system was repaired and checks clean now"); return "fixed"
    warn(f"{card.name()}: repair incomplete ({'; '.join(issues) or 'problems remain'}). "
         "Copy the card before trying anything else: gadgets hw clone (see Guide/Gadgets.md).")
    return "still"


def _backup_boot_differs(card):
    """FAT32 keeps a copy of its first sector. Linux and Windows mark only the first one 'in use', so after a
    card is pulled out the two differ and dosfsck won't pick one by itself. The first one is the right one when
    it still describes a readable card."""
    if OS != "linux" or card.fs not in ("vfat", "fat", "fat32"): return False
    try:
        raw = fatfs.Raw(card.raw_path)
        try:
            v = fatfs.Volume(raw, card.voloff)
            if v.kind != "FAT32": return False
            bk = fatfs.u16(v.bs, 50)
            if not 0 < bk < 32: return False
            return raw.read(card.voloff + bk * v.bps, 90) != v.bs[:90]
        finally:
            raw.close()
    except fatfs.FsError:
        return False


def _sync_backup_boot(card):
    """Copy the (valid) first sector over its backup copy: the same as answering '1' in dosfsck. The area is in
    the session's backup already (it lies in the boot area)."""
    raw = fatfs.Raw(card.raw_path, write=True)
    try:
        v = fatfs.Volume(raw, card.voloff)
        bk = fatfs.u16(v.bs, 50)
        b = bytearray(v.bs); b[65] &= 0xFE          # the copy never carries the 'in use' mark
        raw.write(card.voloff + bk * v.bps, bytes(b))
    finally:
        raw.close()


def _repair_ext(card, session):
    if OS != "linux" or not which("e2fsck"):
        warn(f"the {card.name()} is a Linux card; repair it on Linux, on the device itself, or by booting the stick"); return "skipped"
    if not is_admin(): warn("repairing needs administrator rights"); return "skipped"
    state = Mount.release(card.dev)
    try:
        for _ in range(2):          # e2fsck sometimes needs a second pass; each pass gets its own undo file
            undo_file = os.path.join(session.dir, f"e2undo-{len(session.data['actions']):04d}.e2undo")
            session.e2undo(card.dev, undo_file)
            rc, out, err = run(_fsck_cmd(card, True, undo_file), timeout=7200)
            st, issues = check_fs(card)
            if st == "clean": break
    finally:
        # opened read-only again: writing to it now would stop the repair from being undoable
        Mount.restore(state, ro=True)
    if state: note("the card is open read-only for now; unplug it and plug it back in to use it normally")
    if st == "clean":
        fixed(f"the {card.name()} file system was repaired and checks clean now"); return "fixed"
    warn(f"{card.name()}: repair incomplete ({'; '.join(issues) or 'problems remain'}).")
    return "still"


# ------------------------------------------------------------------ reading a card's folders (mounted or raw)

class Lister:
    """Folder listing for layout detection: from the open card, or straight from the raw card when it won't open."""

    def __init__(self, card):
        self.card, self.vol, self.raw, self.tmp = card, None, None, None
        self.root = card.mount if card.mount and os.path.isdir(card.mount) else None
        if not self.root and card.is_ext() and OS == "linux" and card.dev and is_admin():
            import tempfile
            t = tempfile.mkdtemp(prefix="unbrick-look-")
            rc, _, _ = run(["mount", "-o", "ro,noload,noatime", card.dev, t], timeout=60)
            if rc == 0: self.root = self.tmp = t
            else: os.rmdir(t)
        if not (card.mount and os.path.isdir(card.mount)) and card.is_fat() and card.raw_path:
            try:
                self.raw = fatfs.Raw(card.raw_path)
                self.vol = fatfs.Volume(self.raw, card.voloff)
            except fatfs.FsError:
                self.vol = None

    def ls(self, rel=""):
        """[(name, is_dir, size)] or [] if missing."""
        if self.root:
            p = os.path.join(self.root, *[x for x in rel.split("/") if x])
            try:
                with os.scandir(p) as it:
                    return [(e.name, e.is_dir(follow_symlinks=False), (e.stat(follow_symlinks=False).st_size if not e.is_dir() else 0)) for e in it]
            except OSError:
                return []
        if self.vol:
            try:
                ent = self.vol.find(rel) if rel else None
                if rel and (ent is None or not ent.is_dir): return []
                return [(e.name, e.is_dir, e.size) for e in self.vol.listdir(ent)]
            except fatfs.FsError:
                return []
        return []

    def close(self):
        if self.raw: self.raw.close()
        if self.tmp:
            run(["umount", self.tmp], timeout=60)
            try: os.rmdir(self.tmp)
            except OSError: pass
