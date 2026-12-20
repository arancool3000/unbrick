#!/usr/bin/env python3
"""Freeze ransomware and catch its keys from memory (Linux / Raspberry Pi, as root).
  python3 memcatch.py <stick> [<watched folder> ...]

While ransomware is encrypting, its keys sit in its own memory. Killing it throws them away; freezing it
(SIGSTOP) keeps them. This:
  1. finds the processes writing the most into the watched folders right now,
  2. freezes them on the spot (no more files get locked),
  3. saves their writable memory to the stick (Quarantine/<computer>-memory/),
  4. searches that memory for AES encryption keys (an expanded AES key schedule is mathematically
     self-checking, so real keys stand out from random data; the same idea as the published aeskeyfind),
  5. lists the keys found, and only then stops the frozen process for good.
The keys are what a decryptor needs, including for strong ransomware. Standard library only.
"""
import os, sys, time, signal, json

STICK = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WATCH = [os.path.realpath(d) for d in sys.argv[2:] if os.path.isdir(d)] or ["/home"]
HOST = os.uname().nodename
SAFE = {"systemd", "systemd-journald", "systemd-logind", "init", "sshd", "python3-unbrick", "inotifywait", "dmesg",
        "Xorg", "Xwayland", "gnome-shell", "kwin_x11", "kwin_wayland", "dbus-daemon", "NetworkManager", "journalctl"}


def say(t):
    try: print(time.strftime("%H:%M:%S ") + t, flush=True)
    except (BrokenPipeError, OSError): pass


def out_dir():
    """Where the memory goes: the stick, or this computer if the stick can't be written."""
    for d in (os.path.join(STICK, "Quarantine", f"{HOST}-memory"), f"/var/tmp/unbrick-memory"):
        try:
            os.makedirs(d, exist_ok=True)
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


def touches_watch(pid):
    """Has this process got a file open (or its working folder) inside a watched folder?"""
    try:
        if any(os.path.realpath(f"/proc/{pid}/cwd").startswith(w) for w in WATCH): return True
        for fd in os.listdir(f"/proc/{pid}/fd"):
            try: t = os.readlink(f"/proc/{pid}/fd/{fd}")
            except OSError: continue
            if any(t.startswith(w) for w in WATCH): return True
    except OSError: pass
    return False


def name(pid):
    try:
        with open(f"/proc/{pid}/comm") as f: return f.read().strip()
    except OSError: return "?"


def culprits():
    a = {p: writes(p) for p in procs()}; time.sleep(1.0); out = []
    for p, w0 in a.items():
        w1 = writes(p)
        if w0 is None or w1 is None or name(p) in SAFE: continue
        rate = w1 - w0
        if rate > 200_000 or (rate > 20_000 and touches_watch(p)): out.append((rate, p))
    return [p for _, p in sorted(out, reverse=True)[:3]]


def dump(pid, out, limit=1_500_000_000):
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in name(pid)).lstrip(".") or "proc"  # the program picks its own name: never let it pick the path
    path = os.path.join(out, f"{safe}-{pid}.mem"); total = 0
    with open(f"/proc/{pid}/maps") as maps, open(f"/proc/{pid}/mem", "rb", 0) as mem, open(path, "wb") as o:
        for line in maps:
            try:
                addr, perms = line.split()[:2]
                a, b = (int(x, 16) for x in addr.split("-"))
            except ValueError: continue
            if "r" not in perms or "w" not in perms: continue          # keys live in writable memory
            if total + (b - a) > limit: break
            try: mem.seek(a); o.write(mem.read(b - a)); total += b - a
            except (OSError, ValueError, OverflowError): pass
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

def find_keys(path, max_bytes=1_500_000_000, chunk=64 << 20):
    """Read the memory copy in pieces (small computers have little RAM); pieces overlap so no key is cut in two."""
    found = set(); pos = 0; tail = b""
    with open(path, "rb") as f:
        while pos < max_bytes:
            block = f.read(chunk)
            if not block: break
            data = tail + block; pos += len(block)
            for ks, need in ((16, 176), (32, 240)):
                for i in range(0, len(data) - need, 4):          # schedules are word-aligned in practice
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
    out = out_dir()
    if not out: say("WARNING nowhere to save the program's memory (the stick and this computer are full or read-only)"); return 1
    bad = culprits()
    if not bad: say("WARNING no process is writing heavily into your folders now (it may have finished)"); return 1
    frozen = []
    for p in bad:
        n = name(p)
        if stop(p, signal.SIGSTOP): frozen.append(p); say(f"FIXED froze '{n}' (process {p}): it can't lock any more files")
        else: say(f"WARNING could not freeze '{n}' (process {p}): it may already have stopped")
    report = {}
    for p in frozen:
        n = name(p)
        try:
            path, size = dump(p, out); say(f"saved {size // 1048576} MB of its memory")
            keys = find_keys(path); report[f"{n}-{p}"] = keys
            say(f"FIXED found {len(keys)} encryption key(s) in its memory" if keys else "no encryption keys in its memory")
        except MemoryError:
            say("WARNING not enough memory to search its memory for keys (the saved copy can be searched on another computer)")
        except OSError:
            say("WARNING could not read its memory (it may have exited)")
        stop(p, signal.SIGKILL); say(f"stopped '{n}' for good")
    try:
        with open(os.path.join(out, "keys.json"), "w") as f: json.dump(report, f, indent=1)
        where = "the stick's Quarantine folder" if out.startswith(STICK) else out
        say(f"keys saved to {where} (keys.json: give them to a decryptor, or Unbrick tries them)")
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
