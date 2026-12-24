#!/usr/bin/env python3
"""Unbrick Guardian tripwire for the Mac: stays on the computer after the stick is removed.
  python3 tripwire-mac.py <install folder> [<home folder> ...]
Run by launchd (installed by guardian-unix.sh). Every 5 seconds it fingerprints (SHA-256) the reference
files that canary.py put in each user's Documents, Desktop and Pictures. Nothing but ransomware touches
those, so when one is changed or locked it:
  1. finds the program writing the most into the users' folders (ps + lsof, plus each process's
     disk-write counter) and freezes it on the spot (SIGSTOP: it can't lock any more files),
  2. turns Wi-Fi off (stops it spreading or sending files out),
  3. saves evidence to <install folder>/Quarantine/tripwire-<time>/: the program's path, a locked
     (password "infected") copy of it, its open files, a memory map (vmmap) and a stack sample (sample),
  4. tells the person with a notification and virus-scans the copy. The program stays frozen, never ended: if it was
     a mistake, it can carry on with nothing lost.
Reference files that simply disappear (moved to the Bin) are only reported: that's usually a person tidying up.
Never deletes anything. Standard library only. Every line is plain English; nothing raw reaches the person.
"""
import os, sys, time, signal, hashlib, subprocess, platform, shutil, threading, ctypes, ctypes.util

POLL = 5            # seconds between checks
RESCAN = 300        # look for newly placed reference files this often
SAMPLE = 1.5        # seconds spent measuring who is writing
MAX_COPY = 200 * 1024 * 1024
MAC = platform.system() == "Darwin"
ME = {os.getpid(), os.getppid()}
# operating-system programs that are never blamed (most also live in the system folders below); tools such
# as zip, openssl or osascript are NOT on this list, because ransomware can use them too
SAFE_NAMES = {"launchd", "kernel_task", "init", "systemd", "loginwindow", "WindowServer", "Finder", "Dock",
              "mds", "mds_stores", "mdworker", "mdworker_shared", "backupd", "fseventsd", "sshd"}
SYSTEM_DIRS = ("/System/", "/usr/libexec/", "/usr/sbin/", "/sbin/", "/usr/lib/systemd/", "/lib/systemd/")


def say(t):
    print(time.strftime("%H:%M:%S ") + t, flush=True)


def short(path):
    """Show a path without the person's account name: /Users/<name>/Documents/x -> ~/Documents/x"""
    parts = (path or "").split("/")
    if len(parts) > 3 and parts[1] in ("Users", "home"):
        return "~/" + "/".join(parts[3:])
    return path


def run(cmd, timeout=30, **kw):
    """Run a command; never raise. Returns (exit code, output text)."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout, **kw)
        return r.returncode, r.stdout + r.stderr
    except (OSError, subprocess.SubprocessError, ValueError):
        return 127, ""


DEST = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].strip() else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.join(DEST, "ScanAndFix")
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.dirname(os.path.abspath(__file__)))
try:
    import canary
except Exception:
    canary = None
HOMES_ARG = [os.path.realpath(h) for h in sys.argv[2:] if h.strip() and os.path.isdir(h)]


# ---------------------------------------------------------------- reference files

def homes():
    if HOMES_ARG:
        return HOMES_ARG
    try:
        return [os.path.realpath(h) for h in canary.homes()]
    except Exception:
        return []


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


_expected = {}
def expected(name, maker):
    """Fingerprint of the original: the copy canary.py kept, else rebuilt (canary's files never change)."""
    if name not in _expected:
        vault = os.path.join(DEST, "Vault", platform.node().split(".")[0] or "computer", name)
        try:
            _expected[name] = sha(vault)
        except OSError:
            try:
                _expected[name] = hashlib.sha256(maker(name)).hexdigest()
            except Exception:
                _expected[name] = None
    return _expected[name]


def references():
    if canary is None:
        return []
    out = []
    for h in homes():
        for folder, (name, maker) in canary.FILES.items():
            out.append((os.path.join(h, folder, name), name, maker))
    return out


def locked_sibling(path, want):
    """Ransomware usually writes '<name>.locked' (or any longer name) and removes the original.
    A person renaming the file leaves its contents as they were: that isn't a locked copy."""
    d, base = os.path.split(path)
    try:
        names = [e for e in os.listdir(d) if e != base and e.startswith(base)]
    except OSError:                        # a folder macOS keeps private: ask for the usual names one by one
        return any(os.path.lexists(path + e) for e in (".locked", ".encrypted", ".enc", ".crypt", ".crypted", ".lock"))
    for e in names:
        try:
            if sha(os.path.join(d, e)) != want:
                return True
        except IsADirectoryError:
            pass
        except OSError:
            return True
    return False


def size_and_date(path):
    st = os.stat(path)
    return st.st_size, st.st_mtime_ns


# ---------------------------------------------------------------- who is writing

class RUsage(ctypes.Structure):          # struct rusage_info_v2 from <sys/resource.h>
    _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [(n, ctypes.c_uint64) for n in (
        "user_time", "system_time", "pkg_idle_wkups", "interrupt_wkups", "pageins", "wired_size",
        "resident_size", "phys_footprint", "proc_start_abstime", "proc_exit_abstime", "child_user_time",
        "child_system_time", "child_pkg_idle_wkups", "child_interrupt_wkups", "child_pageins",
        "child_elapsed_abstime", "diskio_bytesread", "diskio_byteswritten")]

LIBPROC = None
if MAC:
    try:
        LIBPROC = ctypes.CDLL(ctypes.util.find_library("proc") or "/usr/lib/libproc.dylib")
    except OSError:
        LIBPROC = None


def written(pid):
    """Bytes this process has written so far (None if unknown)."""
    if LIBPROC is not None:
        ru = RUsage()
        try:
            if LIBPROC.proc_pid_rusage(int(pid), 2, ctypes.byref(ru)) == 0:
                return int(ru.diskio_byteswritten)
        except Exception:
            return None
        return None
    try:                                   # Linux (used when testing the logic in a VM)
        with open(f"/proc/{pid}/io") as f:
            for line in f:
                if line.startswith("wchar:"):
                    return int(line.split()[1])
    except (OSError, ValueError):
        return None
    return None


def ended_children(pid):
    """A counter that rises whenever a program this one started has ended (None if unknown)."""
    if LIBPROC is not None:
        ru = RUsage()
        try:
            if LIBPROC.proc_pid_rusage(int(pid), 2, ctypes.byref(ru)) == 0:
                return ru.child_user_time + ru.child_system_time
        except Exception:
            pass
        return None
    try:
        with open(f"/proc/{pid}/stat") as f:
            return int(f.read().rsplit(")", 1)[1].split()[8])
    except (OSError, ValueError, IndexError):
        return None


def exe_path(pid):
    if LIBPROC is not None:
        buf = ctypes.create_string_buffer(4096)
        try:
            if LIBPROC.proc_pidpath(int(pid), buf, 4096) > 0:
                return buf.value.decode(errors="replace")
        except Exception:
            pass
    try:
        return os.readlink(f"/proc/{pid}/exe")
    except OSError:
        pass
    _, out = run(["ps", "-o", "comm=", "-p", str(pid)], timeout=10)
    return out.strip()


def processes():
    """pid -> (name, executable path, parent's pid) from ps."""
    code, out = run(["ps", "-Ao", "pid=,ppid=,comm="], timeout=20)
    procs = {}
    for line in out.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            pid = int(parts[0])
            if pid > 1 and pid not in ME:
                procs[pid] = (os.path.basename(parts[2]), parts[2], int(parts[1]))
    return procs


def open_in_homes(roots, parents=None):
    """pid -> {path: open for writing?} for files open (or working folders) inside the users' own folders, not their Library.
    parents, if given, is filled with pid -> parent's pid."""
    hits = {}
    code, out = run(["lsof", "-nP", "-w", "-R", "-F", "pRan"], timeout=20)
    pid = None; mode = ""
    for line in out.splitlines():
        if not line:
            continue
        k, v = line[0], line[1:]
        if k == "p":
            pid = int(v) if v.isdigit() else None
        elif k == "R" and parents is not None and v.isdigit():
            parents[pid] = int(v)
        elif k == "a":
            mode = v
        elif k == "n" and pid is not None:
            for r in roots:
                if v.startswith(r + "/") and not v.startswith(r + "/Library/") and "/." not in v[len(r):]:
                    h = hits.setdefault(pid, {}); h[v] = h.get(v, False) or mode in ("w", "u")
                    break
            mode = ""
    return hits


def one_file_helpers(roots, at_first, found):
    """Note programs that have only just started and were given a file of the user's to work on (pid -> parent's pid): some
    ransomware is a script that starts openssl or zip once per file. Each is gone too quickly for lsof to see it."""
    _, out = run(["ps", "-Ao", "pid=,ppid=,args="], timeout=20)
    for line in out.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit() and int(parts[0]) not in at_first and int(parts[1]) not in ME \
                and any(r + "/" in parts[2] and r + "/Library/" not in parts[2] for r in roots):
            found[int(parts[0])] = int(parts[1])


def system_process(name, path):
    return name in SAFE_NAMES or (path or "").startswith(SYSTEM_DIRS)


def find_culprit(roots, again=True):
    """(pid, name, binary path, why) of the program writing most into the users' folders now, or None."""
    at_first = processes(); procs = dict(at_first)
    before = {p: written(p) for p in procs}; ended = {p: ended_children(p) for p in procs}
    looks, parents, helpers = [], {}, {}
    t_end = time.time() + SAMPLE
    while len(looks) < 2 or time.time() < t_end:    # a few looks: files are opened and closed fast
        until = time.time() + 0.6
        while looks and time.time() < until:
            one_file_helpers(roots, at_first, helpers); time.sleep(0.02)
        looks.append(open_in_homes(roots, parents))
        for p, v in processes().items(): procs.setdefault(p, v)

    def blamed(p):
        """A script that starts one short-lived program per file (openssl, zip): it's the script that has to be stopped."""
        for _ in range(4):
            parent = parents.get(p) or (procs[p][2] if p in procs else 0)
            if p in at_first or parent not in procs or system_process(*procs[parent][:2]):
                break
            p = parent
        return p

    parents.update(helpers)
    hits = {}                                       # pid -> [files opened or closed while looking, files held open to write, files read]
    for p in {p for look in looks for p in look}:
        if p in ME or p <= 1:
            continue
        if p not in procs:
            path = exe_path(p); procs[p] = (os.path.basename(path) or "?", path, 0)
        files = [look.get(p, {}) for look in looks]
        every = set().union(*files)
        writes = {f for f in every if any(x.get(f) for x in files)}
        moving = {f for f in writes if not all(f in x for x in files)}
        h = hits.setdefault(blamed(p), [0, 0, 0])
        h[0] += len(moving); h[1] += len(writes) - len(moving); h[2] += len(every) - len(writes)
    scripts = [blamed(p) for p in helpers]
    for p in set(scripts) & set(at_first):          # one after the other: seen twice, or once while others came and went
        if scripts.count(p) >= 2 or (ended_children(p) or 0) > (ended[p] or 0):
            hits.setdefault(p, [0, 0, 0])[0] += scripts.count(p)
    best = None
    for p, (moving, held, read) in hits.items():
        name, path = procs[p][:2]
        b0, b1 = before.get(p), written(p)
        delta = (b1 - (b0 or 0)) if b1 is not None and (b0 is not None or p not in at_first) else 0
        # Only a program tied to the users' folders can be blamed: one going through files there, one writing to a file it
        # has open there, or one with files (or its working folder) there that is also writing heavily. Busy programs
        # elsewhere (a backup, a build, a download) are never frozen just for writing a lot, and neither is a program that
        # only has its document or photo catalogue open and isn't writing anything.
        if not (moving or (held and delta > 0) or (read and delta >= 2_000_000)):
            continue
        path = exe_path(p) or path
        if system_process(name, path) or system_process(os.path.basename(path), path):
            continue
        try: os.kill(p, 0); there = True
        except OSError as e: there = isinstance(e, PermissionError)
        score = (there, delta + 256_000_000 * moving + 8_000_000 * held)      # freezing one that has ended stops nothing
        if best is None or score > best[0]:
            best = (score, p, name, path, delta)
    if best is None:
        return find_culprit(roots, False) if again else None        # between two files just now, perhaps: one more look
    _, p, name, path, delta = best
    return p, name, path, (f"wrote {delta // 1024} KB in a moment and " if delta >= 1024 else "") + "was working on your files"


# ---------------------------------------------------------------- responses

def wifi_devices():
    code, out = run(["networksetup", "-listallhardwareports"], timeout=20)
    devices, port = [], ""
    for line in out.splitlines():
        if line.startswith("Hardware Port:"):
            port = line.split(":", 1)[1].strip()
        elif line.startswith("Device:") and port in ("Wi-Fi", "AirPort"):
            devices.append(line.split(":", 1)[1].strip())
    return devices


WIFI_OFF, WIFI_WAS_OFF = "Wi-Fi switched off", "Wi-Fi was already off"

def wifi_off():
    if not shutil.which("networksetup"):
        return "Wi-Fi control isn't available on this computer"
    devices = wifi_devices()
    if not devices:
        return "no Wi-Fi on this computer"
    on = [d for d in devices if not run(["networksetup", "-getairportpower", d], timeout=20)[1].rstrip().endswith("Off")]
    if not on:
        return WIFI_WAS_OFF
    done = [d for d in on if run(["networksetup", "-setairportpower", d, "off"], timeout=20)[0] == 0]
    return WIFI_OFF if done else "Wi-Fi could not be switched off"


def cable_in_use():
    """Is this Mac on the network some other way (a cable, a phone) once the Wi-Fi is off?"""
    m = [l.split(":", 1)[1].strip() for l in run(["route", "-n", "get", "default"], timeout=10)[1].splitlines() if l.strip().startswith("interface:")]
    return bool(m) and m[0].startswith("en") and m[0] not in wifi_devices()


def console_user():
    """(name, uid) of the person at the screen, or None."""
    try:
        st = os.stat("/dev/console")
        if st.st_uid == 0:
            return None
        import pwd
        return pwd.getpwuid(st.st_uid).pw_name, st.st_uid
    except (OSError, KeyError, ImportError):
        return None


def notify(title, text, dialog=False):
    if not shutil.which("osascript"):
        return
    esc = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')
    script = f'display notification "{esc(text)}" with title "{esc(title)}" sound name "Basso"'
    who = console_user()
    prefix = ["launchctl", "asuser", str(who[1]), "sudo", "-u", who[0]] if (who and os.geteuid() == 0) else []
    run(prefix + ["osascript", "-e", script], timeout=20)
    if dialog:            # a notification can be silenced; a dialog can't be missed. Don't wait for it.
        alert = f'display alert "{esc(title)}" message "{esc(text)}" as critical'
        try:
            subprocess.Popen(prefix + ["osascript", "-e", alert], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass


def lock_copy(src, qd):
    """Copy a file into the quarantine folder inside a password-protected zip (password: infected)."""
    try:
        if not os.path.isfile(src) or os.path.getsize(src) > MAX_COPY:
            return None
        z = os.path.join(qd, os.path.basename(src) + ".zip")
        if shutil.which("zip") and run(["zip", "-q", "-j", "-P", "infected", z, src], timeout=120)[0] == 0:
            return z
    except OSError:
        pass
    return None


def evidence(pid, name, path, qd):
    """Save what is known about the frozen program. Returns the files worth a virus scan."""
    def save(fn, text):
        with open(os.path.join(qd, fn), "w") as f:
            f.write(text)
    _, line = run(["ps", "-o", "pid=,ppid=,user=,lstart=,args=", "-p", str(pid)], timeout=10)
    _, args = run(["ps", "-o", "args=", "-p", str(pid)], timeout=10)
    info = [f"program: {name}", f"process: {pid}", f"binary path: {path}"]
    try:
        h = sha(path)
        info.append(f"binary SHA-256: {h}")
        info.append(f"look it up: https://www.virustotal.com/gui/file/{h}")
    except OSError:
        info.append("binary SHA-256: (could not be read)")
    info.append(f"ps: {line.strip()}")
    save("program.txt", "\n".join(info) + "\n")
    save("open-files.txt", run(["lsof", "-nP", "-w", "-p", str(pid)], timeout=30)[1])
    if shutil.which("vmmap"):
        save("vmmap.txt", run(["vmmap", "-summary", str(pid)], timeout=90)[1])
        save("vmmap-regions.txt", run(["vmmap", "-wide", str(pid)], timeout=120)[1])
    elif os.path.exists(f"/proc/{pid}/maps"):
        try: shutil.copyfile(f"/proc/{pid}/maps", os.path.join(qd, "memory-map.txt"))
        except OSError: pass
    if shutil.which("sample"):
        run(["sample", str(pid), "2", "-file", os.path.join(qd, "sample.txt")], timeout=60)
    suspects = [path]
    for a in args.split()[1:]:            # a script run by python, bash, node...: keep the script too
        if a.startswith("/") and os.path.isfile(a) and a != path:
            suspects.append(a)
    copies = [c for c in (lock_copy(s, qd) for s in suspects) if c]
    return suspects, copies


def clam():
    c = shutil.which("clamscan"); env = dict(os.environ)
    base = os.path.join(DEST, "Tools", "Mac", "clamav") if MAC else os.path.join(DEST, "Tools", "Linux", f"clamav-{os.uname().machine}")
    if os.path.exists(os.path.join(base, "bin", "clamscan")):
        c = os.path.join(base, "bin", "clamscan")
        env["CVD_CERTS_DIR"] = os.path.join(base, "etc", "certs")
        if not MAC:
            env["LD_LIBRARY_PATH"] = os.path.join(base, "lib")
    return c, env


def virus_scan(files):
    c, env = clam(); db = os.path.join(DEST, "Tools", "clamav-db")
    if not c or not files:
        return
    cmd = [c, "--no-summary"] + ([f"--database={db}"] if os.path.isdir(db) else []) + files
    code, out = run(cmd, timeout=300, env=env)
    for line in out.splitlines():
        if line.endswith(" FOUND"):
            f, sig = line.rsplit(": ", 1)
            say(f"FOUND: {sig.replace(' FOUND', '')} in {os.path.basename(f)}")
    if code == 0:
        say("the virus scanner doesn't know this program (new ransomware is often unknown)")


def respond(changed):
    names = sorted({os.path.basename(p) for p in changed})
    say(f"ALERT reference files were changed or locked ({', '.join(names)}): finding the program doing it")
    roots = sorted({os.path.realpath(os.path.dirname(os.path.dirname(p))) for p in changed} | set(homes()))
    found = find_culprit(roots)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    qd = os.path.join(DEST, "Quarantine", f"tripwire-{stamp}")
    try:
        os.makedirs(qd, exist_ok=True); os.chmod(qd, 0o700)
    except OSError:
        qd = None
    frozen = None
    if found:
        pid, name, path, why = found
        try:
            os.kill(pid, signal.SIGSTOP); frozen = pid
            say(f"FIXED froze '{name}' (process {pid}): it {why}. It can't lock any more files")
        except ProcessLookupError:
            say(f"WARNING '{name}' finished before it could be frozen")
        except OSError:
            say(f"WARNING '{name}' could not be frozen (not allowed)")
    else:
        say("WARNING no program is writing into your folders right now (it may have finished)")
    wifi = wifi_off()
    off = wifi in (WIFI_OFF, WIFI_WAS_OFF); cable = off and cable_in_use()
    say(f"FIXED {wifi}" if wifi == WIFI_OFF else wifi if off else f"WARNING {wifi}")
    if cable: say("WARNING this Mac is still on the network by cable: unplug the cable now")
    notify("Unbrick: a program was frozen" if frozen else "Unbrick: ransomware warning",
           "A file only ransomware should touch was changed. "
           + (f"'{found[1]}' looked like the cause, so it has been frozen. " if frozen else "The program doing it wasn't found. ")
           + ("The Wi-Fi has been switched off. " if wifi == WIFI_OFF else "")
           + ("This Mac is still on the network by cable: unplug the cable now. " if cable else "" if off
              else "The network is still on: unplug the cable or switch Wi-Fi off now. ")
           + "Don't pay anyone. Plug in the Unbrick stick and run Scan and Fix."
           + (f" If you trust the program, open Terminal and type: sudo kill -CONT {frozen}" if frozen else ""), dialog=True)
    if frozen:      # left frozen, not ended: if this was a mistake, no unsaved work is lost
        say(f"'{found[1]}' stays frozen. If it's a program you trust, let it carry on: sudo kill -CONT {frozen}")
    if qd and not frozen:
        try: os.rmdir(qd)
        except OSError: pass
        qd = None
    try:
        with open(os.path.join(DEST, "Reports", "alerts.log"), "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + f"reference files changed: {', '.join(names)}; "
                    + (f"froze '{found[1]}' ({short(found[2])})" if frozen else "no program caught")
                    + f"; {wifi}" + (f"; evidence in {qd}" if qd else "") + "\n")
    except OSError:
        pass
    say("ALERT to get files back: plug in the Unbrick stick and run Scan and Fix (it can unlock weak ransomware)"
        + (". Turn the Wi-Fi back on afterwards from the menu bar." if wifi == WIFI_OFF else "."))
    if qd:          # takes minutes, so it doesn't hold up watching the other reference files
        threading.Thread(target=look_closer, args=(frozen, found[1], found[2], qd)).start()


def look_closer(pid, name, path, qd):
    try:
        suspects, copies = evidence(pid, name, path, qd)
        say(f"evidence saved: {os.path.join(qd, 'program.txt')} (binary path, memory map, stack sample, locked copy)")
    except OSError:
        say("WARNING the evidence could not be saved (disk full?)"); return
    virus_scan([s for s in suspects if os.path.isfile(s)])   # the program itself (a locked zip can't be scanned)


# ---------------------------------------------------------------- main loop

def main():
    if canary is None:
        say("WARNING the tripwire's helper (canary.py) is missing: run the Guardian install again from the stick")
        return 1
    watched, private, retired, warned, unreadable = {}, {}, set(), set(), set()   # private: watched by size and date only
    last_scan = 0.0; last_beat = 0.0

    def rescan():
        unreadable.clear()
        for p, name, maker in references():
            if p in watched or p in private or p in retired:
                continue
            want = expected(name, maker)
            try:
                have = sha(p)
            except FileNotFoundError:
                continue
            except OSError:           # macOS keeps Documents and Desktop from background programs, but usually still tells size and date
                try: private[p] = size_and_date(p)
                except FileNotFoundError: pass
                except OSError: unreadable.add(p)
                continue
            if want and have == want:
                watched[p] = want
            elif p in warned:
                pass
            elif canary.same(p, maker(name)):     # the same picture, packed differently by another Python
                watched[p] = have
            else:
                warned.add(p)
                say(f"WARNING a reference file was already changed before watching started: {short(p)} (worth a virus scan)")
        if unreadable and "tcc" not in warned:
            warned.add("tcc")
            say(f"WARNING {len(unreadable)} reference file(s) can't be read: macOS keeps those folders private, so they aren't watched")

    def beat():
        """What Guardian's status shows. Written at once, so an install doesn't have to wait for it."""
        try:
            with open(os.path.join(DEST, "Reports", "tripwire-status.txt"), "w") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} watching {len(watched) + len(private)} reference file(s)"
                        + (f", {len(private)} of them by size and date only (macOS keeps those folders private)" if private else "")
                        + (f", {len(unreadable)} unreadable (macOS keeps those folders private)" if unreadable else "") + "\n")
        except OSError:
            pass

    rescan(); last_scan = time.time()
    say(f"tripwire on: watching {len(watched) + len(private)} reference file(s) every {POLL} s")
    if not watched and not private and not unreadable:
        say("WARNING no reference files to watch yet: run the Guardian install again from the stick")
    beat(); last_beat = time.time()
    while True:
        time.sleep(POLL)
        now = time.time()
        changed, missing = [], []
        for p, was in list(private.items()):
            try:
                if size_and_date(p) != was:
                    changed.append(p)
            except FileNotFoundError:
                (changed if locked_sibling(p, expected(os.path.basename(p), None)) else missing).append(p)
            except OSError:
                pass
        for p, want in list(watched.items()):
            try:
                if sha(p) != want:
                    changed.append(p)
            except FileNotFoundError:
                (changed if locked_sibling(p, want) else missing).append(p)
            except OSError:
                pass
        for p in missing:
            say(f"WARNING a reference file was removed: {short(p)} (if you didn't do this, run Scan and Fix)")
        # Files that just vanish are never a reason to act: people tidy up files they don't recognise. Only a reference
        # file that was rewritten, or replaced by a locked copy beside it, freezes anything.
        for p in changed + missing:
            watched.pop(p, None); private.pop(p, None); retired.add(p)
        if changed:
            respond(changed)
        if now - last_scan > RESCAN:
            rescan(); last_scan = now
        if now - last_beat > 60:
            last_beat = now; beat()


if __name__ == "__main__":
    try:
        sys.exit(main() or 0)
    except KeyboardInterrupt:
        say("tripwire stopped"); sys.exit(0)
    except Exception as e:
        say(f"WARNING the tripwire stopped unexpectedly ({type(e).__name__}); it restarts by itself")
        sys.exit(1)
