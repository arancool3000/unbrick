#!/usr/bin/env python3
"""Unbrick server mode: network watch and tripwire (Linux servers and Raspberry Pis). Standard library only.
  python3 netguard.py run              watch (the unbrick-netguard service runs this)
  python3 netguard.py baseline         trust the programs that are using the network right now
  python3 netguard.py block <program>  cut one program off the network (until "allow")
  python3 netguard.py allow            give every blocked program its network back
  python3 netguard.py status           plain summary
A program that connects out and is not part of an installed package (or whose file no longer matches its
package, or that runs from a temporary folder or a deleted file) raises an ALERT: a message on every terminal
(wall) and a line in the log. The tripwire fires when a reference file ("Unbrick reference - do not delete") is
changed or locked, or when Unbrick Live sees files being locked. Then every unknown program seen recently, and
any that connects later, is cut off the network with nftables until "servermode.sh allow-network".
How a program is cut off: its processes move into their own control group, and one nftables rule drops every
packet that group's sockets send. New copies of the program are moved as soon as they appear.
"""
import os, sys, re, time, json, glob, socket, struct, subprocess, hashlib, fcntl, threading, shutil, ipaddress

ST = "/var/lib/unbrick-server"
STATE = os.path.join(ST, "netguard.json")
LOG = os.path.join(ST, "netguard.log")
TRUSTED = os.path.join(ST, "trusted-programs.txt")   # one program path per line: never alert on these
CG_ROOT = "/sys/fs/cgroup"
CG_NAME = "unbrick-netguard-cutoff"
CG = os.path.join(CG_ROOT, CG_NAME)
TABLE = "unbrick_block"
RECENT = 1800              # unknown programs seen this recently are cut off when the tripwire fires
REALERT = 3600             # alert about the same program at most once an hour
NEVER_BLOCK = re.compile(r"/(sshd|sshd-session|systemd[^/]*|init|dhclient|dhcpcd|NetworkManager|wpa_supplicant)$")
TEMP_DIRS = ("/tmp/", "/var/tmp/", "/dev/shm/", "/run/user/")
CANARY_GLOBS = ["/home/*/%s/*Unbrick reference - do not delete*" % d for d in ("Documents", "Desktop", "Pictures")] + \
               ["/root/%s/*Unbrick reference - do not delete*" % d for d in ("Documents", "Desktop", "Pictures")]
LOCK_EXT = (".locked", ".encrypted", ".enc", ".crypt")


def stamp():
    return time.strftime("%H:%M:%S")


def scrub(t):   # no user names or addresses in logs
    t = t.encode("utf-8", "backslashreplace").decode()   # odd bytes in a file name must not stop the watch
    t = re.sub(r"/home/[^/\s]+", "/home/~", t)
    return re.sub(r"\b(\d{1,3}\.){3}\d{1,3}\b", "<ip>", t)


def event(t):
    """One plain line for the journal and the app; the log keeps a copy."""
    print(stamp() + " " + scrub(t), flush=True)
    try:
        with open(LOG, "a") as f:
            f.write(time.strftime("%F %T ") + scrub(t) + "\n")
    except OSError:
        pass


def wall(t):
    try:
        subprocess.run(["wall"], input="Unbrick server mode: " + t + "\n", text=True, errors="backslashreplace", timeout=10,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        pass


def run(cmd, data=None):
    try:
        return subprocess.run(cmd, input=data, capture_output=True, text=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


# ---------- shared state (the watcher and the command line both change it, so it is locked) ----------
class State:
    def __enter__(self):
        os.makedirs(ST, mode=0o700, exist_ok=True)
        self.lk = open(STATE + ".lock", "a")
        fcntl.flock(self.lk, fcntl.LOCK_EX)
        try:
            with open(STATE) as f:
                self.s = json.load(f)
        except (OSError, ValueError):
            self.s = {}
        for k, d in (("known", []), ("blocked", {}), ("moved", {}), ("recent", {}), ("tripped", ""), ("cut", {})):
            if not isinstance(self.s.get(k), type(d)):
                self.s[k] = d
        return self.s

    def __exit__(self, *exc):
        try:
            tmp = STATE + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.s, f, indent=1)
            os.replace(tmp, STATE)
            os.chmod(STATE, 0o600)
        finally:
            self.lk.close()
        return False


def peek():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


# ---------- which programs are known ----------
class Packages:
    def __init__(self):
        self.stamp = None
        self.cache = {}
        self.load()

    def load(self):
        self.files, self.sums = set(), {}
        stamp = self.changed()   # taken first: a change while we read means reading again
        for f in glob.glob("/var/lib/dpkg/info/*.list"):
            try:
                with open(f, errors="replace") as fh:
                    self.files.update(l.rstrip("\n") for l in fh)
            except OSError:
                pass
        for f in glob.glob("/var/lib/dpkg/info/*.md5sums"):
            try:
                with open(f, errors="replace") as fh:
                    for line in fh:
                        p = line.rstrip("\n").split("  ", 1)
                        if len(p) == 2:
                            self.sums["/" + p[1]] = p[0]
            except OSError:
                pass
        self.rpm = shutil.which("rpm") if not self.files else None
        self.cache = {}
        self.stamp = stamp

    @staticmethod
    def changed():
        try:
            return os.stat("/var/lib/dpkg/status").st_mtime, os.stat("/var/lib/dpkg/info").st_mtime
        except OSError:
            return None

    def refresh(self):   # something was installed or removed
        if self.changed() != self.stamp:
            self.load()

    @staticmethod
    def variants(path):   # /bin is /usr/bin on modern systems, and the other way round
        out = {path}
        for a, b in (("/usr/bin/", "/bin/"), ("/usr/sbin/", "/sbin/"), ("/usr/lib/", "/lib/")):
            if path.startswith(a):
                out.add(b + path[len(a):])
            elif path.startswith(b):
                out.add(a + path[len(b):])
        return out

    def why_unknown(self, exe):
        """None if the program is a known, unchanged part of an installed package; otherwise the reason."""
        if exe.endswith(" (deleted)"):
            if not exe.startswith(TEMP_DIRS) and os.path.isfile(exe[:-10]) and self.why_unknown(exe[:-10]) is None:
                return None   # an update replaced it while it runs: the new file is a known, unchanged package file
            return "its program file was deleted while it runs"
        if exe.startswith(TEMP_DIRS):
            return "it runs from a temporary folder"
        if exe.startswith(("/snap/", "/var/lib/snapd/")):
            return None
        try:
            st = os.stat(exe)
        except OSError:
            return "its program file can't be found"
        key = (exe, st.st_mtime, st.st_size)
        if key in self.cache:
            return self.cache[key]
        why = "it is not part of any installed package"
        names = self.variants(exe) | self.variants(os.path.realpath(exe))
        owned = [n for n in names if n in self.files]
        if owned:
            why = None
            want = next((self.sums[n] for n in owned if n in self.sums), None)
            if want:
                try:
                    h = hashlib.md5()
                    with open(exe, "rb") as f:
                        for chunk in iter(lambda: f.read(1 << 20), b""):
                            h.update(chunk)
                    if h.hexdigest() != want:
                        why = "its file no longer matches its package (changed since it was installed)"
                except OSError:
                    pass
        elif self.rpm and run([self.rpm, "-qf", exe]):
            why = None
        elif not self.files and not self.rpm and exe.startswith(("/usr/", "/bin/", "/sbin/", "/lib")) and not exe.startswith("/usr/local/"):
            why = None        # no package list we can read (Arch, Alpine...): the system's own folders count as installed
        self.cache[key] = why
        return why


def trusted():
    try:
        with open(TRUSTED) as f:
            return {l.strip() for l in f if l.strip() and not l.startswith("#")}
    except OSError:
        return set()


# ---------- connections ----------
def hexip(h):
    if len(h) == 8:
        return socket.inet_ntop(socket.AF_INET, struct.pack("<I", int(h, 16)))
    return socket.inet_ntop(socket.AF_INET6, b"".join(struct.pack("<I", int(h[i:i + 8], 16)) for i in range(0, 32, 8)))


def is_local(ip):
    try:
        a = ipaddress.ip_address(ip)
        if getattr(a, "ipv4_mapped", None):
            a = a.ipv4_mapped
        return a.is_loopback or a.is_unspecified
    except ValueError:
        return True


def outbound():
    """Connections this computer opened to somewhere else: (local ip, local port, remote ip, remote port, inode)."""
    listen, conns = set(), []
    for fn in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(fn) as f:
                lines = f.read().splitlines()[1:]
        except OSError:
            continue
        for l in lines:
            p = l.split()
            if len(p) < 10:
                continue
            try:
                la, lp = p[1].split(":")
                ra, rp = p[2].split(":")
                if p[3] == "0A":
                    listen.add(int(lp, 16))
                elif p[3] in ("01", "02") and p[9] != "0":
                    conns.append((hexip(la), int(lp, 16), hexip(ra), int(rp, 16), p[9]))
            except (ValueError, OSError):
                continue
    return [c for c in conns if c[1] not in listen and not is_local(c[2])]


def pids():
    for d in os.listdir("/proc"):
        if d.isdigit():
            yield int(d)


def owners(inodes):
    want = {"socket:[%s]" % i: i for i in inodes}
    found = {}
    for pid in pids():
        try:
            fds = os.listdir("/proc/%d/fd" % pid)
        except OSError:
            continue
        for fd in fds:
            try:
                l = os.readlink("/proc/%d/fd/%s" % (pid, fd))
            except OSError:
                continue
            if l in want:
                found[want[l]] = pid
        if len(found) == len(want):
            break
    return found


def exe_of(pid):
    try:
        return os.readlink("/proc/%d/exe" % pid)
    except OSError:
        return None


def sock_inodes(pid):
    out = set()
    try:
        for fd in os.listdir("/proc/%d/fd" % pid):
            try:
                l = os.readlink("/proc/%d/fd/%s" % (pid, fd))
            except OSError:
                continue
            if l.startswith("socket:["):
                out.add(l[8:-1])
    except OSError:
        pass
    return out


def cgroup_of(pid):
    try:
        with open("/proc/%d/cgroup" % pid) as f:
            for l in f:
                if l.startswith("0::"):
                    return l[3:].strip()
    except OSError:
        pass
    return None


# ---------- cutting a program off ----------
def cgroup_ready():
    if not os.path.exists(os.path.join(CG_ROOT, "cgroup.controllers")):
        return False   # no cgroup v2 (old system)
    try:
        os.makedirs(CG, exist_ok=True)
        return True
    except OSError:
        return False


def apply_rules(s):
    """Make nftables match the blocked list. Returns how programs are cut off, or None if not possible."""
    if not s["blocked"]:
        if shutil.which("nft"):
            run(["nft", "delete", "table", "inet", TABLE])
        return "none"
    if not shutil.which("nft"):
        return None
    head = "table inet %s {}\ndelete table inet %s\ntable inet %s {\n  chain output {\n" \
           "    type filter hook output priority 0; policy accept;\n" % (TABLE, TABLE, TABLE)
    if cgroup_ready() and run(["nft", "-f", "-"], head + '    socket cgroupv2 level 1 "%s" counter drop\n  }\n}\n' % CG_NAME):
        return "cgroup"
    # fallback (old kernels): drop traffic to the addresses the blocked programs were talking to
    v4, v6 = set(), set()
    for e in s["blocked"].values():
        for ip in e.get("dests", []):
            (v6 if ":" in ip else v4).add(ip)
    rules = ""
    if v4:
        rules += "    ip daddr { %s } counter drop\n" % ", ".join(sorted(v4))
    if v6:
        rules += "    ip6 daddr { %s } counter drop\n" % ", ".join(sorted(v6))
    if rules and run(["nft", "-f", "-"], head + rules + "  }\n}\n"):
        return "addresses"
    return None


def kill_connections(pid, conns):
    mine = sock_inodes(pid)
    for la, lp, ra, rp, ino in conns:
        if ino in mine and shutil.which("ss"):
            run(["ss", "-K", "-tn", "dst", ra, "dport", "=", ":%d" % rp, "sport", "=", ":%d" % lp])


def enforce(s, conns):
    """Move every running copy of a blocked program into the blocked group and end its open connections."""
    if not s["blocked"] or not os.path.isdir(CG):
        return
    me = os.getpid()
    for pid in pids():
        if pid in (1, me):
            continue
        exe = exe_of(pid)
        if not exe or exe not in s["blocked"]:
            continue
        cg = cgroup_of(pid)
        if cg is None or cg == "/" + CG_NAME:
            continue
        try:
            with open(os.path.join(CG, "cgroup.procs"), "w") as f:
                f.write(str(pid))
        except OSError:
            continue
        s["moved"][str(pid)] = cg
        kill_connections(pid, conns)
        event("FIXED cut %s off the network (process %d)" % (exe, pid))


def block(s, exe, why, dest=None):
    if NEVER_BLOCK.search(exe.replace(" (deleted)", "")):
        return False
    e = s["blocked"].setdefault(exe, {"since": time.strftime("%F %T"), "why": why, "dests": []})
    if dest and dest not in e["dests"]:
        e["dests"] = (e["dests"] + [dest])[-50:]
    return True


class ExecWatch:
    """Catch every new copy of a blocked program as it starts, so it runs in the blocked group from its first
    instruction. Best: fanotify exec permission events (the kernel holds the start until it has been moved).
    Fallback: netlink process connector (told just after the start). Polling stays as a last backup."""
    FAN_CLOEXEC, FAN_CLASS_CONTENT, FAN_MARK_ADD, FAN_MARK_FLUSH = 0x1, 0x4, 0x1, 0x80
    FAN_OPEN_EXEC_PERM, FAN_ALLOW = 0x00040000, 0x1

    def __init__(self):
        self.blocked = set()
        self.moved = []          # (pid, original group, program) for the main loop to record
        self.kind = None
        self.fan = None
        self.held = None         # (event fd, since): a program start we are holding right now
        self.answered = set()
        self.answer_lock = threading.Lock()

    def start(self):
        if self.start_fanotify():
            self.kind = "fanotify"
            threading.Thread(target=self.loop_fanotify, daemon=True).start()
            threading.Thread(target=self.watchdog, daemon=True).start()
        elif self.start_connector():
            self.kind = "connector"
            threading.Thread(target=self.loop_connector, daemon=True).start()
        return self.kind

    def move(self, pid, exe):
        cg = cgroup_of(pid)
        if cg == "/" + CG_NAME or not os.path.isdir(CG):
            return
        try:
            with open(os.path.join(CG, "cgroup.procs"), "w") as f:
                f.write(str(pid))
            self.moved.append((pid, cg, exe))
        except OSError:
            pass

    def update(self, blocked):
        blocked = set(blocked)
        if blocked == self.blocked:
            return
        self.blocked = blocked
        if self.fan is not None:
            lib, fd = self.fan
            lib.fanotify_mark(fd, self.FAN_MARK_FLUSH, 0, -100, None)
            for exe in blocked:
                if os.path.isfile(exe):
                    lib.fanotify_mark(fd, self.FAN_MARK_ADD, self.FAN_OPEN_EXEC_PERM, -100, os.fsencode(exe))

    # fanotify (kernel 5.0+)
    def start_fanotify(self):
        try:
            import ctypes
            lib = ctypes.CDLL(None, use_errno=True)
            lib.fanotify_init.argtypes = [ctypes.c_uint, ctypes.c_uint]
            lib.fanotify_mark.argtypes = [ctypes.c_int, ctypes.c_uint, ctypes.c_uint64, ctypes.c_int, ctypes.c_char_p]
            fd = lib.fanotify_init(self.FAN_CLOEXEC | self.FAN_CLASS_CONTENT, os.O_RDONLY | getattr(os, "O_LARGEFILE", 0))
            if fd < 0:
                return False
            probe = os.path.join(ST, ".exec-probe")     # an empty file nobody runs: does the kernel support it?
            os.makedirs(ST, mode=0o700, exist_ok=True)
            open(probe, "a").close()
            if lib.fanotify_mark(fd, self.FAN_MARK_ADD, self.FAN_OPEN_EXEC_PERM, -100, probe.encode()) < 0:
                os.close(fd)      # this kernel can't hold program starts
                return False
            lib.fanotify_mark(fd, self.FAN_MARK_FLUSH, 0, -100, None)
            self.fan = (lib, fd)
            return True
        except (OSError, AttributeError, ImportError):
            return False

    def loop_fanotify(self):
        lib, fd = self.fan
        while True:
            try:
                data = os.read(fd, 8192)
            except OSError:
                time.sleep(1)
                continue
            off = 0
            while off + 24 <= len(data):
                ln, _v, _r, _m, mask, efd, pid = struct.unpack_from("=IBBHQii", data, off)
                off += max(ln, 24)
                if efd < 0:
                    continue
                self.held = (efd, time.time())
                try:
                    try:
                        exe = os.readlink("/proc/self/fd/%d" % efd)
                    except OSError:
                        exe = "?"
                    if exe in self.blocked:
                        self.move(pid, exe)
                finally:
                    self.allow(efd)     # always let the start go on (now inside the blocked group)
                    self.held = None
                    with self.answer_lock:
                        self.answered.discard(efd)
                    os.close(efd)

    def allow(self, efd):
        with self.answer_lock:
            if efd in self.answered:
                return
            self.answered.add(efd)
        try:
            os.write(self.fan[1], struct.pack("=iI", efd, self.FAN_ALLOW))
        except OSError:
            pass

    def watchdog(self):
        """Never hold a program start for more than 2 seconds, whatever goes wrong while moving it."""
        while True:
            time.sleep(0.5)
            h = self.held
            if h and time.time() - h[1] > 2:
                self.allow(h[0])

    # netlink process connector (older kernels)
    def start_connector(self):
        try:
            self.sock = socket.socket(socket.AF_NETLINK, socket.SOCK_DGRAM, 11)        # NETLINK_CONNECTOR
            self.sock.bind((os.getpid(), 1))                                            # CN_IDX_PROC
            cn = struct.pack("=IIIIHH", 1, 1, 0, 0, 4, 0) + struct.pack("=I", 1)        # PROC_CN_MCAST_LISTEN
            self.sock.send(struct.pack("=IHHII", 16 + len(cn), 3, 0, 0, os.getpid()) + cn)
            return True
        except (OSError, AttributeError):
            return False

    def loop_connector(self):
        while True:
            try:
                data = self.sock.recv(4096)
            except OSError:
                time.sleep(1)
                continue
            if len(data) < 60 or struct.unpack_from("=I", data, 36)[0] != 2 or not self.blocked:   # PROC_EVENT_EXEC
                continue
            tgid = struct.unpack_from("=I", data, 56)[0]
            exe = exe_of(tgid)
            if exe and exe in self.blocked:
                self.move(tgid, exe)


# ---------- tripwire ----------
class Tripwire:
    def __init__(self):
        self.files, self.flag, self.scanned = {}, None, 0
        self.rescan()

    @staticmethod
    def fingerprint(p):
        try:
            st = os.stat(p)
            return [st.st_size, st.st_mtime_ns, st.st_ino]
        except OSError:
            return None

    @staticmethod
    def sha(p):
        try:
            h = hashlib.sha256()
            with open(p, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            return h.hexdigest()
        except OSError:
            return None

    def rescan(self):
        for g in CANARY_GLOBS:
            for p in glob.glob(g):
                if p.endswith(LOCK_EXT) or p in self.files:
                    continue
                self.files[p] = (self.fingerprint(p), self.sha(p))
        self.scanned = time.time()

    def check(self):
        if self.flag:
            r, self.flag = self.flag, None
            return r
        if time.time() - self.scanned > 300:
            self.rescan()
        for p, (fp, sha) in list(self.files.items()):
            now = self.fingerprint(p)
            if now == fp:
                continue
            locked = any(os.path.exists(p + e) for e in LOCK_EXT)
            if now is None:
                del self.files[p]
                if locked:
                    return "a reference file was locked (%s)" % os.path.basename(p)
                event("WARNING a reference file was deleted: %s" % p)
                continue
            new = self.sha(p)
            self.files[p] = (now, new)
            if new != sha:
                return "a reference file was changed (%s)" % os.path.basename(p)
        return None

    def follow_live(self):
        """Unbrick Live reports files being locked; that fires the tripwire too."""
        if not shutil.which("journalctl"):
            return
        try:
            p = subprocess.Popen(["journalctl", "-u", "unbrick-live.service", "-f", "-n", "0", "-o", "cat"],
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        except OSError:
            return
        for line in p.stdout:
            if "ALERT files are being locked" in line or "ALERT cutting the network" in line:
                self.flag = "Unbrick Live saw files being locked"


# ---------- second safety net for the 2-minute SSH/firewall rollback ----------
PENDING = os.path.join(ST, "pending")
SERVERMODE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "servermode.sh")
_rb = {"last": 0}


def rollback_if_due():
    """If nobody confirmed the SSH/firewall changes and the safety timer didn't undo them, undo them now."""
    if time.time() - _rb["last"] < 20:
        return
    try:
        with open(PENDING) as f:
            due = int(f.read().strip() or 0)
    except (OSError, ValueError):
        return
    if due and time.time() > due + 15 and os.path.exists(SERVERMODE):
        _rb["last"] = time.time()
        event("WARNING the SSH and firewall changes were not confirmed in time: undoing them")
        try:
            subprocess.Popen(["bash", SERVERMODE, "rollback"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        except OSError:
            pass


# ---------- the watcher ----------
def watch():
    sys.setswitchinterval(0.0005)   # let the exec watcher act within half a millisecond
    pk = Packages()
    trip = Tripwire()
    seen = set()
    with State() as s:
        how = apply_rules(s)
        nblocked = len(s["blocked"])
    ew = ExecWatch()
    ew.start()
    ew.update(peek().get("blocked", {}))
    threading.Thread(target=trip.follow_live, daemon=True).start()
    event("watching outbound connections; %d reference file(s) on the tripwire; %d program(s) cut off%s%s" % (
        len(trip.files), nblocked, "" if how else " (WARNING: nftables is missing, programs can't be cut off)",
        "" if ew.kind == "fanotify" else " (older kernel: a blocked program may get a moment of network as it starts)"))
    last_pk, said = time.time(), {}
    while True:
        rollback_if_due()
        conns = outbound()
        new = [c for c in conns if c[4] not in seen]
        seen = {c[4] for c in conns}
        if time.time() - last_pk > 60:
            pk.refresh()
            last_pk = time.time()
        reason = trip.check()
        on_disk = set(peek().get("blocked") or {})
        if on_disk != ew.blocked and not reason:
            ew.update(on_disk)            # "block" or "allow" from the command line
        if new or reason or ew.blocked or ew.moved:
            with State() as s:
                while ew.moved:
                    pid, cg, exe = ew.moved.pop(0)
                    if cg and cg != "/" + CG_NAME:
                        s["moved"][str(pid)] = cg
                    kill_connections(pid, conns)
                    if time.time() - said.get(exe, 0) > 60:      # one line a minute per program is enough
                        said[exe] = time.time()
                        event("FIXED cut %s off the network as it started (process %d)" % (exe, pid))
                if new:
                    look(s, pk, new, owners({c[4] for c in new}))
                if reason:
                    fire(s, reason)
                enforce(s, conns)
                ew.update(s["blocked"])
        time.sleep(1)


def look(s, pk, new, own):
    known, trust, t = set(s["known"]), trusted(), time.time()
    changed = False
    for la, lp, ra, rp, ino in new:
        pid = own.get(ino)
        exe = exe_of(pid) if pid else None
        if not exe or exe in known or exe in trust:
            continue
        if exe.endswith(" (deleted)") and exe[:-10] in known | trust and os.path.isfile(exe[:-10]):
            continue          # a trusted program that updated itself
        why = pk.why_unknown(exe)
        if why is not None:
            pk.refresh()          # an update a moment ago explains a changed file: look at the new package list first
            why = pk.why_unknown(exe)
        if why is None:
            continue
        dest = "%s:%d" % (ra, rp)
        r = s["recent"].get(exe, {})
        s["recent"][exe] = {"t": t, "why": why, "dest": dest, "alerted": r.get("alerted", 0)}
        if s["tripped"] and exe not in s["blocked"]:
            if block(s, exe, "connected out after the tripwire fired", ra):
                event("ALERT tripwire is set: cut off unknown program %s (%s) as it connected out" % (exe, why))
                wall("cut off unknown program %s: it connected to %s after the tripwire fired." % (exe, dest))
                changed = True
            continue
        if exe in s["blocked"]:
            block(s, exe, s["blocked"][exe]["why"], ra)
            continue
        if t - r.get("alerted", 0) > REALERT:
            s["recent"][exe]["alerted"] = t
            event("ALERT unknown program %s connected out to port %d: %s" % (exe, rp, why))
            wall("unknown program %s (process %d) connected to %s - %s. If you don't recognise it: "
                 "sudo servermode.sh block %s" % (exe, pid, dest, why, exe))
    for exe in [e for e, r in s["recent"].items() if t - r.get("t", 0) > 86400]:
        del s["recent"][exe]
    if changed:
        apply_rules(s)


def fire(s, reason):
    t = time.time()
    s["tripped"] = time.strftime("%F %T ") + reason
    cut = []
    for exe, r in s["recent"].items():
        if t - r.get("t", 0) < RECENT and exe not in s["blocked"]:
            ip = r.get("dest", "").rsplit(":", 1)[0]
            if block(s, exe, "tripwire: " + reason, ip or None):
                cut.append(exe)
    how = apply_rules(s)
    if cut:
        msg = "tripwire: %s. Cut %d unknown program(s) off the network: %s" % (reason, len(cut), ", ".join(cut))
    else:
        msg = "tripwire: %s. No unknown program used the network recently; any that tries now is cut off" % reason
    if not how:
        msg += " (WARNING: nftables is missing, so nothing could be cut off)"
    event("ALERT " + msg + ". To undo: sudo servermode.sh allow-network")
    wall(msg + ". To give the network back: sudo servermode.sh allow-network")


# ---------- command line ----------
def cmd_baseline():
    pk, n, names = Packages(), 0, set()
    conns = outbound()
    own = owners({c[4] for c in conns})
    for c in conns:
        exe = exe_of(own[c[4]]) if c[4] in own else None
        if not exe or exe.endswith(" (deleted)") or exe.startswith(TEMP_DIRS):
            continue
        if pk.why_unknown(exe) is not None:
            names.add(exe)
    with State() as s:
        for e in names:
            if e not in s["known"]:
                s["known"].append(e)
                n += 1
    print("%d program(s) outside any package already use the network and are trusted%s" % (
        n, (": " + ", ".join(sorted(names))) if names else ""))
    print("(trust more: add their paths to %s)" % TRUSTED)


def cmd_block(target):
    exe = target if target.startswith("/") else (shutil.which(target) or os.path.abspath(target))
    if not exe.endswith(" (deleted)"):
        exe = os.path.realpath(exe)
    if NEVER_BLOCK.search(exe.replace(" (deleted)", "")):
        print("Not cut off: %s is needed to reach and run this computer." % exe)
        return 1
    with State() as s:
        if not os.path.exists(exe) and exe not in s["recent"] and not any(exe_of(p) == exe for p in pids()):
            print("No program found at %s. Give its full path, as shown in the alert." % exe)
            return 1
        block(s, exe, "blocked by hand", None)
        r = s["recent"].get(exe, {}).get("dest")
        if r:
            block(s, exe, s["blocked"][exe]["why"], r.rsplit(":", 1)[0])
        how = apply_rules(s)
        enforce(s, outbound())
    if not how:
        print("WARNING: could not cut %s off: nftables is missing or refused the rule (apt install nftables)." % exe)
        return 1
    print("FIXED %s is cut off the network%s. To undo: sudo servermode.sh allow-network" % (
        exe, "" if how == "cgroup" else " (by blocking the addresses it was using)"))
    return 0


def cmd_allow(quiet=False):
    with State() as s:
        n = len(s["blocked"])
        moved = dict(s["moved"])
        s["blocked"], s["moved"], s["tripped"] = {}, {}, ""
        apply_rules(s)
    back = 0
    for pid, cg in moved.items():
        try:
            if cgroup_of(int(pid)) == "/" + CG_NAME:
                with open(os.path.join(CG_ROOT, cg.lstrip("/"), "cgroup.procs"), "w") as f:
                    f.write(pid)
                back += 1
        except (OSError, ValueError):
            pass
    try:
        os.rmdir(CG)
    except OSError:
        pass
    if n or not quiet:
        print("Network given back to %d program(s); the tripwire is armed again." % n if n else
              "No program was cut off. The tripwire is armed.")
    return 0


def cmd_status():
    s = peek()
    blocked, t = s.get("blocked", {}), time.time()
    if s.get("tripped"):
        print("ALERT tripwire fired: %s" % s["tripped"])
    if blocked:
        print("Cut off the network (%d): %s" % (len(blocked), ", ".join(sorted(blocked))))
        print("  give the network back: sudo servermode.sh allow-network")
    recent = {e: r for e, r in s.get("recent", {}).items() if t - r.get("t", 0) < 86400}
    if recent:
        print("Unknown programs that connected out in the last 24 hours (%d):" % len(recent))
        for e, r in sorted(recent.items(), key=lambda x: -x[1].get("t", 0))[:10]:
            print("  %s  (%s, %s)" % (e, time.strftime("%H:%M", time.localtime(r.get("t", 0))), r.get("why", "")))
    elif not blocked:
        print("No unknown program has connected out in the last 24 hours.")
    return 0


def main(argv):
    if not sys.platform.startswith("linux"):
        print("The network watch is for Linux.")
        return 1
    if os.geteuid() != 0:
        print("The network watch needs administrator rights: run it with sudo.")
        return 1
    cmd = argv[1] if len(argv) > 1 else "status"
    if cmd == "run":
        watch()
    elif cmd == "baseline":
        cmd_baseline()
    elif cmd == "block" and len(argv) > 2 and argv[2].strip():
        return cmd_block(argv[2].strip())
    elif cmd == "allow":
        return cmd_allow(quiet=len(argv) > 2)
    elif cmd == "status":
        return cmd_status()
    else:
        print("Use: netguard.py run | baseline | block <program> | allow | status")
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except KeyboardInterrupt:
        sys.exit(0)
    except Exception as e:   # never show a traceback; the service restarts itself
        try:
            with open(LOG, "a") as f:
                f.write(time.strftime("%F %T ") + "stopped: %s: %s\n" % (type(e).__name__, scrub(str(e))))
        except OSError:
            pass
        print(stamp() + " WARNING the network watch hit a problem and stopped (%s). "
              "It restarts by itself; details are in %s" % (type(e).__name__, LOG), flush=True)
        sys.exit(1)
