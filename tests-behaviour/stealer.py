#!/usr/bin/env python3
"""HARMLESS LAB PASSWORD-STEALER SIMULATOR (test VM only). Reads the FAKE browser profile that lab.py made in a lab
home, then 'sends' only a byte count to a listener inside the VM (no data, nothing leaves the VM).
  stealer.py <lab home> <log name> <listener ip> <port>"""
import os, sys, time, socket
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import labguard

home, name, ip, port = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
labguard.require(home); log = labguard.logger(name)
targets = [".mozilla/firefox/lab.default-release/logins.json", ".mozilla/firefox/lab.default-release/key4.db",
           ".mozilla/firefox/lab.default-release/cookies.sqlite", ".config/google-chrome/Local State",
           ".config/google-chrome/Default/Login Data", ".config/google-chrome/Default/Cookies"]
log("start"); total = 0
for t in targets:
    try:
        with open(os.path.join(home, t), "rb") as f: total += len(f.read())
        log("cred", path=t)
    except OSError as e: log("error", path=t, err=str(e))
    time.sleep(0.3)
try:
    s = socket.create_connection((ip, port), timeout=5); s.sendall(f"lab stealer would send {total} bytes\n".encode()); s.close()
    log("sent", bytes=total)
except OSError as e: log("blocked", err=str(e))
log("done")
