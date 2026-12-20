#!/usr/bin/env python3
"""Harmless lab "ransomware" for testing the behaviour engines. It is NOT malware: it only touches a folder it
creates itself (name must contain 'unbrick-lab'), writes plain text files there, then overwrites them with random
bytes and renames them to .locked, the way ransomware looks from outside. No network, no persistence, no keys.
  python3 tests-behaviour-lab.py <new folder containing 'unbrick-lab'> [files=60] [delay=0.1]
Delete the folder afterwards. Run the engine with --watch <that folder> --dry-run.
"""
import os, sys, time

args = [a for a in sys.argv[1:] if not a.startswith("--")]
d = os.path.abspath(args[0]) if args else ""
if "unbrick-lab" not in os.path.basename(d):
    print("refusing: give a folder whose name contains 'unbrick-lab'"); sys.exit(1)
n = int(args[1]) if len(args) > 1 else 60; delay = float(args[2]) if len(args) > 2 else 0.1
os.makedirs(d, exist_ok=True)
if any(not f.startswith("lab-") for f in os.listdir(d)):
    print("refusing: that folder has files the lab didn't make"); sys.exit(1)
if "--prepare" in sys.argv or not any(f.endswith(".txt") for f in os.listdir(d)):
    for i in range(n):
        with open(os.path.join(d, f"lab-{i:03}.txt"), "w") as f: f.write(("lab file %d, plain text. " % i) * 800)
    print(f"made {n} plain files"); sys.stdout.flush()
    if "--prepare" in sys.argv: sys.exit(0)
    time.sleep(8)          # give the engine time to take its baseline
for f in sorted(os.listdir(d)):
    if not f.endswith(".txt"): continue
    p = os.path.join(d, f); size = os.path.getsize(p)
    with open(p, "r+b") as h: h.write(os.urandom(size)); h.flush(); os.fsync(h.fileno())
    os.rename(p, p + ".locked"); time.sleep(delay)
print("lab finished: files scrambled and renamed to .locked")
time.sleep(int(os.environ.get("LAB_LINGER", "20")))   # stay alive so the engine can find (and freeze) it
