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
import os, sys, time, signal, hashlib, subprocess, platform, shutil, ctypes, ctypes.util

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
    except OSError:
        return False
    for e in names:
        try:
            if sha(os.path.join(d, e)) != want:
                return True
        except IsADirectoryError:
            pass
        except OSError:
            return True
    return False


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
    """pid -> (name, executable path) from ps."""
    code, out = run(["ps", "-Ao", "pid=,comm="], timeout=20)
    procs = {}
    for line in out.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[0].isdigit():
            pid = int(parts[0])
            if pid > 1 and pid not in ME:
                procs[pid] = (os.path.basename(parts[1]), parts[1])
    return procs


def open_in_homes(roots):
    """pid -> [writes, other] for files open (or working folders) inside the users' own folders, not their Library."""
    hits = {}
    code, out = run(["lsof", "-nP", "-w", "-F", "pan"], timeout=20)
    pid = None; mode = ""
    for line in out.splitlines():
        if not line:
            continue
        k, v = line[0], line[1:]
        if k == "p":
            pid = int(v) if v.isdigit() else None
        elif k == "a":
            mode = v
        elif k == "n" and pid is not None:
            for r in roots:
                if v.startswith(r + "/") and not v.startswith(r + "/Library/") and "/." not in v[len(r):]:
                    w = hits.setdefault(pid, [0, 0])
                    w[0 if mode in ("w", "u") else 1] += 1
                    break
            mode = ""
    return hits


def system_process(name, path):
    return name in SAFE_NAMES or (path or "").startswith(SYSTEM_DIRS)


def find_culprit(roots):
    """(pid, name, binary path, why) of the program writing most into the users' folders now, or None."""
    procs = processes()
    before = {p: written(p) for p in procs}
    hits = {}
    t_end = time.time() + SAMPLE
    while True:                                     # a few lsof snapshots: files are opened and closed fast
        for p, (w, r) in open_in_homes(roots).items():
            h = hits.setdefault(p, [0, 0]); h[0] += w; h[1] += r
        if time.time() >= t_end:
            break
        time.sleep(0.3)
    for p in hits:                                  # started after the list was taken (one per file, say)
        if p not in procs and p not in ME and p > 1:
            path = exe_path(p)
            procs[p] = (os.path.basename(path) or "?", path)
    best = None
    for p, (name, path) in procs.items():
        b0, b1 = before.get(p), written(p)
        delta = (b1 - b0) if (b0 is not None and b1 is not None) else 0
        w, r = hits.get(p, (0, 0))
        # Only a program tied to the users' folders can be blamed: one writing files there, or one with
        # files (or its working folder) there that is also writing heavily. Busy programs elsewhere (a
        # backup, a build, a download) are never frozen just for writing a lot.
        if not (w or (r and delta >= 2_000_000)):
            continue
        path = exe_path(p) or path
        if system_process(name, path) or system_process(os.path.basename(path), path):
            continue
        score = delta + 64_000_000 * w + 8_000_000 * r
        if best is None or score > best[0]:
            best = (score, p, name, path, delta, w, r)
    if best is None:
        return None
    _, p, name, path, delta, w, r = best
    why = []
    if delta:
        why.append(f"wrote {delta // 1024} KB in {SAMPLE:g} s")
    if w or r:
        why.append("had your files open")
    return p, name, path, " and ".join(why) or "busy in your folders"


# ---------------------------------------------------------------- responses

def wifi_off():
    if not shutil.which("networksetup"):
        return "Wi-Fi control isn't available on this computer"
    code, out = run(["networksetup", "-listallhardwareports"], timeout=20)
    devices, port = [], ""
    for line in out.splitlines():
        if line.startswith("Hardware Port:"):
            port = line.split(":", 1)[1].strip()
        elif line.startswith("Device:") and port in ("Wi-Fi", "AirPort"):
            devices.append(line.split(":", 1)[1].strip())
    if not devices:
        return "no Wi-Fi on this computer"
    done = [d for d in devices if run(["networksetup", "-setairportpower", d, "off"], timeout=20)[0] == 0]
    return "Wi-Fi switched off" if done else "Wi-Fi could not be switched off"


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
        info.append(f"binary SHA-256: {sha(path)}")
        info.append(f"look it up: https://www.virustotal.com/gui/file/{sha(path)}")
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
    say(f"FIXED {wifi}" if wifi == "Wi-Fi switched off" else f"WARNING {wifi}")
    notify("Unbrick: a program was frozen" if frozen else "Unbrick: ransomware warning",
           "A file only ransomware should touch was changed. "
           + (f"'{found[1]}' looked like the cause, so it has been frozen. " if frozen else "The program doing it wasn't found. ")
           + ("The Wi-Fi has been switched off. " if wifi == "Wi-Fi switched off"
              else "The network is still on: unplug the cable or switch Wi-Fi off now. ")
           + "Don't pay anyone. Plug in the Unbrick stick and run Scan and Fix."
           + (f" If you trust the program, open Terminal and type: sudo kill -CONT {frozen}" if frozen else ""), dialog=True)
    scan = []
    if frozen and qd:
        try:
            suspects, copies = evidence(frozen, found[1], found[2], qd)
            scan = suspects
            say(f"evidence saved: {os.path.join(qd, 'program.txt')} (binary path, memory map, stack sample, locked copy)")
        except OSError:
            say("WARNING the evidence could not be saved (disk full?)")
    if frozen:      # left frozen, not ended: if this was a mistake, no unsaved work is lost
        say(f"'{found[1]}' stays frozen. If it's a program you trust, let it carry on: sudo kill -CONT {frozen}")
    if scan:
        virus_scan([s for s in scan if os.path.isfile(s)])   # the program itself (a locked zip can't be scanned)
    if qd and not os.listdir(qd):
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
        + (". Turn the Wi-Fi back on afterwards from the menu bar." if wifi == "Wi-Fi switched off" else "."))


# ---------------------------------------------------------------- main loop

def main():
    if canary is None:
        say("WARNING the tripwire's helper (canary.py) is missing: run the Guardian install again from the stick")
        return 1
    watched, retired, warned, unreadable = {}, set(), set(), set()
    last_scan = 0.0; last_beat = 0.0

    def rescan():
        unreadable.clear()
        for p, name, maker in references():
            if p in watched or p in retired:
                continue
            want = expected(name, maker)
            try:
                have = sha(p)
            except FileNotFoundError:
                continue
            except OSError:
                unreadable.add(p); continue
            if want and have == want:
                watched[p] = want
            elif p not in warned:
                warned.add(p)
                say(f"WARNING a reference file was already changed before watching started: {short(p)} (worth a virus scan)")
        if unreadable and "tcc" not in warned:
            warned.add("tcc")
            say(f"WARNING {len(unreadable)} reference file(s) can't be read: macOS keeps those folders private, so they aren't watched")

    rescan(); last_scan = time.time()
    say(f"tripwire on: watching {len(watched)} reference file(s) every {POLL} s")
    if not watched:
        say("WARNING no reference files to watch yet: run the Guardian install again from the stick")
    while True:
        time.sleep(POLL)
        now = time.time()
        changed, missing = [], []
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
            watched.pop(p, None); retired.add(p)
        if changed:
            respond(changed)
        if now - last_scan > RESCAN:
            rescan(); last_scan = now
        if now - last_beat > 60:
            last_beat = now
            try:
                with open(os.path.join(DEST, "Reports", "tripwire-status.txt"), "w") as f:
                    f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} watching {len(watched)} reference file(s)"
                            + (f", {len(unreadable)} unreadable (macOS keeps those folders private)" if unreadable else "") + "\n")
            except OSError:
                pass


if __name__ == "__main__":
    try:
        sys.exit(main() or 0)
    except KeyboardInterrupt:
        say("tripwire stopped"); sys.exit(0)
    except Exception as e:
        say(f"WARNING the tripwire stopped unexpectedly ({type(e).__name__}); it restarts by itself")
        sys.exit(1)
