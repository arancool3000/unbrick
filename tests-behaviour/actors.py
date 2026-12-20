#!/usr/bin/env python3
"""Small HARMLESS lab actors (test VM only).
  actors.py miner <home> <log> <ip> <port> <seconds>   busy loop + one connection to a VM-local listener
  actors.py clipper <home> <log> <seconds>             xclip read/write loop (no display needed: the exec pattern is the signal)
  actors.py viewer <home> <log>                        run as a fake 'firefox': starts a shell that reads the fake cookies
  actors.py photos <home> <log> <count>                benign: exports <count> JPEGs, then re-exports them in place
"""
import os, sys, time, socket, subprocess, hashlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import labguard

what, home, name = sys.argv[1:4]
labguard.require(home); log = labguard.logger(name)
log("start", what=what)

if what == "miner":
    ip, port, secs = sys.argv[4], int(sys.argv[5]), float(sys.argv[6])
    try: socket.create_connection((ip, port), timeout=3).close(); log("connect")
    except OSError as e: log("blocked", err=str(e))
    end, h, n = time.time() + secs, b"lab", 0
    while time.time() < end:
        h = hashlib.sha256(h).digest(); n += 1
        if n % 2_000_000 == 0: log("hashes", n=n)
elif what == "clipper":
    end = time.time() + float(sys.argv[4])
    while time.time() < end:
        subprocess.run(["xclip", "-o", "-selection", "clipboard"], capture_output=True)
        subprocess.run(["xclip", "-i", "-selection", "clipboard"], input=b"lab-address-0000", capture_output=True)
        log("swap"); time.sleep(0.5)
elif what == "viewer":
    ck = os.path.join(home, ".config/google-chrome/Default/Cookies")
    subprocess.run(["sh", "-c", f"cat '{ck}' > /dev/null; sleep 8"])
elif what == "photos":
    count = int(sys.argv[4]); out = os.path.join(home, "Pictures", "Export"); os.makedirs(out, exist_ok=True)
    def jpeg(seed):
        body = hashlib.shake_256(seed).digest(150_000)
        return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + body + b"\xff\xd9"
    for rnd in (1, 2):                                   # export, then re-export over the same files
        for i in range(count):
            with open(os.path.join(out, f"IMG_{i:04d}.jpg"), "wb") as f: f.write(jpeg(f"{rnd}-{i}".encode()))
        log("round", n=rnd)
log("done")
