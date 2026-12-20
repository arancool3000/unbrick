"""Safety net for the self-hosted server fixer: every change is written down before it is made, so one command
can put it back.  Python 3 standard library only.

  * backup_file(path)   copy a file before changing it (kept on the server, so undo works without the stick)
  * quarantine(path)    move a file away instead of deleting it (to the stick's Quarantine/ when it is plugged in)
  * squeeze(path)       move a big log into Quarantine compressed and leave an empty file in its place
  * record(kind, ...)   anything else that can be reversed (a git rollback, a re-tagged image, a chmod ...)

The undo log is /var/lib/unbrick-selfhosted/undo.jsonl: one JSON line per change, grouped by run.
"undo" walks one run backwards. Nothing in here deletes a person's file: an undo that would overwrite something
moves the thing in the way into Quarantine first.
"""
import os, sys, json, time, shutil, gzip, stat, socket, subprocess

STATE = os.environ.get("UNBRICK_SH_STATE", "/var/lib/unbrick-selfhosted")
UNDO = os.path.join(STATE, "undo.jsonl")
LOG = os.path.join(STATE, "selfhosted.log")


def _home_scrub(s):
    """Logs never carry account names: /home/alice/app -> /home/~/app"""
    import re
    s = re.sub(r"/(home|Users)/[^/\s]+", r"/\1/~", str(s))
    try:
        h = socket.gethostname()
        if h and len(h) > 2:
            s = s.replace(h, "<host>")
    except Exception:
        pass
    return s


def log(*parts):
    try:
        os.makedirs(STATE, exist_ok=True)
        with open(LOG, "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + _home_scrub(" ".join(str(p) for p in parts)) + "\n")
        os.chmod(LOG, 0o600)
    except Exception:
        pass


def free_bytes(path):
    try:
        st = os.statvfs(path)
        return st.f_bavail * st.f_frsize
    except Exception:
        return 0


def same_fs(a, b):
    try:
        return os.stat(a).st_dev == os.stat(b).st_dev
    except Exception:
        return False


def _copy_meta(src_stat, dst):
    try:
        os.chown(dst, src_stat.st_uid, src_stat.st_gid)
    except Exception:
        pass
    try:
        os.chmod(dst, stat.S_IMODE(src_stat.st_mode))
    except Exception:
        pass


def write_over(path, data):
    """Replace a file's contents, keeping its owner and mode. Atomic rename when possible; a file that is
    bind-mounted (containers, /etc/resolv.conf) can't be renamed over, so it is rewritten in place."""
    st = None
    try:
        st = os.stat(path)
    except Exception:
        pass
    tmp = path + ".unbrick-new"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if st:
            _copy_meta(st, tmp)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except Exception:
            pass
        with open(path, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())


class Net:
    """One run's safety net."""

    def __init__(self, stick=None, run_id=None, dry=False):
        self.dry = dry
        self.run = run_id or time.strftime("%Y%m%d-%H%M%S") + "-%d" % (os.getpid() % 100000)
        self.stick = stick
        self.backups = os.path.join(STATE, "backups", self.run)
        self._quar = None
        self.changes = 0
        self.seq = 0
        self.real_changes = 0
        self.last = None

    # ---------- where things go ----------
    def quarantine_dir(self, need=0, prefer_off=None):
        """The stick's Quarantine/ when it is plugged in, writable and has room; else one on this server.
        prefer_off: a path whose disk is full, so Quarantine should not be on that disk."""
        cands = []
        if self.stick and os.path.isdir(os.path.join(self.stick, "Quarantine")):
            cands.append(os.path.join(self.stick, "Quarantine", "server-%s-selfhosted" % self.run))
        cands.append(os.path.join(STATE, "Quarantine", self.run))
        for c in cands:
            parent = os.path.dirname(c)
            if not os.access(parent, os.W_OK) and not (os.path.isdir(STATE) or parent.startswith(STATE)):
                continue
            reserve = 1024 * 2**20 if c is not cands[-1] else 50 * 2**20     # never fill the stick
            if free_bytes(parent if os.path.isdir(parent) else STATE) < need + reserve:
                continue
            if prefer_off and same_fs(parent if os.path.isdir(parent) else STATE, prefer_off) and c is not cands[-1]:
                continue
            try:
                os.makedirs(c, exist_ok=True)
                t = os.path.join(c, ".w")
                open(t, "w").close()
                os.unlink(t)
                return c
            except Exception:
                continue
        return None

    def _restore_note(self, qdir, line):
        try:
            with open(os.path.join(qdir, "RESTORE.txt"), "a") as f:
                f.write(line + "\n")
        except Exception:
            pass

    # ---------- the undo log ----------
    def record(self, kind, desc, **data):
        if self.dry:
            return None
        self.seq += 1
        e = dict(run=self.run, id="%s-%d" % (self.run, self.seq), time=int(time.time()), kind=kind, desc=desc)
        e.update(data)
        os.makedirs(STATE, exist_ok=True)
        os.chmod(STATE, 0o700)
        with open(UNDO, "a") as f:
            f.write(json.dumps(e) + "\n")
            f.flush()
            os.fsync(f.fileno())
        self.changes += 1
        if kind != "note":
            self.real_changes += 1
        self.last = e["id"]
        log("change:", kind, desc)
        return e["id"]

    def cancel(self, entry_id):
        """A change we tried and took back ourselves (e.g. a candidate config that didn't pass)."""
        if entry_id and not self.dry:
            with open(UNDO, "a") as f:
                f.write(json.dumps(dict(run=self.run, kind="cancel", target=entry_id, time=int(time.time()))) + "\n")
            self.changes -= 1

    def take_back(self, entry_id):
        """Undo one change of this run right away (a fix that didn't help) and strike it from the log."""
        if not entry_id or self.dry:
            return None
        for e in _entries():
            if e.get("id") == entry_id:
                try:
                    msg = undo_entry(e)
                finally:
                    self.cancel(entry_id)
                return msg
        return None

    # ---------- the three safe moves ----------
    def backup_file(self, path, desc=None):
        """Copy a file before we change it. Returns the undo entry id (None in dry mode)."""
        if self.dry:
            return None
        os.makedirs(self.backups, exist_ok=True)
        exists = os.path.lexists(path)
        bk = os.path.join(self.backups, "%d-%s" % (self.seq + 1, os.path.basename(path) or "file"))
        if exists:
            shutil.copy2(path, bk, follow_symlinks=False)
            try:
                st = os.lstat(path)
                os.lchown(bk, st.st_uid, st.st_gid)
            except Exception:
                pass
        return self.record("file", desc or ("changed " + path), path=path, backup=bk if exists else None)

    def quarantine(self, path, why, prefer_off=None):
        """Move a file (or symlink, or folder) into Quarantine. Returns where it went, or None."""
        if self.dry:
            return None
        size = 0
        try:
            size = os.lstat(path).st_size if not os.path.isdir(path) else 0
        except Exception:
            return None
        q = self.quarantine_dir(size, prefer_off)
        if not q:
            return None
        dest = os.path.join(q, path.lstrip("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        st = os.lstat(path)
        shutil.move(path, dest)
        self._restore_note(q, "%s  <-  %s   (%s)" % (path, dest, why))
        self.record("moved", why, orig=path, now=dest, uid=st.st_uid, gid=st.st_gid, mode=stat.S_IMODE(st.st_mode))
        return dest

    def squeeze(self, path, why, prefer_off=None, truncate=True):
        """Keep a big file's contents compressed in Quarantine. truncate=True leaves an empty file in its place
        (for logs a program still writes to); truncate=False moves the file away completely (old rotated logs)."""
        if self.dry:
            return None
        try:
            st = os.stat(path)
        except Exception:
            return None
        q = self.quarantine_dir(st.st_size // 4, prefer_off)
        if not q:
            return None
        dest = os.path.join(q, path.lstrip("/")) + ".gz"
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        n = 0
        try:
            with open(path, "rb") as src, gzip.open(dest, "wb", compresslevel=6) as dst:
                while True:
                    b = src.read(4 * 2**20)
                    if not b:
                        break
                    dst.write(b)
                    n += len(b)
            with gzip.open(dest, "rb") as chk:          # read it back before touching the original
                m = 0
                while True:
                    b = chk.read(4 * 2**20)
                    if not b:
                        break
                    m += len(b)
            if m != n or (not truncate and n != os.path.getsize(path)):
                raise IOError("copy incomplete")
        except Exception as ex:
            log("squeeze failed", path, repr(ex))
            try:
                os.unlink(dest)                            # our own half-written copy, not the person's file
            except Exception:
                pass
            return None
        if truncate:
            # copy-truncate: the program keeps its open file; what it wrote since the copy started stays
            with open(path, "r+b") as f:
                f.seek(n)
                tail = f.read()
                f.seek(0)
                f.write(tail)
                f.truncate(len(tail))
        else:
            os.unlink(path)        # its contents are safe in the .gz (read back and compared above)
        self._restore_note(q, "%s  <-  gunzip %s   (%s)" % (path, dest, why))
        self.record("squeezed", why, orig=path, now=dest, truncated=truncate, uid=st.st_uid, gid=st.st_gid,
                    mode=stat.S_IMODE(st.st_mode), bytes=n)
        return dest


# ---------------- undo ----------------
def _entries():
    out = []
    try:
        with open(UNDO) as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except Exception:
                    pass
    except Exception:
        pass
    return out


def runs():
    """[(run, [entries], undone?)] oldest first"""
    es = _entries()
    cancelled = {e.get("target") for e in es if e.get("kind") == "cancel"}
    undone = {e.get("run") for e in es if e.get("kind") == "undone"}
    order, by = [], {}
    for e in es:
        if e.get("kind") in ("cancel", "undone") or e.get("id") in cancelled:
            continue
        r = e.get("run")
        if r not in by:
            by[r] = []
            order.append(r)
        by[r].append(e)
    return [(r, by[r], r in undone) for r in order]


def _run(argv, timeout=120, user=None, cwd=None):
    if user:
        argv = ["runuser", "-u", user, "--"] + argv if shutil.which("runuser") else ["sudo", "-u", user, "--"] + argv
    try:
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True,
                           timeout=timeout, cwd=cwd, errors="replace")
        return p.returncode, p.stdout
    except Exception as ex:
        return 127, str(ex)


def _out_of_the_way(path, run):
    """Something now sits where we want to put the old copy back: move it to Quarantine, never delete it."""
    if not os.path.lexists(path):
        return True
    n = Net(None, "undo-" + run)
    q = os.path.join(STATE, "Quarantine", "undo-" + run)
    os.makedirs(os.path.dirname(os.path.join(q, path.lstrip("/"))), exist_ok=True)
    dest = os.path.join(q, path.lstrip("/"))
    if os.path.lexists(dest):
        dest += ".%d" % int(time.time())
    shutil.move(path, dest)
    n._restore_note(q, "%s  <-  %s   (was there when an undo put the older copy back)" % (path, dest))
    return True


def undo_entry(e):
    """Reverse one change. Returns a plain sentence."""
    k = e.get("kind")
    if k == "file":
        p, bk = e["path"], e.get("backup")
        if bk and os.path.lexists(bk):
            if os.path.islink(bk):
                _out_of_the_way(p, e["run"])
                os.symlink(os.readlink(bk), p)
            else:
                with open(bk, "rb") as f:
                    data = f.read()
                if os.path.islink(p):
                    _out_of_the_way(p, e["run"])
                write_over(p, data)
                st = os.stat(bk)
                _copy_meta(st, p)
            return "put back the earlier " + p
        # we created the file: move ours away
        if os.path.lexists(p):
            _out_of_the_way(p, e["run"])
        return "took away " + p + " (Unbrick had added it)"
    if k == "moved":
        o, n = e["orig"], e["now"]
        if not os.path.lexists(n):
            return "could not put back %s: its quarantined copy is not here (is the stick plugged in?)" % o
        _out_of_the_way(o, e["run"])
        os.makedirs(os.path.dirname(o), exist_ok=True)
        shutil.move(n, o)
        return "put back " + o
    if k == "squeezed":
        o, n = e["orig"], e["now"]
        if not os.path.exists(n):
            return "could not put back %s: its compressed copy is not here (is the stick plugged in?)" % o
        newer = b""
        if os.path.exists(o) and e.get("truncated"):
            with open(o, "rb") as f:
                newer = f.read()
        elif os.path.lexists(o):
            _out_of_the_way(o, e["run"])
        tmp = o + ".unbrick-restore"
        with gzip.open(n, "rb") as src, open(tmp, "wb") as dst:
            shutil.copyfileobj(src, dst, 4 * 2**20)
            dst.write(newer)
        try:
            os.chown(tmp, e.get("uid", 0), e.get("gid", 0))
            os.chmod(tmp, e.get("mode", 0o640))
        except Exception:
            pass
        if e.get("truncated") and os.path.exists(o):
            # same inode as the writer holds: copy back in place
            with open(tmp, "rb") as src, open(o, "r+b") as dst:
                shutil.copyfileobj(src, dst, 4 * 2**20)
            os.unlink(tmp)
        else:
            os.replace(tmp, o)
        return "put back the contents of " + o
    if k == "mode":
        os.chmod(e["path"], e["mode"])
        return "put back the permissions of " + e["path"]
    if k == "owner":
        for p, uid, gid in e.get("items", []):
            try:
                os.lchown(p, uid, gid)
            except Exception:
                pass
        return "put back the owners of %d item(s) under %s" % (len(e.get("items", [])), e.get("top", "?"))
    if k == "cmd":
        rc, out = _run(e["undo"], timeout=e.get("timeout", 120), user=e.get("user"), cwd=e.get("cwd"))
        log("undo cmd", e["undo"], rc, out[-500:])
        return ("undid: " if rc == 0 else "could not undo: ") + e["desc"]
    if k == "git":
        repo, user = e["repo"], e.get("user")
        g = ["git", "-c", "safe.directory=" + repo, "-C", repo]
        rc, out = _run(g + ["reset", "--keep", e["from"]], user=user)
        log("undo git", rc, out[-500:])
        if rc != 0:
            return "could not move %s back to the newer version (files changed since? see the log)" % repo
        if e.get("stashed"):
            rc, out = _run(g + ["stash", "pop"], user=user)
            log("undo git stash pop", rc, out[-500:])
            if rc != 0:
                return "moved %s back to the newer version; its local changes are still saved in 'git stash list'" % repo
        for c in e.get("after", []):
            _run(c, timeout=300, cwd=repo)
        return "moved %s back to the newer version" % repo
    if k == "dockertag":
        eng = e.get("engine", "docker")
        rc, out = _run([eng, "tag", e["image_id"], e["ref"]])
        for c in e.get("after", []):
            _run(c, timeout=300, cwd=e.get("cwd"))
        return ("put %s back on the newer image" if rc == 0 else "could not put %s back on the newer image") % e["ref"]
    if k == "note":
        return "nothing to undo for: " + e["desc"]
    return "unknown change type, left alone: " + e.get("desc", "?")


def undo(run=None):
    """Undo one run (the newest not-yet-undone one by default). Returns printable lines."""
    rs = runs()
    if not rs:
        return ["Nothing to undo: the self-hosted fixer hasn't changed anything on this computer."]
    if run:
        pick = [x for x in rs if x[0] == run]
        if not pick:
            return ["There is no run called %s. See the list with: selfhosted.py undo --list" % run]
    else:
        pick = [x for x in reversed(rs) if not x[2] and any(e.get("kind") != "note" for e in x[1])][:1]
        if not pick:
            return ["Nothing left to undo: every change has already been undone."]
    r, es, done = pick[0]
    if done:
        return ["Run %s was already undone." % r]
    when = time.strftime("%d %b %Y %H:%M", time.localtime(es[0].get("time", 0)))
    lines = ["Undoing the changes made on %s (run %s, %d change(s), newest first):" % (when, r, len(es))]
    for e in reversed(es):
        try:
            lines.append("  " + undo_entry(e))
        except Exception as ex:
            log("undo failed", e.get("id"), repr(ex))
            lines.append("  could not undo: %s (details in %s)" % (e.get("desc", "?"), LOG))
    with open(UNDO, "a") as f:
        f.write(json.dumps(dict(run=r, kind="undone", time=int(time.time()))) + "\n")
    return lines


def list_runs():
    rs = runs()
    if not rs:
        return ["No changes recorded."]
    out = []
    for r, es, done in rs:
        out.append("%s  %s  %d change(s)" % (r, "undone" if done else "can be undone", len(es)))
        for e in es:
            out.append("    - " + e.get("desc", "?"))
    return out
