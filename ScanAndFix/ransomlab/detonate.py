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
    for t in ("ip", "unshare", "mount", "iptables"):
        if not shutil.which(t):
            return False, "a needed system tool (%s) is missing, so the sample was NOT run" % t
    if not os.path.exists("/proc/self/ns/mnt"):
        return False, "this kernel has no namespace support, so the sample was NOT run"
    return True, ""


# ---------------------------------------------------------------- network namespace
def net_up(logdir):
    """Create the private netns wired only to the fake internet. Returns nothing; raises on hard failure."""
    net_down()                                           # clean any leftover from a previous run
    sh(["ip", "netns", "add", NS], check=True)
    sh(["ip", "link", "add", VETH_H, "type", "veth", "peer", "name", VETH_P], check=True)
    sh(["ip", "link", "set", VETH_P, "netns", NS], check=True)
    sh(["ip", "addr", "add", HOST_IP + "/24", "dev", VETH_H], check=True)
    sh(["ip", "link", "set", VETH_H, "up"], check=True)
    sh(["ip", "-n", NS, "addr", "add", NS_IP + "/24", "dev", VETH_P], check=True)
    sh(["ip", "-n", NS, "link", "set", VETH_P, "up"], check=True)
    sh(["ip", "-n", NS, "link", "set", "lo", "up"], check=True)
    sh(["ip", "-n", NS, "route", "add", "default", "via", HOST_IP], check=True)
    # Funnel EVERYTHING the sample sends to the fake server, keeping the port (so :53 hits fake DNS,
    # :80 hits fake HTTP, and so on). Done in the netns OUTPUT chain, before routing.
    for proto in ("tcp", "udp"):
        sh(["ip", "netns", "exec", NS, "iptables", "-t", "nat", "-A", "OUTPUT",
            "-p", proto, "!", "-d", HOST_IP, "-j", "DNAT", "--to-destination", HOST_IP])
    # Let the sample reach the fake server even when the host firewall defaults to DROP (e.g. ufw):
    # accept ONLY what arrives on the lab wire, nothing else.
    sh(["iptables", "-I", "INPUT", "-i", VETH_H, "-j", "ACCEPT"])
    # Make doubly sure nothing is forwarded off this computer (DNAT already keeps it local).
    sh(["iptables", "-I", "FORWARD", "-i", VETH_H, "-j", "DROP"])
    sh(["iptables", "-I", "FORWARD", "-o", VETH_H, "-j", "DROP"])
    # DNS for the namespace -> the fake server.
    os.makedirs("/etc/netns/%s" % NS, exist_ok=True)
    with open("/etc/netns/%s/resolv.conf" % NS, "w") as f:
        f.write("nameserver %s\noptions timeout:1 attempts:1\n" % HOST_IP)


def net_down():
    sh(["iptables", "-D", "INPUT", "-i", VETH_H, "-j", "ACCEPT"])
    sh(["iptables", "-D", "FORWARD", "-i", VETH_H, "-j", "DROP"])
    sh(["iptables", "-D", "FORWARD", "-o", VETH_H, "-j", "DROP"])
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
NR="$1"; DOCS_HOST="$2"; SAMPLE="$3"; RUNNER="$4"; SECS="$5"
mount --make-rprivate / 2>/dev/null || true
mkdir -p "$NR"
mount -t tmpfs tmpfs "$NR"
mkdir -p "$NR/proc" "$NR/dev" "$NR/tmp" "$NR/run" "$NR/oldroot" "$NR/home/labuser/Documents" "$NR/opt"
# System folders, READ-ONLY. The real home and real disks are never mounted.
for d in usr bin sbin lib lib32 lib64 libx32 etc; do
  if [ -e "/$d" ]; then mkdir -p "$NR/$d"; mount --bind "/$d" "$NR/$d"; mount -o remount,ro,bind "$NR/$d"; fi
done
mount -t proc proc "$NR/proc"
mount -t tmpfs tmpfs "$NR/tmp"
mount -t tmpfs tmpfs "$NR/run"
# A minimal /dev.
for n in null zero random urandom full tty; do
  [ -e "/dev/$n" ] && { touch "$NR/dev/$n"; mount --bind "/dev/$n" "$NR/dev/$n"; }
done
# The ONLY writable place with real files: the honeypot folder, bound from a throwaway host folder so we
# can watch it live. The sample binary is bound in read-only.
mount --bind "$DOCS_HOST" "$NR/home/labuser/Documents"
touch "$NR/opt/sample"; mount --bind "$SAMPLE" "$NR/opt/sample"; mount -o remount,ro,bind "$NR/opt/sample"
chown -R 65534:65534 "$NR/home/labuser" 2>/dev/null || true
cd "$NR"
pivot_root "$NR" "$NR/oldroot"
umount -l /oldroot 2>/dev/null || true
cd /home/labuser/Documents
export HOME=/home/labuser USER=labuser LOGNAME=labuser PATH=/usr/bin:/bin:/usr/sbin:/sbin
# Drop to the unprivileged user and run the sample against the honeypots, under a hard time limit.
exec setpriv --reuid 65534 --regid 65534 --clear-groups \
     timeout --kill-after=5 "$SECS" $RUNNER /opt/sample /home/labuser/Documents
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


def find_sample_pids():
    """PIDs on the host whose command line mentions our sandbox (the sample and its children)."""
    pids = []
    for p in os.listdir("/proc"):
        if not p.isdigit():
            continue
        try:
            with open("/proc/%s/cmdline" % p, "rb") as f:
                cl = f.read().replace(b"\x00", b" ").decode("latin1", "replace")
        except OSError:
            continue
        if "/opt/sample" in cl or "/home/labuser/Documents" in cl:
            pids.append(int(p))
    return pids


def capture_memory_keys(outdir):
    """Freeze the sample briefly, copy its memory, search it for AES keys, let it carry on (no kill)."""
    mc = _load_memcatch()
    if mc is None:
        return []
    keys = []
    for pid in find_sample_pids():
        if pid in getattr(mc, "ME", set()):
            continue
        try:
            os.kill(pid, signal.SIGSTOP)                 # freeze so the key can't be wiped mid-copy
        except OSError:
            continue
        try:
            path, size = mc.dump(pid, outdir)
            keys.extend(mc.find_keys(path))
        except Exception:
            pass
        finally:
            try:
                os.kill(pid, signal.SIGCONT)             # resume: let the sample continue (maybe self-decrypt)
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
        p = os.path.join(docs_host, name)
        try:
            with open(p, "rb") as f:
                if f.read() == data:
                    restored += 1
        except OSError:
            pass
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
        os.makedirs(d, exist_ok=True)
    honeypot.plant(docs)
    originals = honeypot.originals()
    out("planted %d honeypot files; the sample will only ever see these" % len(originals))

    lab = fakenet.Lab(logdir, answer_ip)
    report["fakenet_log"] = lab.logfile
    ext = os.path.splitext(sample)[1].lower()
    sample_copy = os.path.join(work, "sample" + (ext if re.match(r"^\.[a-z0-9]{1,6}$", ext) else ""))
    shutil.copyfile(sample, sample_copy)                 # never run the original
    os.chmod(sample_copy, 0o755)                          # so an ELF sample can be executed in the sandbox

    newroot = "/run/rlab-root-%d" % os.getpid()
    proc = None
    try:
        net_up(logdir)
        fakenet.start(lab, bind="0.0.0.0")               # listens on HOST_IP (and everywhere) in root ns
        out("fake internet is up on %s; nothing can leave this computer" % answer_ip)

        runner = runner_for(sample_copy)
        bootstrap = os.path.join(work, "bootstrap.sh")
        with open(bootstrap, "w") as f:
            f.write(BOOTSTRAP)
        cmd = ["ip", "netns", "exec", NS,
               "unshare", "--mount", "--uts", "--ipc", "--pid", "--fork", "--kill-child",
               "/bin/sh", bootstrap, newroot, docs, sample_copy, runner, str(int(seconds))]
        out("detonating a COPY of the sample in isolation (time limit %ds)..." % seconds)
        sample_log = open(os.path.join(logdir, "sample.log"), "wb")
        proc = subprocess.Popen(cmd, stdout=sample_log, stderr=subprocess.STDOUT)
        report["ran"] = True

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
                got = capture_memory_keys(memdir)
                if got:
                    mem_keys.extend(got)
                    out("FIXED caught %d key(s) in the sample's memory" % len(set(mem_keys)))
                grabbed += 1
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.send_signal(signal.SIGKILL)
        # One last memory pass in case it was mid-encrypt at the deadline.
        mem_keys.extend(capture_memory_keys(memdir))
        mem_keys = sorted(set(mem_keys))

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

        if not encryption_seen:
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
    finally:
        if proc and proc.poll() is None:
            try:
                proc.send_signal(signal.SIGKILL)
            except OSError:
                pass
        net_down()
        sh(["umount", "-l", newroot])
        shutil.rmtree(newroot, ignore_errors=True)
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
