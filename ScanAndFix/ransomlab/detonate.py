#!/usr/bin/env python3
"""Detonate a ransomware sample in isolation (Linux / Raspberry Pi), safely, to make it give files back.

THE SAFETY RULE: the sample is only ever run against our own throwaway honeypot files, never the
person's real files, and it can never reach the real internet.

How the isolation is built (needs administrator rights and a recent Linux kernel):
  * Network: a private network namespace whose only link is a wire to a fake internet (fakenet.py)
    running on this computer. Every name resolves to the fake server and every connection is funnelled
    to it, so the sample believes it is online while nothing it sends can leave this computer.
  * Files: a disposable sandbox root. The system folders (/usr, /bin, /lib, /etc ...) are mounted
    READ-ONLY, the real home folder and real disks are NOT mounted at all, and the ONLY writable place
    is a throwaway folder of honeypot files (our own reference files, thrown away afterwards). So even a
    sample that tries to encrypt "everything" can only touch the honeypots.
  * The sample runs as an unprivileged user, in its own mount / PID / IPC / UTS namespaces, under a hard
    time limit, and is killed when the limit is reached.
  * Hardening (adversarially tested): the lab wire reaches ONLY the fake internet's own ports - not this
    computer's other services (ssh, printers, a local proxy) - on IPv4, and IPv6 is switched off on it;
    the sandbox's own firewall drops anything not addressed to the fake internet; no set-user-ID programs
    (sudo, su, mount ...) can raise privileges ("no new privileges" + nosuid mounts); the sample has no
    terminal (so it can't type commands into one), a fresh empty key ring, a made-up computer name and
    user list (so nothing personal can end up in the lab log), and limits on processes, memory, file
    size and space (a fork bomb or disk filler can't take this computer down). Anything the sample
    leaves behind (links, pipes, huge files) is read with care, and every one of its processes is killed
    at the end, even ones that hid from the time limit.

While it runs we watch for the sample giving the files back by itself (after the fake internet answers
"you have paid"), for keys in its memory (reusing memcatch.py's key finder, by freezing and dumping the
process WITHOUT killing it, then letting it carry on), and for keys it leaks to the fake internet.
Every key found is checked against the honeypots instantly (we hold the originals).

  sudo python3 detonate.py <sample> --work DIR [--seconds 90] [--answer-ip 10.7.0.1] [--json]

On a kernel without the needed features it does NOT run the sample; it says so plainly and returns 3,
so the caller can fall back to static analysis and memory capture only. Standard library only.
"""
import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fakenet          # noqa: E402
import honeypot         # noqa: E402
import keycheck         # noqa: E402

NS = "rlab"
HOST_IP = "10.7.0.1"
LAB_HOSTNAME = "labpc"
DOCS_SIZE = "256m"                 # the honeypot folder is a RAM disk this big: a sample can't fill the disk
LIMITS = {                         # resource limits for the sample (applied before it starts)
    "nproc": 512,                  # processes (a fork bomb stops here)
    "fsize": 256 * 1024 * 1024,    # largest file it may write
    "as": 4 * 1024 * 1024 * 1024,  # address space
    "nofile": 1024,
    "core": 0,
}
MEM_DUMP_LIMIT = 256 * 1024 * 1024  # bytes of memory copied per process when looking for keys
MEM_MAX_PIDS = 3                    # processes looked at per pass
NS_IP = "10.7.0.2"
VETH_H = "rlab-h"
VETH_P = "rlab-p"


def out(msg, kind=""):
    line = time.strftime("%H:%M:%S ") + (kind + " " if kind else "") + msg
    print(line, flush=True)


def sh(cmd, check=False, timeout=30):
    """Run a command, swallow its noise, never raise on failure unless asked."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (subprocess.TimeoutExpired, OSError) as e:
        if check:
            raise
        return 1, "", str(e)
    if check and r.returncode != 0:
        raise RuntimeError("%s -> %s" % (" ".join(cmd), r.stderr.strip()[:200]))
    return r.returncode, r.stdout, r.stderr


# ---------------------------------------------------------------- capability check
def can_detonate():
    """Return (ok, reason). ok is False when this kernel/tooling can't isolate a sample safely."""
    if sys.platform != "linux":
        return False, "this safe detonation needs Linux (on Windows the lab builds a Windows Sandbox instead)"
    if os.geteuid() != 0:
        return False, "detonation needs administrator rights (run from the Unbrick app, or with sudo)"
    for t in ("ip", "unshare", "mount", "iptables", "setpriv", "pivot_root", "timeout"):
        if not shutil.which(t):
            return False, "a needed system tool (%s) is missing, so the sample was NOT run" % t
    if not os.path.exists("/proc/self/ns/mnt"):
        return False, "this kernel has no namespace support, so the sample was NOT run"
    return True, ""


# ---------------------------------------------------------------- network namespace
def _ns(*cmd, check=True):
    return sh(["ip", "netns", "exec", NS] + list(cmd), check=check)


def net_up(logdir):
    """Create the private netns wired only to the fake internet. Raises on ANY failure (fail closed: the
    sample is never run on a half-built network). The lab wire is closed on this computer's side until
    allow_ports() opens exactly the fake internet's own ports."""
    net_down()                                           # clean any leftover from a previous run
    sh(["ip", "netns", "add", NS], check=True)
    sh(["ip", "link", "add", VETH_H, "type", "veth", "peer", "name", VETH_P], check=True)
    # No IPv6 on the lab wire at all (a link-local address would otherwise reach this computer's services).
    _disable_ipv6_host()
    sh(["ip", "link", "set", VETH_P, "netns", NS], check=True)
    _ns("sh", "-c", "for f in /proc/sys/net/ipv6/conf/*/disable_ipv6; do echo 1 > $f; done", check=False)
    # This computer's side: drop EVERYTHING arriving on the lab wire (IPv4 and IPv6) before it gets an
    # address; allow_ports() later lets through only the fake internet's ports.
    sh(["iptables", "-I", "INPUT", "-i", VETH_H, "-j", "DROP"], check=True)
    sh(["iptables", "-I", "FORWARD", "-i", VETH_H, "-j", "DROP"], check=True)
    sh(["iptables", "-I", "FORWARD", "-o", VETH_H, "-j", "DROP"], check=True)
    if shutil.which("ip6tables"):
        sh(["ip6tables", "-I", "INPUT", "-i", VETH_H, "-j", "DROP"])
        sh(["ip6tables", "-I", "FORWARD", "-i", VETH_H, "-j", "DROP"])
    sh(["ip", "addr", "add", HOST_IP + "/24", "dev", VETH_H], check=True)
    sh(["ip", "link", "set", VETH_H, "up"], check=True)
    _ns("ip", "addr", "add", NS_IP + "/24", "dev", VETH_P)
    _ns("ip", "link", "set", VETH_P, "up")
    _ns("ip", "link", "set", "lo", "up")
    _ns("ip", "route", "add", "default", "via", HOST_IP)
    # Inside the sandbox: funnel EVERY TCP/UDP connection to the fake server, keeping the port (so :53
    # hits fake DNS, :80 fake HTTP ...), and drop anything else that is not addressed to it.
    for proto in ("tcp", "udp"):
        _ns("iptables", "-t", "nat", "-A", "OUTPUT", "!", "-o", "lo",
            "-p", proto, "!", "-d", HOST_IP, "-j", "DNAT", "--to-destination", HOST_IP)
    _ns("iptables", "-A", "OUTPUT", "-o", "lo", "-j", "ACCEPT")
    _ns("iptables", "-A", "OUTPUT", "-d", HOST_IP, "-j", "ACCEPT")
    _ns("iptables", "-P", "OUTPUT", "DROP")
    if shutil.which("ip6tables"):
        _ns("ip6tables", "-P", "OUTPUT", "DROP", check=False)
        _ns("ip6tables", "-A", "OUTPUT", "-o", "lo", "-j", "ACCEPT", check=False)
    # DNS for the namespace -> the fake server.
    os.makedirs("/etc/netns/%s" % NS, exist_ok=True)
    with open("/etc/netns/%s/resolv.conf" % NS, "w") as f:
        f.write("nameserver %s\noptions timeout:1 attempts:1\n" % HOST_IP)


def _disable_ipv6_host():
    for path in ("/proc/sys/net/ipv6/conf/%s/disable_ipv6" % VETH_H,):
        try:
            with open(path, "w") as f:
                f.write("1")
        except OSError:
            pass                                         # no IPv6 in this kernel: nothing to switch off


def allow_ports(opened):
    """Open the lab wire on this computer's side for exactly the ports the fake internet listens on.
    `opened` is fakenet.start()'s list of (name, server). Everything else stays dropped."""
    n = 0
    for name, srv in opened:
        try:
            port = int(srv.server_address[1])
        except Exception:
            continue
        proto = "udp" if name == "dns-udp" else "tcp"
        sh(["iptables", "-I", "INPUT", "-i", VETH_H, "-d", HOST_IP, "-p", proto, "--dport", str(port),
            "-j", "ACCEPT"], check=True)
        n += 1
    return n


def _flush_rules(tool, chain):
    """Remove every rule in `chain` that mentions the lab wire (ours, including leftovers from a crash)."""
    if not shutil.which(tool):
        return
    rc, outp, _ = sh([tool, "-S", chain])
    if rc != 0:
        return
    for line in outp.splitlines():
        if ("-i %s " % VETH_H) in line + " " or ("-o %s " % VETH_H) in line + " ":
            parts = line.split()
            if parts and parts[0] == "-A":
                sh([tool, "-D"] + parts[1:])


def net_down():
    for tool in ("iptables", "ip6tables"):
        for chain in ("INPUT", "FORWARD"):
            _flush_rules(tool, chain)
    sh(["ip", "netns", "del", NS])
    sh(["ip", "link", "del", VETH_H])
    try:
        os.remove("/etc/netns/%s/resolv.conf" % NS)
        os.rmdir("/etc/netns/%s" % NS)
    except OSError:
        pass


# ---------------------------------------------------------------- the in-sandbox bootstrap
# Runs inside `ip netns exec NS unshare --mount --uts --ipc --pid --fork`. Builds a disposable root where
# only the honeypot folder is writable, then becomes an unprivileged user and runs the sample.
BOOTSTRAP = r"""
set -e
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
NR="$1"; DOCS_HOST="$2"; SAMPLE="$3"; RUNNER="$4"; SECS="$5"; PY="$6"; SHIM="$7"; LABHOST="$8"
mount --make-rprivate / 2>/dev/null || true
# A made-up computer name (this is a private UTS namespace: the real one is untouched).
echo "$LABHOST" > /proc/sys/kernel/hostname 2>/dev/null || true
mkdir -p "$NR"
mount -t tmpfs -o nosuid,nodev,size=64m,mode=0755 tmpfs "$NR"
mkdir -p "$NR/proc" "$NR/dev" "$NR/tmp" "$NR/run" "$NR/oldroot" "$NR/home/labuser/Documents" "$NR/opt"
# System folders, READ-ONLY, with set-user-ID programs disarmed (nosuid). Real home and disks never mounted.
for d in usr bin sbin lib lib32 lib64 libx32 etc; do
  if [ -e "/$d" ] && [ ! -L "/$d" ]; then
    mkdir -p "$NR/$d"; mount --bind "/$d" "$NR/$d"; mount -o remount,ro,bind,nosuid,nodev "$NR/$d"
  elif [ -L "/$d" ]; then
    ln -s "$(readlink "/$d")" "$NR/$d"
  fi
done
mount -t proc -o nosuid,nodev,noexec proc "$NR/proc"
mount -t tmpfs -o nosuid,nodev,size=64m tmpfs "$NR/tmp"
mount -t tmpfs -o nosuid,nodev,size=16m,mode=0755 tmpfs "$NR/run"
# Made-up identity files laid over the real /etc ones, so the sample (and so the lab log) never sees this
# computer's name, its users' names or its machine id. resolv.conf points at the fake internet.
E="$NR/run/rlab-etc"; mkdir -p "$E"
printf 'root:x:0:0:root:/root:/bin/sh\nlabuser:x:1000:1000:Lab User:/home/labuser:/bin/sh\nnobody:x:65534:65534:nobody:/nonexistent:/usr/sbin/nologin\n' > "$E/passwd"
printf 'root:x:0:\nlabuser:x:1000:\nnogroup:x:65534:\n' > "$E/group"
echo "$LABHOST" > "$E/hostname"
printf '127.0.0.1 localhost\n127.0.1.1 %s\n' "$LABHOST" > "$E/hosts"
echo 0123456789abcdef0123456789abcdef > "$E/machine-id"
printf 'nameserver 10.7.0.1\noptions timeout:1 attempts:1\n' > "$E/resolv.conf"
over() {  # over <made-up file> <path inside the sandbox>; follows a symlinked /etc file to its target
  t="$2"
  if [ -L "$NR$t" ]; then
    l="$(readlink "$NR$t")"
    case "$l" in /*) t="$l" ;; *) t="$(dirname "$t")/$l" ;; esac
  fi
  case "$t" in /etc/*|/run/*|/etc/../run/*) ;; *) return 0 ;; esac
  [ -e "$NR$t" ] || { mkdir -p "$(dirname "$NR$t")" 2>/dev/null && touch "$NR$t" 2>/dev/null; } || return 0
  mount --bind "$1" "$NR$t"
}
for f in passwd group hostname hosts machine-id resolv.conf; do over "$E/$f" "/etc/$f"; done
# A minimal /dev (no terminal: the sample can't type commands into anyone's terminal).
for n in null zero random urandom full; do
  [ -e "/dev/$n" ] && { touch "$NR/dev/$n"; mount --bind "/dev/$n" "$NR/dev/$n"; }
done
mkdir -p "$NR/dev/shm"; mount -t tmpfs -o nosuid,nodev,size=16m tmpfs "$NR/dev/shm"
# The ONLY writable place with real files: the honeypot RAM disk, bound from the throwaway host folder so
# we can watch it live. The sample binary is bound in read-only.
mount --bind "$DOCS_HOST" "$NR/home/labuser/Documents"
mount -o remount,bind,nosuid,nodev "$NR/home/labuser/Documents"
touch "$NR/opt/sample"; mount --bind "$SAMPLE" "$NR/opt/sample"; mount -o remount,ro,bind,nosuid,nodev "$NR/opt/sample"
touch "$NR/opt/shim.py"; mount --bind "$SHIM" "$NR/opt/shim.py"; mount -o remount,ro,bind,nosuid,nodev "$NR/opt/shim.py"
chown -R 65534:65534 "$NR/home/labuser" 2>/dev/null || true
cd "$NR"
pivot_root "$NR" "$NR/oldroot"
# The real root MUST be gone before the sample starts: if it can't be detached, stop here.
umount -l /oldroot
rmdir /oldroot
cd /home/labuser/Documents
export HOME=/home/labuser USER=labuser LOGNAME=labuser PATH=/usr/bin:/bin:/usr/sbin:/sbin
echo "rlab: sandbox ready"
# Fresh empty key ring + resource limits (shim), then drop to the unprivileged user with no way back to
# root ("no new privileges", empty capability sets), and run the sample under a hard time limit.
exec "$PY" -I -S /opt/shim.py setpriv --reuid 65534 --regid 65534 --clear-groups --no-new-privs \
     --inh-caps=-all --bounding-set=-all \
     timeout --kill-after=5 "$SECS" $RUNNER /opt/sample /home/labuser/Documents
"""

# Runs as root inside the sandbox just before the drop to the unprivileged user: joins a fresh, empty
# session key ring (so the sample can't use keys the person's login session holds) and applies LIMITS.
SHIM = r"""
import ctypes, os, platform, resource, sys
LIM = %r
try:
    nr = {"x86_64": 250, "aarch64": 219, "arm64": 219, "riscv64": 219, "i686": 288, "i386": 288,
          "armv7l": 311, "armv6l": 311, "armv8l": 311, "ppc64le": 271, "s390x": 280}.get(platform.machine())
    if nr:
        ctypes.CDLL(None, use_errno=True).syscall(nr, 1, None)   # KEYCTL_JOIN_SESSION_KEYRING, anonymous
except Exception:
    pass
for name, val in LIM.items():
    try:
        r = getattr(resource, "RLIMIT_" + name.upper())
        resource.setrlimit(r, (val, val))
    except Exception:
        pass
os.execvp(sys.argv[1], sys.argv[1:])
"""



def runner_for(sample):
    """How to start the sample: '' = execute it directly (ELF, or a script with its own #! line),
    else the interpreter to hand it to. Decided by content, not by the copy's file name."""
    try:
        with open(sample, "rb") as f:
            head = f.read(256)
    except OSError:
        head = b""
    if head[:4] == b"\x7fELF" or head[:2] == b"#!":
        return ""                                        # runs itself
    low = sample.lower()
    if low.endswith((".sh", ".bash")):
        return "/bin/sh"
    if low.endswith(".py"):
        return "/usr/bin/python3 -I"
    printable = sum(32 <= c < 127 or c in (9, 10, 13) for c in head)
    if head and printable / len(head) > 0.9:             # looks like a text script -> try Python
        return "/usr/bin/python3 -I"
    return ""                                             # unknown binary: try to execute directly


# ---------------------------------------------------------------- memory key capture (reuses memcatch)
def _load_memcatch():
    scan = os.path.dirname(HERE)                         # ScanAndFix/
    sys.path.insert(0, scan)
    try:
        import memcatch
        return memcatch
    except Exception:
        return None


def _ns_id(pid, kind="pid"):
    try:
        return os.readlink("/proc/%d/ns/%s" % (pid, kind))
    except OSError:
        return None


def _children(pid):
    out = []
    for p in os.listdir("/proc"):
        if not p.isdigit():
            continue
        try:
            with open("/proc/%s/stat" % p) as f:
                ppid = int(f.read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        if ppid == pid:
            out.append(int(p))
    return out


def sandbox_init(proc, wait=5.0):
    """The host PID of the sandbox's first process (PID 1 inside it). Killing it kills everything in the
    sandbox, wherever those processes have wandered off to."""
    end = time.time() + wait
    while time.time() < end:
        for c in _children(proc.pid):
            if _ns_id(c) and _ns_id(c) != _ns_id(os.getpid()):
                return c
        if proc.poll() is not None:
            return None
        time.sleep(0.05)
    return None


def find_sample_pids(lab_ns):
    """Host PIDs of processes inside the lab's own PID namespace (never anything else on this computer)."""
    pids = []
    if not lab_ns:
        return pids
    for p in os.listdir("/proc"):
        if p.isdigit() and _ns_id(int(p)) == lab_ns:
            pids.append(int(p))
    return pids


def kill_sandbox(init_pid, lab_ns):
    """SIGKILL every process in the lab's PID namespace (the init first: the kernel then kills the rest)."""
    if init_pid:
        try:
            os.kill(init_pid, signal.SIGKILL)
        except OSError:
            pass
    for _ in range(20):
        left = find_sample_pids(lab_ns)
        if not left:
            return 0
        for p in left:
            try:
                os.kill(p, signal.SIGKILL)
            except OSError:
                pass
        time.sleep(0.1)
    return len(find_sample_pids(lab_ns))


def _dump(pid, outdir, limit=MEM_DUMP_LIMIT, chunk=16 * 1024 * 1024):
    """Copy the writable memory of one lab process to a file with a SAFE name (the sample controls its
    own process name, so it is never used in a path), at most `limit` bytes, a piece at a time."""
    path = os.path.join(outdir, "proc-%d.mem" % pid)
    total = 0
    with open("/proc/%d/maps" % pid) as maps, open("/proc/%d/mem" % pid, "rb", 0) as mem, \
            open(path, "wb") as o:
        for line in maps:
            try:
                addr, perms = line.split()[:2]
                a, b = (int(x, 16) for x in addr.split("-"))
            except ValueError:
                continue
            if "r" not in perms or "w" not in perms:
                continue
            while a < b and total < limit:
                n = min(b - a, chunk, limit - total)
                try:
                    mem.seek(a)
                    data = mem.read(n)
                except (OSError, ValueError, OverflowError):
                    break
                if not data:
                    break
                o.write(data)
                total += len(data)
                a += n
            if total >= limit:
                break
    return path, total


def capture_memory_keys(outdir, lab_ns, skip=None):
    """Freeze a lab process briefly, copy its memory, search it for AES keys, let it carry on (no kill).
    Only processes inside the lab's PID namespace are ever touched; each copy is deleted after the search."""
    mc = _load_memcatch()
    if mc is None:
        return []
    keys = []
    for pid in [p for p in find_sample_pids(lab_ns) if p != skip][:MEM_MAX_PIDS]:
        if pid in getattr(mc, "ME", set()):
            continue
        try:
            os.kill(pid, signal.SIGSTOP)                 # freeze so the key can't be wiped mid-copy
        except OSError:
            continue
        path = None
        try:
            path, size = _dump(pid, outdir)
        except Exception:
            pass
        finally:
            try:
                os.kill(pid, signal.SIGCONT)             # resume: let the sample continue (maybe self-decrypt)
            except OSError:
                pass
        if path:
            try:
                keys.extend(mc.find_keys(path, max_bytes=MEM_DUMP_LIMIT))
            except Exception:
                pass
            try:
                os.remove(path)
            except OSError:
                pass
    return sorted(set(keys))


# ---------------------------------------------------------------- recovery check
def recover_from_keys(docs_host, originals, mem_keys, net_keys):
    """Try every caught key against the honeypots. Returns (working_keys, restored_now).

    working_keys: keys proven to unlock a honeypot (safe to try on the person's real files next).
    restored_now: honeypots that are already back to their original content (the sample decrypted them
                  itself after the fake 'paid' reply)."""
    pairs = []
    for path, data, orig in honeypot.locked_pairs(docs_host):
        pairs.append((data, orig))
    restored = 0
    man = honeypot.originals()
    for name, data in man.items():
        if honeypot.safe_read(os.path.join(docs_host, name), limit=len(data) + 1) == data:
            restored += 1
    candidates = []
    for k in mem_keys:
        try:
            candidates.append(bytes.fromhex(k))
        except ValueError:
            pass
    for item in net_keys:
        if item.get("hex"):
            try:
                candidates.append(bytes.fromhex(item["hex"]))
            except ValueError:
                pass
    working = []
    for k in candidates:
        hit = keycheck.unlocks_any(pairs, k)
        if hit:
            working.append(k.hex())
    return sorted(set(working)), restored


# ---------------------------------------------------------------- main
def _python_for_sandbox():
    for p in ("/usr/bin/python3", "/bin/python3"):
        if os.path.isfile(p):
            return p
    return sys.executable


def _ram_disk(path, size=DOCS_SIZE):
    """Mount a size-limited RAM disk at `path` (on this computer's side) for the honeypots."""
    rc, _, _ = sh(["mount", "-t", "tmpfs", "-o", "nosuid,nodev,noexec,size=%s,mode=0700" % size, "tmpfs", path])
    return rc == 0


def detonate(sample, work, seconds=90, answer_ip=HOST_IP):
    report = {"sample": os.path.basename(sample), "ran": False, "reason": "",
              "restored_by_itself": 0, "honeypots_locked": 0,
              "keys_in_memory": [], "keys_in_traffic": [], "working_keys": [], "fakenet_log": ""}
    ok, why = can_detonate()
    if not ok:
        report["reason"] = why
        out("WARNING " + why)
        return report

    work = os.path.abspath(work)
    docs = os.path.join(work, "docs")
    logdir = os.path.join(work, "fakenet")
    memdir = os.path.join(work, "memory")
    for d in (work, docs, logdir, memdir):
        os.makedirs(d, mode=0o700, exist_ok=True)
        if os.path.islink(d) or not os.path.isdir(d):
            report["reason"] = "unsafe-workdir"
            out("WARNING the lab's working folder is not safe to use; the sample was NOT run")
            return report
    os.chmod(work, 0o700)
    shutil.rmtree(docs, ignore_errors=True)               # nothing a previous sample left behind (links never followed)
    os.makedirs(docs, mode=0o700, exist_ok=True)
    ram = _ram_disk(docs)                                # a sample can't fill this computer's disk
    honeypot.plant(docs)
    originals = honeypot.originals()
    out("planted %d honeypot files; the sample will only ever see these" % len(originals))

    lab = fakenet.Lab(logdir, answer_ip)
    report["fakenet_log"] = lab.logfile
    ext = os.path.splitext(sample)[1].lower()
    sample_copy = os.path.join(work, "sample" + (ext if re.match(r"^\.[a-z0-9]{1,6}$", ext) else ""))
    shutil.copyfile(sample, sample_copy)                 # never run the original
    os.chmod(sample_copy, 0o755)                          # so an ELF sample can be executed in the sandbox
    shim = os.path.join(work, "shim.py")
    with open(shim, "w") as f:
        f.write(SHIM % (LIMITS,))

    newroot = "/run/rlab-root-%d" % os.getpid()
    proc = None
    init_pid = lab_ns = None
    servers = []
    try:
        net_up(logdir)
        servers = fakenet.start(lab, bind=HOST_IP)       # listens ONLY on the lab wire's address
        if not allow_ports(servers):
            raise RuntimeError("fake internet could not open any port")
        out("fake internet is up on %s; nothing can leave this computer" % answer_ip)

        runner = runner_for(sample_copy)
        bootstrap = os.path.join(work, "bootstrap.sh")
        with open(bootstrap, "w") as f:
            f.write(BOOTSTRAP)
        cmd = ["ip", "netns", "exec", NS,
               "unshare", "--mount", "--uts", "--ipc", "--pid", "--fork", "--kill-child",
               "/bin/sh", bootstrap, newroot, docs, sample_copy, runner, str(int(seconds)),
               _python_for_sandbox(), shim, LAB_HOSTNAME]
        out("detonating a COPY of the sample in isolation (time limit %ds)..." % seconds)
        sample_log_path = os.path.join(logdir, "sample.log")
        sample_log = open(sample_log_path, "wb")
        # No terminal and no input: own session (no controlling terminal) and stdin from /dev/null.
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=sample_log, stderr=subprocess.STDOUT,
                                start_new_session=True)
        init_pid = sandbox_init(proc)
        lab_ns = _ns_id(init_pid) if init_pid else None

        # Watch while it runs: note when it starts locking files, and grab memory keys while it is busy.
        mem_keys = []
        max_locked = 0
        encryption_seen = False
        deadline = time.time() + seconds + 8
        grabbed = 0
        while proc.poll() is None and time.time() < deadline:
            time.sleep(2)
            n_locked = len(honeypot.locked_pairs(docs))
            if n_locked:
                encryption_seen = True
                max_locked = max(max_locked, n_locked)
            if grabbed < 2 and (time.time() > deadline - seconds + 3 + grabbed * (seconds / 3)):
                got = capture_memory_keys(memdir, lab_ns, skip=init_pid)
                if got:
                    mem_keys.extend(got)
                    out("FIXED caught %d key(s) in the sample's memory" % len(set(mem_keys)))
                grabbed += 1
        if proc.poll() is None:
            # One last memory pass in case it was mid-encrypt at the deadline.
            mem_keys.extend(capture_memory_keys(memdir, lab_ns, skip=init_pid))
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        left = kill_sandbox(init_pid, lab_ns)            # everything in the sandbox, even hidden children
        try:
            proc.kill()
            proc.wait(timeout=5)
        except Exception:
            pass
        sample_log.close()
        mem_keys = sorted(set(mem_keys))
        try:
            with open(sample_log_path, "rb") as f:
                report["ran"] = b"rlab: sandbox ready" in f.read(4096)
        except OSError:
            report["ran"] = False
        if not report["ran"]:
            report["reason"] = "sandbox-not-ready"
            out("WARNING the sandbox could not be fully built on this computer, so the sample was NOT run")
        if left:
            out("WARNING %d lab process(es) would not stop; restart the computer to be sure" % left)

        net_keys = lab.keys
        working, restored = recover_from_keys(docs, originals, mem_keys, net_keys)
        still_locked = len(honeypot.locked_pairs(docs))
        report["keys_in_memory"] = mem_keys
        report["keys_in_traffic"] = net_keys
        report["working_keys"] = working
        report["encryption_seen"] = encryption_seen
        report["honeypots_locked_peak"] = max_locked
        report["honeypots_still_locked"] = still_locked
        # "Gave the files back by itself" only counts if the sample actually locked them first.
        report["restored_by_itself"] = restored if encryption_seen else 0

        if report["ran"] and not encryption_seen:
            out("the sample did not lock any honeypot in the lab (it may need Windows, a password, "
                "or a condition the lab did not meet)")
        if encryption_seen and restored and still_locked == 0:
            out("FIXED the sample gave the files back by itself after the fake 'paid' reply "
                "(%d honeypots restored)" % restored)
        if working:
            out("FIXED %d caught key(s) unlock the honeypots - these can now be tried on the real files" % len(working))
        if net_keys:
            out("the sample leaked %d key-like value(s) to the fake internet (see leaked-keys.json)" % len(net_keys))
        if encryption_seen and not (restored or working):
            out("no key recovered from this sample in the lab (strong, correctly-used encryption, most likely)")
    except Exception as e:
        out("WARNING detonation stopped early (%s); the real files were never touched" % type(e).__name__)
        report["reason"] = type(e).__name__
        report["ran"] = False
    finally:
        if proc is not None:
            kill_sandbox(init_pid, lab_ns)
            try:
                if proc.poll() is None:
                    proc.kill()
            except OSError:
                pass
        for _, srv in servers:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass
        net_down()
        sh(["umount", "-l", newroot])
        shutil.rmtree(newroot, ignore_errors=True)
        # Leave no live ransomware or memory copies behind; keep only the logs.
        for p in (sample_copy, shim):
            try:
                os.remove(p)
            except OSError:
                pass
        shutil.rmtree(memdir, ignore_errors=True)
        if ram:
            sh(["umount", "-l", docs])
    return report


def main(argv=None):
    a = argparse.ArgumentParser(description="Safely detonate a ransomware sample against honeypots (Linux/Pi).")
    a.add_argument("sample")
    a.add_argument("--work", required=True, help="throwaway working folder (wiped between runs)")
    a.add_argument("--seconds", type=int, default=90)
    a.add_argument("--answer-ip", default=HOST_IP)
    a.add_argument("--json", action="store_true")
    o = a.parse_args(argv)
    if not os.path.isfile(o.sample):
        out("WARNING can't find that sample file")
        return 2
    rep = detonate(o.sample, o.work, seconds=o.seconds, answer_ip=o.answer_ip)
    if o.json:
        print(json.dumps(rep, indent=1))
    return 0 if rep["ran"] else 3


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        net_down()
        out("stopped")
        sys.exit(130)
    except Exception as e:                                # plain English, never a traceback
        try:
            net_down()
        except Exception:
            pass
        out("WARNING the lab stopped (%s); your real files were never touched" % type(e).__name__)
        sys.exit(1)
