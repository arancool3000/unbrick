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
import os, sys, json, time, shutil, gzip, stat, socket, subprocess, hashlib, errno

STATE = os.environ.get("UNBRICK_SH_STATE", "/var/lib/unbrick-selfhosted")
UNDO = os.path.join(STATE, "undo.jsonl")
LOG = os.path.join(STATE, "selfhosted.log")


def set_state(path):
    """Use another folder for the undo log and backups (the usual one is on a read-only disk)."""
    global STATE, UNDO, LOG
    STATE = path
    UNDO = os.path.join(STATE, "undo.jsonl")
    LOG = os.path.join(STATE, "selfhosted.log")


def _text(path, mode="a"):
    """Odd file names (bytes that aren't UTF-8) are written back exactly, never crash a log line."""
    return open(path, mode, encoding="utf-8", errors="surrogateescape")


def _head_sha(path, n=65536):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read(n)).hexdigest()
    except Exception:
        return None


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
        with _text(LOG) as f:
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
    except OSError as ex:
        try:
            os.unlink(tmp)
        except Exception:
            pass
        if ex.errno in (errno.ENOSPC, errno.EDQUOT, errno.EIO):
            raise                            # rewriting in place would empty the file and then fail the same way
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
        self.kinds = {}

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
            with _text(os.path.join(qdir, "RESTORE.txt")) as f:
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
        self.kinds[e["id"]] = kind
        self.last = e["id"]
        log("change:", kind, desc)
        return e["id"]

    def cancel(self, entry_id):
        """A change we tried and took back ourselves (e.g. a candidate config that didn't pass)."""
        if entry_id and not self.dry:
            with open(UNDO, "a") as f:
                f.write(json.dumps(dict(run=self.run, kind="cancel", target=entry_id, time=int(time.time()))) + "\n")
            self.changes -= 1
            if self.kinds.pop(entry_id, "note") != "note":
                self.real_changes -= 1

    def take_back(self, entry_id):
        """Undo one change of this run right away (a fix that didn't help) and strike it from the log."""
        if not entry_id or self.dry:
            return None
        for e in _entries():
            if e.get("id") == entry_id:
                try:
                    msg = undo_entry(e)
                except Exception as ex:
                    log("take back failed", entry_id, repr(ex))
                    return None                    # stays in the undo log, so 'undo' can still put it back
                if not msg.startswith("could not"):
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

    def quarantine(self, path, why, prefer_off=None, regenerated=False):
        """Move a file (or symlink, or folder) into Quarantine. Returns where it went, or None.
        regenerated=True: a lock/socket/pid file its program makes afresh; undo never moves a fresh one away."""
        if self.dry:
            return None
        size = 0
        try:
            size = os.lstat(path).st_size if not os.path.isdir(path) else 0
        except Exception:
            return None
        st = os.lstat(path)
        special = not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode))
        if stat.S_ISLNK(st.st_mode):
            q = note_q = os.path.join(STATE, "Quarantine", self.run)      # a USB stick (FAT) can't hold a link
        elif special:
            # a socket or pipe holds no data and can't be copied to another disk: move it within its own disk
            q = os.path.join(_mount_of(path), ".unbrick-quarantine", self.run)
            note_q = self.quarantine_dir(0, prefer_off) or q
        else:
            q = note_q = self.quarantine_dir(size, prefer_off)
        if not q:
            return None
        dest = os.path.join(q, path.lstrip("/"))
        eid = None
        try:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            self.record("moved", why, orig=path, now=dest, uid=st.st_uid, gid=st.st_gid, mode=stat.S_IMODE(st.st_mode),
                        regenerated=regenerated)
            eid = self.last
            if special:
                os.rename(path, dest)
            else:
                shutil.move(path, dest)
        except Exception as ex:
            log("could not move to Quarantine", path, repr(ex))
            if os.path.lexists(path) and os.path.lexists(dest) and not os.path.isdir(dest):
                try:
                    os.unlink(dest)          # our own half-made copy; the original is still in place
                except Exception:
                    pass
            if os.path.lexists(path):
                self.cancel(eid)
                return None
            raise
        self._restore_note(note_q, "%s  <-  %s   (%s)" % (path, dest, why))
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
        # written down BEFORE the original is emptied, so a power cut from here on can still be undone
        head = _head_sha(path)
        try:
            eid = self.record("squeezed", why, orig=path, now=dest, truncated=truncate, uid=st.st_uid, gid=st.st_gid,
                              mode=stat.S_IMODE(st.st_mode), bytes=n, head=head)
        except Exception as ex:
            log("squeeze: could not write the undo log", repr(ex))
            return None                      # nothing changed: the original is untouched
        self._restore_note(q, "%s  <-  gunzip %s   (%s)" % (path, dest, why))
        try:
            self._empty(path, n, truncate)
        except Exception as ex:
            log("squeeze: could not empty", path, repr(ex))
            if _untouched(path, n, head):
                self.cancel(eid)             # the original is still complete: nothing changed
                return None
            raise
        return dest

    def _empty(self, path, n, truncate):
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


# ---------------- undo ----------------
def _untouched(path, n, head):
    """The original still holds everything (a squeeze was interrupted before it emptied the file)."""
    try:
        return head is not None and os.path.getsize(path) >= n and _head_sha(path) == head
    except Exception:
        return False


def _mount_of(path):
    p = os.path.dirname(os.path.abspath(path))
    while p != "/" and not os.path.ismount(p):
        p = os.path.dirname(p)
    return p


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
    """[(run, [entries], undone?)] oldest first. An entry put back by an earlier undo carries _done=True."""
    es = _entries()
    cancelled = {e.get("target") for e in es if e.get("kind") == "cancel"}
    done_ids = {e.get("target") for e in es if e.get("kind") == "entry-undone"}
    undone = {e.get("run") for e in es if e.get("kind") == "undone"}
    order, by = [], {}
    for e in es:
        if e.get("kind") in ("cancel", "undone", "entry-undone") or e.get("id") in cancelled:
            continue
        r = e.get("run")
        if r not in by:
            by[r] = []
            order.append(r)
        e["_done"] = e.get("id") in done_ids
        by[r].append(e)
    res = []
    for r in order:
        real = [e for e in by[r] if e.get("kind") != "note"]
        res.append((r, by[r], r in undone or bool(real and all(e["_done"] for e in real))))
    return res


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
        return None
    n = Net(None, "undo-" + run)
    q = os.path.join(STATE, "Quarantine", "undo-" + run)
    try:
        st = os.lstat(path)
        if not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode)):
            q = os.path.join(_mount_of(path), ".unbrick-quarantine", "undo-" + run)   # sockets can't change disks
    except Exception:
        pass
    os.makedirs(os.path.dirname(os.path.join(q, path.lstrip("/"))), exist_ok=True)
    dest = os.path.join(q, path.lstrip("/"))
    if os.path.lexists(dest):
        dest += ".%d" % int(time.time())
    shutil.move(path, dest)
    n._restore_note(q, "%s  <-  %s   (was there when an undo put the older copy back)" % (path, dest))
    return dest


def _put_back(now, orig, run):
    """Move a quarantined copy home. If that fails half way (full disk, stick pulled out), what was there stays."""
    aside = _out_of_the_way(orig, run)
    try:
        os.makedirs(os.path.dirname(orig), exist_ok=True)
        shutil.move(now, orig)
    except Exception:
        if os.path.lexists(now) and not os.path.isdir(now):
            if os.path.lexists(orig):
                os.unlink(orig)              # our own half-made copy; the quarantined one is still complete
            if aside:
                shutil.move(aside, orig)
        raise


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
        if e.get("regenerated") and os.path.lexists(o):
            # a running database made a fresh lock/socket: putting the stale one back would stop it
            return "left the fresh %s in place (its program made a new one); the stale one stays in Quarantine" % o
        if not os.path.lexists(n):
            return "could not put back %s: its quarantined copy is not here (is the stick plugged in?)" % o
        _put_back(n, o, e["run"])
        # a move between disks (or by way of a USB stick) loses the owner and mode: put those back too
        if e.get("uid") is not None:
            try:
                os.lchown(o, e["uid"], e["gid"])
                if not os.path.islink(o):
                    os.chmod(o, e["mode"])
            except Exception as ex:
                log("could not restore owner/mode", o, repr(ex))
        return "put back " + o
    if k == "squeezed":
        o, n = e["orig"], e["now"]
        if os.path.exists(o) and _untouched(o, e.get("bytes", 0), e.get("head")):
            return "%s was never emptied (the run was interrupted first); nothing to put back" % o
        if not os.path.exists(n):
            return "could not put back %s: its compressed copy is not here (is the stick plugged in?)" % o
        size = e.get("bytes") or 0
        cur = os.path.getsize(o) if os.path.exists(o) else 0
        need = size + (cur if not e.get("truncated") else 0) + 20 * 2**20
        d = os.path.dirname(o)
        if os.path.isdir(d) and free_bytes(d) < need:
            return ("could not put back %s yet: its disk has %d MB free and it needs about %d MB. "
                    "Free some space, then run undo again." % (o, free_bytes(d) // 2**20, need // 2**20))
        if e.get("truncated") and os.path.exists(o):
            # same inode as the writer holds: put the old part back in front of what was written since, in place
            with open(o, "rb") as f:
                newer = f.read()
            try:
                with gzip.open(n, "rb") as src, open(o, "r+b") as dst:
                    shutil.copyfileobj(src, dst, 4 * 2**20)
                    dst.write(newer)
                    dst.truncate()
            except Exception:
                with open(o, "r+b") as dst:          # no room after all: leave it as it was before this undo
                    dst.write(newer)
                    dst.truncate(len(newer))
                raise
            return "put back the contents of " + o
        if os.path.lexists(o):
            _out_of_the_way(o, e["run"])
        tmp = o + ".unbrick-restore"
        try:
            with gzip.open(n, "rb") as src, open(tmp, "wb") as dst:
                shutil.copyfileobj(src, dst, 4 * 2**20)
            try:
                os.chown(tmp, e.get("uid", 0), e.get("gid", 0))
                os.chmod(tmp, e.get("mode", 0o640))
            except Exception:
                pass
            os.replace(tmp, o)
        except Exception:
            try:
                os.unlink(tmp)                    # our own half-written copy; the .gz in Quarantine is untouched
            except Exception:
                pass
            raise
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
        rc, head = _run(g + ["rev-parse", "HEAD"], user=user)
        if rc == 0 and e.get("to") and head.strip() not in (e["to"], e["from"]):
            return "left %s alone: it has been updated again since%s" % (
                repo, "; the local changes Unbrick saved are in 'git stash list'" if e.get("stashed") else "")
        rc, out = _run(["env", "GIT_REFLOG_ACTION=unbrick-undo"] + g + ["reset", "--keep", e["from"]], user=user)
        log("undo git", rc, out[-500:])
        if rc != 0:
            return "could not move %s back to the newer version (files changed since? see the log)" % repo
        if e.get("stashed"):
            # pop only the stash Unbrick made (never someone's own, older stash)
            rc, lst = _run(g + ["stash", "list", "--format=%gd %gs"], user=user)
            mine = [l.split()[0] for l in lst.splitlines() if l.split() and e.get("stamp", "\0") in l]
            if not mine:
                return "moved %s back to the newer version; its saved local changes are in 'git stash list'" % repo
            rc, out = _run(g + ["stash", "pop", mine[0]], user=user)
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
    """Undo one run (by default the newest run that changed anything). Running it again never reaches back
    into an older run by itself: an older run has to be named. Returns printable lines."""
    rs = runs()
    real = [x for x in rs if any(e.get("kind") != "note" for e in x[1])]
    if not real:
        return ["Nothing to undo: the self-hosted fixer hasn't changed anything on this computer."]
    if run:
        pick = [x for x in rs if x[0] == run]
        if not pick:
            return ["There is no run called %s. See the list with: selfhosted.py undo --list" % run]
    else:
        pick = real[-1:]
    r, es, done = pick[0]
    if done:
        older = [x[0] for x in real if not x[2] and x[0] != r]
        return ["The changes of run %s were already undone." % r] + (
            ["An earlier run can be undone by name, for example: selfhosted.py undo %s (see: undo --list)" % older[-1]] if older else [])
    todo = [e for e in es if not e.get("_done")]
    when = time.strftime("%d %b %Y %H:%M", time.localtime(es[0].get("time", 0)))
    lines = ["Undoing the changes made on %s (run %s, %d change(s), newest first):" % (when, r, len(todo))]
    failed = 0
    for e in reversed(todo):
        try:
            msg = undo_entry(e)
            good = not msg.startswith("could not")
        except Exception as ex:
            log("undo failed", e.get("id"), repr(ex))
            msg, good = "could not undo: %s (details in %s)" % (e.get("desc", "?"), LOG), False
        lines.append("  " + msg)
        if good and e.get("kind") != "note":
            with open(UNDO, "a") as f:
                f.write(json.dumps(dict(run=r, kind="entry-undone", target=e.get("id"), time=int(time.time()))) + "\n")
        elif not good:
            failed += 1
    if failed:
        lines.append("%d change(s) couldn't be put back yet. Fix what is said above, then run the same undo again: "
                     "it only does what is left." % failed)
    else:
        with open(UNDO, "a") as f:
            f.write(json.dumps(dict(run=r, kind="undone", time=int(time.time()))) + "\n")
        lines.append("Done: that run is undone.")
    return lines


def list_runs():
    rs = runs()
    if not rs:
        return ["No changes recorded."]
    out = []
    for r, es, done in rs:
        left = [e for e in es if not e.get("_done")]
        state = "undone" if done else ("can be undone" if len(left) == len(es) else "partly undone, %d left" % len(left))
        out.append("%s  %s  %d change(s)" % (r, state, len(es)))
        for e in es:
            out.append("    - " + e.get("desc", "?") + ("  (undone)" if e.get("_done") and not done else ""))
    return out
