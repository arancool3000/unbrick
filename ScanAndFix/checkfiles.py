#!/usr/bin/env python3
"""Check every installed system file against the fingerprint its package shipped with (Debian, Ubuntu,
Raspberry Pi OS). Finds files that are missing or whose contents changed, which is what a failing SD card
or a tampering virus leaves behind. Needs nothing installed: dpkg keeps the fingerprints itself.

Output matches debsums, so the repair step can read either:
  debsums: missing file /usr/bin/nano (from nano package)
  debsums: changed file /usr/bin/xxd (from xxd package)
Config files (/etc) are skipped on purpose: people are meant to edit those.
"""
import glob, hashlib, os, sys

INFO = "/var/lib/dpkg/info"
if not os.path.isdir(INFO):
    print("not a Debian-family system: nothing to check"); sys.exit(0)

def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""): h.update(chunk)
    return h.hexdigest()

conf = set()
for c in glob.glob(f"{INFO}/*.conffiles"):
    conf.update(l.strip() for l in open(c, errors="replace") if l.strip())

bad = 0; checked = 0
for sums in sorted(glob.glob(f"{INFO}/*.md5sums")):
    pkg = os.path.basename(sums)[:-8].split(":")[0]
    for line in open(sums, errors="replace"):
        parts = line.rstrip("\n").split("  ", 1)
        if len(parts) != 2: continue
        want, rel = parts; path = "/" + rel
        if path in conf: continue
        checked += 1
        if not os.path.lexists(path):
            print(f"debsums: missing file {path} (from {pkg} package)"); bad += 1
        elif os.path.isfile(path) and not os.path.islink(path):
            try:
                if md5(path) != want:
                    print(f"debsums: changed file {path} (from {pkg} package)"); bad += 1
            except OSError:
                print(f"debsums: unreadable file {path} (from {pkg} package)"); bad += 1
print(f"checked {checked} files, {bad} problems", file=sys.stderr)
