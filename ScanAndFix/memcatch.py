#!/usr/bin/env python3
"""Freeze ransomware and catch its keys from memory (Linux / Raspberry Pi, as root).
  python3 memcatch.py <stick> [<watched folder> ...]

While ransomware is encrypting, its keys sit in its own memory. Killing it throws them away; freezing it
(SIGSTOP) keeps them. This:
  1. finds the programs scrambling files in the watched folders right now, by looking at what each one has just written
     (copying, downloads, backups and databases are left alone),
  2. freezes them on the spot (no more files get locked),
  3. saves their writable memory to the stick (Quarantine/<computer>-memory/),
  4. searches that memory for AES encryption keys (an expanded AES key schedule is mathematically
     self-checking, so real keys stand out from random data; the same idea as the published aeskeyfind),
  5. lists the keys found, and only then stops the frozen process for good.
The keys are what a decryptor needs, including for strong ransomware. Standard library only.
"""
import os, sys, time, signal, json, re, shutil, ctypes, math, select, struct, collections

STICK = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WATCH = [os.path.realpath(d) for d in sys.argv[2:] if os.path.isdir(d)] or ["/home"]
HOST = os.uname().nodename
OUT = os.path.join(STICK, "Quarantine", f"{HOST}-memory")      # behaviour.py sets this to its own folder
# system programs that can't scramble files, copiers included (copying files that are already locked is no crime). They are
# known by their real program file, which must belong to the system: any program can call itself "systemd"
SAFE = {"systemd", "systemd-journald", "systemd-logind", "init", "sshd", "sshd-session", "sftp-server", "inotifywait", "Xorg", "Xwayland",
        "gnome-shell", "kwin_x11", "kwin_wayland", "dbus-daemon", "NetworkManager", "journalctl", "dpkg", "apt", "apt-get", "rpm",
        "packagekitd", "snapd", "mysqld", "mariadbd", "postgres", "mongod", "redis-server", "dockerd", "containerd", "clamscan",
        "cp", "mv", "rsync", "tar", "scp", "nautilus", "nemo", "caja", "thunar", "dolphin", "pcmanfm", "kioslave5", "kioworker"}
LOCKED = re.compile(r"\.(locked|encrypted|enc|crypt)$", re.I)
KEEPERS = {"git", "node", "npm", "npm install", "unzip", "steam", "dropbox", "nextcloud", "syncthing", "rclone", "restic", "borg", "kopia",
           "duplicity", "duplicati", "gocryptfs", "encfs", "cryfs", "veracrypt", "firefox", "firefox-bin", "chrome", "chromium", "thunderbird"}  # they keep scrambled files of their own
ENCRYPTERS = {"openssl", "gpg", "gpg2", "age", "ccrypt", "aescrypt", "rclone", "restic", "7z", "7zz", "7za", "zip"}   # a person locking one file on purpose
SHELLS = {"sh", "bash", "dash", "zsh", "fish", "ksh"}
# how ordinary files start. A photo or a document that starts with none of these, and looks random, has been scrambled
STARTS = (b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"PK", b"\x1f\x8b", b"BZh", b"\xfd7zXZ", b"7z\xbc\xaf", b"(\xb5/\xfd", b"%PDF", b"Rar!", b"OggS",
          b"fLaC", b"ID3", b"RIFF", b"\x1aE\xdf\xa3", b"SQLite", b"\x7fELF", b"-----BEGIN", b"\0\0\1\xba", b"\xd0\xcf\x11\xe0", b"8BPS", b"II", b"MM\0",
          b"BM", b"FORM", b"FUJIFILM", b"\x30\x26\xb2\x75", b"age-encryption", b"\xff\xfe", b"\xfe\xff",
          b"\xff\xfb", b"\xff\xf3", b"\xff\xfa", b"\xff\xf1", b"wOF", b"LUKS", b"\x78\x9c", b"\x78\xda", b"PACK", b"\x04\x22\x4d\x18", b"!<arch>",
          b"MSCF", b"\xca\xfe\xba\xbe", b"bplist", b"\0asm", b"BLENDER")
DOCS = set("""jpg jpeg png gif bmp webp heic tif tiff psd pdf doc docx xls xlsx ppt pptx odt ods odp rtf epub zip rar 7z gz mp4 m4v m4a mov avi mkv
webm flac ogg wav sqlite txt md csv html htm xml json svg""".split())
UNFINISHED = {"part", "crdownload", "download", "tmp", "partial", "filepart", "aria2", "gpg", "pgp", "asc", "age"}   # downloads, and locked by a person


def say(t):
    try: print(time.strftime("%H:%M:%S ") + t, flush=True)
    except (BrokenPipeError, OSError): pass


def out_dir():
    """Where the memory goes: the stick, or this computer if the stick can't be written."""
    for d in (OUT, "/var/tmp/unbrick-memory"):
        try:
            os.makedirs(d, mode=0o700, exist_ok=True)
            if d.startswith("/var/tmp") and (os.path.islink(d) or os.lstat(d).st_uid != os.geteuid()): continue   # someone else made it
            t = os.path.join(d, ".write-test"); open(t, "w").close(); os.remove(t)
            return d
        except OSError: continue
    return None


def ancestors():
    """This program and everything that started it (the app, live.py, the shell): never frozen."""
    me = {os.getpid()}; p = os.getpid()
    for _ in range(64):
        try:
            with open(f"/proc/{p}/stat") as f: p = int(f.read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError): break
        if p <= 1: break
        me.add(p)
    return me


ME = ancestors()


def procs():
    try: pids = os.listdir("/proc")
    except OSError: return
    for p in pids:
        if p.isdigit() and int(p) > 1 and int(p) not in ME:
            try: os.readlink(f"/proc/{p}/exe")        # kernel threads have no program file: never touch them
            except OSError: continue
            yield int(p)


def writes(pid):
    try:
        with open(f"/proc/{pid}/io") as f:
            for line in f:
                if line.startswith("write_bytes:") or line.startswith("wchar:"): return int(line.split()[1])
    except (OSError, ValueError, IndexError): return None


def watched(path): return any(path.startswith(w.rstrip("/") + "/") for w in WATCH)


def writing_in_watch(pid):
    """The files inside a watched folder that this process has open for writing right now, and how to reach each one."""
    out = {}
    try: fds = os.listdir(f"/proc/{pid}/fd")
    except OSError: return out
    for fd in fds:
        try:
            t = os.readlink(f"/proc/{pid}/fd/{fd}")
            if not watched(t): continue
            with open(f"/proc/{pid}/fdinfo/{fd}") as f: flags = int(re.search(r"^flags:\s*(\d+)", f.read(), re.M).group(1), 8)
            if flags & (os.O_WRONLY | os.O_RDWR): out[t[:-10] if t.endswith(" (deleted)") else t] = f"/proc/{pid}/fd/{fd}"
        except (OSError, AttributeError, ValueError): continue
    return out


def name(pid):
    try:
        with open(f"/proc/{pid}/comm") as f: return f.read().strip()
    except OSError: return "?"


def safe(pid):
    try: return os.path.basename(os.readlink(f"/proc/{pid}/exe").replace(" (deleted)", "")) in SAFE and os.stat(f"/proc/{pid}/exe").st_uid == 0
    except OSError: return False


def parent(pid):
    try:
        with open(f"/proc/{pid}/stat") as f: return int(f.read().rsplit(")", 1)[1].split()[1])
    except (OSError, ValueError, IndexError): return 0


def cmdline(pid):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f: return f.read().split(b"\0")[:-1]
    except OSError: return []


def typed_by_a_person(pid):
    """A shell with somebody typing into it, not one that is running a script."""
    try: return name(pid) in SHELLS and all(a[:1] == b"-" for a in cmdline(pid)[1:]) and os.readlink(f"/proc/{pid}/fd/0").startswith(("/dev/pts/", "/dev/tty"))
    except OSError: return False


def garbled(b):
    """Does this look random? Real files start in a way that is known, or are plain text."""
    if len(b) < 64 or b.startswith(STARTS) or b[4:8] in (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip", b"jP  ") or b[:1] == b[188:189] == b"G": return False
    b = b[:65536:8] if len(b) > 16384 else b; n = len(b); c = collections.Counter(b)
    h = -sum(v / n * math.log2(v / n) for v in c.values())
    return h >= min(7.1, math.log2(n) - 0.6) or (h >= 4 and c[0] < n / 5 and sum(c[i] for i in range(32) if i not in (0, 9, 10, 12, 13, 27)) > n / 20)


def judge(path, head):
    """What was just written there? "locked": it has a ransomware ending. "ruined": somebody's document, scrambled (under its own
    name, or with something added to it). "odd": scrambled, but the name says nothing. None: nothing wrong with it."""
    if LOCKED.search(path): return "locked"
    parts = os.path.basename(path).lower().split(".")[1:]
    if not garbled(head) or (parts and parts[-1] in UNFINISHED): return None
    if set(parts[-2:]) & DOCS: return "ruined"
    return "odd" if len(head) >= 512 and "/." not in path else None


def lost(path):
    """Is the original gone? A copy that sits beside its original is a backup, not a ransom."""
    parts = os.path.basename(path).lower().split(".")
    return (parts[-1] in DOCS and not LOCKED.search(path)) or not os.path.exists(path.rsplit(".", 1)[0])


def listen():
    """Ask Linux to tell us which program wrote each file (fanotify). None if this system can't."""
    try:
        c = ctypes.CDLL(None, use_errno=True)
        c.fanotify_init.argtypes = [ctypes.c_uint, ctypes.c_uint]
        c.fanotify_mark.argtypes = [ctypes.c_int, ctypes.c_uint, ctypes.c_uint64, ctypes.c_int, ctypes.c_char_p]
        fd = c.fanotify_init(0x1 | 0x2 | 0x10, os.O_RDONLY | getattr(os, "O_LARGEFILE", 0) | os.O_CLOEXEC)
    except (OSError, AttributeError): return None
    if fd < 0: return None
    if any([any(c.fanotify_mark(fd, 0x1 | how, 0x8, -100, os.fsencode(w)) == 0 for how in (0x100, 0x10)) for w in WATCH]): return fd   # the whole disk, else this mount
    os.close(fd); return None


def written(fan, wait):
    """(process, path, first part of the file) for every file closed after writing."""
    try: data = os.read(fan, 1 << 16) if select.select([fan], [], [], wait)[0] else b""
    except OSError: return
    while len(data) >= 24:
        size, _, _, _, _, fd, pid = struct.unpack_from("=IBBHQii", data); data = data[max(size, 24):]
        if fd < 0: continue
        try:
            path = os.readlink(f"/proc/self/fd/{fd}")
            if watched(path): yield pid, path, os.pread(fd, 65536, 0)
        except OSError: pass
        finally: os.close(fd)


def culprits(longest=3.0):
    """Being busy is not enough: downloads, backups and databases write a lot too, and what is picked here gets stopped
    for good. So look at what each program has just written in your folders: locked or scrambled files, or ordinary ones?"""
    seen = collections.defaultdict(dict); boss = {}; fine = {}; busy = {}; half = {}
    fan = listen(); start = {p: writes(p) for p in procs()}; now = time.time(); end = now + longest; look = now + 0.1

    def note(pid, path, head):
        if pid not in fine: fine[pid] = pid in ME or safe(pid); boss[pid] = parent(pid)
        k = None if fine[pid] else judge(path, head)
        if k: seen[pid][path] = k

    def bad(p): return sum(k == "locked" or (k == "ruined" and lost(f)) for f, k in seen[p].items())

    try:
        while now < end:
            if fan is not None:
                for ev in written(fan, 0.05): note(*ev)
            else: time.sleep(0.002)
            now = time.time()
            if now >= look:
                look = now + 0.1; busy = {p for p, w in start.items() if w is not None and (writes(p) or 0) - w > 10_000}
                if end - now > 0.3 and any(bad(p) >= 3 for p in list(seen)): end = now + 0.3      # sure: only see who else is at it
            elif fan is not None: continue
            for p in busy:                                  # the files still open: a big one can take minutes
                for path, link in writing_in_watch(p).items():
                    try:
                        with open(link, "rb") as f: note(p, path, f.read(65536))
                        if seen[p].get(path) == "ruined": half.setdefault(p, {}).setdefault(path, now)
                    except OSError: pass
    finally:
        if fan is not None: os.close(fan)
    score = {p: bad(p) for p in seen}; kids = collections.defaultdict(list)
    for p in seen:                                          # a script that starts a new program for each file: it's the script
        kids[boss.get(p, 0)] += [p] * any(lost(f) for f, k in seen[p].items() if k != "odd")
    for q, ps in kids.items():
        if len(ps) >= 3 and q > 1 and q not in ME and os.path.exists(f"/proc/{q}/exe") and not safe(q) and not typed_by_a_person(q): score[q] = score.get(q, 0) + len(ps)
    sure = {p: n for p, n in score.items() if n >= (2 if name(p) in ENCRYPTERS else 1)}
    sure = {p: n for p, n in sure.items() if n >= 3} or sure
    if not sure:
        # scrambled files with names that say nothing, or one big one it is still busy with
        odd = {p: sum(k == "odd" for k in fs.values()) + 5 * any(f in writing_in_watch(p) and now - t > 0.5 for f, t in half.get(p, {}).items())
               for p, fs in seen.items() if name(p) not in KEEPERS | ENCRYPTERS}
        odd = {p: n for p, n in odd.items() if n >= 5}
        sure = dict(sorted(odd.items(), key=lambda x: -x[1])[:3])
    picked = [p for p in sorted(sure, key=lambda p: -sure[p]) if os.path.exists(f"/proc/{p}/exe")]
    return picked + [p for p in procs() if p not in picked and any(same_program(p, q) for q in picked)]


def same_program(p, q):
    """Another copy of q, started by it or beside it: they share the work, and one starts the next."""
    a, b = parent(p), parent(q)
    return (a == q or b == p or a == b > 1) and cmdline(p) == cmdline(q) != [] and not typed_by_a_person(p)


def dump(pid, out=None, limit=1_500_000_000):
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in name(pid)).lstrip(".") or "proc"  # the program picks its own name: never let it pick the path
    out = out or OUT; path = os.path.join(out, f"{safe}-{pid}.mem"); total = 0
    limit = min(limit, max(0, shutil.disk_usage(out).free - 200_000_000))     # never fill the stick to the brim
    with open(f"/proc/{pid}/maps") as maps, open(f"/proc/{pid}/mem", "rb", 0) as mem, open(path, "wb") as o:
        for line in maps:
            try:
                addr, perms = line.split()[:2]
                a, b = (int(x, 16) for x in addr.split("-"))
            except ValueError: continue
            if "r" not in perms or "w" not in perms: continue          # keys live in writable memory
            try:
                mem.seek(a)
                while a < b and total < limit:                         # in pieces: small computers have little RAM
                    d = mem.read(min(b - a, limit - total, 16 << 20))
                    if not d: break
                    o.write(d); a += len(d); total += len(d)
            except (OSError, ValueError, OverflowError): pass
            if total >= limit: break
    return path, total

# --- AES key schedule search ---
SBOX = bytes.fromhex(
 "637c777bf26b6fc53001672bfed7ab76ca82c97dfa5947f0add4a2af9ca472c0b7fd9326363ff7cc34a5e5f171d8311504c723c31896059a071280e2eb27b27509832c1a1b6e5aa0523bd6b329e32f8453d100ed20fcb15b6acbbe394a4c58cfd0efaafb434d338545f9027f503c9fa851a3408f929d38f5bcb6da2110fff3d2cd0c13ec5f974417c4a77e3d645d197360814fdc222a908846eeb814de5e0bdbe0323a0a4906245cc2d3ac629195e479e7c8376d8dd54ea96c56f4ea657aae08ba78252e1ca6b4c6e8dd741f4bbd8b8a703eb5664803f60e613557b986c11d9ee1f8981169d98e949b1e87e9ce5528df8ca1890dbfe6426841992d0fb054bb16")
RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1b, 0x36]

def expand(key):
    nk = len(key) // 4; rounds = {4: 10, 8: 14}[nk]; w = [key[4*i:4*i+4] for i in range(nk)]
    for i in range(nk, 4 * (rounds + 1)):
        t = w[i-1]
        if i % nk == 0: t = bytes(SBOX[b] for b in t[1:] + t[:1]); t = bytes([t[0] ^ RCON[i // nk - 1]]) + t[1:]
        elif nk > 6 and i % nk == 4: t = bytes(SBOX[b] for b in t)
        w.append(bytes(x ^ y for x, y in zip(w[i-nk], t)))
    return b"".join(w)

def find_keys(path, max_bytes=1_500_000_000, chunk=64 << 20, deadline=None, done=None):
    """Read the memory copy in pieces (small computers have little RAM); pieces overlap so no key is cut in two.
    done: what was searched before, so the copies a program makes of itself don't take as long again."""
    done = set() if done is None else done
    found = set(); pos = 0; tail = b""
    with open(path, "rb") as f:
        while pos < max_bytes and not (deadline and time.time() > deadline):
            block = f.read(chunk)
            if not block: break
            data = tail + block; pos += len(block)
            for s in range(0, len(data), 4096):
                if deadline and time.time() > deadline: break
                page = hash(data[s:s + 4096 + 240])
                if page in done or data.count(0, s, s + 4096 + 240) > min(len(data) - s, 4096 + 240) - 64: continue   # searched before, or empty
                done.add(page)
                for ks, need in ((16, 176), (32, 240)):
                    for i in range(s, min(s + 4096, len(data) - need), 4):          # schedules are word-aligned in practice
                        k = data[i:i + ks]
                        if k.count(0) > ks // 2 or len(set(k)) < ks // 3: continue
                        # cheap test on the first derived word before doing the whole expansion
                        t = k[-4:]; t = bytes(SBOX[b] for b in t[1:] + t[:1]); t = bytes([t[0] ^ 1]) + t[1:]
                        if bytes(x ^ y for x, y in zip(k[:4], t)) != data[i + ks:i + ks + 4]: continue
                        if expand(k) == data[i:i + need]: found.add(k.hex())
            keep = 240 + (len(data) % 4)
            tail = data[-keep:] if len(data) > keep else data
    return sorted(found)


def stop(p, sig):
    try: os.kill(p, sig); return True
    except (ProcessLookupError, PermissionError, OSError): return False


def main():
    if os.geteuid() != 0:
        say("WARNING catching keys needs administrator rights (run from the Unbrick app, or with sudo)"); return 1
    os.umask(0o077)          # saved memory can hold passwords: only the administrator may read it
    out = out_dir()
    if not out: say("WARNING nowhere to save the program's memory (the stick and this computer are full or read-only)"); return 1
    bad = culprits()
    if not bad: say("WARNING no program is locking files in your folders right now (it may have finished), so nothing was stopped"); return 1
    names = {p: name(p) for p in bad}; frozen = [p for p in bad if stop(p, signal.SIGSTOP)]
    for n in dict.fromkeys(names.values()):
        ps = [p for p in frozen if names[p] == n]
        if ps: say(f"FIXED froze '{n}' (process {', '.join(map(str, ps))}): it can't lock any more files")
        else: say(f"WARNING could not freeze '{n}': it may already have stopped")
    if not frozen: return 1
    report = {}; signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try: catch(frozen, out, report)
    finally:
        for p in frozen: stop(p, signal.SIGKILL)       # never leave one frozen for ever if we're cut short
    return save_report(report, out)


def catch(frozen, out, report):
    names = {p: name(p) for p in frozen}; share = 1200 / len(set(names.values())) if frozen else 0      # whoever started this waits 30 minutes at most
    for n in dict.fromkeys(names.values()):
        mine = [p for p in frozen if names[p] == n]; saved = {}; keys = set(); done = set(); stopby = time.time() + share
        for p in mine:
            try: saved[p] = dump(p, out)
            except OSError: pass
        if saved:
            say(f"saved {sum(size for _, size in saved.values()) / 1048576:.0f} MB of its memory. Looking for its keys in there now (up to {share / 60:.0f} minutes; no more files are being locked)")
            try:
                for p, (path, _) in saved.items(): report[f"{n}-{p}"] = find_keys(path, chunk=8 << 20, deadline=stopby, done=done); keys |= set(report[f"{n}-{p}"])
                say(f"FIXED found {len(keys)} encryption key(s) in its memory" if keys else
                    "no encryption keys found yet: searching took too long (its memory is saved)" if time.time() > stopby else "no encryption keys in its memory")
            except MemoryError:
                say("WARNING not enough memory to search its memory for keys (the saved copy can be searched on another computer)")
            except OSError:
                say("WARNING could not read back the saved memory (was the stick pulled out?)")
        else: say("WARNING could not save its memory (it may have exited, or the stick is full)")
        for p in mine: stop(p, signal.SIGKILL); frozen.remove(p)
        say(f"stopped '{n}' for good")


def save_report(report, out):
    old = {}
    try:
        with open(os.path.join(out, "keys.json")) as f: old = json.load(f)
    except (OSError, ValueError): pass
    if isinstance(old, dict): report = {**old, **{k: sorted(set(v) | set(old.get(k) or [])) for k, v in report.items()}}   # never lose keys an earlier catch found
    try:
        tmp = os.path.join(out, "keys.json.tmp")
        with open(tmp, "w") as f: json.dump(report, f, indent=1)
        os.replace(tmp, os.path.join(out, "keys.json"))
        where = "the stick's Quarantine folder" if out.startswith(STICK) else out
        say(f"keys saved to {where} (keys.json). Next: press Unlock in Unbrick to try them on your files" if any(report.values()) else
            f"no keys to save. A copy of the program's memory is in {where}: keep it, an expert may still find the key in it")
    except OSError:
        say("WARNING could not save the keys file: " + (", ".join(k for v in report.values() for k in v) or "no keys"))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        say("stopped"); sys.exit(130)
    except Exception as e:
        say(f"WARNING catching keys stopped unexpectedly ({type(e).__name__})"); sys.exit(1)
