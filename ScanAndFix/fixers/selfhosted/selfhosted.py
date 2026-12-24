#!/usr/bin/env python3
"""Unbrick self-hosted server fixer: small servers, Raspberry Pis and home labs.  Python 3 standard library only.

  sudo python3 selfhosted.py [--mode auto|ask|scan] [--stick DIR] [check]   find and fix (default: auto)
  sudo python3 selfhosted.py undo [RUN]          put back everything one run changed (the newest by default)
  sudo python3 selfhosted.py undo --list         what each run changed
  sudo python3 selfhosted.py sqlite-swap DB      use the repaired copy of a damaged SQLite file (original kept)
  sudo python3 selfhosted.py git-rollback REPO   move a git-deployed app back to the version before the last pull
  sudo python3 selfhosted.py db-copy DIR         copy a stopped database's folder to the stick before any repair

What it looks at, in this order (each part is skipped when that software isn't installed):
  clock, DNS, disk space, web server config (nginx / Apache / Caddy), TLS certificates, containers in restart
  loops and half-up compose stacks, databases (SQLite, MySQL/MariaDB, PostgreSQL), apps that broke right after a
  git pull, cron jobs that can't work, reverse-proxy targets and Cloudflare tunnels.

Safety: every change goes through safetynet.py first (backup + undo log); nothing is deleted, only moved to
Quarantine/ with a RESTORE.txt. Databases' own files are never modified. MODE=scan changes nothing.
Output: plain-English lines only. "FIXED:" = repaired now, "PROBLEM:" = still needs attention.
"""
import os, sys, re, json, time, glob, shutil, socket, struct, subprocess, hashlib, stat, threading, random, calendar, shlex

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import safetynet as sn                                    # noqa: E402
from safetynet import log, write_over, free_bytes         # noqa: E402

MODE = "auto"
NET = None
STICK = None
COUNT = {"fixed": 0, "problem": 0}
FIRST = []                                                # the first problem found: where to start
HEALTHY_SECS = int(os.environ.get("UNBRICK_SH_HEALTHY_SECS", "600"))     # a container up this long counts as good
WAITF = float(os.environ.get("UNBRICK_SH_WAITF", "1"))                   # tests shorten the back-off waits
DB_DIRS = ("/var/lib/mysql", "/var/lib/mariadb", "/var/lib/postgresql", "/var/lib/pgsql", "/var/lib/mongodb",
           "/var/lib/redis", "/var/lib/influxdb", "/var/lib/docker/volumes", "/var/lib/containers/storage/volumes",
           "/var/lib/couchdb", "/var/lib/elasticsearch", "/var/lib/clickhouse", "/var/lib/etcd")
DB_EXT = re.compile(r"\.(db|db3|sqlite|sqlite3|ibd|frm|MYD|MYI|ibdata\d*|ib_logfile\d*|wal|rdb|aof|mdb)(-wal|-shm|-journal)?$", re.I)
PROTECTED_UNITS = re.compile(r"^(ssh|sshd|dbus|systemd-(?!journald)|mysql|mariadb|mysqld|postgresql|mongod|redis|docker|containerd|podman|networking|NetworkManager|wpa_supplicant)")

# restarting these to free disk space would sign people out, close their programs or stop other machines and databases
NO_RESTART = re.compile(r"^(user@|user-runtime|getty|serial-getty|gdm|lightdm|sddm|lxdm|xdm|display-manager|greetd|xrdp|vnc|libvirt|virt|qemu|pve|lxc|lxd|incus|"
                        r"influxd|couchdb|elasticsearch|opensearch|clickhouse|etcd|cassandra|valkey|k3s|kubelet|crio)")


# ----------------------------------------------------------------- output
def out(s=""):
    try:
        print(s, flush=True)
    except UnicodeEncodeError:        # a file name with bytes the terminal can't show: show them escaped
        enc = getattr(sys.stdout, "encoding", None) or "ascii"
        print(str(s).encode(enc, "backslashreplace").decode(enc, "replace"), flush=True)


def ok(area, msg):
    out("  %s: %s" % (area, msg))


def fixed(area, msg):
    COUNT["fixed"] += 1
    out("  FIXED: %s: %s" % (area, msg))


def problem(area, msg):
    COUNT["problem"] += 1
    FIRST.append("%s: %s" % (area, msg))
    out("  PROBLEM: %s: %s" % (area, msg))


def tip(msg):
    out("    " + msg)


def ask(q):
    """MODE=auto: yes. MODE=scan: no (and nothing changes). Otherwise ask on the terminal."""
    if MODE == "auto":
        out("    %s -> yes (automatic)" % q)
        return True
    if MODE == "scan":
        out("    %s -> not now (scan only, nothing changed)" % q)
        return False
    try:
        with open("/dev/tty", "r+") as t:
            t.write("    %s [y/N] " % q)
            t.flush()
            return t.readline().strip().lower().startswith("y")
    except Exception:
        out("    %s -> no (no one to ask)" % q)
        return False


def mb(n):
    n = float(n)
    return "%.1f GB" % (n / 2**30) if n >= 2**30 else "%d MB" % max(1, round(n / 2**20))


def sleep(s):
    time.sleep(max(0.2, s * WAITF))


# ----------------------------------------------------------------- running things
def which(x):
    return shutil.which(x, path=os.environ.get("PATH", "") + ":/usr/sbin:/sbin:/usr/local/sbin:/usr/local/bin:/snap/bin")


def run(argv, timeout=60, user=None, cwd=None, input=None, binary=False):
    """(exit code, output). Never raises: a missing program is 127, a timeout is 124."""
    if user and user != "root":
        argv = (["runuser", "-u", user, "--"] if which("runuser") else ["sudo", "-n", "-u", user, "--"]) + argv
    try:
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT if not binary else subprocess.PIPE,
                           universal_newlines=not binary, timeout=timeout, cwd=cwd, input=input,
                           **({} if binary else {"errors": "replace"}))
        o = p.stdout if p.stdout is not None else ("" if not binary else b"")
        log("ran", " ".join(argv[:4])[:160], "->", p.returncode)
        return p.returncode, o
    except subprocess.TimeoutExpired:
        log("timeout", " ".join(argv)[:200])
        return 124, b"" if binary else ""
    except Exception as ex:
        log("could not run", " ".join(argv)[:200], repr(ex))
        return 127, b"" if binary else ""


def read(path, binary=False, limit=None):
    try:
        with open(path, "rb" if binary else "r", **({} if binary else {"errors": "replace"})) as f:
            return f.read(limit) if limit else f.read()
    except Exception:
        return None


def is_db_path(p):
    return any(p == d or p.startswith(d + "/") for d in DB_DIRS) or bool(DB_EXT.search(p)) or "/pg_wal/" in p


def owner_of(path):
    try:
        import pwd
        return pwd.getpwuid(os.stat(path).st_uid).pw_name
    except Exception:
        return None


def last_lines(text, n=2):
    """The last meaningful lines of a log, without stack traces or blank lines, shortened."""
    keep = []
    for l in (text or "").splitlines():
        s = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", l).strip()
        if not s or s.startswith(("Traceback", "File \"", "at ", "^", "...")) or re.match(r"^\s*(at|File) ", l):
            continue
        s = re.sub(r"/(home|Users)/[^/\s]+", r"/\1/~", s)[:160]
        if not keep or keep[-1] != s:
            keep.append(s)
    return keep[-n:]


EXPLAIN = [
    (r"lock file .* already exists|Another process with pid|is another postmaster", "a leftover lock file from an earlier crash is in the way"),
    (r"exec format error", "it was built for a different kind of processor (for example a PC image on a Raspberry Pi)"),
    (r"OOMKilled|out of memory|Killed process|Cannot allocate memory", "it ran out of memory"),
    (r"No space left on device|disk full|ENOSPC|errno: 28|Disk is full", "the disk is full"),
    (r"address already in use|bind\(\) .* failed|EADDRINUSE|Bind on TCP/IP port|could not bind", "another program is already using its network port"),
    (r"permission denied|EACCES|Operation not permitted|errno: 13|error number 13|Errcode: 13|invalid permissions|wrong ownership|group or world access", "it isn't allowed to read or write a file or folder it needs (wrong owner or permissions)"),
    (r"no such file or directory|ENOENT|not found|cannot find", "a file, folder or program it needs is missing"),
    (r"connection refused|ECONNREFUSED|could not connect|Can't connect|getaddrinfo|Name or service not known|Temporary failure in name resolution",
     "it can't reach something it depends on (a database, another service, or the internet)"),
    (r"environment variable|is not set|missing required|must be set|KeyError", "a setting it needs is missing (often an environment variable or .env file)"),
    (r"syntax error|SyntaxError|unexpected token|invalid configuration|parse error|yaml:", "its code or configuration has a mistake in it"),
    (r"certificate|x509|SSL|TLS", "a security certificate problem"),
    (r"database is locked|malformed|corrupt", "its database file is damaged or locked"),
]


def explain(text):
    # systemd's own notices are not the program's error (Ubuntu's mariadb unit always prints this one)
    text = re.sub(r"(?m)^.*Referenced but unset environment variable.*$", "", text or "")
    for pat, why in EXPLAIN:
        if re.search(pat, text or "", re.I):
            return why
    return None


# ----------------------------------------------------------------- systemd helpers
def systemd():
    return os.path.isdir("/run/systemd/system") and bool(which("systemctl"))


def uprops(unit, *props):
    rc, o = run(["systemctl", "show", unit, "--no-pager", "-p", ",".join(props)])
    d = {}
    for l in o.splitlines():
        if "=" in l:
            k, v = l.split("=", 1)
            d[k] = v
    return d


def unit_loaded(unit):
    return systemd() and uprops(unit, "LoadState").get("LoadState") == "loaded"


def unit_active(unit):
    return uprops(unit, "ActiveState").get("ActiveState") == "active"


def unit_wanted(unit):
    p = uprops(unit, "UnitFileState", "ActiveState")
    return p.get("UnitFileState") in ("enabled", "enabled-runtime", "static", "indirect", "generated") or p.get("ActiveState") in ("active", "activating", "failed")


def unit_broken(unit):
    """failed, or stuck restarting"""
    p = uprops(unit, "ActiveState", "SubState", "UnitFileState", "NRestarts")
    a, s = p.get("ActiveState"), p.get("SubState")
    if a == "failed" or s == "auto-restart":
        return True
    if a in ("inactive",) and p.get("UnitFileState") == "enabled":
        return True
    try:
        return a == "activating" and int(p.get("NRestarts") or 0) >= 3
    except ValueError:
        return False


def stopped_cleanly(unit):
    """It ran since the last start-up and was then shut down normally: someone stopped it, it didn't crash."""
    p = uprops(unit, "ActiveState", "Result", "InactiveEnterTimestampMonotonic")
    return p.get("ActiveState") == "inactive" and p.get("Result") == "success" and p.get("InactiveEnterTimestampMonotonic", "0") not in ("", "0")


def journal(unit, n=40):
    if not which("journalctl"):
        return ""
    return run(["journalctl", "-u", unit, "-n", str(n), "--no-pager", "-o", "cat"], timeout=20)[1]


def restart_backoff(unit, waits=(3, 10, 25), start_only=False):
    """Restart, then watch it for a while; try again with longer waits. True when it stays up."""
    for w in waits:
        run(["systemctl", "reset-failed", unit])
        run(["systemctl", "start" if start_only else "restart", unit], timeout=90)
        n0 = uprops(unit, "NRestarts").get("NRestarts")
        sleep(w)
        p = uprops(unit, "ActiveState", "SubState", "NRestarts")
        if p.get("ActiveState") == "active" and p.get("SubState") in ("running", "exited", "listening", "waiting", "") and p.get("NRestarts") == n0:
            return True
    return False


def service_units():
    rc, o = run(["systemctl", "list-units", "--type=service", "--all", "--no-legend", "--plain", "--no-pager"])
    return [l.split()[0] for l in o.splitlines() if l.split() and l.split()[0].endswith(".service")]


# ----------------------------------------------------------------- network helpers
def tcp_ok(host, port, timeout=2.0):
    try:
        s = socket.create_connection((host, int(port)), timeout=timeout)
        s.close()
        return True
    except Exception:
        return False


def unix_ok(path, timeout=2.0):
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(path)
        s.close()
        return True
    except Exception:
        return False


def dns_query(server, name="example.com", timeout=2.0):
    """Ask one DNS server directly (our own tiny query, so it works even when the system resolver doesn't)."""
    try:
        tid = random.randint(0, 65535)
        q = struct.pack(">HHHHHH", tid, 0x0100, 1, 0, 0, 0)
        q += b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0" + struct.pack(">HH", 1, 1)
        fam = socket.AF_INET6 if ":" in server else socket.AF_INET
        s = socket.socket(fam, socket.SOCK_DGRAM)
        s.settimeout(timeout)
        s.sendto(q, (server, 53))
        r, _ = s.recvfrom(1500)
        s.close()
        rid, flags, qd, an = struct.unpack(">HHHH", r[:8])
        return rid == tid and (flags & 0xF) == 0 and an > 0
    except Exception:
        return False


def resolves(name, timeout=6.0):
    res = []

    def go():
        try:
            socket.getaddrinfo(name, 80)
            res.append(True)
        except Exception:
            res.append(False)
    t = threading.Thread(target=go)
    t.daemon = True
    t.start()
    t.join(timeout)
    return bool(res and res[0])


PUBLIC_DNS = ["1.1.1.1", "9.9.9.9", "8.8.8.8"]


def internet_ip():
    return any(tcp_ok(h, 53, 2) or tcp_ok(h, 443, 2) for h in PUBLIC_DNS[:2])


def gateway():
    rc, o = run(["ip", "route", "show", "default"])
    m = re.search(r"default via (\S+)", o)
    return m.group(1) if m else None


def port_owner(port):
    rc, o = run(["ss", "-Hltnp", "sport = :%s" % port])
    m = re.search(r'users:\(\("([^"]+)",pid=(\d+)', o)
    return (m.group(1), m.group(2)) if m else (None, None)


# ================================================================= 1. clock
def check_clock():
    A = "Clock"
    if not systemd() or not which("timedatectl"):
        return
    p = {}
    for l in run(["timedatectl", "show"])[1].splitlines():
        if "=" in l:
            k, v = l.split("=", 1)
            p[k] = v
    yr = time.gmtime().tm_year
    if p.get("NTP") == "no" and p.get("CanNTP", "yes") == "yes":
        if ask("Turn on automatic time setting (NTP)?"):
            if run(["timedatectl", "set-ntp", "true"])[0] == 0:
                NET.record("cmd", "turned on automatic time setting", undo=["timedatectl", "set-ntp", "false"])
                fixed(A, "automatic time setting was off; it is on now")
            else:
                problem(A, "automatic time setting (NTP) is off and couldn't be switched on")
        else:
            problem(A, "automatic time setting (NTP) is off")
    if p.get("NTPSynchronized") == "yes" and yr >= 2025:
        ok(A, "in sync")
        return
    # not synchronised: nudge whichever time service is in use
    svc = None
    if which("chronyc") and (unit_active("chrony") or unit_active("chronyd")):
        svc = "chrony"
        if MODE != "scan":
            run(["chronyc", "-a", "makestep"])
            run(["chronyc", "-a", "burst", "4/4"])
    elif unit_loaded("systemd-timesyncd.service"):
        svc = "systemd-timesyncd"
        if MODE != "scan":
            run(["systemctl", "restart", "systemd-timesyncd"])
    for _ in range(6):
        sleep(2.5)
        if run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"])[1].strip() == "yes":
            if MODE == "scan" or not svc:
                ok(A, "in sync")
            else:
                fixed(A, "the clock wasn't in sync; %s set it" % svc)
            return
    # compare with a web server's clock (plain HTTP, so a wrong clock can't break the check itself)
    remote = http_time()
    if remote is None:
        if yr < 2025:
            problem(A, "the clock says %s, which is in the past, and there is no internet to correct it. "
                       "Secure websites and updates will fail until it is right." % time.strftime("%d %b %Y"))
            tip("set it by hand: sudo date -s '2026-12-20 12:00'")
        else:
            ok(A, "not confirmed in sync (no time server reachable); it looks plausible")
        return
    off = remote - time.time()
    if abs(off) < 120:
        ok(A, "within %d seconds of internet time (the time service isn't confirming it yet)" % abs(off))
        return
    if ask("The clock is %s %s. Set it from internet time?" % (human_secs(abs(off)), "slow" if off > 0 else "fast")):
        NET.record("note", "set the clock (it was %s %s)" % (human_secs(abs(off)), "slow" if off > 0 else "fast"))
        rc, _ = run(["date", "-u", "-s", "@%d" % int(remote)])
        if rc == 0:
            run(["hwclock", "--systohc"], timeout=15)
            fixed(A, "the clock was %s off; it is right now%s" % (human_secs(abs(off)),
                  "" if svc else " (no time service is installed: install chrony or systemd-timesyncd so it stays right)"))
            return
    problem(A, "the clock is %s off. Certificates, logins and cron jobs misbehave until it is right." % human_secs(abs(off)))


def human_secs(s):
    for n, u in ((86400 * 365, "year"), (86400, "day"), (3600, "hour"), (60, "minute")):
        if s >= n:
            v = int(s // n)
            return "%d %s%s" % (v, u, "s" if v != 1 else "")
    return "%d seconds" % s


def http_time():
    import http.client
    import email.utils
    for host in ("deb.debian.org", "archive.ubuntu.com", "www.cloudflare.com"):
        try:
            c = http.client.HTTPConnection(host, 80, timeout=4)
            c.request("HEAD", "/")
            d = c.getresponse().getheader("Date")
            c.close()
            if d:
                return calendar.timegm(email.utils.parsedate(d))
        except Exception:
            continue
    return None


# ================================================================= 2. DNS
RESOLV = "/etc/resolv.conf"


def nameservers():
    t = read(RESOLV) or ""
    return re.findall(r"^\s*nameserver\s+(\S+)", t, re.M)


def check_dns():
    A = "DNS"
    if sys.platform != "linux":
        return
    if resolves("example.com") or resolves("deb.debian.org"):
        ok(A, "names resolve")
        check_hostname()
        return
    if not internet_ip():
        gw = gateway()
        if not gw:
            problem(A, "this computer has no network route at all (no router configured): check the cable / Wi-Fi first")
        else:
            ok(A, "no internet connection right now, so names can't be checked (not a DNS fault)")
        return
    # the internet works but names don't: DNS really is broken
    link = os.path.realpath(RESOLV) if os.path.islink(RESOLV) else None
    stub = link and "systemd/resolve" in link
    ns = nameservers()
    resolved_installed = unit_loaded("systemd-resolved.service")
    out("  %s: the internet works but names don't resolve. Looking for the cause." % A)
    if (stub or "127.0.0.53" in ns) and resolved_installed and not unit_active("systemd-resolved"):
        if ask("The local name service (systemd-resolved) is stopped. Start it?"):
            if restart_backoff("systemd-resolved", waits=(2, 5), start_only=True):
                NET.record("note", "started systemd-resolved")
                for _ in range(5):
                    if resolves("example.com"):
                        fixed(A, "the local name service had stopped; it is running again")
                        return
                    sleep(1.5)
    if os.path.islink(RESOLV) and not os.path.exists(RESOLV):
        out("    /etc/resolv.conf points to a file that doesn't exist")
    working = None
    known = []
    if which("resolvectl"):
        known = [x for x in re.findall(r"(?<![\w.:])((?:\d{1,3}\.){3}\d{1,3})(?![\w.])", run(["resolvectl", "dns"])[1]) if not x.startswith("127.")]
    for s in list(dict.fromkeys([x for x in ns if not x.startswith("127.")] + known + [x for x in [gateway()] if x] + PUBLIC_DNS)):
        if dns_query(s):
            working = working or []
            working.append(s)
        if working and len(working) >= 2:
            break
    if not working:
        problem(A, "no DNS server answers, not even the public ones. A firewall may be blocking DNS (port 53).")
        return
    if resolved_installed and unit_active("systemd-resolved") and (stub or "127.0.0.53" in ns):
        dropin = "/etc/systemd/resolved.conf.d/90-unbrick-dns.conf"
        if ask("The DNS servers this computer was given don't answer. Use %s instead?" % " and ".join(working)):
            NET.record("cmd", "restarted the local name service", undo=["systemctl", "restart", "systemd-resolved"])
            eid = NET.backup_file(dropin, "added %s (DNS servers that answer)" % dropin)
            os.makedirs(os.path.dirname(dropin), exist_ok=True)
            write_over(dropin, ("# Added by Unbrick because the DNS servers from the network didn't answer.\n"
                                "# Undo: sudo python3 selfhosted.py undo\n[Resolve]\nDNS=%s\nFallbackDNS=%s\n"
                                % (" ".join(working), " ".join(PUBLIC_DNS))).encode())
            run(["systemctl", "restart", "systemd-resolved"])
            sleep(2)
            if resolves("example.com"):
                fixed(A, "names resolve again (using %s)" % " and ".join(working))
            else:
                NET.take_back(eid)
                run(["systemctl", "restart", "systemd-resolved"])
                problem(A, "names still didn't resolve with other DNS servers, so the old settings were put back")
        else:
            problem(A, "the DNS servers in use don't answer; %s would work" % " and ".join(working))
        return
    # plain /etc/resolv.conf (or a broken link)
    why = "it is empty" if not ns else ("its DNS servers (%s) don't answer" % ", ".join(ns))
    if os.path.islink(RESOLV) and not os.path.exists(RESOLV):
        why = "it points to a file that doesn't exist"
    if ask("/etc/resolv.conf is broken (%s). Point it at %s?" % (why, " and ".join(working))):
        eid = NET.backup_file(RESOLV, "rewrote /etc/resolv.conf (%s)" % why)
        keep = [l for l in (read(RESOLV) or "").splitlines() if re.match(r"\s*(search|domain|options)\s", l)]
        body = "# Written by Unbrick because %s.\n# The old file can be put back with: sudo python3 selfhosted.py undo\n" % why
        body += "".join("nameserver %s\n" % s for s in working[:3]) + "".join(l + "\n" for l in keep)
        if os.path.islink(RESOLV) and not os.path.exists(RESOLV):
            os.unlink(RESOLV)           # a dangling link holds no data; its target is recorded in the backup
        write_over(RESOLV, body.encode())
        if resolves("example.com"):
            fixed(A, "names resolve again (using %s)" % " and ".join(working))
            for mgr in ("NetworkManager", "dhcpcd", "resolvconf", "systemd-networkd"):
                if unit_active(mgr):
                    tip("%s may rewrite this file later: set the DNS servers in its own settings too" % mgr)
                    break
        else:
            NET.take_back(eid)
            problem(A, "names still didn't resolve with other DNS servers, so the old /etc/resolv.conf was put back")
    else:
        problem(A, "/etc/resolv.conf is broken: %s" % why)


def check_hostname():
    h = socket.gethostname()
    if not h or resolves(h, 3):
        return
    hosts = read("/etc/hosts") or ""
    if re.search(r"^\s*[0-9a-f.:]+\s+.*\b%s\b" % re.escape(h), hosts, re.M):
        return
    if ask("This computer's own name doesn't resolve (sudo says 'unable to resolve host'). Add it to /etc/hosts?"):
        NET.backup_file("/etc/hosts", "added this computer's name to /etc/hosts")
        old = read("/etc/hosts", binary=True) or b"127.0.0.1\tlocalhost\n"       # as bytes: odd characters in it stay as they are
        write_over("/etc/hosts", old.rstrip(b"\n") + ("\n127.0.1.1\t%s\n" % h).encode())
        fixed("DNS", "this computer's own name resolves again")


# ================================================================= 3. disk space
def mounts():
    seen, res = set(), []
    for l in (read("/proc/mounts") or "").splitlines():
        p = l.split()
        if len(p) < 3:
            continue
        dev, mp, fs = p[0], p[1].replace("\\040", " "), p[2]
        if fs not in ("ext2", "ext3", "ext4", "xfs", "btrfs", "f2fs", "zfs", "jfs", "reiserfs", "vfat", "exfat"):
            continue
        if mp.startswith(("/snap", "/boot/efi")) and mp != "/":
            continue
        if len(p) > 3 and "ro" in p[3].split(","):
            continue                 # read-only: nothing can fill it or be moved off it
        if dev in seen:
            continue
        seen.add(dev)
        res.append(mp)
    return res


def usage(mp):
    try:
        s = os.statvfs(mp)
        total = s.f_blocks * s.f_frsize
        free = s.f_bavail * s.f_frsize
        used = total - s.f_bfree * s.f_frsize
        return total, free, (100.0 * used / (used + free) if used + free else 0)
    except Exception:
        return 0, 0, 0


def check_disk():
    A = "Disk space"
    if sys.platform != "linux":
        return
    full = []
    for mp in mounts():
        total, free, pct = usage(mp)
        if total < 64 * 2**20 or (STICK and mp != "/" and sn.same_fs(mp, STICK)):      # a full Unbrick stick is normal
            continue
        if pct >= 90 or (free < 500 * 2**20 and total > 4 * 2**30):
            full.append((mp, pct, free))
    if not full:
        ok(A, "every disk has room")
        return
    for mp, pct, free in full:
        out("  %s: %s is %d%% full (%s free). Looking for what can safely be moved off it." % (A, mp, pct, mb(free)))
        critical = pct >= 97 or free < 200 * 2**20
        dev = os.stat(mp).st_dev
        before = free
        on_fs = lambda p: os.path.exists(p) and os.stat(p).st_dev == dev   # noqa: E731
        moved = 0
        # (a) old system logs (the journal): keep the newest, move the rest compressed into Quarantine
        target = (100 if critical else 200) * 2**20
        for jdir in ("/var/log/journal",):
            if not on_fs(jdir):
                continue
            files = []
            for f in glob.glob(jdir + "/*/*.journal") + glob.glob(jdir + "/*/*.journal~"):
                try:
                    files.append((os.path.getmtime(f), os.path.getsize(f), f))
                except Exception:
                    pass
            size = sum(x[1] for x in files)
            archived = sorted(x for x in files if "@" in os.path.basename(x[2]) or x[2].endswith("~"))
            if size <= target or not archived:
                continue
            want = size - target
            if not ask("The system log (journal) uses %s. Move its oldest %s into Quarantine, compressed?" % (mb(size), mb(want))):
                problem(A, "the system log (journal) uses %s on %s" % (mb(size), mp))
                continue
            got = 0
            for t, sz, f in archived:
                if got >= want:
                    break
                if NET.squeeze(f, "old system log (journal) moved off a full disk", prefer_off=mp, truncate=False):
                    got += sz
                else:
                    tip("no room for a safe copy of the old system logs: plug in the Unbrick stick and run again")
                    break
            if got:
                moved += got
                fixed(A, "moved %s of old system logs into Quarantine, compressed (journalctl shows newer entries only)" % mb(got))
        # (b) huge log files (system logs and Docker container logs) - never anything that belongs to a database
        limit = (50 if critical else 100) * 2**20
        logs = []
        for root in ("/var/log", "/var/lib/docker/containers", "/opt", "/srv", "/var/www"):
            if not os.path.isdir(root):
                continue
            for d, dirs, files in os.walk(root):
                dirs[:] = [x for x in dirs if not is_db_path(os.path.join(d, x))]
                if d.startswith("/var/log/journal"):
                    continue
                for fn in files:
                    p = os.path.join(d, fn)
                    if root in ("/opt", "/srv", "/var/www") and not looks_like_log(p, fn):
                        continue
                    if root == "/var/lib/docker/containers" and not fn.endswith("-json.log"):
                        continue
                    try:
                        st = os.lstat(p)
                    except Exception:
                        continue
                    used = min(st.st_size, st.st_blocks * 512)      # a sparse file (lastlog) frees nothing
                    if stat.S_ISREG(st.st_mode) and used >= limit and st.st_dev == dev and not is_db_path(p) \
                            and used >= st.st_size // 2 and looks_like_text(p, fn):
                        logs.append((used, p))
        logs.sort(reverse=True)
        for sz, p in logs[:15]:
            rotated = bool(re.search(r"\.(\d+|old|gz|xz|bz2|zst)$|-\d{8}$", p))
            compressed = p.endswith((".gz", ".xz", ".bz2", ".zst"))
            what = "old rotated log" if rotated else "log"
            if not ask("%s is a %s %s. Move %s into Quarantine compressed%s?" % (p, mb(sz), what, "it" if rotated else "its contents",
                                                                               "" if rotated else " and keep the file going empty")):
                problem(A, "%s is %s" % (p, mb(sz)))
                continue
            if compressed:
                q = NET.quarantine(p, "compressed old log moved off a full disk", prefer_off=mp)
                done = q and not sn.same_fs(q, mp)
                if q and not done:
                    NET.take_back(NET.last)            # moving it within the same disk frees nothing
            else:
                done = NET.squeeze(p, "big log moved off a full disk (compressed)", prefer_off=mp, truncate=not rotated)
            if done:
                moved += sz
                fixed(A, "%s (%s) is now compressed in Quarantine%s" % (p, mb(sz), "" if rotated else "; the program keeps writing to the same file"))
            else:
                problem(A, "%s is %s and there is no room for a safe copy: plug in the Unbrick stick and run again" % (p, mb(sz)))
                break
        # (c) deleted files a running program still holds open: the space only comes back when it lets go
        held = deleted_but_open(dev)
        for (pid, unit, name), (sz, files) in sorted(held.items(), key=lambda x: -x[1][0])[:5]:
            if sz < 100 * 2**20:
                continue
            who = unit or name
            restartable = unit and not PROTECTED_UNITS.match(unit) and not NO_RESTART.match(unit) and not any(is_db_path(f) for f in files)
            if restartable and critical:
                if ask("%s still holds %s of deleted files (%s). Restart it to free the space?" % (who, mb(sz), files[0])):
                    run(["systemctl", "restart", unit], timeout=90)
                    NET.record("note", "restarted %s to free deleted files it held open" % unit)
                    sleep(2)
                    if not unit_active(unit):
                        problem(A, "%s was restarted to free %s but isn't running again: sudo systemctl start %s" % (unit, mb(sz), unit))
                        continue
                    fixed(A, "restarted %s, which freed %s of already-deleted files" % (unit, mb(sz)))
                    continue
            problem(A, "%s still holds %s of already-deleted files; restarting it frees that space" % (who, mb(sz)))
            tip("e.g. %s" % (("sudo systemctl restart " + unit) if unit and not NO_RESTART.match(unit) else "close and reopen %s (process ID %s)" % (name, pid)))
        # (d) runaway files: big and recently changed. Shown, never touched.
        for sz, p in runaway_files(mp, dev):
            problem(A, "big and still changing: %s (%s). Check what writes it before deleting anything." % (p, mb(sz)))
        # (e) easy wins the person can choose
        apt_cache = dir_size("/var/cache/apt/archives") if on_fs("/var/cache/apt/archives") else 0
        if apt_cache > 300 * 2**20:
            tip("downloaded update packages use %s: 'sudo apt-get clean' frees them (they can be downloaded again)" % mb(apt_cache))
        if which("docker") and on_fs("/var/lib/docker"):
            rc, o = run(["docker", "system", "df", "--format", "{{.Type}}\t{{.Reclaimable}}"], timeout=30)
            for l in o.splitlines():
                if l.startswith("Images") and re.search(r"[0-9.]+\s*GB", l):
                    tip("unused Docker images could free %s: 'docker image prune' (keeps everything in use)" % l.split("\t")[1])
        t2, free2, pct2 = usage(mp)
        if free2 > before + 10 * 2**20:
            out("  %s: %s now has %s free (was %s)" % (A, mp, mb(free2), mb(before)))
        if pct2 >= 95:
            problem(A, "%s is still %d%% full" % (mp, pct2))


LOG_NAME = re.compile(r"\.(log|out|err)(\.\d+)?(\.(gz|xz|bz2|zst))?$|\.log[.-]\d{8}(\.(gz|xz|bz2|zst))?$|^(catalina|nohup)\.out", re.I)
NOT_LOG = re.compile(r"\.(mp4|mkv|mov|avi|m4v|webm|mp3|flac|m4a|wav|ogg|jpe?g|png|gif|heic|webp|tiff?|raw|cr2|nef|pdf|docx?|xlsx?|pptx?|"
                     r"odt|ods|zip|7z|rar|tar|tgz|iso|img|qcow2|vmdk|vdi|bak|dump|sql|bin|exe|dmg|apk|pst|ost|mbox|kdbx)$", re.I)


def looks_like_log(p, fn):
    """In app and web folders only files named like logs count (a video in a folder called 'logs' is not a log)."""
    return bool(LOG_NAME.search(fn)) or (bool(re.search(r"/logs?/", p)) and not NOT_LOG.search(fn) and looks_like_text(p, fn))


def looks_like_text(p, fn):
    """Logs are text (or compressed text). Anything with zero bytes near its start is some other kind of file."""
    if fn.endswith((".gz", ".xz", ".bz2", ".zst")) or "/var/log/journal" in p:
        return True
    if NOT_LOG.search(fn) and not LOG_NAME.search(fn):
        return False
    if fn in ("wtmp", "btmp", "lastlog", "faillog") or fn.startswith(("wtmp", "btmp")):
        return True                       # binary login records: real logs, safe to move compressed
    try:
        with open(p, "rb") as f:
            head = f.read(8192)
        return b"\0" not in head
    except Exception:
        return False


def dir_size(d):
    t = 0
    for r, ds, fs in os.walk(d):
        for f in fs:
            try:
                t += os.lstat(os.path.join(r, f)).st_size
            except Exception:
                pass
    return t


def unit_of_pid(pid):
    c = read("/proc/%s/cgroup" % pid) or ""
    m = re.search(r"/([^/\s]+\.service)", c)
    return m.group(1) if m else None


def deleted_but_open(dev):
    res = {}
    for fd in glob.glob("/proc/[0-9]*/fd/*"):
        try:
            l = os.readlink(fd)
            if not l.endswith(" (deleted)") or not l.startswith("/"):
                continue
            st = os.stat(fd)
            if st.st_dev != dev or not stat.S_ISREG(st.st_mode) or st.st_size == 0 or st.st_nlink > 0:
                continue
            pid = fd.split("/")[2]
            name = (read("/proc/%s/comm" % pid) or "?").strip()
            k = (pid, unit_of_pid(pid), name)
            sz, files = res.get(k, (0, []))
            res[k] = (sz + st.st_size, files + [l[:-10]])
        except Exception:
            continue
    return res


def runaway_files(mp, dev, budget=40):
    t0, big = time.time(), []
    lim = 500 * 2**20
    skip = ("/proc", "/sys", "/dev", "/run", "/snap", "/var/lib/docker/overlay2", "/var/lib/containers/storage/overlay") + DB_DIRS
    for d, dirs, files in os.walk(mp):
        if time.time() - t0 > budget:
            break
        dirs[:] = [x for x in dirs if not os.path.join(d, x).startswith(skip)]
        for fn in files:
            p = os.path.join(d, fn)
            try:
                st = os.lstat(p)
            except Exception:
                continue
            if st.st_dev == dev and stat.S_ISREG(st.st_mode) and st.st_size >= lim and time.time() - st.st_mtime < 3 * 86400 \
                    and not is_db_path(p) and not p.startswith("/var/log/journal"):
                big.append((st.st_size, p))
    return sorted(big, reverse=True)[:5]


# ================================================================= 4. web server configuration
WEBS = [
    dict(key="nginx", name="nginx", procs=["nginx"], bins=["nginx"], units=["nginx"], roots=["/etc/nginx"], main=["nginx.conf"]),
    dict(key="apache", name="Apache", procs=["apache2", "httpd"], bins=["apache2ctl", "apachectl", "httpd"], units=["apache2", "httpd"],
         roots=["/etc/apache2", "/etc/httpd"], main=["apache2.conf", "httpd.conf"]),
    dict(key="caddy", name="Caddy", procs=["caddy"], bins=["caddy"], units=["caddy"], roots=["/etc/caddy"], main=["Caddyfile"]),
]


def web_installed():
    res = []
    for w in WEBS:
        b = next((which(x) for x in w["bins"] if which(x)), None)
        if not b:
            continue
        unit = next((u for u in w["units"] if unit_loaded(u + ".service")), None) if systemd() else None
        if unit and not unit_wanted(unit):
            continue                     # installed but switched off on purpose
        root = next((r for r in w["roots"] if os.path.isdir(r)), None)
        if not root:
            continue
        res.append(dict(w, bin=b, unit=unit, root=root))
    return res


def web_test(w):
    if w["key"] == "caddy":
        cf = os.path.join(w["root"], "Caddyfile")
        if not os.path.exists(cf):
            return 0, ""
        return run([w["bin"], "validate", "--config", cf, "--adapter", "caddyfile"], timeout=60)
    return run([w["bin"], "-t"], timeout=60)


def web_error_line(text):
    for l in text.splitlines():
        if re.search(r"emerg|error|Syntax error|AH0\d+|invalid|unknown|unexpected", l, re.I) and "test failed" not in l:
            l = re.sub(r"^(nginx: )?(\d{4}/\d\d/\d\d \d\d:\d\d:\d\d )?\[emerg\]\s*(\d+#\d+: )?", "", l.strip())
            l = re.sub(r"^\{.*\"msg\":\"(.*?)\".*$", r"\1", l)
            return l[:200]
    return (text.strip().splitlines() or ["(no detail)"])[-1][:200]


def web_locate(text, w):
    """The config file the error is in. For errors about a missing file (a certificate, an include) it is the
    config file that names that path."""
    # a site whose file was deleted (the sites-enabled link points nowhere): that link is the broken part,
    # not the main config that includes it
    m = re.search(r'open\(\) "(/[^"]+)" failed \(2:', text)
    if m and os.path.islink(m.group(1)) and not os.path.exists(m.group(1)) and m.group(1).startswith(w["root"]):
        return m.group(1)
    pats = [(r" in (/[^\s:\"]+):(\d+)", 1), (r" in (/[^\":]+?):(\d+)\s*$", 1), (r"line (\d+) of (/[^:]+?):?\s*$", 2),
            (r"line (\d+) of (/[^\s:]+)", 2), (r"(/[^\s:\"',]+):(\d+)", 1)]
    for pat, g in pats:
        m = re.search(pat, text, re.M)
        if m and not m.group(g).endswith((".pem", ".crt", ".key")) and os.path.lexists(m.group(g)):
            return m.group(g)
    m = re.search(r'(?:open\(\) |load certificate(?: key)? |Could not open configuration file |SSLCertificate\w* \S+ )"?(/[^"\s:]+)"?', text)
    if m:
        missing = m.group(1)
        for d, ds, fs in os.walk(w["root"]):
            for fn in fs:
                p = os.path.join(d, fn)
                t = read(p, limit=2**20) or ""
                if missing in t and p != missing:
                    return p
        return missing if missing.startswith(w["root"]) else None
    return None


SNAPROOT = os.path.join(sn.STATE, "snapshots")
SKIP_SNAP = re.compile(r"\.(key|pem|crt|p12|pfx|der)$|/ssl/private/", re.I)


def snapshot_web(w):
    """Keep a copy of a configuration that passes its test, so a later break can be rolled back to it."""
    files = {}
    for d, ds, fs in os.walk(w["root"]):
        for fn in fs:
            p = os.path.join(d, fn)
            if os.path.islink(p) or SKIP_SNAP.search(p):
                continue
            try:
                if os.path.getsize(p) > 2 * 2**20:
                    continue
                files[p] = read(p, binary=True)
            except Exception:
                continue
    h = hashlib.sha256(b"".join(k.encode() + (v or b"") for k, v in sorted(files.items()))).hexdigest()
    base = os.path.join(SNAPROOT, w["key"])
    prev = sorted(glob.glob(base + "/*"))
    if prev and read(os.path.join(prev[-1], ".hash")) == h:
        return
    if free_bytes(sn.STATE if os.path.isdir(sn.STATE) else "/var") < 100 * 2**20:
        return
    d = os.path.join(base, time.strftime("%Y%m%d-%H%M%S"))
    for p, data in files.items():
        q = d + p
        os.makedirs(os.path.dirname(q), exist_ok=True)
        with open(q, "wb") as f:
            f.write(data or b"")
    with open(os.path.join(d, ".hash"), "w") as f:
        f.write(h)
    os.chmod(sn.STATE, 0o700)
    for old in prev[:-9]:              # our own copies: keep the newest 10
        shutil.rmtree(old, ignore_errors=True)


def config_candidates(path, key):
    """Earlier versions of one config file, best first: our snapshots, etckeeper, editor/package backups."""
    cur = read(path, binary=True)
    seen = {hashlib.sha256(cur).hexdigest()} if cur is not None else set()
    res = []

    def add(label, data):
        if data is None:
            return
        h = hashlib.sha256(data).hexdigest()
        if h not in seen:
            seen.add(h)
            res.append((label, data))
    for d in sorted(glob.glob(os.path.join(SNAPROOT, key, "*")), reverse=True):
        when = os.path.basename(d)
        add("the copy Unbrick saved on %s-%s-%s when it last worked" % (when[:4], when[4:6], when[6:8]), read(d + path, binary=True))
    if path.startswith("/etc/") and os.path.isdir("/etc/.git") and which("git"):
        rel = path[5:]
        rc, o = run(["git", "-C", "/etc", "log", "--format=%H %ct", "-n", "8", "--", rel])
        for l in o.splitlines()[:8] if rc == 0 else []:
            c, t = l.split()
            rc2, data = run(["git", "-C", "/etc", "show", "%s:%s" % (c, rel)], binary=True)
            if rc2 == 0:
                add("the etckeeper copy from %s" % time.strftime("%Y-%m-%d", time.localtime(int(t))), data)
    extra = []
    for suf in ("~", ".bak", ".orig", ".save", ".old", ".backup", ".bk", ".dpkg-old", ".ucf-old", ".rpmsave"):
        extra += glob.glob(glob.escape(path) + suf)
    extra += [p for p in glob.glob(glob.escape(path) + ".*") if re.search(r"\.(bak|backup|old)[-.]?\w*$|\.\d{8}", p)]
    for p in sorted(set(extra), key=lambda p: -os.path.getmtime(p)):
        add("the backup copy %s" % os.path.basename(p), read(p, binary=True))
    for suf in (".dpkg-dist", ".ucf-dist", ".rpmnew"):
        if os.path.exists(path + suf):
            add("the package's original version (%s)" % os.path.basename(path + suf), read(path + suf, binary=True))
    return res


def web_reload(w):
    if not w.get("unit"):
        return True
    u = w["unit"]
    if unit_active(u):
        rc, _ = run(["systemctl", "reload", u], timeout=60)
        if rc != 0:
            run(["systemctl", "restart", u], timeout=60)
        sleep(1)
        return unit_active(u)
    return restart_backoff(u, waits=(2, 6), start_only=True)


def check_web():
    for w in web_installed():
        A = w["name"]
        rc, o = web_test(w)
        if rc == 0:
            try:
                if MODE != "scan":
                    snapshot_web(w)
            except Exception as ex:
                log("snapshot failed", repr(ex))
            if w.get("unit") and not unit_active(w["unit"]):
                fix_web_down(w)
            else:
                ok(A, "configuration is valid" + (" and it is running" if w.get("unit") else ""))
            continue
        out("  %s: the configuration has an error: %s" % (A, web_error_line(o)))
        if MODE == "scan":
            f = web_locate(o, w)
            c = config_candidates(os.path.realpath(f), w["key"]) if f and os.path.exists(f) else []
            problem(A, "configuration error in %s%s" % (f or "an unknown file",
                    "; an earlier copy exists (%s), the automatic fix will try it" % c[0][0] if c else ""))
            continue
        if fix_web_config(w, o):
            if web_reload(w):
                fixed(A, "running again with the repaired configuration")
            else:
                problem(A, "the configuration is valid now but %s won't start: %s" % (A, last_lines(journal(w["unit"]), 1)))
        else:
            problem(A, "configuration error still there: %s" % web_error_line(web_test(w)[1]))
            tip("check it yourself with: sudo %s" % ("caddy validate --config /etc/caddy/Caddyfile" if w["key"] == "caddy" else w["bin"] + " -t"))


def fix_web_config(w, o):
    A = w["name"]
    trail = []
    # still serving visitors with the settings it loaded earlier: a guess that reloads it could take a working site down
    live = bool(w.get("unit") and unit_active(w["unit"]))
    for _round in range(5):
        f = web_locate(o, w)
        if not f:
            break
        real = os.path.realpath(f)
        cands = config_candidates(real, w["key"]) if os.path.exists(real) or os.path.islink(f) else []
        if not cands and not os.path.exists(real):
            # a site file that is gone (dangling link in sites-enabled): earlier copies by name
            cands = config_candidates(real, w["key"])
        if live:
            cands = [c for c in cands if not c[0].startswith(("the backup copy", "the package's"))]
        orig = read(real, binary=True)
        progressed = False
        if cands and ask("Put back the last working copy of %s?" % real):
            eid = NET.backup_file(real, "rolled back %s (its config error stopped %s)" % (real, A))
            for label, data in cands:
                os.makedirs(os.path.dirname(real), exist_ok=True)
                write_over(real, data)
                rc, o2 = web_test(w)
                if rc == 0:
                    fixed(A, "%s had an error; put back %s. The broken version is kept for undo." % (real, label))
                    keep_broken(real, orig)
                    return True
                f2 = web_locate(o2, w)
                if f2 and os.path.realpath(f2) != real:
                    out("    %s is fine now (%s); the next error is in %s" % (real, label, f2))
                    keep_broken(real, orig)
                    trail.append(eid)
                    o, progressed = o2, True
                    break
            if not progressed:
                if orig is None:
                    os.unlink(real)
                else:
                    write_over(real, orig)
                NET.cancel(eid)
        if progressed:
            continue
        # last resort for one site's file: switch just that site off so every other site comes back
        top = os.path.basename(f) in w["main"] or os.path.dirname(f) == w["root"]
        if live and not trail:
            tip("%s is still running with its earlier settings, so it was left alone. Fix this before the next restart." % A)
        if not top and not live and re.search(r"/(sites-enabled|conf\.d|conf-enabled|sites\.d|vhosts?\.d|http\.d)/", f):
            if ask("No earlier working copy of %s. Switch that one site off so the others work again?" % f):
                q = NET.quarantine(f, "switched off a site whose config is broken (no earlier working copy)")
                if q:
                    rc, o2 = web_test(w)
                    if rc == 0:
                        fixed(A, "switched off %s (its config is broken and there was no earlier copy); every other site works. "
                                 "It is in Quarantine; fix it and put it back, or undo." % f)
                        return True
                    if web_locate(o2, w) and os.path.realpath(web_locate(o2, w)) != real:
                        trail.append(NET.last)
                        o = o2
                        continue
                    NET.take_back(NET.last)
            break
        break
    for eid in reversed(trail):        # still not valid: take back every partial change, leave it as it was
        NET.take_back(eid)
    return False


def keep_broken(real, data):
    """Also keep the broken version next to the backups so the person can compare."""
    if data is None:
        return
    try:
        q = NET.quarantine_dir(len(data))
        if q:
            p = os.path.join(q, real.lstrip("/") + ".broken")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as fh:
                fh.write(data)
            NET._restore_note(q, "%s.broken  is the version that failed the test (for comparing; undo puts it back)" % real)
    except Exception:
        pass


def fix_web_down(w):
    A, u = w["name"], w["unit"]
    j = journal(u, 30)
    why = explain(j)
    if "port" in (why or ""):
        for port in ("80", "443"):
            n, pid = port_owner(port)
            if n and n not in w["procs"]:
                problem(A, "can't start: port %s is taken by %s (process %s)" % (port, n, pid))
                return
    if ask("%s is stopped although its configuration is valid. Start it?" % A):
        if restart_backoff(u, waits=(2, 6), start_only=True):
            NET.record("note", "started %s" % A)
            fixed(A, "it was stopped; it is running again")
            return
    problem(A, "not running%s" % (": " + why if why else ""))
    for l in last_lines(j, 2):
        tip("its last message: " + l)


# ================================================================= 5. TLS certificates
def cert_expiry(path):
    try:
        import ssl
        d = ssl._ssl._test_decode_cert(path)
        return ssl.cert_time_to_seconds(d["notAfter"])
    except Exception:
        pass
    rc, o = run(["openssl", "x509", "-enddate", "-noout", "-in", path])
    m = re.search(r"notAfter=(.+)", o)
    if rc == 0 and m:
        try:
            return calendar.timegm(time.strptime(re.sub(r"\s+", " ", m.group(1).strip()), "%b %d %H:%M:%S %Y %Z"))
        except Exception:
            return None
    return None


def cert_window(path):
    """Days before the end when a certificate counts as nearly expired. Short-lived ones (Caddy's own last 12 hours,
    Let's Encrypt's short kind 6 days) are renewed late on purpose."""
    try:
        import ssl
        d = ssl._ssl._test_decode_cert(path)
        return min(14.0, (ssl.cert_time_to_seconds(d["notAfter"]) - ssl.cert_time_to_seconds(d["notBefore"])) / 86400.0 / 6)
    except Exception:
        return 14.0


def find_certs():
    certs = {}   # realpath -> dict(path, tool, name, home)

    def add(p, tool, name, home=None, user=None):
        if os.path.exists(p):
            certs.setdefault(os.path.realpath(p), dict(path=p, tool=tool, name=name, home=home, user=user))
    for p in glob.glob("/etc/letsencrypt/live/*/cert.pem"):
        add(p, "certbot", os.path.basename(os.path.dirname(p)))
    for home in glob.glob("/root/.acme.sh") + glob.glob("/home/*/.acme.sh"):
        for p in glob.glob(home + "/*/*.cer"):
            b = os.path.basename(p)
            if b in ("ca.cer", "fullchain.cer"):
                continue
            add(p, "acme.sh", os.path.basename(os.path.dirname(p)).replace("_ecc", ""), home, owner_of(home))
    for w in web_installed():
        for d, ds, fs in os.walk(w["root"]):
            for fn in fs:
                t = read(os.path.join(d, fn), limit=2**20) or ""
                for m in re.finditer(r"^\s*(?:ssl_certificate|SSLCertificateFile)\s+\"?([^;\s\"]+)", t, re.M):
                    p = m.group(1)
                    if p.startswith("/") and "$" not in p:
                        lm = re.match(r"/etc/letsencrypt/live/([^/]+)/", p)
                        add(p, "certbot" if lm else "manual", lm.group(1) if lm else p)
    for p in glob.glob("/var/lib/caddy/.local/share/caddy/certificates/*/*/*.crt"):
        add(p, "caddy", os.path.basename(os.path.dirname(p)))
    return certs


def check_tls():
    A = "Certificates"
    certs = find_certs()
    check_renewal_timers(certs)
    if not certs:
        return
    now, bad = time.time(), 0
    done_names = set()
    for real, c in sorted(certs.items()):
        exp = cert_expiry(real)
        if exp is None:
            continue
        days = (exp - now) / 86400
        label = "%s (%s)" % (c["name"], c["path"]) if c["tool"] != "manual" else c["path"]
        if days >= cert_window(real):
            continue
        bad += 1
        state = "EXPIRED %d day(s) ago" % -days if days < 0 else "expires in %d day(s)" % days
        if (c["tool"], c["name"]) in done_names:
            continue
        done_names.add((c["tool"], c["name"]))
        if c["tool"] == "manual":
            problem(A, "%s %s. It isn't renewed by certbot or acme.sh, so it has to be replaced by hand." % (label, state))
            continue
        if not internet_ip():
            problem(A, "%s %s. Renewing needs the internet, which isn't reachable now." % (label, state))
            continue
        if not ask("Certificate %s %s. Renew it now?" % (label, state)):
            problem(A, "%s %s" % (label, state))
            continue
        if c["tool"] == "certbot":
            rc, o = run([which("certbot") or "certbot", "renew", "--cert-name", c["name"], "--non-interactive",
                         "--no-random-sleep-on-renew"], timeout=300)
        elif c["tool"] == "acme.sh":
            sh = os.path.join(c["home"], "acme.sh")
            rc, o = run([sh, "--home", c["home"], "--cron"], timeout=300, user=c.get("user"))
        else:   # caddy renews by itself; a restart unsticks it
            rc, o = run(["systemctl", "restart", "caddy"], timeout=90)
            sleep(20)
        new = cert_expiry(real) or exp
        if new > exp + 86400:
            NET.record("note", "renewed certificate %s" % c["name"])
            fixed(A, "%s renewed; valid until %s" % (label, time.strftime("%d %b %Y", time.gmtime(new))))
            for w in web_installed():
                web_reload(w)
        else:
            problem(A, "%s %s and renewing it failed: %s" % (label, state, renew_reason(o)))
    if not bad:
        ok(A, "%d certificate(s), none about to expire" % len(certs))


def renew_reason(o):
    for pat, why in [
        (r"Timeout during connect|Connection refused|Fetching http://.* Timeout",
         "Let's Encrypt couldn't reach this server on port 80 from the internet (router port forwarding or firewall)"),
        (r"NXDOMAIN|DNS problem|no valid A records", "the domain name no longer points to this server (check its DNS records)"),
        (r"too many|rateLimited|rate limit", "Let's Encrypt's limit on renewals was hit; it works again after a few days"),
        (r"unauthorized|Invalid response|403", "the check file couldn't be served (a web server rule or redirect blocks /.well-known/acme-challenge/)"),
        (r"Could not bind|Address already in use|Problem binding", "port 80 is in use by the web server; use the web server plugin instead of standalone"),
        (r"another instance of Certbot", "another certbot is already running; try again in a few minutes"),
        (r"certificate .* not yet due|not due for renewal", "certbot thinks it isn't due yet (check the clock)"),
    ]:
        if re.search(pat, o or "", re.I):
            return why
    m = re.search(r"with error: (.+)", o or "")
    if m:
        return "certbot says: " + m.group(1).strip()[:160]
    l = [x for x in last_lines(o, 6) if not re.search(r"Ask for help|logfile|re-run Certbot|^-+$", x)]
    return l[-1] if l else "no reason given (see /var/log/letsencrypt/letsencrypt.log)"


def check_renewal_timers(certs):
    A = "Certificates"
    tools = {c["tool"] for c in certs.values()}
    cb = which("certbot")
    if cb and glob.glob("/etc/letsencrypt/renewal/*.conf") and systemd():
        timers = [t for t in ("certbot.timer", "snap.certbot.renew.timer", "unbrick-certbot-renew.timer") if unit_loaded(t)]
        # a cron line counts only if it really runs here (Debian's /etc/cron.d/certbot steps aside when systemd is running)
        cron = any(re.search(r"certbot.*renew", l) and "/run/systemd/system" not in l and not l.lstrip().startswith("#")
                   for f in glob.glob("/etc/cron.d/*") + ["/etc/crontab"] + glob.glob("/var/spool/cron/crontabs/*") + glob.glob("/var/spool/cron/*")
                   if os.path.isfile(f) for l in (read(f) or "").splitlines())
        working = [t for t in timers if unit_active(t)]
        if not working and not cron:
            if timers:
                t = timers[0]
                p = uprops(t, "UnitFileState")
                if ask("Automatic certificate renewal (%s) is switched off. Switch it on?" % t):
                    run(["systemctl", "enable", "--now", t])
                    was_on = p.get("UnitFileState") == "enabled"
                    NET.record("cmd", "switched on %s" % t, undo=["systemctl", "stop", t] if was_on else ["systemctl", "disable", "--now", t])
                    fixed(A, "automatic renewal was off; %s is on again" % t)
                else:
                    problem(A, "automatic certificate renewal is off")
            elif ask("Nothing renews the certificates automatically. Add a twice-daily renewal timer?"):
                svc, tim = "/etc/systemd/system/unbrick-certbot-renew.service", "/etc/systemd/system/unbrick-certbot-renew.timer"
                NET.record("cmd", "switched on the Unbrick renewal timer", undo=["systemctl", "disable", "--now", "unbrick-certbot-renew.timer"])
                NET.backup_file(svc, "added " + svc)
                NET.backup_file(tim, "added " + tim)
                write_over(svc, ("[Unit]\nDescription=Renew Let's Encrypt certificates (added by Unbrick)\n\n[Service]\nType=oneshot\n"
                                 "ExecStart=%s renew --quiet\n" % cb).encode())
                write_over(tim, b"[Unit]\nDescription=Renew certificates twice a day (added by Unbrick)\n\n[Timer]\n"
                                b"OnCalendar=*-*-* 03,15:17\nRandomizedDelaySec=1h\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n")
                run(["systemctl", "daemon-reload"])
                run(["systemctl", "enable", "--now", "unbrick-certbot-renew.timer"])
                fixed(A, "added a timer that renews certificates twice a day")
            else:
                problem(A, "nothing renews the certificates automatically")
    if "acme.sh" in tools:
        for c in certs.values():
            if c["tool"] != "acme.sh":
                continue
            rc, o = run(["crontab", "-l", "-u", c.get("user") or "root"])
            if "acme.sh" not in o:
                if ask("acme.sh's renewal job is missing for %s. Put it back?" % c["home"]):
                    sh = os.path.join(c["home"], "acme.sh")
                    rc, _ = run([sh, "--home", c["home"], "--install-cronjob"], user=c.get("user"))
                    if rc == 0:
                        NET.record("cmd", "put back acme.sh's renewal job", undo=[sh, "--home", c["home"], "--uninstall-cronjob"], user=c.get("user"))
                        fixed(A, "acme.sh's daily renewal job was missing; it is back")
                    else:
                        problem(A, "acme.sh's renewal job is missing and couldn't be put back")
                else:
                    problem(A, "acme.sh's renewal job is missing")
            break


# ================================================================= 6. containers
IMAGES = os.path.join(sn.STATE, "images.json")


def engines():
    res = []
    for e in ("docker", "podman"):
        if which(e):
            rc, _ = run([e, "info", "--format", "{{.ID}}"], timeout=20)
            if rc == 0:
                res.append(e)
    return res


def containers(eng):
    rc, o = run([eng, "ps", "-aq", "--no-trunc"], timeout=30)
    ids = o.split()
    if rc != 0 or not ids:
        return []
    rc, o = run([eng, "inspect"] + ids, timeout=60)
    try:
        return json.loads(o)
    except Exception:
        return []


def cname(c):
    return (c.get("Name") or "?").lstrip("/")


def clabels(c):
    return (c.get("Config") or {}).get("Labels") or {}


def ckey(c):
    L = clabels(c)
    if L.get("com.docker.compose.project"):
        return "compose:%s/%s" % (L["com.docker.compose.project"], L.get("com.docker.compose.service"))
    return "name:" + cname(c)


def tsecs(s):
    try:
        s = re.sub(r"\.\d+", "", s or "")
        s = re.sub(r"Z$", "+00:00", s)
        s = re.sub(r"([+-]\d\d):(\d\d)$", r"\1\2", s)
        return calendar.timegm(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")) - (
            (int(s[-5:-2]) * 3600 + int(s[-5] + s[-2:]) * 60) if re.search(r"[+-]\d{4}$", s) else 0)
    except Exception:
        return 0


def looping(c):
    st = c.get("State") or {}
    if st.get("Restarting"):
        return True
    rcount = c.get("RestartCount") or 0
    # 137 and 143 are how a container ends when someone stops it: leave it stopped (unless it ran out of memory)
    if st.get("Status") == "exited" and rcount >= 3 and (st.get("ExitCode") not in (0, 137, 143) or st.get("OOMKilled")):
        return True
    if st.get("Running") and rcount >= 5 and time.time() - tsecs(st.get("StartedAt")) < 120:
        return True
    return False


def load_images():
    try:
        return json.loads(read(IMAGES) or "{}")
    except Exception:
        return {}


def remember_healthy(eng, cs, db):
    changed = False
    for c in cs:
        st = c.get("State") or {}
        if not st.get("Running") or st.get("Restarting") or looping(c):
            continue
        if time.time() - tsecs(st.get("StartedAt")) < HEALTHY_SECS:
            continue
        k, img = eng + "|" + ckey(c), c.get("Image")
        e = db.get(k) or {}
        if e.get("id") != img:
            hist = [x for x in (e.get("older") or []) if x != img]
            if e.get("id"):
                hist = [e["id"]] + hist
            db[k] = dict(id=img, ref=(c.get("Config") or {}).get("Image"), seen=int(time.time()), older=hist[:3])
            changed = True
    if changed and MODE != "scan":
        try:
            os.makedirs(sn.STATE, exist_ok=True)
            write_over(IMAGES, json.dumps(db, indent=1).encode())
        except Exception:
            pass


def image_exists(eng, iid):
    return run([eng, "image", "inspect", "--format", "{{.Id}}", iid], timeout=20)[0] == 0


def previous_image(eng, c, db):
    cur = c.get("Image")
    e = db.get(eng + "|" + ckey(c)) or {}
    for iid in [e.get("id")] + list(e.get("older") or []):
        if iid and iid != cur and image_exists(eng, iid):
            return iid, "the image it ran happily on before (%s)" % time.strftime("%d %b", time.localtime(e.get("seen", 0)))
    # no record: an older local image of the same repository
    ref = (c.get("Config") or {}).get("Image") or ""
    repo = re.sub(r"(@sha256:.*|:[^/:]+)$", "", ref)
    rc, o = run([eng, "image", "ls", "-a", "--no-trunc", "--format", "{{.ID}}"], timeout=30)
    ids = list(dict.fromkeys(o.split()))
    if not ids:
        return None, None
    rc, o = run([eng, "image", "inspect"] + ids, timeout=60)
    try:
        imgs = json.loads(o)
    except Exception:
        return None, None
    curc = next((tsecs(i.get("Created")) for i in imgs if i.get("Id") == cur), 0)
    best = None
    for i in imgs:
        # only an untagged image that came from the same repository: what this tag pointed to before the update.
        # An image that still has a tag of its own (myapp:1 when myapp:2 crashes, a database's older major
        # version, or one kept as ...:unbrick-crashing-...) is a different version line, never picked by itself.
        if [t for t in (i.get("RepoTags") or []) if not t.startswith("<none>")]:
            continue
        names = [re.sub(r"(@sha256:.*|:[^/:]+)$", "", x) for x in (i.get("RepoDigests") or [])]
        if i.get("Id") != cur and repo and (repo in names or "docker.io/library/" + repo in names) and 0 < tsecs(i.get("Created")) < curc:
            if not best or tsecs(i.get("Created")) > tsecs(best.get("Created")):
                best = i
    if best:
        return best["Id"], "the %s image it used before the update, still on this computer (from %s)" % (ref, (best.get("Created") or "")[:10])
    return None, None


def compose_cmd(eng):
    if eng == "docker" and run(["docker", "compose", "version"], timeout=15)[0] == 0:
        return ["docker", "compose"]
    if eng == "docker" and which("docker-compose"):
        return ["docker-compose"]
    if eng == "podman" and which("podman-compose"):
        return ["podman-compose"]
    return None


def compose_args(c):
    L = clabels(c)
    wd = L.get("com.docker.compose.project.working_dir")
    files = [f for f in (L.get("com.docker.compose.project.config_files") or "").split(",") if f]
    if not wd or not files or not all(os.path.exists(f if f.startswith("/") else os.path.join(wd, f)) for f in files):
        return None
    a = ["-p", L["com.docker.compose.project"], "--project-directory", wd]
    for f in files:
        a += ["-f", f]
    return a


def stable(eng, cid, secs=20):
    sleep(secs)
    rc, o = run([eng, "inspect", "--format", "{{.State.Running}} {{.State.Restarting}} {{.RestartCount}}", cid])
    a = o.split()
    if rc != 0 or len(a) < 3:
        return False
    r0 = a[2]
    if a[0] != "true" or a[1] == "true":
        return False
    sleep(max(5, secs / 2))
    rc, o = run([eng, "inspect", "--format", "{{.State.Running}} {{.State.Restarting}} {{.RestartCount}}", cid])
    a = o.split()
    return rc == 0 and len(a) >= 3 and a[0] == "true" and a[1] != "true" and a[2] == r0


def current_id(eng, c):
    """After compose recreates a container its ID changes: find it again by compose labels or name."""
    L = clabels(c)
    if L.get("com.docker.compose.project"):
        rc, o = run([eng, "ps", "-aq", "--no-trunc", "--filter", "label=com.docker.compose.project=%s" % L["com.docker.compose.project"],
                     "--filter", "label=com.docker.compose.service=%s" % L.get("com.docker.compose.service")])
    else:
        rc, o = run([eng, "ps", "-aq", "--no-trunc", "--filter", "name=^/?%s$" % re.escape(cname(c))])
    ids = o.split()
    return ids[0] if ids else c["Id"]


def check_containers():
    A = "Containers"
    for eng in engines():
        cs = containers(eng)
        db = load_images()
        remember_healthy(eng, cs, db)
        if not cs:
            continue
        handled_projects = set()
        loops = [c for c in cs if looping(c)]
        for c in loops:
            n = cname(c)
            rc, logs = run([eng, "logs", "--tail", "40", c["Id"]], timeout=30)
            st = c.get("State") or {}
            why = "it ran out of memory" if st.get("OOMKilled") else explain(logs)
            out("  %s: %s keeps crashing and restarting (%d restarts)%s" % (A, n, c.get("RestartCount") or 0, ": " + why if why else ""))
            for l in last_lines(logs, 2):
                tip("its last message: " + l)
            if MODE == "scan":
                problem(A, "%s is in a restart loop" % n)
                continue
            if not ask("Restart %s with pauses in between, and go back to its previous image if it still crashes?" % n):
                problem(A, "%s is in a restart loop" % n)
                continue
            good = False
            for w in (5, 15, 30):
                run([eng, "restart", c["Id"]], timeout=90)
                if stable(eng, c["Id"], w):
                    good = True
                    break
            if good:
                NET.record("note", "restarted container %s" % n)
                fixed(A, "%s was stuck restarting; after a clean restart it stays up" % n)
                continue
            # image rollback
            prev, label = previous_image(eng, c, db)
            ref = (c.get("Config") or {}).get("Image") or ""
            cargs = compose_args(c)
            cc = compose_cmd(eng) if cargs else None
            if not prev:
                problem(A, "%s keeps crashing and there is no earlier image of it on this computer to go back to" % n)
                continue
            if "@sha256:" in ref or not ref:
                problem(A, "%s keeps crashing; an earlier image is here (%s) but the container is pinned to an exact digest" % (n, prev[:19]))
                continue
            if not cc:
                problem(A, "%s keeps crashing. Its earlier image is still here: %s (%s). Re-create the container with it." % (n, prev[7:19], label))
                tip("for example: docker tag %s %s, then re-create the container the way you first started it" % (prev[7:19], ref))
                continue
            svc = clabels(c).get("com.docker.compose.service")
            if not ask("Go back to %s for %s?" % (label, n)):
                problem(A, "%s keeps crashing" % n)
                continue
            stamp = time.strftime("%Y%m%d%H%M%S")
            repo = re.sub(r":[^/:]+$", "", ref)
            run([eng, "tag", c["Image"], "%s:unbrick-crashing-%s" % (repo, stamp)])       # keep the new one, by name
            up = cc + cargs + ["up", "-d", "--no-build", "--no-deps", svc]         # never re-create the database beside it
            tag_id = NET.record("dockertag", "went back to the previous image for %s" % n, engine=eng, ref=ref, image_id=c["Image"],
                       after=[up], cwd=clabels(c).get("com.docker.compose.project.working_dir"))
            run([eng, "tag", prev, ref])
            rc, o = run(up, timeout=300, cwd=clabels(c).get("com.docker.compose.project.working_dir"))
            nid = current_id(eng, c)
            if stable(eng, nid, 20):
                handled_projects.add(clabels(c).get("com.docker.compose.project"))
                fixed(A, "%s crashed on its new image; it is back on %s and stays up. The new image is kept as %s:unbrick-crashing-%s."
                      % (n, label, repo, stamp))
            else:
                NET.take_back(tag_id)
                problem(A, "%s crashes on the previous image too, so it was put back on the new one. The fault is likely in its "
                           "settings or data, not the image." % n)
        if not loops:
            ok(A, "%d container(s), none stuck restarting" % len(cs))
        check_compose(eng, handled_projects, loops)


def check_compose(eng, skip, loops):
    A = "Compose stacks"
    cs = containers(eng)
    projects = {}
    for c in cs:
        p = clabels(c).get("com.docker.compose.project")
        if p:
            projects.setdefault(p, []).append(c)
    loop_ids = {c["Id"] for c in loops}
    for p, members in sorted(projects.items()):
        if p in skip:
            continue
        running = [c for c in members if (c.get("State") or {}).get("Running")]
        down = []
        for c in members:
            st = c.get("State") or {}
            if st.get("Running") or c["Id"] in loop_ids:
                continue
            if st.get("Status") in ("created", "dead") or st.get("OOMKilled") or st.get("ExitCode") not in (0, 137, 143):
                down.append(c)
        if not running or not down:
            continue
        names = ", ".join(clabels(c).get("com.docker.compose.service") or cname(c) for c in down)
        out("  %s: %s is only half up: %d running, not running: %s" % (A, p, len(running), names))
        cc, ca = compose_cmd(eng), compose_args(down[0])
        if not cc or not ca:
            if ask("Start the stopped containers of %s one by one?" % p):
                for c in down:
                    run([eng, "start", c["Id"]], timeout=90)
            else:
                problem(A, "%s is half up" % p)
                continue
        elif ask("Start the stopped parts of %s?" % p):
            # only those parts, and as they are: a plain "up" would also move running databases to newer images,
            # run finished one-off jobs again and start what someone stopped on purpose
            svcs = sorted({clabels(c).get("com.docker.compose.service") for c in down} - {None})
            rc, o = run(cc + ca + ["up", "-d", "--no-build", "--no-recreate"] + svcs, timeout=600, cwd=clabels(down[0]).get("com.docker.compose.project.working_dir"))
            if rc != 0:
                problem(A, "%s couldn't be brought up: %s" % (p, (last_lines(o, 1) or ["no reason given"])[0]))
                continue
        else:
            problem(A, "%s is half up" % p)
            continue
        sleep(10)
        still = [c for c in containers(eng) if clabels(c).get("com.docker.compose.project") == p and not (c.get("State") or {}).get("Running")
                 and ((c.get("State") or {}).get("ExitCode") not in (0, 137, 143) or (c.get("State") or {}).get("Status") == "created")]
        NET.record("note", "brought compose stack %s up" % p)
        if still:
            problem(A, "%s: %s still won't stay up" % (p, ", ".join(cname(c) for c in still)))
            for c in still[:2]:
                rc, logs = run([eng, "logs", "--tail", "20", c["Id"]], timeout=30)
                why = explain(logs)
                if why:
                    tip("%s: %s" % (cname(c), why))
        else:
            off = [c for c in members if c not in running and c not in down]
            fixed(A, "%s was half up; %s" % (p, "its crashed parts are running now (%d stopped normally earlier, left as they are)" % len(off)
                                             if off else "every container is running now"))


# ================================================================= 7. databases
def sqlite_files(budget=25, limit=300):
    roots = ["/var/www", "/srv", "/opt", "/home", "/root", "/var/lib", "/usr/local/share"]
    skip = ("/var/lib/docker/overlay2", "/var/lib/containers/storage/overlay", "/var/lib/snapd", "/var/lib/dpkg", "/var/lib/apt",
            "/proc", "/sys", "/var/lib/mysql", "/var/lib/postgresql", "/var/lib/flatpak")
    t0, res = time.time(), []
    for r in roots:
        if not os.path.isdir(r):
            continue
        base = r.count("/")
        for d, ds, fs in os.walk(r):
            if time.time() - t0 > budget or len(res) >= limit:
                return res
            ds[:] = [x for x in ds if not os.path.join(d, x).startswith(skip) and x not in ("node_modules", ".git", ".cache", "__pycache__")
                     and d.count("/") - base < 7]
            for fn in fs:
                if not re.search(r"\.(db|db3|sqlite|sqlite3)$", fn, re.I):
                    continue
                p = os.path.join(d, fn)
                try:
                    if os.path.islink(p) or os.path.getsize(p) < 512 or os.path.getsize(p) > 4 * 2**30:
                        continue
                    with open(p, "rb") as f:
                        if f.read(16) != b"SQLite format 3\0":
                            continue
                except Exception:
                    continue
                res.append(p)
    return res


RECOVERED = re.compile(r"\.recovered-\d{8}-\d{6}$")


def scratch_name(p):
    """Copies kept in Unbrick's own folder carry a tag of the folder they belong to: two apps' data.db never mix."""
    return "%s.%s" % (os.path.basename(p), hashlib.sha256(os.path.dirname(os.path.abspath(p)).encode("utf-8", "surrogateescape")).hexdigest()[:10])


def recovered_copies(p):
    c = glob.glob(glob.escape(p) + ".recovered-*") + glob.glob(os.path.join(glob.escape(os.path.join(sn.STATE, "tmp")), glob.escape(scratch_name(p)) + ".recovered-*"))
    return sorted((x for x in c if RECOVERED.search(x)), key=lambda x: x[-15:])


def dir_writable(d):
    try:
        if os.statvfs(d).f_flag & getattr(os, "ST_RDONLY", 1):
            return False
    except Exception:
        return False
    return os.access(d, os.W_OK)


def scratch_dir(need):
    for d in (os.path.join(sn.STATE, "tmp"), os.path.join(STICK or "/nonexistent", "Quarantine", ".selfhosted-tmp")):
        try:
            os.makedirs(d, exist_ok=True)
            if free_bytes(d) > need * 2 + 200 * 2**20:
                return d
        except Exception:
            continue
    return None


def sqlite_really_damaged(ex):
    """SQLite also raises errors for healthy files: an app's own sort rules or search add-ons that aren't installed
    here (Plex, for one), newer features than this Python knows, or no disk space. Those aren't damage."""
    return bool(re.search(r"disk image is malformed|not a database|corrupt", str(ex), re.I))


# broken table rules inside a healthy file: the app's business, not damaged storage
SQLITE_RULES = re.compile(r"^(NULL value in |CHECK constraint failed|(non-)?\w+ value in )")


def sqlite_check_copy(path):
    """Check a consistent copy, never the live file. Returns (state, detail): ok / damaged / skipped."""
    import sqlite3
    sz = os.path.getsize(path)
    tmp = scratch_dir(sz)
    if not tmp:
        return "skipped", "no room for a safe copy to check"
    cp = os.path.join(tmp, "check-%d.db" % os.getpid())
    try:
        try:
            from urllib.parse import quote
            src = sqlite3.connect("file:%s?mode=ro" % quote(path), uri=True, timeout=5)
            if not hasattr(src, "backup"):                 # Python before 3.7
                src.close()
                raise sqlite3.OperationalError("unable to open (old Python): plain copy")
            dst = sqlite3.connect(cp)
            src.backup(dst)
            src.close()
            dst.close()
        except sqlite3.DatabaseError as ex:
            if re.search(r"locked|busy|unable to open", str(ex), re.I):
                def sig():
                    return [(os.stat(path + s).st_mtime_ns, os.stat(path + s).st_size) if os.path.exists(path + s) else None for s in ("", "-wal", "-journal")]
                before = sig()
                shutil.copy2(path, cp)
                for s in ("-wal",):
                    if os.path.exists(path + s):
                        shutil.copy2(path + s, cp + s)
                if before[2] or sig() != before:      # half of an app's change: the copy would look broken
                    return "skipped", "in use"
            else:
                return ("damaged" if sqlite_really_damaged(ex) else "skipped"), str(ex)
        con = sqlite3.connect(cp)
        try:
            r = [x[0] for x in con.execute("PRAGMA integrity_check(20)").fetchall()]
        finally:
            con.close()
        r = [x for x in r if x != "ok" and not SQLITE_RULES.match(x)]
        return ("damaged", "; ".join(r[:3])) if r else ("ok", "")
    except sqlite3.DatabaseError as ex:
        return ("damaged" if sqlite_really_damaged(ex) else "skipped"), str(ex)
    except OSError as ex:
        return "skipped", str(ex)
    finally:
        for s in ("", "-wal", "-shm", "-journal"):
            try:
                os.unlink(cp + s)
            except Exception:
                pass


def sqlite_recover(path):
    """Rescue what is readable into a NEW file next to the original. Returns (newpath, rows) or (None, reason)."""
    import sqlite3
    stamp = time.strftime("%Y%m%d-%H%M%S")
    d = os.path.dirname(path)
    if not dir_writable(d) or free_bytes(d) < os.path.getsize(path) * 2 + 50 * 2**20:
        d = scratch_dir(os.path.getsize(path))       # read-only or full: make it in Unbrick's own folder instead
        if not d:
            return None, "no room for a repaired copy"
    name = os.path.basename(path) if d == os.path.dirname(path) else scratch_name(path)
    final = os.path.join(d, name + ".recovered-%s" % stamp)
    new = final + ".partial"               # only gets its real name once it is complete and checked
    work = final + ".work"
    try:
        shutil.copy2(path, work)
        for s in ("-wal",):
            if os.path.exists(path + s):
                shutil.copy2(path + s, work + s)
    except Exception as ex:
        log("sqlite recover copy failed", repr(ex))
        for s in ("", "-wal"):
            try:
                os.unlink(work + s)
            except Exception:
                pass
        return None, "no room (or no permission) for a working copy"
    try:
        cli = which("sqlite3")
        okcli = False
        if cli:
            rc, sql = run([cli, work, ".recover"], timeout=1800, binary=True)      # bytes: accented text comes back exactly
            if rc == 0 and sql.strip():
                rc2, o2 = run([cli, new], input=sql, timeout=1800, binary=True)
                okcli = rc2 == 0 or os.path.exists(new)
        if not okcli:
            src = sqlite3.connect(work)
            dst = sqlite3.connect(new)
            try:
                tables = src.execute("SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
            except sqlite3.DatabaseError:
                tables = []
            for name, sql in tables:
                try:
                    dst.execute(sql)
                    cur = src.execute('SELECT * FROM "%s"' % name.replace('"', '""'))
                    while True:
                        try:
                            row = cur.fetchone()
                        except sqlite3.DatabaseError:
                            break
                        if row is None:
                            break
                        dst.execute('INSERT INTO "%s" VALUES (%s)' % (name.replace('"', '""'), ",".join("?" * len(row))), row)
                except sqlite3.DatabaseError:
                    continue
            for (sql,) in src.execute("SELECT sql FROM sqlite_master WHERE type IN ('index','trigger','view') AND sql IS NOT NULL").fetchall() if tables else []:
                try:
                    dst.execute(sql)
                except sqlite3.DatabaseError:
                    pass
            dst.commit()
            src.close()
            dst.close()
        con = sqlite3.connect(new)
        rows = 0
        for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            try:
                rows += con.execute('SELECT count(*) FROM "%s"' % t.replace('"', '""')).fetchone()[0]
            except sqlite3.DatabaseError:
                pass
        good = con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        con.close()
        st = os.stat(path)
        sn._copy_meta(st, new)
        if not good:
            os.replace(new, final + "-incomplete")
            return None, "the rescued copy wasn't clean either (what was read is kept at %s-incomplete)" % final
        if not rows:
            return None, "nothing readable was left in it"        # never offer an empty file as the repaired copy
        os.replace(new, final)
        return final, rows
    except Exception as ex:
        log("sqlite recover failed", repr(ex))
        return None, "the file is too damaged to read"
    finally:
        for s in ("", "-wal", "-shm", "-journal"):
            for f in (work + s, new + s):         # our own scratch files, never the person's
                try:
                    os.unlink(f)
                except Exception:
                    pass


def check_sqlite():
    A = "SQLite"
    files = sqlite_files()
    if not files:
        return
    bad = skipped = 0
    for p in files:
        try:
            state, detail = sqlite_check_copy(p)
        except OSError as ex:                 # gone or unreadable since we listed it
            state, detail = "skipped", str(ex)
        if state != "damaged":
            if state == "skipped":
                skipped += 1
                log("sqlite not checked", p, detail)
            continue
        bad += 1
        log("sqlite damage detail", (detail or "")[:300])
        out("  %s: %s is damaged (SQLite's own check found broken pages)" % (A, p))
        prev = [c for c in recovered_copies(p) if os.path.getmtime(c) >= os.path.getmtime(p)]
        if prev:
            problem(A, "%s is damaged. A repaired copy made earlier is at %s (the original is untouched)." % (p, sorted(prev)[-1]))
            tip("stop the app that uses it, then switch with: sudo python3 %s sqlite-swap %s" % (os.path.abspath(__file__), p))
            continue
        if not ask("Rescue what can be read from %s into a new file (the original is not touched)?" % os.path.basename(p)):
            problem(A, "%s is damaged" % p)
            continue
        new, rows = sqlite_recover(p)
        if new:
            NET.record("note", "rescued a damaged SQLite file into %s" % new)
            problem(A, "%s is damaged. A repaired copy with %d row(s) is at %s (the original is untouched)." % (p, rows, new))
            tip("stop the app that uses it, then switch with: sudo python3 %s sqlite-swap %s" % (os.path.abspath(__file__), p))
        else:
            problem(A, "%s is damaged and couldn't be rescued: %s" % (p, rows))
    if not bad:
        if skipped < len(files):
            ok(A, "%d database file(s) checked, all intact" % (len(files) - skipped))
    if skipped:
        ok(A, "%d database file(s) couldn't be checked (in use, no room for a copy, or they need the app's own add-ons)" % skipped)


def sqlite_swap(db):
    if not os.path.isfile(db):
        return ["There is no file at %s. Nothing was changed." % db]
    cands = recovered_copies(db)
    if not cands:
        return ["There is no repaired copy of %s. Run the check first." % db]
    new = cands[-1]
    if file_sha(new) == file_sha(db):
        return ["%s is already the repaired copy. Nothing was changed." % db]
    if not dir_writable(os.path.dirname(db)):
        return ["%s is on a disk that can't be written to (read-only). Nothing was changed." % db]
    lines, moved, q = [], [], None
    st = os.stat(db)
    if st.st_mtime > os.path.getmtime(new) + 1:
        lines.append("Note: the app has saved to this file since the repaired copy was made; anything newer is only in the original kept in Quarantine.")
    try:
        # the database first, then its side files: its -wal can hold the newest data, so it is all of them or none
        for s in ("", "-wal", "-shm", "-journal"):
            if not os.path.exists(db + s):
                continue
            to = NET.quarantine(db + s, "damaged SQLite file, replaced by its repaired copy" if not s else "side file of the damaged database %s" % db)
            if not to:
                raise OSError("no room")
            q = q or to
            moved.append(NET.last)
        moved.append(NET.backup_file(db, "put the repaired copy in place of %s" % db))   # nothing there now: undo moves our copy away
        shutil.copy2(new, db)
        sn._copy_meta(st, db)
    except Exception as ex:
        log("sqlite swap failed", repr(ex))
        back = [NET.take_back(e) for e in reversed(moved)]
        if all(b and not b.startswith("could not") for b in back):
            return ["No room to keep the damaged original safe, so nothing was changed. Plug in the stick and try again."]
        return ["The switch failed half way. Put the original back with: sudo python3 %s undo" % os.path.abspath(__file__)]
    lines.append("Switched %s to its repaired copy. The damaged original is in Quarantine (%s)." % (db, q))
    lines.append("Undo: sudo python3 %s undo" % os.path.abspath(__file__))
    return lines


def file_sha(p):
    h = hashlib.sha256()
    try:
        with open(p, "rb") as f:
            for b in iter(lambda: f.read(4 * 2**20), b""):
                h.update(b)
    except Exception:
        return None
    return h.hexdigest()


DB_GUIDE = {
    "mysql": [
        "Don't delete ib_logfile*, ibdata1 or anything else in the data folder.",
        "1. Copy the data folder first: sudo python3 %s db-copy {datadir}" % os.path.abspath(__file__),
        "2. Add 'innodb_force_recovery = 1' under [mysqld] in a new file /etc/mysql/conf.d/recovery.cnf and start it.",
        "3. If it starts, save everything: mysqldump --all-databases > all.sql (raise the number to 2 or 3 only if 1 isn't enough).",
        "4. Take the setting out again, restart, and check your data. Values above 3 can lose data: get help first.",
    ],
    "postgres": [
        "Don't delete anything in the data folder, and don't run pg_resetwal yet: it can lose data.",
        "1. Copy the data folder first: sudo python3 %s db-copy {datadir}" % os.path.abspath(__file__),
        "2. Then look at the full log for the first error after the crash, and restore from your latest backup if you have one.",
        "3. pg_resetwal is a last resort, only on the copy, and only after reading its manual page.",
    ],
}


def check_databases():
    if not systemd():
        return
    for u in ("mariadb", "mysql", "mysqld"):
        if unit_loaded(u + ".service"):
            fix_mysql(u)
            break
    pg = []
    if which("pg_lsclusters"):
        rc, o = run(["pg_lsclusters", "-h"])
        for l in o.splitlines():
            a = l.split()
            if len(a) >= 6:
                pg.append(dict(ver=a[0], name=a[1], port=a[2], status=a[3], owner=a[4], datadir=a[5],
                               log=a[6] if len(a) > 6 else None, unit="postgresql@%s-%s" % (a[0], a[1])))
    elif unit_loaded("postgresql.service"):
        dd = next((d for d in glob.glob("/var/lib/pgsql/data") + glob.glob("/var/lib/pgsql/*/data") if os.path.isdir(d)), None)
        if dd:
            pg.append(dict(ver="", name="main", port="5432", status="online" if unit_active("postgresql") else "down",
                           owner="postgres", datadir=dd, log=None, unit="postgresql"))
    for c in pg:
        fix_postgres(c)


def stale_pid(pidfile, expect):
    """True if the pid file names a process that isn't running, or isn't the database at all."""
    t = (read(pidfile) or "").split()
    if not t or not t[0].isdigit():
        return True
    pid = t[0]
    comm = (read("/proc/%s/comm" % pid) or "").strip()
    return not comm or not re.search(expect, comm)


def fix_owner(top, user, why):
    """Give a database's folder back to its own account; every old owner is recorded so undo puts it back."""
    import pwd
    try:
        pw = pwd.getpwnam(user)
    except KeyError:
        return 0
    items = []
    for d, ds, fs in os.walk(top):
        for x in [d] + [os.path.join(d, f) for f in fs]:
            try:
                st = os.lstat(x)
                if st.st_uid != pw.pw_uid or st.st_gid != pw.pw_gid:
                    items.append((x, st.st_uid, st.st_gid))
            except Exception:
                pass
    if not items:
        return 0
    NET.record("owner", why, top=top, items=items)
    for x, _, _ in items:
        try:
            os.lchown(x, pw.pw_uid, pw.pw_gid)
        except Exception:
            pass
    return len(items)


def fix_mysql(u):
    A = "MySQL/MariaDB"
    if not unit_broken(u):
        if unit_active(u):
            ok(A, "running")
        return
    if stopped_cleanly(u):
        problem(A, "it is stopped. It was shut down normally, not by a crash, so it was left alone")
        tip("to start it: sudo systemctl start %s" % u)
        return
    logs = journal(u, 60)
    for f in ("/var/log/mysql/error.log", "/var/log/mariadb/mariadb.log", "/var/log/mysqld.log"):
        t = read(f)
        if t:
            logs += "\n" + "\n".join(t.splitlines()[-80:])
    datadir = "/var/lib/mysql"
    rc, o = run(["my_print_defaults", "mysqld"]) if which("my_print_defaults") else (1, "")
    m = re.search(r"--datadir=(\S+)", o)
    if m:
        datadir = m.group(1).rstrip("/")
    user = owner_of(datadir) if owner_of(datadir) in ("mysql", "mariadb") else "mysql"
    out("  %s: won't start%s" % (A, (": " + explain(logs)) if explain(logs) else ""))
    did = []
    if re.search(r"No space left|Disk is full|errno: 28", logs) and usage(datadir)[2] >= 99:
        problem(A, "the disk with its data is full; free space first (see Disk space above)")
        return
    if MODE == "scan":
        problem(A, "won't start")
        return
    if re.search(r"Permission denied|errno: 13|Can't create/write|Operation not permitted|Can't open and lock", logs):
        try:
            import pwd
            pwd.getpwnam("mysql")
            n = 0
            if ask("Its files don't all belong to the database's own account. Give %s back to '%s'?" % (datadir, "mysql")):
                n = fix_owner(datadir, "mysql", "gave %s back to the mysql account" % datadir)
            if n:
                did.append("gave %d file(s) in %s back to the database's own account" % (n, datadir))
        except KeyError:
            pass
    for rund in ("/run/mysqld", "/var/run/mysqld"):
        if os.path.isdir(os.path.dirname(rund)) and not os.path.isdir(rund) and os.path.exists("/etc/mysql"):
            os.makedirs(rund, exist_ok=True)
            NET.record("note", "created %s" % rund)
            try:
                import pwd
                pw = pwd.getpwnam("mysql")
                os.chown(rund, pw.pw_uid, pw.pw_gid)
            except Exception:
                pass
            did.append("re-created its missing run folder %s" % rund)
            break
    if not any(re.search(r"mysqld|mariadbd", (read(c) or "")) for c in glob.glob("/proc/[0-9]*/comm")):
        for f in glob.glob("/run/mysqld/*.sock") + glob.glob("/run/mysqld/*.pid") + glob.glob("/var/run/mysqld/*") + \
                glob.glob(datadir + "/*.pid") + ["/tmp/mysql.sock"]:
            if os.path.exists(f) and (f.endswith(".sock") or stale_pid(f, r"mysqld|mariadbd")):
                if NET.quarantine(f, "stale lock/socket file left by a database that isn't running", regenerated=True):
                    did.append("moved away the stale file %s" % f)
    if re.search(r"Bind on TCP/IP port|Address already in use", logs):
        n, pid = port_owner(3306)
        if n and not re.search(r"mysqld|mariadbd", n):
            problem(A, "port 3306 is taken by %s (process %s)" % (n, pid))
            return
    if restart_backoff(u, waits=(5, 15), start_only=True):
        fixed(A, "running again" + (" (" + "; ".join(did) + ")" if did else ""))
        return
    logs2 = journal(u, 40)
    problem(A, "still won't start%s" % ((": " + explain(logs2)) if explain(logs2) else ""))
    for l in last_lines(logs2, 2):
        tip("its last message: " + l)
    if re.search(r"InnoDB.*(corrupt|Database page corruption|log sequence number .* in the future|crash recovery|Plugin 'InnoDB' init function returned error|redo log)", logs + logs2, re.I):
        tip("This looks like data damage after a crash. To get it back without losing anything:")
        for g in DB_GUIDE["mysql"]:
            tip("  " + g.format(datadir=datadir))


def pg_leftovers(dd):
    """PostgreSQL processes that still work in this data folder although its main process may be gone."""
    res = []
    for p in glob.glob("/proc/[0-9]*"):
        try:
            if re.search(r"postgres|postmaster", read(p + "/comm") or "") and os.path.samefile(p + "/cwd", dd):
                res.append(os.path.basename(p))
        except OSError:
            continue
    return res


def fix_postgres(c):
    A = "PostgreSQL %s %s" % (c["ver"], c["name"]) if c["ver"] else "PostgreSQL"
    u = c["unit"]
    if c["status"].startswith("online"):
        ok(A, "running")
        return
    if not unit_wanted(u) and uprops(u, "UnitFileState").get("UnitFileState") == "disabled":
        return
    # Debian and Ubuntu start every database through postgresql.service: with that switched off, nobody asked for this one
    if u.startswith("postgresql@") and uprops(u, "ActiveState").get("ActiveState") == "inactive" and uprops("postgresql.service", "UnitFileState").get("UnitFileState") == "disabled":
        out("  %s: switched off on this computer, so it was left alone" % A)
        return
    if stopped_cleanly(u):
        problem(A, "it is stopped. It was shut down normally, not by a crash, so it was left alone")
        tip("to start it: sudo systemctl start %s" % u)
        return
    logs = journal(u, 60)
    if c.get("log") and os.path.exists(c["log"]):
        logs += "\n" + "\n".join((read(c["log"]) or "").splitlines()[-80:])
    dd = c["datadir"]
    out("  %s: won't start%s" % (A, (": " + explain(logs)) if explain(logs) else ""))
    if MODE == "scan":
        problem(A, "won't start")
        return
    did = []
    left = pg_leftovers(dd)
    if left:
        # with these alive, a second server on the same files would destroy the data: the lock file must stay
        problem(A, "parts of it are still running after a crash (process %s), so its lock file was left in place" % ", ".join(left[:5]))
        tip("restart the computer, or end those processes, then run this check again. Don't delete postmaster.pid yourself.")
        return
    pidf = os.path.join(dd, "postmaster.pid")
    if os.path.exists(pidf) and stale_pid(pidf, r"postgres|postmaster"):
        if ask("A leftover lock file (postmaster.pid) from a crash stops it. Move it away?"):
            if NET.quarantine(pidf, "stale PostgreSQL lock file (the process it names isn't PostgreSQL)", regenerated=True):
                did.append("moved away a stale lock file")
    for lk in glob.glob("/var/run/postgresql/.s.PGSQL.*.lock") + glob.glob("/tmp/.s.PGSQL.*.lock"):
        if stale_pid(lk, r"postgres|postmaster") and NET.quarantine(lk, "stale PostgreSQL socket lock", regenerated=True):
            did.append("moved away a stale socket lock")
    try:
        st = os.stat(dd)
        if stat.S_IMODE(st.st_mode) & 0o027 and re.search(r"invalid permissions|group or world access", logs):
            if ask("Its data folder can be read by other accounts, so PostgreSQL refuses to start. Make it private (0700)?"):
                NET.record("mode", "made %s private again" % dd, path=dd, mode=stat.S_IMODE(st.st_mode))
                os.chmod(dd, 0o700)
                did.append("made its data folder private again")
        if re.search(r"wrong ownership|Permission denied|could not open file|could not create", logs):
            if ask("Some of its files don't belong to '%s'. Give the data folder back to it?" % c["owner"]):
                n = fix_owner(dd, c["owner"], "gave %s back to %s" % (dd, c["owner"]))
                if n:
                    did.append("gave %d file(s) back to %s" % (n, c["owner"]))
    except Exception as ex:
        log("pg perms", repr(ex))
    if re.search(r"No space left on device", logs) and usage(dd)[2] >= 99:
        problem(A, "the disk with its data is full; free space first (see Disk space above)")
        return
    if re.search(r"could not bind|Address already in use", logs):
        n, pid = port_owner(c["port"])
        if n and "postgres" not in n:
            problem(A, "port %s is taken by %s (process %s)" % (c["port"], n, pid))
            return
    if restart_backoff(u, waits=(5, 15), start_only=True):
        fixed(A, "running again" + (" (" + "; ".join(did) + ")" if did else ""))
        return
    logs2 = journal(u, 40) + "\n" + ("\n".join((read(c["log"]) or "").splitlines()[-20:]) if c.get("log") else "")
    problem(A, "still won't start%s" % ((": " + explain(logs2)) if explain(logs2) else ""))
    for l in last_lines(logs2, 2):
        tip("its last message: " + l)
    if re.search(r"PANIC|invalid checkpoint|could not locate a valid checkpoint|invalid (primary|secondary) checkpoint|corrupt|invalid page", logs + logs2):
        tip("This looks like data damage after a crash. To get it back without losing anything:")
        for g in DB_GUIDE["postgres"]:
            tip("  " + g.format(datadir=dd))


def db_copy(src):
    src = src.rstrip("/")
    if not os.path.isdir(src):
        return ["%s isn't a folder." % src]
    if any(re.search(r"mysqld|mariadbd|postgres", (read(c) or "")) for c in glob.glob("/proc/[0-9]*/comm")):
        lines = ["Note: a database program is running; for a clean copy stop it first (systemctl stop ...)."]
    else:
        lines = []
    need = dir_size(src)
    q = NET.quarantine_dir(need)
    if not q:
        return lines + ["No room for a %s copy on the stick or this computer. Nothing was changed." % mb(need)]
    dest = os.path.join(q, "db-copy", src.lstrip("/"))
    try:
        shutil.copytree(src, dest, symlinks=True)
    except Exception as ex:
        log("db-copy failed", repr(ex)[:500])
        return lines + ["The copy is NOT complete, so don't rely on it (what was copied is in %s). The original wasn't touched." % dest,
                        "Usual causes: the database is still running, or the stick can't hold this kind of file. Stop the database, or use a Linux disk, and try again."]
    return lines + ["Copied %s (%s) to %s. The original wasn't touched." % (src, mb(need), dest)]


# ================================================================= 8. git-deployed apps
def git_repos(budget=15):
    t0, res = time.time(), []
    for r in ("/var/www", "/srv", "/opt", "/home", "/root"):
        if not os.path.isdir(r):
            continue
        base = r.count("/")
        for d, ds, fs in os.walk(r):
            if time.time() - t0 > budget:
                return res
            if ".git" in ds and os.path.isdir(os.path.join(d, ".git")):
                res.append(d)
                ds[:] = []
                continue
            ds[:] = [x for x in ds if x not in ("node_modules", "vendor", ".cache", "venv", ".venv", "__pycache__") and not x.startswith(".")
                     and d.count("/") - base < 4]
    return res


def git(repo, *a, user=None, timeout=60, action=None):
    # action names Unbrick's own HEAD moves in the reflog ("unbrick-rollback: moving to ..."), so a later run
    # can tell them from a person's pull and never goes back and forth
    pre = ["env", "GIT_REFLOG_ACTION=" + action] if action else []
    return run(pre + ["git", "-c", "safe.directory=" + repo, "-C", repo] + list(a), user=user, timeout=timeout)


def last_move(repo, user):
    """(when, subject, new_sha, previous_sha) of the newest HEAD move that came from outside (pull, merge, reset...).
    Reflog lines that don't move HEAD (git stash writes 'reset: moving to HEAD') are passed over; if one of them
    is Unbrick's own, the move counts as Unbrick's."""
    rc, o = git(repo, "log", "-g", "-n", "40", "--date=unix", "--format=%H|%gd|%gs", user=user)
    ent = []
    for l in o.splitlines() if rc == 0 else []:
        try:
            sha, gd, subj = l.split("|", 2)
            ent.append((sha, int(re.search(r"\{(\d+)\}", gd).group(1)), subj))
        except Exception:
            continue
    ours = False
    for k in range(len(ent) - 1):
        new, when, subj = ent[k]
        if new == ent[k + 1][0]:
            ours = ours or subj.startswith("unbrick-")
            continue
        if not re.match(r"(pull|merge|reset|rebase|checkout|cherry-pick|unbrick-)", subj):
            return None
        return when, ("unbrick-" + subj if ours and not subj.startswith("unbrick-") else subj), new, ent[k + 1][0]
    return None


def container_failing(c):
    """Crashed, not just stopped: a stack someone stopped is no reason to roll their code back."""
    st = c.get("State") or {}
    return looping(c) or bool(not st.get("Running") and st.get("Status") in ("exited", "dead")
                              and (st.get("ExitCode") not in (0, 130, 137, 143) or st.get("OOMKilled")))


def apps_for(repo, stopped_too=False):
    """Failing things that run from this repo: systemd services and compose stacks."""
    res = []
    if systemd():
        for u in service_units():
            p = uprops(u, "WorkingDirectory", "ExecStart", "FragmentPath", "ActiveState", "SubState", "NRestarts", "UnitFileState")
            blob = " ".join([p.get("WorkingDirectory", ""), p.get("ExecStart", "")])
            if re.search(r"(^|[\s=])%s(/|\s|;|$)" % re.escape(repo), blob):
                if unit_broken(u) and (stopped_too or not stopped_cleanly(u)):
                    res.append(("unit", u))
    for eng in engines():
        for c in containers(eng):
            wd = clabels(c).get("com.docker.compose.project.working_dir") or ""
            if wd and (wd == repo or wd.startswith(repo + "/")) and (container_failing(c) or (stopped_too and not (c.get("State") or {}).get("Running"))):
                res.append(("compose", (eng, c)))
    return res


def check_git(only=None):
    A = "Deployed apps"
    if not which("git"):
        return
    repos = [only] if only else git_repos()
    for repo in repos:
        user = owner_of(repo) or "root"
        mv = last_move(repo, user)
        if not mv:
            if only:
                out("  %s: %s has no recent pull or merge to go back from" % (A, repo))
            continue
        when, subj, new, prev = mv
        if not only and time.time() - when > 2 * 86400:
            continue
        if not only and re.match(r"(checkout|rebase|pull.*\((pick|continue|squash|fixup|reword)\))", subj) and git(repo, "symbolic-ref", "-q", "HEAD", user=user)[0] == 0:
            continue          # someone switched branch or rebased by hand: going "back" would move their branch somewhere it never was
        rc, refs = git(repo, "for-each-ref", "--format=%(objectname)", "refs/unbrick/", user=user)
        tried = set(refs.split()) if rc == 0 else set()
        if subj.startswith("unbrick-") or new in tried:
            # the last move was Unbrick's own rollback (or its taking-back), or the version Unbrick already rolled
            # back from came back: don't go back and forth on every run
            if only:
                out("  %s: %s was last moved by Unbrick itself; to return to the newer version use: selfhosted.py undo" % (A, repo))
            elif apps_for(repo):
                problem(A, "%s is failing, and Unbrick already tried going back from this version; the fault is elsewhere "
                           "(settings, data, or something it depends on)" % repo)
            continue
        apps = apps_for(repo, stopped_too=bool(only))
        if not apps and not only:
            continue
        what = ", ".join(a[1] if a[0] == "unit" else "the %s stack" % clabels(a[1][1]).get("com.docker.compose.project") for a in apps) or "the app"
        out("  %s: %s stopped working after '%s' %s ago (%s is failing)" % (A, repo, subj.split(":")[0], human_secs(time.time() - when), what))
        if not ask("Roll %s back to the version before (%s), keeping any local changes in git stash?" % (repo, prev[:8])):
            problem(A, "%s broke after the last update" % repo)
            continue
        stamp = time.strftime("%Y%m%d%H%M%S")
        git(repo, "update-ref", "refs/unbrick/before-rollback-%s" % stamp, new, user=user)
        rc, st = git(repo, "status", "--porcelain", "--untracked-files=no", user=user)
        dirty = bool(st.strip())
        after = []
        for kind, x in apps:
            if kind == "compose":
                eng, c = x
                cc, ca = compose_cmd(eng), compose_args(c)
                if cc and ca:
                    after.append(cc + ca + ["up", "-d", "--build"])
        # written down first, so a power cut in the middle can still be undone (undo pops only this stash)
        gid = NET.record("git", "rolled %s back from %s to %s" % (repo, new[:8], prev[:8]), repo=repo, user=user, stashed=dirty,
                         stamp=stamp, **{"from": new, "to": prev, "after": after})
        stashed = False
        if dirty:
            rc, o = git(repo, "stash", "push", "-m", "Unbrick: local changes saved before rollback %s" % stamp, user=user)
            stashed = rc == 0
            if not stashed:
                NET.cancel(gid)
                problem(A, "%s has local changes that couldn't be saved, so it was left alone" % repo)
                continue
        rc, o = git(repo, "reset", "--keep", prev, user=user, action="unbrick-rollback")
        if rc != 0:
            if stashed:
                git(repo, "stash", "pop", user=user)
            NET.cancel(gid)
            problem(A, "%s couldn't be rolled back (files in the way); nothing was changed" % repo)
            continue
        good = True
        for kind, x in apps:
            if kind == "unit":
                good = restart_backoff(x, waits=(5, 15)) and good
            else:
                eng, c = x
                cc, ca = compose_cmd(eng), compose_args(c)
                if cc and ca:
                    run(cc + ca + ["up", "-d", "--build"], timeout=900, cwd=repo)
                good = stable(eng, current_id(eng, c), 20) and good
        if good:
            fixed(A, "%s is back on the version before the update (%s) and works. The new version is kept as "
                     "refs/unbrick/before-rollback-%s%s." % (repo, prev[:8], stamp, "; your local changes are in 'git stash list'" if stashed else ""))
        else:
            NET.take_back(gid)
            for kind, x in apps:
                if kind == "unit":
                    run(["systemctl", "restart", x])
            problem(A, "%s still fails on the older version too, so it was put back on the new one. The fault is elsewhere "
                       "(settings, data, or something it depends on)." % repo)


# ================================================================= 9. cron jobs
def crontab_files():
    res = [("/etc/crontab", True)] + [(f, True) for f in sorted(glob.glob("/etc/cron.d/*"))]
    res += [(f, False) for f in sorted(glob.glob("/var/spool/cron/crontabs/*") + glob.glob("/var/spool/cron/*")) if os.path.isfile(f)]
    return res


def cron_jobs():
    jobs = []
    for f, sysfmt in crontab_files():
        t = read(f) or ""
        user = None if sysfmt else os.path.basename(f)
        env_path = "/usr/bin:/bin"
        for line in t.splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            m = re.match(r"PATH\s*=\s*(.*)", s)
            if m:
                env_path = m.group(1).strip().strip('"')
                continue
            if re.match(r"^\w+\s*=", s):
                continue
            need = (2 if s.startswith("@") else 6) + (1 if sysfmt else 0)
            a = s.split(None, need - 1)
            if len(a) < need:
                continue
            u = a[-2] if sysfmt else user
            cmd = a[-1]
            jobs.append(dict(file=f, user=u, cmd=cmd, path=env_path))
    return jobs


def cron_failures():
    """{command: count} of jobs the cron log says failed, where cron logs that (it does with -L 4 / on RHEL)."""
    if not which("journalctl"):
        return {}
    rc, o = run(["journalctl", "--since", "-3 days", "-t", "CRON", "-t", "cron", "-t", "crond", "-t", "CROND", "--no-pager", "-o", "cat"], timeout=30)
    fails = {}
    for l in o.splitlines():
        m = re.search(r"grandchild #?(\d+) failed with exit status (\d+)", l)
        if m:
            fails[m.group(2)] = fails.get(m.group(2), 0) + 1
    return fails


SHELL_WORDS = {"cd", "test", "[", "[[", "if", "for", "while", "until", "case", "!", "{", "(", "exec", "eval", "source", ".", "export",
               "set", "true", "false", "echo", "printf", "sleep", "run-parts", "nice", "ionice", "flock", "timeout", "sudo", "env",
               "command", "umask", "ulimit", "time", "nohup", "chronic"}


def check_cron():
    A = "Cron jobs"
    jobs = cron_jobs()
    if not jobs and not glob.glob("/etc/cron.d/*"):
        return
    issues = 0
    # files cron silently ignores
    for f, sysfmt in crontab_files():
        try:
            st = os.stat(f)            # a symlinked cron file: cron judges (and we change) the file it points to
        except Exception:
            continue
        real = os.path.realpath(f)
        if f.startswith("/etc/cron.d/") and os.path.exists("/etc/debian_version") and (not re.match(r"^[A-Za-z0-9_-]+$", os.path.basename(f))) and not re.search(r"\.(dpkg|ucf|rpm)|\.(disabled|off|bak|old|orig|save|swp)$|~$", f) \
                and os.path.basename(f) != ".placeholder":
            issues += 1
            problem(A, "%s is ignored by cron because its name contains a dot or other character cron doesn't accept; "
                       "rename it without the dot if it should run" % f)
        if sysfmt and (st.st_uid != 0 or stat.S_IMODE(st.st_mode) & 0o022):
            issues += 1
            if ask("Cron ignores %s because other accounts could change it. Make it root-only (owner root, mode 644)?" % f):
                NET.record("mode", "made %s writable by root only" % real, path=real, mode=stat.S_IMODE(st.st_mode))
                if st.st_uid != 0:
                    NET.record("owner", "gave %s to root" % real, top=real, items=[(real, st.st_uid, st.st_gid)])
                    os.chown(real, 0, 0)
                os.chmod(real, 0o644)
                fixed(A, "%s will run again (cron skipped it because it wasn't root-only)" % f)
            else:
                problem(A, "cron skips %s (not root-only)" % f)
        data = read(real, binary=True) or b""
        last = data.rsplit(b"\n", 1)[-1].strip()
        if last and not last.startswith(b"#"):
            issues += 1
            if ask("The last line of %s has no line ending, so cron never runs it. Add one?" % f):
                NET.backup_file(real, "added the missing line ending at the end of %s" % f)
                write_over(real, data + b"\n")
                if not sysfmt:
                    run(["touch", "/var/spool/cron/crontabs"])
                fixed(A, "the last job in %s will run now (it had no line ending)" % f)
            else:
                problem(A, "the last line of %s never runs (no line ending)" % f)
        data = read(real, binary=True) or b""          # read again: the fix above may have changed it
        if b"\r\n" in data:
            issues += 1
            if ask("%s has Windows line endings, which break its jobs. Convert it?" % f):
                NET.backup_file(real, "converted %s to Linux line endings" % f)
                write_over(real, data.replace(b"\r\n", b"\n"))
                fixed(A, "%s had Windows line endings; converted" % f)
            else:
                problem(A, "%s has Windows line endings" % f)
    # the scripts the jobs run
    seen = set()
    for j in jobs:
        cmd = re.sub(r"^(cd\s+\S+\s*(&&|;)\s*)", "", j["cmd"]).split("%")[0]
        try:
            words = shlex.split(cmd)            # "/opt/my app/run.sh" is one path, not two
        except ValueError:
            words = [w.strip("\"'") for w in cmd.split()]
        first = words[0] if words else ""
        if first in ("bash", "sh", "/bin/bash", "/bin/sh", "/usr/bin/bash", "python3", "/usr/bin/python3", "python", "perl", "php") and len(words) > 1:
            script, direct = words[1], False
        else:
            script, direct = first, True
        if not script.startswith("/") or script in seen or "$" in script or "*" in script:
            if direct and script and not script.startswith("/") and "$" not in script and script not in SHELL_WORDS and not any(
                    os.access(os.path.join(p, script), os.X_OK) for p in j["path"].split(":")):
                if re.match(r"^[\w.+-]+$", script) and not shutil.which(script, path=j["path"]):
                    issues += 1
                    full = shutil.which(script)
                    problem(A, "a job in %s runs '%s', which cron can't find with its short PATH (%s)%s" %
                            (j["file"], script, j["path"], "; use the full path %s" % full if full else ""))
            continue
        seen.add(script)
        if not os.path.exists(script):
            issues += 1
            problem(A, "a job in %s runs %s, which doesn't exist (it fails every time)" % (j["file"], script))
            continue
        try:
            st = os.stat(script)
        except Exception:
            continue
        head = read(script, binary=True, limit=65536) or b""
        if b"\r\n" in head and b"\0" not in (read(script, binary=True) or b"\0"):      # text only: converting a program would break it
            issues += 1
            if ask("%s has Windows line endings (it fails with 'bad interpreter'). Convert it?" % script):
                real = os.path.realpath(script)     # fix the file a symlink points to, and keep the link
                NET.backup_file(real, "converted %s to Linux line endings" % real)
                write_over(real, (read(real, binary=True) or b"").replace(b"\r\n", b"\n"))
                fixed(A, "%s had Windows line endings, which made its cron job fail; converted" % script)
            else:
                problem(A, "%s has Windows line endings" % script)
        if direct and not st.st_mode & 0o111:
            issues += 1
            if ask("%s isn't marked as runnable, so its cron job fails every time. Mark it runnable?" % script):
                NET.record("mode", "marked %s runnable" % script, path=script, mode=stat.S_IMODE(st.st_mode))
                os.chmod(script, stat.S_IMODE(st.st_mode) | ((st.st_mode & 0o444) >> 2))
                fixed(A, "%s is runnable now (its cron job failed every time)" % script)
            else:
                problem(A, "%s isn't runnable" % script)
        m = re.match(rb"#!\s*(\S+)", head)
        if m and not os.path.exists(m.group(1).decode(errors="replace").strip("\r")):
            issues += 1
            problem(A, "%s starts with '%s', which isn't installed, so its job fails" % (script, m.group(1).decode(errors="replace")))
    fails = cron_failures()
    if fails:
        codes = ", ".join("%d time(s) with code %s%s" % (n, c, {"127": " (command not found)", "126": " (not runnable)", "1": "", "2": " (wrong usage)"}.get(c, ""))
                          for c, n in sorted(fails.items(), key=lambda x: -x[1]))
        if sum(fails.values()) >= 3:
            issues += 1
            problem(A, "cron jobs failed in the last 3 days: %s" % codes)
    if not issues:
        ok(A, "%d job(s); none has an obvious fault" % len(jobs))


# ================================================================= 10. reverse proxy targets and tunnels
def proxy_targets():
    res = []   # (server name, target text, kind, host, port/path, source file)
    for w in web_installed():
        for d, ds, fs in os.walk(w["root"]):
            if "available" in d and w["key"] != "caddy":
                continue            # only what is switched on
            for fn in fs:
                p = os.path.join(d, fn)
                t = re.sub(r"(?m)^\s*#.*$", "", read(p, limit=2**20) or "")
                ups = dict(re.findall(r"upstream\s+(\S+)\s*\{([^}]*)\}", t))
                pats = [r"(?:proxy_pass|fastcgi_pass|uwsgi_pass|grpc_pass)\s+([^;\s]+)", r"ProxyPass(?:Match)?\s+\S+\s+(\S+)",
                        r"reverse_proxy\s+(?:\S+\s+)?((?:https?://)?(?:localhost|127\.0\.0\.1|\[::1\]|unix/)[^\s{]*)",
                        r"SetHandler\s+\"?proxy:unix:([^|\"]+)"]
                for pat in pats:
                    for m in re.finditer(pat, t):
                        tgt = m.group(1)
                        name = re.sub(r"^\w+://", "", tgt).split("/")[0]
                        if name in ups:
                            for s in re.findall(r"server\s+([^;\s]+)", ups[name]):
                                res.append((w["name"], s, p))
                        else:
                            res.append((w["name"], tgt, p))
    return res


def parse_target(t):
    t = t.strip("\"'")
    m = re.match(r"^(?:unix:|unix/)(/[^:|]+)", t) or re.match(r"^(/\S+\.sock)", t)
    if m:
        return "unix", m.group(1)
    t = re.sub(r"^\w+://", "", t).split("/")[0]
    m = re.match(r"^\[?(localhost|127\.\d+\.\d+\.\d+|::1|0\.0\.0\.0)\]?:(\d+)$", t)
    if m:
        return "tcp", ("127.0.0.1" if m.group(1) in ("localhost", "0.0.0.0") else m.group(1), int(m.group(2)))
    return None, None


def provider_for(kind, where):
    """Who should be answering there: a stopped container that publishes the port, or a unit that mentions it."""
    for eng in engines():
        for c in containers(eng):
            if (c.get("State") or {}).get("Running"):
                continue
            pb = (c.get("HostConfig") or {}).get("PortBindings") or {}
            for k, v in pb.items():
                for b in v or []:
                    if kind == "tcp" and str(b.get("HostPort")) == str(where[1]):
                        return "container", (eng, c)
    if systemd():
        for u in service_units():
            if PROTECTED_UNITS.match(u):
                continue
            p = uprops(u, "ExecStart", "Environment", "ActiveState", "SubState", "UnitFileState", "FragmentPath")
            if p.get("ActiveState") == "active" and p.get("SubState") == "running":
                continue
            if p.get("UnitFileState") not in ("enabled", "static", "indirect", "generated") and p.get("ActiveState") != "failed":
                continue
            blob = p.get("ExecStart", "") + " " + p.get("Environment", "")
            if kind == "tcp" and re.search(r"(?<![\d.])%d(?!\d)" % where[1], blob):
                return "unit", u
            if kind == "unix" and (where in blob or (re.search(r"php[\d.]*-fpm", where) and re.search(r"php[\d.]*-fpm", u)
                                                    and re.search(r"php([\d.]*)-fpm", where).group(1) in u)):
                return "unit", u
    return None, None


def check_proxy():
    A = "Reverse proxy"
    tg = proxy_targets()
    checked = set()
    for srv, t, src in tg:
        kind, where = parse_target(t)
        if not kind or (kind, str(where)) in checked:
            continue
        checked.add((kind, str(where)))
        up = tcp_ok(*where) if kind == "tcp" else unix_ok(where)
        if up:
            continue
        desc = "port %d" % where[1] if kind == "tcp" else where
        out("  %s: %s sends visitors to %s (set in %s), but nothing answers there" % (A, srv, desc, src))
        pk, pv = provider_for(kind, where)
        if not pk:
            problem(A, "nothing answers on %s; start the app that should be listening there" % desc)
            continue
        label = cname(pv[1]) if pk == "container" else pv
        if not ask("Start %s, which should be answering on %s?" % (label, desc)):
            problem(A, "%s is down" % label)
            continue
        if pk == "container":
            run([pv[0], "start", pv[1]["Id"]], timeout=90)
            sleep(5)
            good = stable(pv[0], pv[1]["Id"], 5)
        else:
            good = restart_backoff(pv, waits=(3, 10), start_only=True)
        for _ in range(5):
            if (tcp_ok(*where) if kind == "tcp" else unix_ok(where)):
                break
            sleep(2)
        if good and (tcp_ok(*where) if kind == "tcp" else unix_ok(where)):
            NET.record("note", "started %s" % label)
            fixed(A, "%s was down; it is running and answering on %s again" % (label, desc))
        else:
            logs = journal(pv, 30) if pk == "unit" else run([pv[0], "logs", "--tail", "30", pv[1]["Id"]], timeout=30)[1]
            problem(A, "%s won't stay up%s" % (label, (": " + explain(logs)) if explain(logs) else ""))
            for l in last_lines(logs, 2):
                tip("its last message: " + l)
    if tg and not [1 for c in checked]:
        pass
    check_tunnels()


def check_tunnels():
    A = "Cloudflare tunnel"
    if not systemd():
        return
    units = [u for u in service_units() if u.startswith("cloudflared")]
    rc, o = run(["systemctl", "list-unit-files", "--no-legend", "--plain", "cloudflared*"])
    units += [l.split()[0] for l in o.splitlines() if l.split() and l.split()[0].endswith(".service") and l.split()[0] not in units]
    for u in units:
        if "@" in u and u.endswith("@.service"):
            continue
        if not unit_wanted(u):
            continue
        logs = journal(u, 60)
        if not unit_broken(u):
            m = re.findall(r"(?:dial tcp|Unable to reach the origin service).*?(127\.0\.0\.1|localhost|\[::1\]):(\d+)", logs)
            if m and "connection refused" in logs[-3000:]:
                port = int(m[-1][1])
                if not tcp_ok("127.0.0.1", port):
                    problem(A, "%s is connected, but the app it serves on port %d isn't answering" % (u, port))
                    continue
            ok(A, "%s is running" % u)
            continue
        why = None
        if re.search(r"Unauthorized|invalid token|credentials file .* (doesn't exist|not found)|Cannot determine default origin certificate|tunnel not found", logs, re.I):
            why = "its login for Cloudflare is missing or no longer valid: run 'cloudflared tunnel login' or install the tunnel token again"
        elif re.search(r"no such host|i/o timeout|failed to dial|network is unreachable", logs, re.I):
            why = "it can't reach Cloudflare (check the internet connection and DNS above)"
        if why and "login" in why:
            problem(A, "%s can't log in to Cloudflare; %s" % (u, why))
            continue
        out("  %s: %s is down%s" % (A, u, (": " + why) if why else ""))
        if ask("Restart %s with pauses in between?" % u):
            if restart_backoff(u):
                NET.record("note", "restarted %s" % u)
                fixed(A, "%s is connected again" % u)
                continue
        problem(A, "%s won't stay up" % u)
        for l in last_lines(journal(u, 30), 2):
            tip("its last message: " + l)


# ================================================================= main
CHECKS = [("clock", check_clock), ("dns", check_dns), ("disk", check_disk), ("web", check_web), ("tls", check_tls),
          ("containers", check_containers), ("databases", check_databases), ("sqlite", check_sqlite),
          ("git", check_git), ("cron", check_cron), ("proxy", check_proxy)]


def install_tool_copy():
    """Keep a copy of this tool on the server so undo works after the stick is unplugged."""
    try:
        d = os.path.join(sn.STATE, "tool")
        os.makedirs(d, exist_ok=True)
        for f in ("selfhosted.py", "safetynet.py"):
            src = os.path.join(HERE, f)
            if os.path.realpath(src) != os.path.realpath(os.path.join(d, f)):
                shutil.copy2(src, os.path.join(d, f))
        return os.path.join(d, "selfhosted.py")
    except Exception:
        return os.path.abspath(__file__)


def lock():
    import fcntl
    os.makedirs(sn.STATE, exist_ok=True)
    os.chmod(sn.STATE, 0o700)
    f = open(os.path.join(sn.STATE, ".lock"), "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    return f


def main(argv):
    global MODE, NET, STICK
    args = list(argv)
    MODE = os.environ.get("MODE", "auto")
    only = None
    while args and args[0].startswith("--"):
        a = args.pop(0)
        if a == "--mode" and args:
            MODE = args.pop(0)
        elif a == "--stick" and args:
            STICK = args.pop(0)
        elif a == "--only" and args:
            only = set(args.pop(0).split(","))
        elif a in ("-h", "--help"):
            print(__doc__)
            return 0
        else:
            # a mistyped option (--modee scan) must never quietly run the automatic fixes
            out("Unknown option %s. Nothing was changed. See: selfhosted.py --help" % a)
            return 1
    if MODE not in ("auto", "ask", "scan"):
        MODE = "ask"
    if STICK is None:
        s = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
        STICK = s if os.path.isdir(os.path.join(s, "ScanAndFix")) else None
    cmd = args.pop(0) if args else "check"
    if sys.platform not in ("linux", "darwin"):
        out("The self-hosted server check is for Linux servers and Raspberry Pis.")
        return 0
    if os.geteuid() != 0:
        out("The self-hosted server check needs administrator rights: run it with sudo.")
        return 1
    why = state_unwritable()
    if why:
        if cmd not in ("check", "fix", "scan") and not (cmd == "undo" and args[:1] == ["--list"]):
            out("Nothing can be changed or undone right now: %s." % why)
            return 1
        if cmd in ("check", "fix", "scan"):
            out("  PROBLEM: System disk: %s. Checking only; nothing will be changed until it can be written again." % why)
            if "read-only" in why:
                tip("a disk that turns read-only by itself is usually failing (on a Raspberry Pi: the SD card). "
                    "Copy your data off it first, then check it with fsck from the Unbrick stick.")
            COUNT["problem"] += 1
            FIRST.append("the system disk")
            MODE = "scan"
            use_temp_state()
        lk = True
    else:
        lk = lock()
    if not lk:
        out("Another self-hosted check is already running. Try again when it has finished.")
        return 1
    NET = sn.Net(STICK, dry=(MODE == "scan"))
    if cmd in ("check", "fix", "scan") and args:
        # "check --mode scan" must not run the automatic fixes because the option came second
        out("Put options before the command, for example: selfhosted.py --mode scan check. Nothing was changed.")
        return 1
    if cmd == "undo":
        if args and args[0] == "--list":
            out("\n".join(sn.list_runs()))
        else:
            out("Putting back what the last run changed. This can take a few minutes ...")
            out("\n".join(sn.undo(args[0] if args else None)))
        return 0
    if cmd in ("sqlite-swap", "git-rollback", "db-copy") and not args:
        out("Which one? For example: selfhosted.py %s /path" % cmd)
        return 1
    if cmd == "sqlite-swap":
        NET.dry = False
        out("\n".join(sqlite_swap(os.path.abspath(args[0]))))
        return 0
    if cmd == "db-copy":
        out("\n".join(db_copy(os.path.abspath(args[0]))))
        return 0
    if cmd == "git-rollback":
        MODE = "auto" if MODE == "scan" else MODE
        NET.dry = False
        check_git(only=os.path.abspath(args[0]))
        return 0
    if cmd not in ("check", "fix", "scan"):
        out("Unknown command. Use: check, undo, undo --list, sqlite-swap, git-rollback, db-copy")
        return 1
    if cmd == "scan":
        MODE = "scan"
        NET.dry = True
    log("run", NET.run, "mode", MODE)
    out("Checking this server: clock, internet names, disk space, websites, certificates, containers, databases, updates and scheduled jobs ...")
    for name, fn in CHECKS:
        if only and name not in only:
            continue
        if sys.platform == "darwin" and name not in ("containers", "sqlite", "git"):
            continue
        try:
            fn()
        except Exception:
            import traceback
            log("check failed:", name, traceback.format_exc())
            out("  %s: couldn't be checked this time (details in %s)" % (name, sn.LOG))
    tool = install_tool_copy() if NET.changes > 0 else os.path.abspath(__file__)
    if NET.real_changes > 0:
        out("  Every change was backed up. Undo all of this run: sudo python3 %s undo %s" % (tool, NET.run))
    n = COUNT["problem"]
    if n:
        if NET.dry and not why:
            tip("Fix repairs the ones it can.")
        out("  Self-hosted check: %d fixed, %d still need%s attention. Start with %s" % (COUNT["fixed"], n, "s" if n == 1 else "", FIRST[0]))
    else:
        out("  Self-hosted check: %s" % ("%d fixed. Nothing else to do." % COUNT["fixed"] if COUNT["fixed"] else "everything looks healthy. Nothing to do."))
    return 0


def state_unwritable():
    """Why Unbrick's own folder (undo log, backups) can't be written, or None when it can."""
    import errno
    try:
        os.makedirs(sn.STATE, exist_ok=True)
        t = os.path.join(sn.STATE, ".w")
        with open(t, "a"):
            pass
        os.unlink(t)
        return None
    except OSError as ex:
        if ex.errno == errno.EROFS:
            return "the system disk is read-only (%s can't be written)" % sn.STATE
        if ex.errno == errno.ENOSPC:
            return "the system disk is completely full (not even the undo log fits)"
        return "%s can't be written (%s)" % (sn.STATE, os.strerror(ex.errno or 0) or "error")


def use_temp_state():
    """Scan-only run on a read-only system: keep this run's notes in memory-backed /run (or the stick)."""
    global SNAPROOT, IMAGES
    import tempfile
    for base in ("/run", "/dev/shm", os.path.join(STICK or "/nonexistent", "Quarantine"), "/tmp"):
        try:
            d = tempfile.mkdtemp(prefix="unbrick-selfhosted-", dir=base)
            break
        except Exception:
            continue
    else:
        d = "/nonexistent-unbrick-state"
    sn.set_state(d)
    SNAPROOT = os.path.join(d, "snapshots")
    IMAGES = os.path.join(d, "images.json")


def _stopped_note():
    if NET is not None and getattr(NET, "real_changes", 0) > 0:
        return " What it changed before stopping is in the undo log: sudo python3 %s undo %s" % (os.path.abspath(__file__), NET.run)
    return " Nothing was changed."


def _on_term(*_):
    raise KeyboardInterrupt


if __name__ == "__main__":
    try:
        import signal
        signal.signal(signal.SIGTERM, _on_term)       # the GUI stopping us: same tidy message as Ctrl-C
    except Exception:
        pass
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        out("Stopped." + _stopped_note())
        sys.exit(130)
    except Exception:
        import traceback
        log("fatal", traceback.format_exc())
        out("The self-hosted check stopped unexpectedly (details in %s).%s" % (sn.LOG, _stopped_note()))
        sys.exit(1)
