#!/usr/bin/env python3
"""Unbrick: undo the last change (Linux and Raspberry Pi).

    sudo python3 undo.py                 same as "list", unless MODE=auto or MODE=ask is set
    sudo python3 undo.py auto            list what changed, find when problems began, roll back the change
                                         that started them (only when it is still causing trouble)
    sudo python3 undo.py list            only list changes and problems, change nothing
    sudo python3 undo.py rollback [N]    roll back change set N from the list (default: the newest);
                                         --include-new also removes packages that set newly installed
    sudo python3 undo.py kernel          start the previous kernel from the next restart on
    sudo python3 undo.py pi-keep         Raspberry Pi: keep a copy of the working kernel and firmware for later
    sudo python3 undo.py pi-firmware     Raspberry Pi: put the kept start-up firmware back
    sudo python3 undo.py etc [--apply]   settings files (/etc) changed since the problems began, and put them back
    sudo python3 undo.py snapshots [--apply ID]   Timeshift / Snapper / btrfs snapshots before the change
    sudo python3 undo.py undo            reverse the last thing this tool did (one command, works offline)
    sudo python3 undo.py history         everything this tool did on this computer

Options: --days N (default 7), --root DIR (a Linux system mounted from the stick; default /),
         --stick DIR, --yes (no questions), --json (list only).
Plain-English lines only. Exit codes: 0 fine, 1 something still wrong, 2 could not run.
Every change is backed up on the stick first and logged in Undo/last-change/<computer id>/log.jsonl.
Nothing is deleted: removed things go to Quarantine/ with a restore line.
"""
import atexit
import glob
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import stat as stat_
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_STICK = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
APT_MARK = "Unbrick::Undo=1"          # put on every apt command we run, so our own work is never "the last change"
KERNEL_PKG = re.compile(r"^(linux-(image|modules|headers|kbuild|tools)-|raspberrypi-kernel|raspberrypi-bootloader|linux-image$)")
SECRET = re.compile(r"^etc/(g?shadow|security/opasswd)|^etc/ssh/.*_key$|^etc/ssl/private/|^etc/NetworkManager/system-connections/"
                    r"|^etc/wpa_supplicant/|\.key$|\.pem$|^etc/sudoers|^etc/krb5\.keytab|^etc/.*(secret|token|credentials)"
                    r"|^etc/netplan/|^etc/wireguard/|^etc/openvpn/|^etc/ppp/|^etc/iwd/|^etc/letsencrypt/|\.(keytab|p12|pfx|psk|jks|kdbx)$"
                    r"|^etc/mysql/debian\.cnf$|^etc/postfix/sasl|^etc/cloud/|^etc/smbcredentials|^etc/davfs2/|^etc/pki/.*private")
# generated or per-machine files that must never be "put back"
NOISE = re.compile(r"^etc/(machine-id|adjtime|resolv\.conf|mtab|ld\.so\.cache|\.pwd\.lock|fake-hwclock\.data|hostname|hosts|"
                   r"passwd|group|subuid|subgid|.*-$|.*\.(dpkg|ucf)-(old|new|dist|bak)$|\.git/|\.etckeeper|"
                   r"apparmor\.d/cache/|ssl/certs/|alternatives/|lvm/(archive|backup|cache)/|cups/subscriptions)")
DAY = 86400
NEW_PROBLEM_WINDOW = 2 * DAY          # a problem that starts within 2 days of a change can be blamed on it

OUT = []
APP = bool(os.environ.get("UNBRICK_STICK"))     # started by the app, which has buttons; otherwise somebody is typing commands


def press(button, words):
    """How to do the next thing: the app's button, or the command to type."""
    if APP:
        return "press " + button
    return "type \"sudo bash '%s'%s\"" % (os.path.join(HERE, "undo-linux.sh"), " " + words if words else "")


def say(line=""):
    print(line, flush=True)
    OUT.append(line)


def fixed(text):
    say("  %s FIXED %s" % (time.strftime("%H:%M:%S"), text))


def warn(text):
    say("  WARNING: %s" % text)


class Plain(Exception):
    """An error already worded for a person."""


def run(cmd, timeout=120, env=None, inp=None):
    try:
        e = dict(os.environ, LC_ALL="C", LANG="C", DEBIAN_FRONTEND="noninteractive")
        e.update(env or {})
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, env=e,
                           input=inp.encode() if inp else None)
        return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"
    except OSError as ex:
        return 127, "", str(ex)


def have(tool):
    return shutil.which(tool) is not None


# ------------------------------------------------------------------ where things are

class Ctx(object):
    def __init__(self, root="/", stick=None, days=7, yes=False):
        self.root = os.path.abspath(root or "/")
        self.live = self.root == "/"
        self.stick = os.path.abspath(stick or os.environ.get("UNBRICK_STICK") or DEFAULT_STICK)
        self.days = days
        self.yes = yes
        self.now = time.time()
        self.run = None                                    # changes made by one press of Fix are undone together
        self.debs = self.arch = None                       # package files kept nearby, listed when first needed
        self.id = self.computer_id()
        self.logdir = os.path.join(self.stick, "Undo", "last-change", self.id)
        self.mirror = self.p("/var/lib/unbrick/undo-log.jsonl")

    def p(self, path):
        return os.path.join(self.root, path.lstrip("/"))

    def computer_id(self):
        for f in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            try:
                with open(self.p(f)) as h:
                    v = h.read().strip()
                if v:
                    return "linux-" + hashlib.sha256(v.encode()).hexdigest()[:12]
            except OSError:
                pass
        return "linux-" + hashlib.sha256(os.uname()[1].encode()).hexdigest()[:12]

    def chroot(self, cmd):
        """Run a package tool inside the repaired system when it is mounted from the stick."""
        return cmd if self.live else ["chroot", self.root] + cmd


# ------------------------------------------------------------------ the undo log

def log_read(ctx):
    rows = {}
    for path in (os.path.join(ctx.logdir, "log.jsonl"), ctx.mirror):
        mine = {}
        try:
            with open(path) as f:
                for line in f:
                    try:
                        r = json.loads(line)
                        mine.setdefault(r.get("id"), []).append(r)
                    except (ValueError, AttributeError):
                        pass
        except OSError:
            continue
        for i, rs in mine.items():       # one copy may have missed lines (stick full or away): the longer one is complete
            if len(rs) > len(rows.get(i, [])):
                rows[i] = rs
    last = {}
    for rs in rows.values():
        for r in rs:                     # later lines update earlier ones with the same id
            last.setdefault(r.get("id"), {}).update(r)
    return sorted(last.values(), key=lambda r: r.get("time", 0))


def log_write(ctx, entry):
    line = json.dumps(entry, sort_keys=True) + "\n"
    ok = False
    for path in (os.path.join(ctx.logdir, "log.jsonl"), ctx.mirror):
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "ab+") as f:
                if f.tell():                               # after a line cut short by a full stick, start a new one
                    f.seek(-1, 2)
                    if f.read(1) != b"\n":
                        f.write(b"\n")
                f.write(line.encode())
                f.flush()
                os.fsync(f.fileno())
            ok = True
        except OSError:
            pass
    if not ok:
        raise Plain("Could not write the undo log on the stick or the computer, so nothing was changed.")


def new_entry(ctx, kind, what):
    stamp = time.strftime("%Y%m%d-%H%M%S")
    bdir = os.path.join(ctx.logdir, stamp)
    n = 1
    while os.path.exists(bdir):
        n += 1
        bdir = os.path.join(ctx.logdir, "%s-%d" % (stamp, n))
    try:
        os.makedirs(bdir)
    except OSError:
        raise Plain("Can't write to the stick (full or read-only), so nothing was changed: every change is backed up there first.")
    e = {"id": os.path.basename(bdir), "time": time.time(), "kind": kind, "what": what, "state": "started",
         "backup": os.path.relpath(bdir, ctx.stick), "undo": {}}
    if ctx.run:
        e["run"] = ctx.run
    return e


def keep(ctx, entry, full, rel):
    """Back up one file on the stick. Sticks (FAT, exFAT) can't store owners, permissions or links, so those go in the log."""
    dst = os.path.join(ctx.stick, entry["backup"], rel)
    st = os.lstat(full)
    meta = {"mode": stat_.S_IMODE(st.st_mode), "uid": st.st_uid, "gid": st.st_gid, "mtime": st.st_mtime_ns}
    if stat_.S_ISLNK(st.st_mode):
        meta["link"] = os.readlink(full)
    elif not stat_.S_ISREG(st.st_mode):
        raise OSError("not an ordinary file")
    else:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(full, dst)
        if not same_file(full, dst):
            raise OSError("the backup copy differs")
    entry["undo"].setdefault("meta", {})[rel] = meta


def set_meta(path, meta):
    """Owner first: changing it clears some permission bits. A FAT start-up partition refuses these, which is fine."""
    for f in (lambda: os.chown(path, meta["uid"], meta["gid"]), lambda: os.chmod(path, meta["mode"]),
              lambda: os.utime(path, ns=(meta["mtime"], meta["mtime"])) if "mtime" in meta else None):
        try:
            f()
        except OSError:
            pass


def sha(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def wrote(entry, full, path):
    """Remember what we put there, so undo can tell when the person has edited it since."""
    if not os.path.islink(full):
        entry["undo"].setdefault("wrote", {})[path] = sha(full)


def put_back(ctx, entry, rel, path):
    """Undo one replaced file from its backup. A version edited since then is kept on the stick first."""
    u = entry["undo"]
    src, full, meta = os.path.join(ctx.stick, entry["backup"], rel), ctx.p(path), u.get("meta", {}).get(rel)
    link = (meta or {}).get("link")
    if link is None and not os.path.lexists(src):
        return False
    ours_ = u.get("wrote", {}).get(path)
    if ours_ and os.path.isfile(full) and not os.path.islink(full) and sha(full) != ours_ and not (link is None and same_file(src, full)):
        aside = os.path.join(ctx.stick, entry["backup"], "changed-since", path.lstrip("/"))
        os.makedirs(os.path.dirname(aside), exist_ok=True)
        shutil.copyfile(full, aside)
        if not same_file(full, aside):
            return False
        say("  %s was edited after Unbrick changed it; that edited version is kept on the stick in %s."
            % (path, os.path.relpath(aside, ctx.stick)))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    tmp = full + ".unbrick-tmp"
    if os.path.lexists(tmp):
        os.remove(tmp)                                     # our own leftover from an interrupted run
    if link is not None:
        os.symlink(link, tmp)
    elif meta:
        shutil.copyfile(src, tmp)
        set_meta(tmp, meta)
    else:
        shutil.copy2(src, tmp, follow_symlinks=False)
    if link is None and not same_file(src, tmp):
        os.remove(tmp)
        return False
    os.rename(tmp, full)
    return True


def need_space(ctx, mb):
    try:
        free = shutil.disk_usage(ctx.stick).free // (1024 * 1024)
    except OSError:
        raise Plain("Can't reach the stick, so nothing was changed.")
    if free < mb:
        raise Plain("The stick needs %d MB free to keep a backup first (it has %d MB), so nothing was changed." % (mb, free))


def quarantine(ctx, path, why):
    """Move a file or folder into the computer's own Quarantine folder (same disk, so owners, permissions and links survive)
    and write how to put it back there and on the stick. Returns the new path."""
    qdir = ctx.p("/var/lib/unbrick/Quarantine/" + time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(qdir, exist_ok=True)
    dst = os.path.join(qdir, path[len(ctx.root):].lstrip("/").replace("/", "__") if path.startswith(ctx.root) else os.path.basename(path))
    n = 1
    while os.path.lexists(dst):
        n += 1
        dst = "%s.%d" % (dst.rsplit(".", 1)[0] if n > 2 else dst, n)
    try:
        os.rename(path, dst)
    except OSError:
        shutil.move(path, dst)
    shown = lambda x: "/" + os.path.relpath(x, ctx.root)
    line = "%s\n  was: %s\n  why: %s\n  put it back: sudo mv '%s' '%s'\n" % (os.path.basename(dst), shown(path), why, shown(dst), shown(path))
    for d in (qdir, os.path.join(ctx.stick, "Quarantine", "undo-" + ctx.id)):
        try:
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "RESTORE.txt"), "a") as f:
                f.write(line)
        except OSError:
            pass
    return dst


# ------------------------------------------------------------------ what other Unbrick tools changed here

def homes(ctx):
    """The home folder of the person using the app (as administrator, ~ is somebody else's)."""
    if not ctx.live:
        return glob.glob(ctx.p("/home/*"))
    who = os.environ.get("SUDO_USER")
    out = [os.environ.get("UNBRICK_HOME"), os.path.expanduser("~" + who) if who else None, os.path.expanduser("~")]
    return [h for i, h in enumerate(out) if h and h not in out[:i]]


def outstanding(path):
    """Is there anything in this record that hasn't been put back yet?"""
    d = os.path.dirname(path)
    if os.path.basename(d).startswith("undone-") or any(os.path.exists(os.path.join(d, m)) for m in ("undone", "UNDONE")):
        return False
    if not os.path.isfile(path):
        return os.path.isdir(path)
    try:
        with open(path, "rb") as f:
            text = f.read(1 << 20).decode("utf-8", "replace")
    except OSError:
        return False
    if path.endswith("unbrick-selfhosted/undo.jsonl"):       # one long log for every run, with the undone ones marked
        runs = {}
        for line in text.splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("kind") in ("undone", "entry-undone", "cancel"):
                for k in [r.get("run")] if r["kind"] == "undone" else []:
                    runs.pop(k, None)
                for ids in runs.values():
                    ids.discard(r.get("target"))
            elif r.get("kind") != "note":
                runs.setdefault(r.get("run"), set()).add(r.get("id"))
        return any(runs.values())
    text = re.sub(r"(?m)^NOTE\b.*$", "", re.sub(r'"[^"]*"\s*:\s*\[\s*\]', "", text))
    return bool(re.sub(r"[\[\]{},\s]", "", text))


def other_tools(ctx):
    """Changes other Unbrick tools made here that can still be undone, newest first (records.tsv says where each keeps its list)."""
    reports = [os.path.join(ctx.stick, "Reports"), os.path.join(tempfile.gettempdir(), "unbrick-reports")]
    found = {}
    try:
        with open(os.path.join(HERE, "records.tsv"), encoding="utf-8") as f:
            rows = [line.rstrip("\r\n").split("\t") for line in f if line.strip() and not line.startswith("#")]
    except OSError:
        return []
    for name, systems, how, where in (r for r in rows if len(r) == 4 and "L" in r[1]):
        spots = [where.replace("{pc}", ctx.id[6:14])] + ([where.replace("-{pc}", "")] if "{pc}" in where else [])   # older versions had no code
        for n, spot in enumerate(spots):
            copy, rescue = "c" in systems, "r" in systems
            sure = not copy and not rescue and ("{pc}" in where and n == 0 or not spot.startswith(("{stick}", "{reports}")))
            if spot.startswith("/"):
                full = [ctx.p(spot)]
            else:
                key, _, rest = spot.partition("/")
                full = [os.path.join(glob.escape(b), rest) for b in {"{stick}": [ctx.stick], "{reports}": reports, "{home}": homes(ctx)}.get(key, [])]
            for path in (p for x in full for p in glob.glob(x)):
                try:
                    t = os.stat(path).st_mtime
                except OSError:
                    continue
                if (name not in found or t > found[name]["when"]) and outstanding(path):
                    found[name] = {"name": name, "when": t, "sure": sure, "copy": copy, "rescue": rescue, "how": how.replace("{dir}", os.path.dirname(path)) if how != "-" else
                                   "open More tools, \"%s\", and press Undo" % name}
    return sorted(found.values(), key=lambda o: -o["when"])


def named(o, now):
    return "%s (%s%s)" % (o["name"], when_l(o["when"], now), "" if o["sure"] else ", only made copies" if o["copy"] else ", from this stick, maybe on another computer")


# ------------------------------------------------------------------ reading what changed

def open_any(path):
    if path.endswith(".gz"):
        return io.TextIOWrapper(gzip.open(path), errors="replace")
    return open(path, errors="replace")


def rotated(path, since=0):
    """path, path.1, path.2.gz ... oldest first, without the ones last written before 'since'."""
    d, base = os.path.split(path)
    try:
        names = [n for n in os.listdir(d) if n == base or re.match(re.escape(base) + r"\.\d+(\.gz)?$", n)]
    except OSError:
        return []

    def age(n):
        m = re.search(r"\.(\d+)(\.gz)?$", n)
        return int(m.group(1)) if m else 0
    out = []
    for n in sorted(names, key=age, reverse=True):
        try:
            if os.stat(os.path.join(d, n)).st_mtime >= since - DAY:
                out.append(os.path.join(d, n))
        except OSError:
            pass
    return out


def ts(text, fmt):
    try:
        return time.mktime(time.strptime(text, fmt))
    except (ValueError, OverflowError):
        return None


DPKG_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (install|upgrade|remove|purge) (\S+) (\S+) (\S+)$")


def read_dpkg_log(ctx, since):
    ev = []
    for path in rotated(ctx.p("/var/log/dpkg.log"), since):
        try:
            with open_any(path) as f:
                for line in f:
                    m = DPKG_LINE.match(line.strip())
                    if not m:
                        continue
                    t = ts(m.group(1), "%Y-%m-%d %H:%M:%S")
                    if t is None or t < since:
                        continue
                    name, _, arch = m.group(3).partition(":")
                    old = None if m.group(4) == "<none>" else m.group(4)
                    new = None if m.group(5) == "<none>" else m.group(5)
                    act = m.group(2)
                    if act == "purge":
                        act = "remove"
                    if act == "upgrade" and old == new:
                        act = "reinstall"
                    ev.append({"t": t, "act": act, "pkg": name, "arch": arch, "old": old, "new": new})
        except (OSError, EOFError, zlib.error):
            continue
    ev.sort(key=lambda e: e["t"])
    return ev


def read_apt_history(ctx, since):
    runs = []
    cur = None
    for path in rotated(ctx.p("/var/log/apt/history.log"), since):
        try:
            with open_any(path) as f:
                for line in f:
                    line = line.rstrip("\n")
                    if line.startswith("Start-Date:"):
                        cur = {"start": ts(" ".join(line.split()[1:]), "%Y-%m-%d %H:%M:%S"), "cmd": "", "end": None}
                    elif cur is not None and line.startswith("Commandline:"):
                        cur["cmd"] = line.split(":", 1)[1].strip()
                    elif cur is not None and line.startswith("End-Date:"):
                        cur["end"] = ts(" ".join(line.split()[1:]), "%Y-%m-%d %H:%M:%S")
                        if cur["start"] and cur["start"] >= since - DAY:
                            runs.append(cur)
                        cur = None
        except (OSError, EOFError, zlib.error):
            continue
    return runs


def ours(ctx, t, log):
    """Was this package event made by this tool (a rollback, or putting one back)? Then it is not "a change"."""
    for r in log:
        if r.get("kind") != "packages":
            continue
        for s, e in ((r.get("time"), r.get("end")), (r.get("undo_start"), r.get("undone"))):
            if s is None:
                continue
            if s - 5 <= t <= (e if e is not None else s + 600) + 5:
                return True
    return False


def change_sets(ctx, days=None):
    """Package changes grouped the way they happened (one apt run, or dpkg calls close together)."""
    since = ctx.now - (days or ctx.days) * DAY
    log = log_read(ctx)
    runs = read_apt_history(ctx, since)
    sets = []
    for e in read_dpkg_log(ctx, since):
        if ours(ctx, e["t"], log):
            continue
        run_ = next((r for r in runs if r["start"] and r["start"] - 2 <= e["t"] <= (r["end"] or r["start"]) + 10), None)
        if run_ and APT_MARK in run_["cmd"]:
            continue
        key = ("apt", run_["start"]) if run_ else None
        last = sets[-1] if sets else None
        if last and ((key and last["key"] == key) or (not key and last["key"][0] == "dpkg" and e["t"] - last["end"] < 180)):
            last["events"].append(e)
            last["end"] = e["t"]
        else:
            sets.append({"key": key or ("dpkg", e["t"]), "start": e["t"], "end": e["t"], "events": [e],
                         "cmd": run_["cmd"] if run_ else ""})
    for s in sets:
        s["id"] = "pkg-%d" % int(s["start"])
        s["when"] = s["start"]
        s["kind"] = "packages"
        s["text"] = describe_set(s)
    return sets


def describe_set(s):
    up, new, gone, down = [], [], [], []
    seen = set()
    for e in s["events"]:
        if e["pkg"] in seen:
            continue
        seen.add(e["pkg"])
        if e["act"] == "install" and not e["old"]:
            new.append(e["pkg"])
        elif e["act"] == "remove":
            gone.append(e["pkg"])
        elif e["act"] in ("upgrade", "install") and e["old"] and e["new"]:
            (down if older(e["new"], e["old"]) else up).append(e["pkg"])
    kern = kernels_in(s)
    parts = []
    if up:
        parts.append("updated %s" % names(up))
    if down:
        parts.append("downgraded %s" % names(down))
    if new:
        parts.append("installed %s" % names(new))
    if gone:
        parts.append("removed %s" % names(gone))
    text = ", ".join(parts) if parts else "changed software"
    if "unattended" in s["cmd"]:
        text = "automatically " + text
    if kern:
        text += " (including a new kernel, %s)" % kern[-1]
    return text


def names(lst, show=3):
    lst = list(lst)
    if len(lst) == 1:
        return lst[0]
    if len(lst) <= show:
        return ", ".join(lst[:-1]) + " and " + lst[-1]
    return "%d packages (%s and %d more)" % (len(lst), ", ".join(lst[:2]), len(lst) - 2)


def kernels_in(s):
    out = []
    for e in s["events"]:
        if e["act"] != "remove" and re.match(r"^linux-image-\d", e["pkg"]):
            out.append(e["pkg"][len("linux-image-"):])
        elif e["act"] != "remove" and e["pkg"] == "raspberrypi-kernel":
            out.append(e["new"] or "")
    return out


def older(a, b):
    """Is Debian version a older than b? (dpkg's own rules; asking dpkg for hundreds of packages takes many seconds)"""
    def split(v):
        epoch, _, rest = v.rpartition(":")
        up, _, rev = rest.rpartition("-") if "-" in rest else (rest, "", "")
        return int(epoch) if epoch.isdigit() else 0, up, rev or "0"

    def key(part):                       # "~" sorts before the end, the end before letters, letters before other signs
        out = []
        for text, num in re.findall(r"(\D*)(\d*)", part):
            out.append([-1 if c == "~" else ord(c) if c.isalpha() else ord(c) + 256 for c in text] + [0])
            out.append(int(num or 0))
        return out
    (e1, u1, r1), (e2, u2, r2) = split(a or ""), split(b or "")
    return (e1, key(u1), key(r1)) < (e2, key(u2), key(r2))


def natural(v):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", v or "")]


def other_changes(ctx, since):
    """Settings changes that are not packages: etckeeper commits and new start-up entries."""
    out = []
    if os.path.isdir(ctx.p("/etc/.git")) and have("git"):
        rc, o, _ = run(["git", "-C", ctx.p("/etc"), "log", "--since=@%d" % int(since), "--format=%ct %s", "-n", "50"], timeout=30)
        for line in o.splitlines() if rc == 0 else []:
            t, _, msg = line.partition(" ")
            if t.isdigit() and not msg.startswith(("committing changes in /etc made by \"apt", "saving uncommitted")):
                out.append({"id": "etc-%s" % t, "when": int(t), "kind": "settings", "text": "settings in /etc were changed (%s)" % msg[:60]})
    for d in ("/etc/systemd/system", "/etc/cron.d", "/etc/xdg/autostart", "/etc/profile.d", "/etc/ld.so.preload"):
        full = ctx.p(d)
        items = [full] if os.path.isfile(full) else [os.path.join(full, n) for n in safe_listdir(full)]
        for f in items:
            try:
                st = os.lstat(f)
            except OSError:
                continue
            if not stat_.S_ISREG(st.st_mode) or os.path.basename(f).startswith("unbrick"):
                continue                       # enable/disable links and folders change all the time; Unbrick's own files aren't "the change"
            if st.st_mtime >= since:
                out.append({"id": "file-%d-%s" % (int(st.st_mtime), os.path.basename(f)), "when": st.st_mtime, "kind": "startup",
                            "text": "a start-up entry was added or changed (%s)" % ("/" + os.path.relpath(f, ctx.root))})
    return out


def safe_listdir(d):
    try:
        return sorted(os.listdir(d))
    except OSError:
        return []


# ------------------------------------------------------------------ reading when problems began

PATTERNS = [
    (re.compile(r"(\S+)\.service: Failed with result '([^']+)'"), lambda m: ("svc:" + m.group(1), "the service %s started failing" % m.group(1))),
    (re.compile(r"(\S+)\.service: Main process exited, code=(dumped|killed), status=\d+/(SEGV|ABRT|BUS|ILL|FPE)"),
     lambda m: ("svc:" + m.group(1), "the service %s started crashing" % m.group(1))),
    (re.compile(r"Process \d+ \(([^)]+)\) of user \d+ dumped core"), lambda m: ("core:" + m.group(1), "the program %s started crashing" % m.group(1))),
    (re.compile(r"\b([\w.+-]+)\[\d+\]: segfault at"), lambda m: ("core:" + m.group(1), "the program %s started crashing" % m.group(1))),
    (re.compile(r"\btraps: ([^\[\]]{1,40})\[\d+\] "), lambda m: ("core:" + m.group(1), "the program %s started crashing" % m.group(1))),
    (re.compile(r"Out of memory: Killed process \d+ \(([^)]+)\)"), lambda m: ("oom:" + m.group(1), "the computer started running out of memory (%s was stopped)" % m.group(1))),
    (re.compile(r"\bkernel: .*(Kernel panic|Oops:|BUG: |general protection fault|kernel BUG at)"),
     lambda m: ("kernel", "the system core (kernel) started reporting crashes")),
    (re.compile(r"Failed to start ([^.]{3,80})\.?$"), lambda m: ("start:" + m.group(1), "\"%s\" stopped starting" % m.group(1))),
]


def match_problem(msg):
    for rx, f in PATTERNS:
        m = rx.search(msg)
        if m:
            return f(m)
    return None


NOISE_UNITS = re.compile(r"^(svc|start):(user@|user-runtime-dir@|session-|systemd-coredump@|unbrick-)")


def add_problem(probs, sig, text, t):
    if NOISE_UNITS.match(sig):
        return                                   # a person's login session or our own helpers: not a system problem
    p = probs.get(sig)
    if not p:
        probs[sig] = {"sig": sig, "text": text, "first": t, "last": t, "count": 1}
    else:
        p["first"] = min(p["first"], t)
        p["last"] = max(p["last"], t)
        p["count"] += 1


def problems(ctx, since):
    """Crashes and failures, keyed by kind, with when each first and last happened."""
    probs = {}
    jdir = None if ctx.live else ctx.p("/var/log/journal")
    if have("journalctl") and (ctx.live or os.path.isdir(jdir or "")):
        base = ["journalctl", "--no-pager", "-q", "-o", "short-unix", "--since", "@%d" % int(since), "-p", "notice"]
        if jdir:
            base[1:1] = ["--directory", jdir]
        rc, out, _ = run(base + ["-n", "200000"], timeout=180)
        for line in out.splitlines():
            t, _, msg = line.partition(" ")
            try:
                t = float(t)
            except ValueError:
                continue
            hit = match_problem(msg)
            if hit:
                add_problem(probs, hit[0], hit[1], t)
        for b in sudden_stops(ctx, since, jdir):
            add_problem(probs, "stop", "the computer started stopping suddenly (crash, freeze or power cut)", b)
    else:
        for path in rotated(ctx.p("/var/log/syslog"), since):
            try:
                with open_any(path) as f:
                    for line in f:
                        t = syslog_time(line)
                        if t is None or t < since:
                            continue
                        hit = match_problem(line)
                        if hit:
                            add_problem(probs, hit[0], hit[1], t)
            except (OSError, EOFError, zlib.error):
                continue
    for f in safe_listdir(ctx.p("/var/crash")):
        if f.endswith(".crash"):
            try:
                t = os.stat(ctx.p("/var/crash/" + f)).st_mtime
            except OSError:
                continue
            if t >= since:
                prog = re.sub(r"\.\d+$", "", f[:-6]).split("_")[-1]       # _usr_bin_prog.<user number>.crash
                add_problem(probs, "core:" + prog, "the program %s started crashing" % prog, t)
    return probs


def syslog_time(line):
    m = re.match(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)", line)
    if m:
        return ts(m.group(1), "%Y-%m-%dT%H:%M:%S")
    m = re.match(r"^([A-Z][a-z]{2} [ \d]\d \d\d:\d\d:\d\d)", line)
    if m:
        y = time.localtime().tm_year
        t = ts("%d %s" % (y, " ".join(m.group(1).split())), "%Y %b %d %H:%M:%S")
        if t and t > time.time() + DAY:
            t = ts("%d %s" % (y - 1, " ".join(m.group(1).split())), "%Y %b %d %H:%M:%S")
        return t
    return None


def sudden_stops(ctx, since, jdir):
    """Earlier boots whose log ends without a normal shutdown: the computer crashed, froze or lost power."""
    base = ["journalctl", "--no-pager", "-q"] + (["--directory", jdir] if jdir else [])
    rc, out, _ = run(base + ["--list-boots"], timeout=60)
    ids = []
    for line in out.splitlines():
        f = line.split()
        if len(f) >= 2 and re.match(r"^-?\d+$", f[0]) and re.match(r"^[0-9a-f]{32}$", f[1]):
            seen = [ts(x, "%Y-%m-%d %H:%M:%S") for x in re.findall(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", line)]
            if seen and seen[-1] and seen[-1] < since - DAY:
                continue                                 # it ended before the period, so its log needn't be read
            ids.append((int(f[0]), f[1]))
    stops = []
    for off, bid in ids:
        if off == 0 and ctx.live:
            continue                                     # the boot we are running in now
        rc, tail, _ = run(base + ["-b", bid, "-o", "short-unix", "-n", "80"], timeout=60)
        lines = [l for l in tail.splitlines() if l.strip()]
        if not lines:
            continue
        try:
            end = float(lines[-1].split()[0])
        except (ValueError, IndexError):
            continue
        if end < since:
            continue
        if not re.search(r"Journal stopped|systemd-shutdown|Reached target (System )?(Power-Off|Reboot|Shutdown|Halt)|"
                         r"Shutting down\.|reboot: (Restarting|Power down)|Stopped target", "\n".join(lines)):
            stops.append(end)
    return stops


# ------------------------------------------------------------------ the shared plain-English summary

def when(t, now=None):
    now = now or time.time()
    lt, ln = time.localtime(t), time.localtime(now)
    hm = time.strftime("%H:%M", lt)
    days = (time.mktime(ln[:3] + (0, 0, 0, 0, 0, -1)) - time.mktime(lt[:3] + (0, 0, 0, 0, 0, -1))) / DAY
    days = int(round(days))
    if days == 0:
        return "Today at " + hm
    if days == 1:
        return "Yesterday at " + hm
    if days < 7:
        return "On %s at %s" % (time.strftime("%A", lt), hm)
    return "On %s at %s" % (time.strftime("%-d %b", lt), hm)


def when_l(t, now=None):
    w = when(t, now)
    return w[0].lower() + w[1:]


def gap(sec):
    sec = max(0, int(sec))
    if sec < 90:
        return "within a minute"
    if sec < 5400:
        return "%d minutes later" % round(sec / 60.0)
    if sec < 36 * 3600:
        return "%d hours later" % round(sec / 3600.0)
    return "%d days later" % round(sec / float(DAY))


def ago(sec):
    sec = max(0, int(sec))
    if sec < 90:
        return "1 minute ago"
    if sec < 5400:
        return "%d minutes ago" % round(sec / 60.0)
    if sec < 36 * 3600:
        return "%d hours ago" % round(sec / 3600.0)
    return "%d days ago" % round(sec / float(DAY))


def correlate(changes, probs, window_start, now, last_boot=None, linked=None):
    """Blame each problem on the newest change before it first happened (within 2 days); when one of those changes is
    clearly linked to the problem (linked(change, problem)), the newest linked one wins over a newer unrelated one.
    A problem already seen before the window started (or before any change) is not blamed on anything."""
    changes = sorted(changes, key=lambda c: c["when"])
    blamed = {}
    for p in sorted(probs.values(), key=lambda p: p["first"]):
        if p["first"] < window_start:
            continue
        cand = [c for c in changes if c["when"] <= p["first"] and p["first"] - c["when"] <= NEW_PROBLEM_WINDOW]
        if not cand:
            continue
        tied = [x for x in cand if linked and linked(x, p)]
        c = tied[-1] if tied else cand[-1]
        p["still"] = p["last"] >= now - DAY or (last_boot is not None and p["last"] >= last_boot)
        blamed.setdefault(c["id"], {"change": c, "problems": []})["problems"].append(p)
    return sorted(blamed.values(), key=lambda b: b["change"]["when"])


def summary_lines(os_name, blamed, changes, probs, now):
    out = []
    for b in blamed:
        c = b["change"]
        ps = sorted(b["problems"], key=lambda p: p["first"])
        bits = ["%s %s" % (p["text"], gap(p["first"] - c["when"])) for p in ps[:3]]
        more = "" if len(ps) <= 3 else " (and %d more problems)" % (len(ps) - 3)
        subj = os_name + " " if c["kind"] == "packages" else ""
        line = "%s %s%s, and %s%s." % (when(c["when"], now), subj, c["text"], "; ".join(bits), more)
        still = [p for p in ps if p.get("still")]
        line += " Still happening (last %s)." % ago(now - max(p["last"] for p in still)) if still else \
            " It has not happened again since %s." % when_l(max(p["last"] for p in ps), now)
        out.append(line)
    if not out:
        if probs:
            first = min(probs.values(), key=lambda p: p["first"])
            out.append("Problems were found (%s, first %s), but nothing changed in the 2 days before they began, "
                       "so undoing a change is unlikely to help." % (first["text"], when_l(first["first"], now)))
        elif changes:
            c = max(changes, key=lambda c: c["when"])
            out.append("No crashes or failures found. The last change: %s %s%s." % (when(c["when"], now), os_name + " " if c["kind"] == "packages" else "", c["text"]))
        else:
            out.append("Nothing changed and nothing failed in this period.")
    return out


# ------------------------------------------------------------------ packages: find the older version

def deb_name(pkg, ver, arch):
    return "%s_%s_%s.deb" % (pkg, ver.replace(":", "%3a"), arch)


def deb_fields(path):
    rc, out, _ = run(["dpkg-deb", "-f", path, "Package", "Version", "Architecture"], timeout=60)
    if rc != 0:
        return None
    d = {}
    for line in out.splitlines():
        k, _, v = line.partition(":")
        d[k.strip()] = v.strip()
    return d


def deb_matches(path, pkg, ver):
    d = deb_fields(path)
    return bool(d) and d.get("Package") == pkg and d.get("Version") == ver


def local_debs(ctx):
    """Every package file kept on this computer or the stick, by name (looked up once)."""
    if ctx.debs is None:
        ctx.debs = {}
        ctx.arch = run(ctx.chroot(["dpkg", "--print-architecture"]), timeout=20)[1].strip() or "all"
        dirs = [apt_archives(ctx)] + [os.path.join(ctx.stick, "Prepared", d, "debs") for d in safe_listdir(os.path.join(ctx.stick, "Prepared"))]
        for d in dirs + [r for r, _, _ in os.walk(ctx.logdir)]:
            for n in safe_listdir(d):
                if n.endswith(".deb"):
                    ctx.debs.setdefault(n, []).append(os.path.join(d, n))
    return ctx.debs


def find_deb(ctx, pkg, ver, arch, tmp, online):
    """Look for pkg=ver: the computer's own package cache, the stick, our backups, then the official archive."""
    kept = local_debs(ctx)
    for a in (arch, "all", ctx.arch):
        for c in kept.get(deb_name(pkg, ver, a), []):
            if os.path.isfile(c) and deb_matches(c, pkg, ver):
                return c, "found on the stick" if c.startswith(ctx.stick + os.sep) else "found on this computer"
    if not online:
        return None, "not on this computer or the stick, and there is no internet"
    # 1. apt itself: only the configured (signed, checksummed) sources of this system
    if ctx.live:
        cwd = os.getcwd()
        try:
            os.chdir(tmp)
            rc, _, _ = run(["apt-get", "download", "%s=%s" % (pkg, ver)], timeout=300)
        finally:
            os.chdir(cwd)
        for n in safe_listdir(tmp):
            f = os.path.join(tmp, n)
            if n.startswith(pkg + "_") and n.endswith(".deb") and deb_matches(f, pkg, ver):
                return f, "downloaded from this system's official package source"
    # 2. snapshot.debian.org keeps every version Debian ever published (Debian and 64-bit Raspberry Pi OS)
    if os_release(ctx).get("ID") == "debian":
        f = from_snapshot(pkg, ver, arch if arch and arch != "all" else ctx.arch, tmp)
        if f:
            return f, "downloaded from snapshot.debian.org (checksum checked)"
    return None, "no longer offered by the official package source"


def apt_archives(ctx):
    """Where apt keeps downloaded packages (usually /var/cache/apt/archives, but it can be moved)."""
    rc, out, _ = run(ctx.chroot(["apt-config", "shell", "A", "Dir::Cache::archives/d"]), timeout=20)
    m = re.search(r"A='([^']+)'", out)
    path = m.group(1) if rc == 0 and m else "/var/cache/apt/archives/"
    return ctx.p(path)


def os_release(ctx):
    d = {}
    for path in ("/etc/os-release", "/usr/lib/os-release"):
        try:
            with open(ctx.p(path)) as f:
                for line in f:
                    k, _, v = line.strip().partition("=")
                    d[k] = v.strip('"')
            break
        except OSError:
            continue
    return d


def from_snapshot(pkg, ver, arch, tmp):
    base = "https://snapshot.debian.org"
    try:
        url = "%s/mr/binary/%s/%s/binfiles?fileinfo=1" % (base, urllib.request.quote(pkg), urllib.request.quote(ver, safe=""))
        with urllib.request.urlopen(url, timeout=30) as r:
            info = json.loads(r.read().decode())
        pick = [x["hash"] for x in info.get("result", []) if x.get("architecture") in (arch, "all")]
        names_ = [fi for h in pick for fi in info.get("fileinfo", {}).get(h, []) if fi.get("archive_name") in ("debian", "debian-security")]
        if not pick or not names_:
            return None
        h = pick[0]
        dst = os.path.join(tmp, deb_name(pkg, ver, arch))
        with urllib.request.urlopen("%s/file/%s" % (base, h), timeout=300) as r, open(dst, "wb") as f:
            shutil.copyfileobj(r, f)
        s = hashlib.sha1()
        with open(dst, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                s.update(chunk)
        if s.hexdigest() != h or not deb_matches(dst, pkg, ver):
            os.rename(dst, dst + ".bad-checksum")
            return None
        return dst
    except Exception:
        return None


def online():
    for host in ("deb.debian.org", "archive.ubuntu.com", "snapshot.debian.org"):
        try:
            import socket
            socket.create_connection((host, 443), timeout=5).close()
            return True
        except Exception:
            continue
    return False


# ------------------------------------------------------------------ packages: back up the current version first

def repack(ctx, pkg, dest):
    """Rebuild a .deb of the version installed now, from the files on disk (like dpkg-repack), so the
    rollback can always be undone offline. Returns the path or None."""
    rc, status, _ = run(ctx.chroot(["dpkg-query", "-s", pkg]), timeout=30)
    if rc != 0 or "Status: install ok installed" not in status:
        return None
    fields, conffiles, key = [], [], None
    for line in status.splitlines():
        if line.startswith((" ", "\t")):
            if key == "Conffiles":
                bits = line.split()
                if bits and "obsolete" not in bits[2:]:
                    conffiles.append(bits[0])
                continue
            if key in ("Status", "Config-Version"):
                continue
            fields.append(line)
            continue
        key = line.split(":", 1)[0]
        if key in ("Status", "Config-Version", "Conffiles"):
            continue
        fields.append(line)
    control = "\n".join(fields).strip() + "\n"
    ver = re.search(r"^Version: (.+)$", control, re.M).group(1)
    arch = re.search(r"^Architecture: (.+)$", control, re.M).group(1)
    rc, lst, _ = run(ctx.chroot(["dpkg-query", "-L", pkg]), timeout=60)
    paths = [l for l in lst.splitlines() if l.startswith("/") and l != "/."]
    diverted = {}
    rc, dv, _ = run(ctx.chroot(["dpkg-divert", "--list"]), timeout=30)
    for line in dv.splitlines():
        m = re.match(r"(?:local )?diversion of (\S+) to (\S+)(?: by (\S+))?", line)
        if m and m.group(3) != pkg:
            diverted[m.group(1)] = m.group(2)
    size = 0
    for p_ in paths:
        try:
            st = os.lstat(ctx.p(diverted.get(p_, p_)))
            if not os.path.isdir(ctx.p(p_)):
                size += st.st_size
        except OSError:
            pass
    if size > 700 * 1024 * 1024:
        return None
    need_space(ctx, size // (1024 * 1024) + 50)
    info = ctx.p("/var/lib/dpkg/info")
    out = os.path.join(dest, deb_name(pkg, ver, arch))
    try:
        cbuf = io.BytesIO()
        with tarfile.open(fileobj=cbuf, mode="w:gz", format=tarfile.GNU_FORMAT) as t:
            addbytes(t, "./control", control.encode(), 0o644)
            if conffiles:
                addbytes(t, "./conffiles", ("\n".join(conffiles) + "\n").encode(), 0o644)
            for suffix in ("preinst", "postinst", "prerm", "postrm", "config", "templates", "triggers", "shlibs", "symbols", "md5sums"):
                for n in (pkg, "%s:%s" % (pkg, arch)):
                    f = os.path.join(info, "%s.%s" % (n, suffix))
                    if os.path.isfile(f):
                        with open(f, "rb") as h:
                            addbytes(t, "./" + suffix, h.read(), 0o755 if suffix in ("preinst", "postinst", "prerm", "postrm", "config") else 0o644)
                        break
        dbuf_path = out + ".data.tmp"
        with tarfile.open(dbuf_path, mode="w:gz", format=tarfile.GNU_FORMAT, compresslevel=2) as t:      # the best squeeze takes ten times as long
            done = set()
            for p_ in paths:
                for parent in parents(p_):                     # dpkg wants every folder before its files
                    if parent not in done and os.path.isdir(ctx.p(parent)):
                        t.add(ctx.p(parent), arcname="." + parent, recursive=False)
                        done.add(parent)
                if p_ in done:
                    continue
                src = ctx.p(diverted.get(p_, p_))
                if os.path.lexists(src):
                    t.add(src, arcname="." + p_, recursive=False)
                    done.add(p_)
        with open(out, "wb") as f:
            f.write(b"!<arch>\n")
            armember(f, "debian-binary", b"2.0\n")
            armember(f, "control.tar.gz", cbuf.getvalue())
            with open(dbuf_path, "rb") as h:
                armember(f, "data.tar.gz", h.read())
        os.remove(dbuf_path)                                  # our own temporary file
    except (OSError, tarfile.TarError):
        return None
    return out if deb_matches(out, pkg, ver) else None


def parents(path):
    bits = path.strip("/").split("/")[:-1]
    return ["/" + "/".join(bits[:i + 1]) for i in range(len(bits))]


def addbytes(t, name, data, mode):
    ti = tarfile.TarInfo(name)
    ti.size, ti.mode, ti.mtime, ti.uname, ti.gname = len(data), mode, int(time.time()), "root", "root"
    t.addfile(ti, io.BytesIO(data))


def armember(f, name, data):
    f.write(("%-16s%-12d%-6d%-6d%-8s%-10d`\n" % (name, int(time.time()), 0, 0, "100644", len(data))).encode())
    f.write(data)
    if len(data) % 2:
        f.write(b"\n")


# ------------------------------------------------------------------ packages: roll back

def dpkg_busy(ctx):
    """True when another program holds the package manager's lock (checked the way apt itself checks it)."""
    import fcntl
    for name in ("/var/lib/dpkg/lock-frontend", "/var/lib/dpkg/lock"):
        path = ctx.p(name)
        if not os.path.exists(path):
            continue
        try:
            fd = os.open(path, os.O_RDWR)
        except OSError:
            continue
        try:
            fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.lockf(fd, fcntl.LOCK_UN)
        except OSError:
            return True
        finally:
            os.close(fd)
    return False


def wait_for_dpkg(ctx, seconds=300):
    end = time.time() + seconds
    told = False
    while dpkg_busy(ctx):
        if time.time() > end:
            return False
        if not told:
            say("  Another program is installing software; waiting for it to finish (up to %d minutes)." % (seconds // 60))
            told = True
        time.sleep(5)
    return True


def installed_version(ctx, pkg):
    rc, out, _ = run(ctx.chroot(["dpkg-query", "-W", "-f", "${db:Status-Abbrev}|${Version}", pkg]), timeout=20)
    if rc != 0:
        return None
    st, _, v = out.partition("|")
    return v if st.startswith("ii") else None


def apt_install_debs(ctx, debs, allowed):
    """Install local .deb files with apt (it checks dependencies). Refuses if apt wants to remove anything
    or touch packages outside the set. Returns (ok, plain message)."""
    if not debs:
        return True, ""
    tmpdir = None
    files = debs
    if not ctx.live:                                       # the debs must be inside the system we chroot into
        tmpdir = ctx.p("/var/cache/unbrick-undo")
        os.makedirs(tmpdir, exist_ok=True)
        files = []
        for d in debs:
            shutil.copy2(d, tmpdir)
            files.append("/var/cache/unbrick-undo/" + os.path.basename(d))
    else:
        files = [os.path.abspath(d) for d in debs]
    opts = ["-o", APT_MARK, "-o", "DPkg::Lock::Timeout=300", "-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold",
            "--allow-downgrades", "--no-install-recommends", "-y"]
    mounts = bind_mounts(ctx)
    try:
        rc, out, err = run(ctx.chroot(["apt-get", "install", "-s"] + opts + files), timeout=300)
        if rc != 0:
            # apt refuses while other software is left broken; dpkg can still check and install just these packages
            rc2, out2, err2 = run(ctx.chroot(["dpkg", "--dry-run", "-i"] + files), timeout=300)
            if rc2 != 0:
                return False, "the package manager says these versions don't fit together (%s)" % first_line(err or out)
            rc2, out2, err2 = run(ctx.chroot(["dpkg", "--force-confdef", "--force-confold", "-i"] + files), timeout=1800)
            return (True, "") if rc2 == 0 else (False, "the package manager stopped (%s)" % first_line(err2 or out2))
        bad = []
        for line in out.splitlines():
            m = re.match(r"^(Remv|Inst|Purg) (\S+)", line)
            if m and (m.group(1) != "Inst" or m.group(2) not in allowed):
                bad.append(m.group(2))
        if bad:
            return False, "it would also have to change %s" % names(sorted(set(bad)))
        rc, out, err = run(ctx.chroot(["apt-get", "install"] + opts + files), timeout=1800)
        if rc == 0:
            return True, ""
        # apt also tries to finish other software that was left half-installed before, and stops when that fails;
        # dpkg on its own only touches these packages (it still checks their dependencies)
        rc2, out2, err2 = run(ctx.chroot(["dpkg", "--force-confdef", "--force-confold", "-i"] + files), timeout=1800)
        if rc2 == 0:
            return True, ""
        return False, "the package manager stopped (%s)" % first_line(err2 or out2 or err or out)
    finally:
        unbind(mounts)
        if tmpdir:
            for d in files:
                try:
                    shutil.move(ctx.p(d), os.path.join(ctx.logdir, os.path.basename(d) + ".copy"))
                except OSError:
                    pass


def first_line(text):
    lines = (text or "").splitlines()
    errs = [l for l in lines if l.strip().startswith(("E: ", "dpkg: error", "dpkg: dependency problems"))]
    for line in errs + lines:
        line = line.strip()
        if line and not line.startswith(("WARNING: apt does not have a stable", "Reading", "Building", "NOTE:")):
            return re.sub(r"^(E|W): ", "", line)[:160]
    return "no details"


def bind_mounts(ctx):
    done = []
    if ctx.live:
        return done
    for d in ("/dev", "/proc", "/sys"):
        tgt = ctx.p(d)
        if os.path.isdir(tgt) and run(["mount", "--bind", d, tgt], timeout=20)[0] == 0:
            done.append(tgt)
    return done


def unbind(mounts):
    for m in reversed(mounts):
        run(["umount", "-l", m], timeout=20)


def rollback_set(ctx, s, include_new=False):
    """Put every package in change set s back to the version it had before.
    Returns "done" (packages changed), "nothing" (nothing to change) or "failed" (left as it was)."""
    if not wait_for_dpkg(ctx):
        warn("another program is still installing software, so nothing was rolled back; try again when it has finished.")
        return "failed"
    want = {}          # pkg -> (version before, arch)
    new = []
    for e in s["events"]:
        if KERNEL_PKG.match(e["pkg"]):
            continue                                       # kernels are switched at start-up instead (see "kernel")
        if e["pkg"] in want or e["pkg"] in new:
            continue
        if e["act"] in ("upgrade", "install") and e["old"]:
            want[e["pkg"]] = (e["old"], e["arch"])
        elif e["act"] == "install" and not e["old"]:
            new.append(e["pkg"])
    want = {k: v for k, v in want.items() if installed_version(ctx, k) not in (None, v[0])}
    new = [p for p in new if installed_version(ctx, p)]
    if not want and not new and kernels_in(s):
        say("  That change was a new kernel; the earlier kernel is chosen at start-up instead.")
        return "nothing"
    if not want and new and not include_new:
        say("  That change only added new software (%s); it isn't removed automatically. To remove it (a backup is kept): "
            "sudo python3 '%s' rollback N --include-new" % (names(new), os.path.abspath(__file__)))
        return "nothing"
    if not want and not (include_new and new):
        say("  Nothing to put back in that change: the software is already at its earlier version, or no longer installed.")
        return "nothing"
    before = {k: installed_version(ctx, k) for k in want}
    entry = new_entry(ctx, "packages", "put %s back to the versions from before %s" % (names(sorted(want) or new), when_l(s["when"])))
    bdir = os.path.join(ctx.stick, entry["backup"])
    tmp = tempfile.mkdtemp(prefix="unbrick-undo-")
    atexit.register(shutil.rmtree, tmp, True)               # our own downloads
    net = None
    debs, missing, where = [], [], {}
    if len(want) > 1:
        say("  Looking for the earlier versions of %d packages." % len(want))
    for pkg, (ver, arch) in sorted(want.items()):
        f, how = find_deb(ctx, pkg, ver, arch, tmp, False)
        if not f:
            if net is None:
                net = online()
            if net:
                f, how = find_deb(ctx, pkg, ver, arch, tmp, True)
        if f:
            debs.append(f)
        else:
            missing.append(pkg)
        where.setdefault(how, []).append(pkg)
    for how, pkgs in sorted(where.items()):
        say("  %s: %s" % (names(pkgs), how))
    if missing:
        warn("the earlier version of %s can't be found, so this change can't be rolled back automatically. "
             "Run prepare.sh on a healthy computer to keep copies on the stick." % names(missing))
        entry.update(state="not-needed", end=time.time())
        log_write(ctx, entry)
        return "failed"
    # back up what is installed now, so "undo" works offline
    backups = []
    say("  Keeping a copy of what is installed now, so this can be undone. This can take a few minutes.")
    for pkg in sorted(want) + (new if include_new else []):
        b = repack(ctx, pkg, bdir)
        if not b:
            warn("couldn't keep a backup copy of %s, so nothing was changed." % pkg)
            entry.update(state="not-needed", end=time.time())
            log_write(ctx, entry)
            return "failed"
        backups.append(os.path.relpath(b, ctx.stick))
    marks = lambda what: set(run(ctx.chroot(["apt-mark", what]), timeout=60)[1].split())
    held, auto = marks("showhold"), sorted(marks("showauto") & (set(want) | set(new)))
    entry["undo"] = {"reinstall": backups, "unhold": sorted(set(want) - held), "auto": auto, "pkgs": {k: v[0] for k, v in want.items()},
                     "removed": new if include_new else []}
    entry["change"] = s["id"]
    log_write(ctx, entry)                                   # logged before anything changes
    if want:
        say("  Putting the earlier version%s in place." % ("" if len(want) == 1 else "s"))
    ok, why = apt_install_debs(ctx, debs, set(want))
    if ok and any(installed_version(ctx, k) != v[0] for k, v in want.items()):
        ok, why = False, "some packages did not change version"
    if ok and include_new and new:
        ok, why = apt_remove(ctx, new)
    entry["end"] = time.time()
    if not ok:
        entry["state"] = "failed"
        log_write(ctx, entry)
        changed = [k for k in want if installed_version(ctx, k) != before[k]] + [p for p in new if include_new and not installed_version(ctx, p)]
        if changed:                                        # half-done: put the newer versions straight back
            back = undo_entry(ctx, entry, quiet=True)
            warn("could not roll back the packages (%s); %s" % (why, "everything was put back as it was." if back else
                 "some packages were changed, and putting them back did not fully work. Undo tries again; keep this stick plugged in."))
        else:
            entry["state"] = "not-needed"                    # nothing to undo, so "undo" must not stop here
            log_write(ctx, entry)
            warn("could not roll back the packages (%s); nothing was changed." % why)
        return "failed"
    if want:
        run(ctx.chroot(["apt-mark", "hold"] + sorted(want)), timeout=60)
        if set(auto) & set(want):                          # apt marks hand-installed files as "chosen by you"
            run(ctx.chroot(["apt-mark", "auto"] + sorted(set(auto) & set(want))), timeout=60)
    entry["state"] = "done"
    log_write(ctx, entry)
    if want:
        fixed("rolled back %s to the versions from before %s, and paused their updates until you undo this, so the problem "
              "doesn't come straight back" % (names(sorted(want)), when_l(s["when"])))
    if include_new and new:
        fixed("removed %s, added %s (a backup copy is on the stick, so Undo can put it back)" % (names(new), when_l(s["when"])))
    return "done"


def apt_remove(ctx, pkgs):
    opts = ["-o", APT_MARK, "-o", "DPkg::Lock::Timeout=300", "-y"]
    rc, out, err = run(ctx.chroot(["apt-get", "remove", "-s"] + opts + pkgs), timeout=300)
    extra = [m.group(1) for m in re.finditer(r"^Remv (\S+)", out, re.M) if m.group(1) not in pkgs]
    if rc != 0 or extra:
        return False, "removing them would also remove %s" % names(extra) if extra else first_line(err)
    rc, out, err = run(ctx.chroot(["apt-get", "remove"] + opts + pkgs), timeout=900)
    return rc == 0, first_line(err)


# ------------------------------------------------------------------ kernel

def is_pi(ctx):
    try:
        with open(ctx.p("/proc/device-tree/model") if ctx.live else "/nonexistent", "rb") as f:
            if b"Raspberry Pi" in f.read():
                return True
    except OSError:
        pass
    return os.path.isfile(ctx.p("/boot/firmware/config.txt")) or (
        os.path.isfile(ctx.p("/boot/config.txt")) and os.path.isfile(ctx.p("/boot/start.elf")))


def pi_boot(ctx):
    return ctx.p("/boot/firmware") if os.path.isfile(ctx.p("/boot/firmware/config.txt")) else ctx.p("/boot")


def kernels(ctx):
    """Installed kernel versions with both the kernel and its start-up file (initrd), oldest first."""
    vers = []
    for n in safe_listdir(ctx.p("/boot")):
        m = re.match(r"^vmlinu[xz]-(.+)$", n)
        if m and not m.group(1).endswith((".old", ".bak", ".dpkg-tmp")):
            v = m.group(1)
            if os.path.exists(ctx.p("/boot/initrd.img-" + v)) or os.path.exists(ctx.p("/boot/initramfs-%s.img" % v)):
                if os.path.isdir(ctx.p("/lib/modules/" + v)) or os.path.isdir(ctx.p("/usr/lib/modules/" + v)):
                    vers.append(v)
    vers.sort(key=natural)
    return vers


def running_kernel(ctx):
    return os.uname()[2] if ctx.live else None


def grub_entries(ctx):
    """(menu id, kernel version) for every 'advanced options' entry in grub.cfg."""
    out = []
    sub = None
    try:
        with open(ctx.p("/boot/grub/grub.cfg"), errors="replace") as f:
            for line in f:
                s = line.strip()
                m = re.match(r"^submenu .*\$menuentry_id_option '([^']+)'", s)
                if m:
                    sub = m.group(1)
                m = re.match(r"^menuentry '[^']*' .*\$menuentry_id_option '(gnulinux-(.+)-advanced-[^']+)'", s)
                if m and sub:
                    out.append((sub + ">" + m.group(1), m.group(2)))
    except OSError:
        pass
    return out


def set_grub_default(ctx, value, entry):
    path = ctx.p("/etc/default/grub")
    with open(path) as f:
        text = f.read()
    entry["undo"] = {"restore": [["etc-default-grub", "/etc/default/grub"], ["grub.cfg", "/boot/grub/grub.cfg"]], "then": "update-grub"}
    keep(ctx, entry, path, "etc-default-grub")
    keep(ctx, entry, ctx.p("/boot/grub/grub.cfg"), "grub.cfg")
    log_write(ctx, entry)
    line = 'GRUB_DEFAULT="%s"' % value
    if re.search(r"^GRUB_DEFAULT=.*$", text, re.M):
        text = re.sub(r"^GRUB_DEFAULT=.*$", line, text, count=1, flags=re.M)
    else:
        text += "\n" + line + "\n"
    write_atomic(path, text)
    wrote(entry, path, "/etc/default/grub")
    log_write(ctx, entry)
    if not update_grub(ctx):
        return False
    try:                                                   # a file in grub.d can override the choice: check it took
        with open(ctx.p("/boot/grub/grub.cfg"), errors="replace") as f:
            return 'default="%s"' % value in f.read()
    except OSError:
        return False


def update_grub(ctx):
    mounts = bind_mounts(ctx)
    try:
        for cmd in (["update-grub"], ["grub-mkconfig", "-o", "/boot/grub/grub.cfg"]):
            if ctx.live and not have(cmd[0]):
                continue
            rc, _, _ = run(ctx.chroot(cmd), timeout=300)
            if rc == 0:
                return True
        return False
    finally:
        unbind(mounts)


def write_atomic(path, text):
    tmp = path + ".unbrick-tmp"
    st = os.stat(path)
    with open(tmp, "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, st.st_mode & 0o7777)
    os.rename(tmp, path)


def kernel_previous(ctx, newer_than_change=None):
    """Make the computer start the previous kernel. Returns True when switched (needs a restart)."""
    if is_pi(ctx):
        return pi_previous(ctx)
    ks = kernels(ctx)
    cur = running_kernel(ctx) or (ks[-1] if ks else None)
    if len(ks) < 2 or cur not in ks:
        say("  Only one kernel is installed, so there is no earlier one to go back to.")
        return False
    idx = ks.index(cur)
    if idx == 0:
        say("  The computer already runs the oldest installed kernel (%s)." % cur)
        return False
    prev = ks[idx - 1]
    # prefer the normal (not recovery) entry
    ids = [i for i, v in grub_entries(ctx) if v == prev and "recovery" not in i]
    if not ids or not os.path.isfile(ctx.p("/etc/default/grub")):
        warn("the earlier kernel %s is installed, but this computer's start-up menu (GRUB) can't be changed automatically. "
             "Hold Shift (or press Esc) while it starts, choose 'Advanced options' and pick %s." % (prev, prev))
        return False
    need_space(ctx, 5)
    entry = new_entry(ctx, "kernel", "start the earlier kernel %s instead of %s" % (prev, cur))
    if set_grub_default(ctx, ids[0], entry):
        entry.update(state="done", end=time.time())
        log_write(ctx, entry)
        fixed("from the next restart the computer starts the earlier kernel %s (the newer %s stays installed; Undo switches back to it)" % (prev, cur))
        return True
    entry.update(state="failed", end=time.time())
    log_write(ctx, entry)
    undo_entry(ctx, entry, quiet=True)
    warn("couldn't update the start-up menu, so it was left as it was.")
    return False


# Raspberry Pi: the firmware loads kernel and device tree files from config.txt's os_prefix folder.
PI_KEEP = "unbrick-kernel-"


def pi_kernel_files(boot):
    return [n for n in safe_listdir(boot) if re.match(r"^(kernel[\w]*\.img|initramfs[\w]*|.*\.dtb)$", n)]


def pi_keep(ctx, quiet=False):
    """Copy the working kernel, device trees, overlays and modules so a later bad update can be undone."""
    boot = pi_boot(ctx)
    if not os.path.isfile(os.path.join(boot, "config.txt")):
        if not quiet:
            say("  Not a Raspberry Pi system.")
        return False
    ver = running_kernel(ctx) or (kernels(ctx) or ["unknown"])[-1]
    dst = os.path.join(boot, PI_KEEP + ver)
    if os.path.isdir(dst):
        if not quiet:
            say("  A copy of the working kernel %s is already kept." % ver)
        return True
    files = pi_kernel_files(boot)
    size = sum(os.path.getsize(os.path.join(boot, n)) for n in safe_listdir(boot)
               if os.path.isfile(os.path.join(boot, n)) and re.match(r"^(kernel|initramfs|start|fixup|bootcode|.*\.dtb$)", n)) \
        + dir_size(os.path.join(boot, "overlays"))
    free = shutil.disk_usage(boot).free
    if free < size * 2 + 20 * 1024 * 1024:
        warn("the start-up partition is too full to keep a copy of the working kernel (%d MB needed)." % (size * 2 // 1048576 + 20))
        return False
    entry = new_entry(ctx, "pi-keep", "keep a copy of the working kernel %s" % ver)
    entry["undo"] = {"quarantine": ["/" + os.path.relpath(dst, ctx.root)]}
    log_write(ctx, entry)
    tmp = dst + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)                  # our own half-made copy from an interrupted run
    os.makedirs(tmp, exist_ok=True)
    for n in files:
        shutil.copy2(os.path.join(boot, n), os.path.join(tmp, n))
    if os.path.isdir(os.path.join(boot, "overlays")):
        shutil.copytree(os.path.join(boot, "overlays"), os.path.join(tmp, "overlays"))
    fw = [n for n in safe_listdir(boot) if re.match(r"^(start\w*\.elf|fixup\w*\.dat|bootcode\.bin)$", n)]
    if fw:
        os.makedirs(os.path.join(tmp, "firmware"), exist_ok=True)
        for n in fw:
            shutil.copy2(os.path.join(boot, n), os.path.join(tmp, "firmware", n))
    mods = ctx.p("/lib/modules/" + ver)
    if os.path.isdir(mods):                 # old Pi kernels delete their modules on update: keep them on the stick
        need_space(ctx, dir_size(mods) // 1048576 + 20)
        with tarfile.open(os.path.join(ctx.logdir, "pi-modules-%s.tar.gz" % ver), "w:gz") as t:
            t.add(mods, arcname="lib/modules/" + ver)
    os.rename(tmp, dst)
    entry.update(state="done", end=time.time(), version=ver)
    log_write(ctx, entry)
    # keep at most two copies; older ones go to Quarantine
    kept = sorted([n for n in safe_listdir(boot) if n.startswith(PI_KEEP) and not n.endswith(".tmp")],
                  key=lambda n: os.path.getmtime(os.path.join(boot, n)))
    for n in kept[:-2]:
        quarantine(ctx, os.path.join(boot, n), "older spare kernel copy made by Unbrick")
    fixed("kept a copy of the working kernel %s on the start-up partition (%d MB), so a bad kernel update can be undone" % (ver, size // 1048576))
    return True


def dir_size(d):
    total = 0
    for r, _, files in os.walk(d):
        for n in files:
            try:
                total += os.lstat(os.path.join(r, n)).st_size
            except OSError:
                pass
    return total


def pi_previous(ctx):
    boot = pi_boot(ctx)
    cfg = os.path.join(boot, "config.txt")
    cur = running_kernel(ctx)
    with open(cfg) as f:
        text = f.read()
    if re.search(r"^\s*os_prefix=%s" % re.escape(PI_KEEP), text, re.M):
        say("  The Raspberry Pi is already set to start an earlier kernel.")
        return False
    # candidates: copies we kept, then earlier versioned kernels Raspberry Pi OS (bookworm) leaves installed
    cands = []
    for n in safe_listdir(boot):
        if n.startswith(PI_KEEP) and os.path.isdir(os.path.join(boot, n)):
            v = n[len(PI_KEEP):]
            if v != cur:
                cands.append((v, "kept"))
    for v in kernels(ctx):
        if v != cur and os.path.isdir(ctx.p("/usr/lib/linux-image-" + v)) and (cur is None or natural(v) < natural(cur)):
            cands.append((v, "installed"))
    older = [c for c in cands if cur is None or natural(c[0]) < natural(cur)]
    if not older:
        say("  No earlier Raspberry Pi kernel is available. Unbrick keeps a copy of the working kernel from now on ('pi-keep').")
        return False
    ver, src = sorted(older, key=lambda c: natural(c[0]))[-1]
    need_space(ctx, 5)
    entry = new_entry(ctx, "kernel", "start the earlier Raspberry Pi kernel %s" % ver)
    rel_cfg = "/" + os.path.relpath(cfg, ctx.root)
    entry["undo"] = {"restore": [["config.txt", rel_cfg]], "quarantine": []}
    keep(ctx, entry, cfg, "config.txt")
    log_write(ctx, entry)
    folder = PI_KEEP + ver
    dst = os.path.join(boot, folder)
    if src == "installed" and not os.path.isdir(dst):
        kimg = [n for n in safe_listdir(boot) if re.match(r"^kernel.*\.img$", n)]
        # the firmware picks the file name it normally would (kernel8.img, kernel_2712.img ...): copy the old kernel under each
        shutil.rmtree(dst + ".tmp", ignore_errors=True)     # our own half-made copy from an interrupted run
        os.makedirs(dst + ".tmp", exist_ok=True)
        for n in kimg:
            shutil.copy2(ctx.p("/boot/vmlinuz-" + ver), os.path.join(dst + ".tmp", n))
        ird = ctx.p("/boot/initrd.img-" + ver)
        for n in safe_listdir(boot):
            if n.startswith("initramfs") and os.path.isfile(ird):
                shutil.copy2(ird, os.path.join(dst + ".tmp", n))
        lib = ctx.p("/usr/lib/linux-image-" + ver)
        for r, _, fs in os.walk(lib):
            for n in fs:
                if n.endswith(".dtb"):
                    shutil.copy2(os.path.join(r, n), os.path.join(dst + ".tmp", n))
        if os.path.isdir(os.path.join(lib, "overlays")):
            shutil.copytree(os.path.join(lib, "overlays"), os.path.join(dst + ".tmp", "overlays"))
        os.rename(dst + ".tmp", dst)
        entry["undo"]["quarantine"].append("/" + os.path.relpath(dst, ctx.root))
        log_write(ctx, entry)
    mods = ctx.p("/lib/modules/" + ver)
    tarball = os.path.join(ctx.logdir, "pi-modules-%s.tar.gz" % ver)
    if not os.path.isdir(mods) and os.path.isfile(tarball):
        with tarfile.open(tarball) as t:
            t.extractall(ctx.root, members=[m for m in t.getmembers() if m.name.startswith("lib/modules/%s" % ver)])
        entry["undo"]["quarantine"].append("/lib/modules/" + ver)
        log_write(ctx, entry)
    if not os.path.isdir(mods):
        warn("the earlier kernel %s has no driver files (modules) left, so it can't be started safely; nothing was changed." % ver)
        undo_entry(ctx, entry, quiet=True)
        return False
    text = text.rstrip("\n") + "\n\n[all]\n# Unbrick: start the earlier kernel. Undo: remove these two lines.\nos_prefix=%s/\n" % folder
    write_atomic(cfg, text)
    wrote(entry, cfg, rel_cfg)
    entry.update(state="done", end=time.time())
    log_write(ctx, entry)
    fixed("from the next restart the Raspberry Pi starts the earlier kernel %s (Undo switches back)" % ver)
    return True


def pi_firmware(ctx):
    """Put back the start-up firmware (start*.elf, fixup*.dat, bootcode.bin) from the newest kept copy that differs."""
    boot = pi_boot(ctx)
    kept = sorted([n for n in safe_listdir(boot) if n.startswith(PI_KEEP) and os.path.isdir(os.path.join(boot, n, "firmware"))],
                  key=lambda n: -os.path.getmtime(os.path.join(boot, n)))
    for k in kept:
        src = os.path.join(boot, k, "firmware")
        diff = [n for n in safe_listdir(src) if not same_file(os.path.join(src, n), os.path.join(boot, n))]
        if not diff:
            continue
        need_space(ctx, dir_size(src) // 1048576 + 5)
        entry = new_entry(ctx, "pi-firmware", "put back the Raspberry Pi start-up firmware kept with %s" % k[len(PI_KEEP):])
        bdir = os.path.join(ctx.stick, entry["backup"])
        entry["undo"] = {"restore": []}
        for n in diff:
            if os.path.isfile(os.path.join(boot, n)):
                shutil.copy2(os.path.join(boot, n), os.path.join(bdir, n))
                entry["undo"]["restore"].append([n, "/" + os.path.relpath(os.path.join(boot, n), ctx.root)])
        log_write(ctx, entry)
        for n in diff:
            shutil.copy2(os.path.join(src, n), os.path.join(boot, n + ".unbrick-tmp"))
            os.rename(os.path.join(boot, n + ".unbrick-tmp"), os.path.join(boot, n))
        entry.update(state="done", end=time.time())
        log_write(ctx, entry)
        fixed("put back %d Raspberry Pi start-up firmware files from the kept copy; restart to use them (Undo puts the others back)" % len(diff))
        return True
    say("  No kept firmware differs from the one in use, so there is nothing to put back.")
    return False


def same_file(a, b):
    try:
        with open(a, "rb") as x, open(b, "rb") as y:
            return hashlib.sha256(x.read()).digest() == hashlib.sha256(y.read()).digest()
    except OSError:
        return False


# ------------------------------------------------------------------ settings files (/etc)

def etc_changes(ctx, since):
    """Files in /etc changed since 'since', with where an earlier copy can be found."""
    out = []
    etc = ctx.p("/etc")
    if os.path.isdir(os.path.join(etc, ".git")) and have("git"):
        rc, base, _ = run(["git", "-C", etc, "rev-list", "-1", "--before=@%d" % int(since), "HEAD"], timeout=30)
        base = base.strip()
        if base:
            rc, o, _ = run(["git", "-C", etc, "diff", "--name-status", "--no-renames", "-z", base], timeout=60)
            f = o.split("\0")
            for st, path in zip(f[::2], f[1::2]):
                if path and not skip_etc("etc/" + path):
                    out.append({"path": "/etc/" + path, "how": "etckeeper", "base": base, "new": st.startswith("A")})
            rc, o, _ = run(["git", "-C", etc, "ls-files", "--others", "--exclude-standard", "-z"], timeout=60)
            for path in o.split("\0"):
                p_ = os.path.join(etc, path)
                if path and not skip_etc("etc/" + path) and os.path.lexists(p_) and os.lstat(p_).st_mtime >= since:
                    out.append({"path": "/etc/" + path, "how": "etckeeper", "base": base, "new": True})
            return out
    snap = etc_snapshot_before(ctx, since)
    if not snap:
        return None
    try:
        with tarfile.open(snap) as t:
            names_ = {m.name: m for m in t.getmembers() if m.isfile() or m.issym()}
            for r, dirs, files in os.walk(etc):
                for n in files:
                    full = os.path.join(r, n)
                    rel = "etc/" + os.path.relpath(full, etc)
                    if skip_etc(rel):
                        continue
                    try:
                        st = os.lstat(full)
                    except OSError:
                        continue
                    if st.st_mtime < since or not (stat_.S_ISREG(st.st_mode) or stat_.S_ISLNK(st.st_mode)):
                        continue
                    m = names_.get(rel)
                    if m is None:
                        out.append({"path": "/" + rel, "how": "snapshot", "base": snap, "new": True})
                    elif m.isfile():
                        if stat_.S_ISLNK(st.st_mode) or sha(full) != hashlib.sha256(t.extractfile(m).read()).hexdigest():
                                out.append({"path": "/" + rel, "how": "snapshot", "base": snap, "new": False})
    except (OSError, tarfile.TarError):
        return None
    return out


def skip_etc(rel):
    return bool(SECRET.search(rel) or NOISE.search(rel))


def etc_snapshot_before(ctx, since):
    """Newest /etc copy on the stick (made by safety.py's undo point or prepare) older than 'since'."""
    best = None
    for root in (os.path.join(ctx.stick, "Undo"), ctx.logdir):
        for r, _, files in os.walk(root):
            for n in files:
                if n == "etc.tar.gz":
                    f = os.path.join(r, n)
                    t = os.path.getmtime(f)
                    if t < since and (best is None or t > best[0]):
                        best = (t, f)
    return best[1] if best else None


def etc_restore(ctx, items):
    need_space(ctx, 50)
    entry = new_entry(ctx, "etc", "put back %d settings files" % len(items))
    entry["undo"] = {"restore": [], "quarantine": [], "moved_back": []}
    log_write(ctx, entry)
    done, failed = 0, []
    for it in items:
        try:
            ok = etc_restore_one(ctx, entry, it)
        except (OSError, KeyError, tarfile.TarError):      # one awkward file (or name the stick can't store) mustn't stop the rest
            ok = False
        if ok:
            done += 1
        else:
            failed.append(it["path"])
    entry.update(state="done" if done else "not-needed", end=time.time())
    log_write(ctx, entry)
    if done:
        fixed("put back %d settings files from before the problems began (Undo reverses this)" % done)
    if failed:
        warn("%d settings files could not be put back and were left as they are: %s%s" % (
            len(failed), ", ".join(failed[:10]), " and %d more" % (len(failed) - 10) if len(failed) > 10 else ""))
    return not failed


def etc_restore_one(ctx, entry, it):
    full, rel = ctx.p(it["path"]), os.path.join("files", it["path"].lstrip("/"))
    if it["new"]:
        if not os.path.lexists(full):
            return True
        q = quarantine(ctx, full, "settings file added after the problems began")
        entry["undo"]["moved_back"].append(["/" + os.path.relpath(q, ctx.root), it["path"]])
        log_write(ctx, entry)
        return True
    # read the earlier copy first, so nothing is touched when it can't be read
    link, meta = None, {"mode": 0o644, "uid": 0, "gid": 0}
    if it["how"] == "etckeeper":
        git = ["git", "-C", ctx.p("/etc")]
        rc, data, _ = run_bytes(git + ["show", "%s:%s" % (it["base"], it["path"][5:])])
        rc2, tree, _ = run_bytes(git + ["ls-tree", it["base"], "--", it["path"][5:]])
        if rc != 0 or rc2 != 0 or not tree:
            return False
        if tree.startswith(b"120000"):
            link = os.fsdecode(data)
        elif tree.startswith(b"100755"):
            meta["mode"] = 0o755
        rc, saved, _ = run_bytes(git + ["show", "%s:.etckeeper" % it["base"]])      # etckeeper's own list of permissions
        m = re.search(r"^maybe chmod 0?([0-7]{3,4}) '?(?:\./)?%s'?$" % re.escape(it["path"][5:]), saved.decode("utf-8", "replace"), re.M)
        if m:
            meta["mode"] = int(m.group(1), 8)
    else:
        with tarfile.open(it["base"]) as t:
            ti = t.getmember(it["path"].lstrip("/"))
            data = t.extractfile(ti).read()
            meta = {"mode": ti.mode, "uid": ti.uid, "gid": ti.gid}
    if os.path.lexists(full):
        st = os.lstat(full)
        if stat_.S_ISREG(st.st_mode):
            meta = {"mode": stat_.S_IMODE(st.st_mode), "uid": st.st_uid, "gid": st.st_gid}
        keep(ctx, entry, full, rel)
        entry["undo"]["restore"].append([rel, it["path"]])
    else:
        entry["undo"]["quarantine"].append(it["path"])
    log_write(ctx, entry)                                  # logged before anything changes
    os.makedirs(os.path.dirname(full), exist_ok=True)
    tmp = full + ".unbrick-tmp"
    if os.path.lexists(tmp):
        os.remove(tmp)                                     # our own leftover from an interrupted run
    try:
        if link is not None:
            os.symlink(link, tmp)
        else:
            with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                f.write(data)
            set_meta(tmp, meta)
            wrote(entry, tmp, it["path"])
            log_write(ctx, entry)
        os.rename(tmp, full)
    except OSError:
        if os.path.lexists(tmp):
            os.remove(tmp)
        raise
    return True


def run_bytes(cmd):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        return p.returncode, p.stdout, p.stderr
    except (OSError, subprocess.TimeoutExpired):
        return 1, b"", b""


# ------------------------------------------------------------------ whole-system snapshots

def snapshots(ctx):
    out = []
    if have("timeshift") and ctx.live:
        rc, o, _ = run(["timeshift", "--list", "--scripted"], timeout=120)
        for line in o.splitlines():
            m = re.match(r"^\s*\d+\s+>\s+(\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d)\s+\S*\s*(.*)$", line)
            if m:
                t = ts(m.group(1), "%Y-%m-%d_%H-%M-%S")
                out.append({"tool": "timeshift", "id": m.group(1), "when": t, "desc": m.group(2).strip()})
    if have("snapper") and ctx.live:
        rc, o, _ = run(["snapper", "--no-headers", "--separator", "|", "list", "--columns", "number,date,description"], timeout=60)
        if rc != 0:
            rc, o, _ = run(["snapper", "list"], timeout=60)
        for line in o.splitlines():
            f = [x.strip() for x in line.split("|")]
            if len(f) >= 3 and f[0].rstrip("*-+ ").isdigit() and f[0].rstrip("*-+ ") != "0":
                t = None
                for fmt in ("%Y-%m-%d %H:%M:%S", "%a %d %b %Y %H:%M:%S %Z", "%a %b %d %H:%M:%S %Y"):
                    t = t or ts(f[1] if len(f) == 3 else f[3], fmt)
                out.append({"tool": "snapper", "id": f[0].rstrip("*-+ "), "when": t, "desc": f[-1]})
    if not out and have("btrfs") and ctx.live:
        rc, o, _ = run(["btrfs", "subvolume", "list", "-s", "/"], timeout=60)
        for line in o.splitlines():
            m = re.search(r"otime (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) .* path (\S+)", line)
            if m:
                out.append({"tool": "btrfs", "id": m.group(2), "when": ts(m.group(1), "%Y-%m-%d %H:%M:%S"), "desc": ""})
    return out


def snapshot_restore(ctx, snap):
    entry = new_entry(ctx, "snapshot", "go back to the %s snapshot from %s" % (snap["tool"], when_l(snap["when"]) if snap["when"] else snap["id"]))
    if snap["tool"] == "timeshift":
        rc, o, _ = run(["timeshift", "--create", "--scripted", "--comments", "Unbrick: before going back"], timeout=3600)
        m = re.search(r"(\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d)", o)
        if rc != 0 or not m:
            raise Plain("Couldn't make a fresh Timeshift snapshot first, so nothing was changed.")
        entry["undo"] = {"timeshift": m.group(1)}
        log_write(ctx, entry)
        rc, o, e = run(["timeshift", "--restore", "--snapshot", snap["id"], "--scripted", "--yes", "--skip-grub"], timeout=7200)
    elif snap["tool"] == "snapper":
        rc, o, _ = run(["snapper", "create", "--print-number", "--description", "Unbrick: before going back"], timeout=600)
        if rc != 0 or not o.strip().isdigit():
            raise Plain("Couldn't make a fresh Snapper snapshot first, so nothing was changed.")
        entry["undo"] = {"snapper": o.strip()}
        log_write(ctx, entry)
        rc, o, e = run(["snapper", "undochange", "%s..%s" % (snap["id"], o.strip())], timeout=7200)
    else:
        raise Plain("Plain btrfs snapshots can't be restored automatically; see Guide/Undo.md.")
    entry.update(state="done" if rc == 0 else "failed", end=time.time())
    log_write(ctx, entry)
    if rc == 0:
        fixed("went back to the snapshot from %s; restart the computer to finish (Undo goes forward again)" % (when_l(snap["when"]) if snap["when"] else snap["id"]))
    else:
        warn("going back to the snapshot did not finish (%s). Undo returns to how it was." % first_line(e or o))


# ------------------------------------------------------------------ undo what this tool did

def undo_entry(ctx, entry, quiet=False):
    u = entry.get("undo", {})
    ok, lost = True, False
    entry["undo_start"] = time.time()
    if u.get("reinstall"):
        log_write(ctx, entry)                     # so the package log knows these installs are ours
    if u.get("reinstall"):
        if not wait_for_dpkg(ctx):
            say("  Another program is installing software right now. Undo again when it has finished. Nothing was changed.")
            return False
        debs = [os.path.join(ctx.stick, d) for d in u["reinstall"]]
        missing = [d for d in debs if not os.path.isfile(d)]
        if missing:
            say("  The backup copies are not on this stick. Plug in the stick that made the change and undo again. Nothing was changed.")
            return False
        if u.get("unhold"):
            run(ctx.chroot(["apt-mark", "unhold"] + u["unhold"]), timeout=60)
        good, why = apt_install_debs(ctx, debs, set(u.get("pkgs", {})) | set(u.get("removed", [])))
        if not good:
            mounts = bind_mounts(ctx)
            try:
                files = debs
                rc, _, err = run(ctx.chroot(["dpkg", "-i"] + files) if ctx.live else ["false"], timeout=1800)
            finally:
                unbind(mounts)
            ok = rc == 0
            if not ok:
                say("  Couldn't put the newer packages back: %s." % why)
        if u.get("auto"):
            run(ctx.chroot(["apt-mark", "auto"] + u["auto"]), timeout=60)
    for src, dst in u.get("restore", []):
        try:
            good = put_back(ctx, entry, src, dst)
        except OSError:
            good = False
        if not good:
            say("  Couldn't put %s back." % dst)
            ok = False
    for path in u.get("quarantine", []):
        full = ctx.p(path)
        if os.path.lexists(full):
            try:
                quarantine(ctx, full, "added by Unbrick, taken away again by undo")
            except OSError:
                say("  Couldn't take %s away again." % path)
                ok = False
    for src, dst in u.get("moved_back", []):
        s, d = ctx.p(src), ctx.p(dst)
        if os.path.lexists(s) and os.path.lexists(d):
            say("  Something new is already at %s, so the old one was left in %s." % (dst, src))
        elif os.path.lexists(s):
            try:
                os.makedirs(os.path.dirname(d), exist_ok=True)
                shutil.move(s, d)
            except OSError:
                say("  Couldn't put %s back; it is safe in %s." % (dst, src))
                ok = False
        elif not os.path.lexists(d):
            say("  %s can't be put back: it is no longer in %s." % (dst, src))
            lost = True                          # trying again can't help, so the next undo moves on to the change before
    if u.get("then") == "update-grub":
        ok = update_grub(ctx) and ok
    if u.get("timeshift"):
        rc, _, _ = run(["timeshift", "--restore", "--snapshot", u["timeshift"], "--scripted", "--yes", "--skip-grub"], timeout=7200)
        ok = rc == 0
    if u.get("snapper"):
        rc, _, _ = run(["snapper", "undochange", "%s..0" % u["snapper"]], timeout=7200)
        ok = rc == 0
    entry.update(state="undone" if ok else "undo-failed", undone=time.time())
    log_write(ctx, entry)
    if not quiet:
        if ok and not lost:
            fixed("undid: %s" % entry.get("what", "the last change"))
        else:
            warn("could only partly undo: %s. The backups are in %s on the stick." % (entry.get("what"), entry.get("backup")))
    return ok and not lost


def cmd_undo(ctx):
    others = other_tools(ctx)
    log = [r for r in log_read(ctx) if r.get("state") in ("done", "failed", "started", "undo-failed")]
    log = [r for r in log if r.get("kind") != "pi-keep"]    # a spare copy of the kernel changes nothing and may be needed later
    if not log:
        if not others:
            say("  Nothing to undo: Unbrick has no change on record here that can be put back.")
            return 0
        say("  This tool has nothing to undo itself. Changes made by other Unbrick tools:")
        for o in others[:10]:
            say("    " + named(o, ctx.now))
        booted = os.environ.get("UNBRICK_RESCUE") == "1"          # running from the stick, so the disks are not in use yet
        o = sorted(others, key=lambda o: (not o["sure"], o["copy"], o["rescue"] and not booted))[0]
        if o["copy"]:
            say("  Next: nothing needs undoing. To take those copies away, %s." % o["how"])
        else:
            say("  Next: %s, %s." % ("to undo %s" % o["name"] if o["sure"] else "if %s was used on this computer" % o["name"], o["how"]))
        return 0
    group = [r for r in log if r.get("run") and r["run"] == log[-1].get("run")] or [log[-1]]
    for e in reversed(group):                              # everything one press of Fix did, newest first
        say("  Undoing: %s (%s)" % (e.get("what"), when_l(e.get("time", 0))))
        if not undo_entry(ctx, e):
            return 1
    left = len(log) - len(group)
    if left:
        say("  Still in place: %d earlier change%s by this tool. Undo again to put back the next one." % (left, "" if left == 1 else "s"))
    sure = [o["name"] for o in others if o["sure"]]
    if sure:
        say("  Still in place, from other tools: %s. Undo each from its own card." % ", ".join(sure))
    say("  Next: %s" % ("restart the computer to finish." if any(e.get("kind") in ("kernel", "pi-firmware", "snapshot") for e in group)
                        else "nothing more to do. It is back as it was."))
    return 0


def cmd_history(ctx):
    log = log_read(ctx)
    others = other_tools(ctx)
    if not log and not others:
        say("  Unbrick has no change on record here that can be put back.")
    names_ = {"done": "done", "undone": "undone", "failed": "failed, left as it was", "started": "interrupted",
              "not-needed": "not done", "undo-failed": "undo only partly worked"}
    for r in log:
        say("  %s: %s [%s]" % (when(r.get("time", 0)), r.get("what"), names_.get(r.get("state"), r.get("state"))))
    if others:
        say("  Changes made by other Unbrick tools:")
        for o in others:
            say("    %s. To undo it, %s." % (named(o, ctx.now), o["how"]))
    say("  Changes to phones, cards and consoles are undone from that tool's own card.")
    return 0


# ------------------------------------------------------------------ the main flow

def last_boot_time(ctx):
    if not ctx.live:
        return None
    try:
        with open("/proc/stat") as f:
            for line in f:
                if line.startswith("btime "):
                    return float(line.split()[1])
    except OSError:
        pass
    return None


def gather(ctx):
    if not OUT:
        say("Looking at what changed in the last %d days and when problems began. This can take a minute." % ctx.days)
    sets = change_sets(ctx)
    other = other_changes(ctx, ctx.now - ctx.days * DAY)
    # problems are read from further back, so a problem that was already there before the changes isn't blamed on them
    probs = problems(ctx, ctx.now - (ctx.days + 14) * DAY)
    return sets, other, probs


def cmd_list(ctx, as_json=False):
    if as_json:
        OUT.append("")                                     # nothing but the JSON may be printed
    sets, other, probs = gather(ctx)
    changes = sets + other
    blamed = correlate(changes, probs, ctx.now - ctx.days * DAY, ctx.now, last_boot_time(ctx), lambda c, p: strong_link(ctx, c, p))
    if as_json:
        print(json.dumps({"changes": [{k: c[k] for k in ("id", "when", "kind", "text")} for c in changes],
                          "problems": list(probs.values()),
                          "blamed": [{"change": b["change"]["id"], "problems": [p["sig"] for p in b["problems"]]} for b in blamed],
                          "summary": summary_lines("Linux", blamed, changes, probs, ctx.now)}, indent=1))
        return 0
    say("[Undo the last change] What changed in the last %d days" % ctx.days)
    if not changes:
        say("  nothing was installed, updated or removed")
    order = sorted(sets, key=lambda s: -s["when"])         # numbered as "rollback N" counts them: 1 is the newest
    shown = {True: 0, False: 0}
    for c in sorted(changes, key=lambda c: -c["when"]):
        tag = (" [%d]" % (order.index(c) + 1)) if c in sets else ""
        shown[bool(tag)] += 1
        if shown[bool(tag)] > (20 if tag else 10):
            continue
        say("  %s%s: %s" % (when(c["when"], ctx.now), tag, c["text"]))
    hidden = max(0, shown[True] - 20) + max(0, shown[False] - 10)
    if hidden:
        say("  and %d more" % hidden)
    if ctx.live and os.geteuid() != 0:
        say("  Not run as administrator, so some crash logs may be missing here.")
    recent = [p for p in probs.values() if p["last"] >= ctx.now - ctx.days * DAY]
    say("  Problems in the same period: %s%s" % ("none found" if not recent else
        "; ".join("%s (%s%s)" % (p["text"].replace(" started ", " kept ") if p["count"] > 1 else p["text"],
                                   "once, " if p["count"] == 1 else "%d times, first " % p["count"], when_l(p["first"], ctx.now))
                  for p in sorted(recent, key=lambda p: p["first"])[:6]), "; and %d more" % (len(recent) - 6) if len(recent) > 6 else ""))
    own = [o for o in other_tools(ctx) if o["sure"] and o["when"] >= ctx.now - ctx.days * DAY]
    if own:
        say("  Changed by Unbrick's other tools: %s" % "; ".join(named(o, ctx.now) for o in own[:5]))
    lines = summary_lines("Linux", worst_first(blamed), changes, probs, ctx.now)
    for line in lines[:3]:
        say("  SUMMARY: " + line)
    if len(lines) > 3:
        say("  (%d older changes were also followed by problems)" % (len(lines) - 3))
    return 0, sets, blamed, recent, own


def worst_first(blamed):
    """What still causes trouble comes first, newest change first."""
    return sorted(blamed, key=lambda b: (not any(p.get("still") for p in b["problems"]), -b["change"]["when"]))


def rolled_back(ctx):
    """Changes this tool has rolled back (and not undone since): which, and when."""
    return {r.get("change"): r.get("end") or r.get("time", 0) for r in log_read(ctx) if r.get("state") == "done" and r.get("change")}


def next_step(ctx, blamed, recent, own, done_ids):
    """The one thing to do now, when nothing has been changed."""
    live = [b for b in worst_first(blamed) if any(p.get("still") for p in b["problems"])]
    clear = [b for b in live if any(p.get("still") and strong_link(ctx, b["change"], p) for p in b["problems"])]
    todo = [b for b in clear if b["change"]["kind"] == "packages" and b["change"]["id"] not in done_ids]
    if todo:
        return "%s to put that software back to the version from before. That can be undone too." % press("Fix", "auto")
    if [b for b in clear if b["change"]["kind"] != "packages"]:
        return "that change can't be rolled back automatically. To see which settings changed, type: sudo python3 '%s' etc" % os.path.abspath(__file__)
    if clear and all(p["last"] <= done_ids[b["change"]["id"]] for b in clear for p in b["problems"]):
        return "that change was already rolled back, and there has been no trouble since. Use the computer as normal."
    if clear:
        return "that change was already rolled back and the trouble goes on, so the cause is something else. Try Unbrick's Repair."
    if live:
        return ("nothing was rolled back, because the timing may be a coincidence (what fails has no clear link to what changed). "
                "To roll a change back anyway, use its number from the list: sudo python3 '%s' rollback N" % os.path.abspath(__file__))
    first = min([p["first"] for p in recent] or [0])
    near = [o for o in own if first and 0 <= first - o["when"] <= NEW_PROBLEM_WINDOW]
    if near:
        return "%s changed something just before the first problem. To undo that, %s." % (near[0]["name"], near[0]["how"])
    if blamed:
        return "nothing to undo. The trouble has not come back by itself since."
    if recent:
        return "undoing a change is unlikely to help here. Try Unbrick's Repair instead."
    return "nothing to do. No change here needs undoing."


def cmd_auto(ctx):
    ctx.run = "%d-%d" % (int(ctx.now), os.getpid())
    rc, sets, blamed, recent, own = cmd_list(ctx)
    done_ids = rolled_back(ctx)
    before = dict(done_ids)
    still_bad = acted = restart = refused = False
    for b in worst_first(blamed):
        c = b["change"]
        strong = [p for p in b["problems"] if p.get("still") and strong_link(ctx, c, p)]
        if not strong:
            continue
        if c["kind"] != "packages":
            still_bad = True
            continue
        if c["id"] in done_ids:
            say("  That change was already rolled back earlier (Undo puts it back).")
            continue
        if not confirm("  Roll back: %s %s?" % (when_l(c["when"]), c["text"])):
            refused = True
            continue
        res = rollback_set(ctx, c)
        acted = acted or res == "done"
        still_bad = still_bad or res == "failed"
        if kernels_in(c) and any(p["sig"] in ("kernel", "stop") for p in strong):
            restart = kernel_previous(ctx) or restart
        done_ids[c["id"]] = time.time()
        if res == "done":
            restart_services(ctx, strong)
    if is_pi(ctx) and ctx.live:
        pi_keep(ctx, quiet=True)
    if acted or restart:
        say("  Next: %s If anything looks worse, %s to put it all back." % (
            "restart the computer and see if the trouble has gone." if restart else "use the computer as normal and see if the trouble has gone.", press("Undo", "undo")))
    elif refused:
        say("  Next: nothing was changed.")
    elif done_ids != before:
        say("  Next: nothing was rolled back; the line above says why. Try Unbrick's Repair.")
    else:
        say("  Next: " + next_step(ctx, blamed, recent, own, done_ids))
    return 1 if still_bad else 0


def strong_link(ctx, c, p):
    """Is this problem clearly tied to this change? (Then it is undone automatically; otherwise it is only reported.)"""
    if p["sig"] == "stop" and p["count"] < 2:
        return False                             # one power cut or flat battery is no reason to undo updates
    if p["sig"] in ("kernel", "stop"):
        return True                              # the whole system began crashing after the change
    if c.get("kind") != "packages" or ":" not in p["sig"]:
        return False
    name = p["sig"].split(":", 1)[1].lower()
    pkgs = {e["pkg"] for e in c["events"]}
    if any(len(name) >= 3 and (name == k or k.startswith(name + "-") or name.startswith(k)) for k in pkgs):
        return True
    owner = owning_package(ctx, p["sig"])
    if owner and owner in pkgs:
        return True
    # repeated failures that began soon after the change
    return p["count"] >= 2 and p["first"] - c["when"] <= 2 * 3600


def owning_package(ctx, sig):
    kind, _, name = sig.partition(":")
    paths = []
    if kind in ("svc", "start") and ctx.live:
        rc, out, _ = run(["systemctl", "show", "-p", "FragmentPath", name + ".service"], timeout=20)
        paths.append(out.strip().partition("=")[2])
    elif kind == "core":
        w = shutil.which(name)
        paths.append(w or "")
    for path in paths:
        if path:
            rc, out, _ = run(ctx.chroot(["dpkg-query", "-S", path]), timeout=20)
            if rc == 0 and ":" in out:
                return out.split(":", 1)[0].split(",")[0].strip()
    return None


def confirm(question):
    """MODE=ask (the scan's default): ask the person; MODE=auto or no screen: yes; MODE=scan never gets here."""
    if os.environ.get("MODE", "auto") != "ask":
        return True
    try:
        with open("/dev/tty", "r+") as tty:
            tty.write(question + " [y/N] ")
            tty.flush()
            ok = tty.readline().strip().lower().startswith("y")
    except OSError:
        return True
    say("%s -> %s" % (question, "yes" if ok else "no"))
    return ok


def restart_services(ctx, probs):
    if not ctx.live or not have("systemctl"):
        return
    for p in probs:
        if p["sig"].startswith("svc:"):
            u = p["sig"][4:] + ".service"
            run(["systemctl", "reset-failed", u], timeout=30)
            run(["systemctl", "restart", u], timeout=90)
            time.sleep(2)
            rc, o, _ = run(["systemctl", "is-active", u], timeout=30)
            if o.strip() == "active":
                fixed("%s is running again" % u[:-8])
            else:
                rc, o, _ = run(["systemctl", "show", "-p", "Type,ActiveState,Result", u], timeout=30)
                if "Type=oneshot" in o and "Result=success" in o:
                    fixed("%s runs without errors again" % u[:-8])
                else:
                    warn("%s still fails after the rollback; the change was probably not the cause (Undo puts it back)" % u[:-8])


def cmd_rollback(ctx, which, include_new):
    sets = change_sets(ctx)
    if not sets:
        say("  No package changes in the last %d days." % ctx.days)
        return 0
    order = sorted(sets, key=lambda s: -s["when"])
    try:
        s = order[int(which) - 1] if which else order[0]
    except (ValueError, IndexError):
        raise Plain("There is no change number %s. The list shows the numbers." % which)
    say("  Rolling back: %s %s" % (when_l(s["when"]), s["text"]))
    ctx.run = "%d-%d" % (int(ctx.now), os.getpid())
    res = rollback_set(ctx, s, include_new)
    if res != "failed" and kernels_in(s):
        kernel_previous(ctx)
    return 1 if res == "failed" else 0


def cmd_etc(ctx, apply_):
    since = ctx.now - ctx.days * DAY
    sets, other, probs = gather(ctx)
    firsts = [p["first"] for p in probs.values() if p["first"] >= since]
    blamed = correlate(sets + other, probs, since, ctx.now)
    if blamed:
        since = blamed[-1]["change"]["when"] - 60
    elif firsts:
        since = min(firsts) - 3600
    items = etc_changes(ctx, since)
    if items is None:
        say("  No earlier copy of the settings folder exists (no etckeeper and no Unbrick undo point), so they can't be compared.")
        return 0
    if not items:
        say("  No settings files changed since %s." % when_l(since))
        return 0
    say("  Settings files changed since %s:" % when_l(since))
    for it in items[:40]:
        say("    %s%s" % (it["path"], " (new)" if it["new"] else ""))
    if len(items) > 40:
        say("    and %d more" % (len(items) - 40))
    if not apply_:
        say("  To put them back (backed up first): sudo python3 '%s' etc --apply" % os.path.abspath(__file__))
        return 0
    return 0 if etc_restore(ctx, items) else 1


def cmd_snapshots(ctx, apply_id):
    snaps = snapshots(ctx)
    if not snaps:
        say("  No Timeshift, Snapper or btrfs snapshots found on this computer.")
        return 0
    for s in snaps[-15:]:
        say("  %s %s: %s %s" % (s["tool"], s["id"], when_l(s["when"]) if s["when"] else "", s["desc"]))
    if not apply_id:
        say("  To go back to one (a fresh snapshot is made first): sudo python3 '%s' snapshots --apply ID" % os.path.abspath(__file__))
        return 0
    pick = [s for s in snaps if s["id"] == apply_id]
    if not pick:
        raise Plain("There is no snapshot called %s." % apply_id)
    snapshot_restore(ctx, pick[0])
    return 0


def main(argv):
    args = list(argv)
    opts = {"days": 7, "root": "/", "stick": None, "yes": False, "json": False, "include_new": False, "apply": None}
    pos = []
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("--days", "--root", "--stick") and i + 1 < len(args):
            opts[a[2:]] = args[i + 1]
            i += 2
            continue
        if a == "--apply":
            nxt = args[i + 1] if i + 1 < len(args) and not args[i + 1].startswith("--") else True
            opts["apply"] = nxt
            i += 2 if nxt is not True else 1
            continue
        if a in ("--yes", "-y"):
            opts["yes"] = True
        elif a == "--json":
            opts["json"] = True
        elif a == "--include-new":
            opts["include_new"] = True
        elif a in ("-h", "--help"):
            print(__doc__)
            return 0
        else:
            pos.append(a)
        i += 1
    # sudo drops a MODE written in front of it, so without a word and without MODE=auto or ask this only looks
    cmd = pos[0] if pos else "auto" if os.environ.get("MODE") in ("auto", "ask") else "list"
    if cmd == "auto" and os.environ.get("MODE") == "scan":
        cmd = "list"                                   # the scan's look-only mode never changes anything
    try:
        days = int(opts["days"])
        if not 1 <= days <= 365:
            raise ValueError
    except ValueError:
        say("  --days needs a number of days between 1 and 365.")
        return 2
    if sys.platform != "linux" and cmd not in ("help",):
        say("  This part is for Linux and Raspberry Pi. On a Mac use undo-mac.sh; on Windows undo.ps1.")
        return 2
    if os.geteuid() != 0 and cmd not in ("list", "history"):
        say("  This needs administrator rights: run it with sudo.")
        return 2
    if not os.path.isdir(opts["root"]):
        say("  The folder %s doesn't exist." % opts["root"])
        return 2
    ctx = Ctx(opts["root"], opts["stick"], days, opts["yes"])
    if not have("dpkg") and cmd in ("auto", "rollback"):
        say("  Package rollback works on Debian, Ubuntu and Raspberry Pi OS; this system uses another package manager.")
        if cmd == "rollback":
            return 2
    if cmd == "auto":
        return cmd_auto(ctx)
    if cmd == "list":
        r = cmd_list(ctx, opts["json"])
        if isinstance(r, int):
            return r
        say("  Next: " + next_step(ctx, r[2], r[3], r[4], rolled_back(ctx)))
        return 0
    if cmd == "rollback":
        return cmd_rollback(ctx, pos[1] if len(pos) > 1 else None, opts["include_new"])
    if cmd == "kernel":
        return 0 if kernel_previous(ctx) else 1
    if cmd == "pi-keep":
        return 0 if pi_keep(ctx) else 1
    if cmd == "pi-firmware":
        return 0 if pi_firmware(ctx) else 1
    if cmd == "etc":
        return cmd_etc(ctx, opts["apply"] is not None)
    if cmd == "snapshots":
        return cmd_snapshots(ctx, opts["apply"] if isinstance(opts["apply"], str) else None)
    if cmd == "undo":
        return cmd_undo(ctx)
    if cmd == "history":
        return cmd_history(ctx)
    say("  Unknown command '%s'. Try: auto, list, rollback, kernel, pi-keep, etc, snapshots, undo, history." % cmd)
    return 2


def details_file():
    d = os.path.join(DEFAULT_STICK, "Reports", "details")
    try:
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, "undo-%s.txt" % time.strftime("%Y%m%d-%H%M%S"))
    except OSError:
        return None


if __name__ == "__main__":
    try:
        code = main(sys.argv[1:])
    except Plain as ex:
        say("  " + str(ex))
        code = 1
    except KeyboardInterrupt:
        say("  Stopped. Anything half-done can be reversed with Undo.")
        code = 1
    except Exception:
        import traceback
        f = details_file()
        if f:
            try:
                with open(f, "w") as h:
                    h.write(traceback.format_exc())
            except OSError:
                f = None
        say("  Something unexpected stopped the undo tool. Undo can reverse anything left half-done.%s"
            % (" Technical details were saved in Reports/details/." if f else ""))
        code = 2
    sys.exit(code)
