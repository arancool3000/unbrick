#!/usr/bin/env python3
"""HARMLESS LAB PERSISTENCE SIMULATOR (test VM only). Adds inert, clearly marked start-up entries that run nothing
harmful (/bin/true); lab.py removes them afterwards.
  persist.py <lab home> <log name>          as the lab user: crontab, systemd user unit, ~/.bashrc, authorized_keys
  persist.py --root <lab home> <log name>   as root: empty /etc/ld.so.preload (only if absent), an un-enabled system unit"""
import os, sys, time, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import labguard

root = sys.argv[1] == "--root"
home, name = sys.argv[2:4] if root else sys.argv[1:3]
labguard.require(home); log = labguard.logger(name)
log("start")
def step(what, fn):
    try: fn(); log("persist", what=what)
    except (OSError, subprocess.SubprocessError) as e: log("error", what=what, err=str(e))
    time.sleep(1)
if root:
    def preload():
        if os.path.exists("/etc/ld.so.preload"): raise OSError("exists already, not touching it")
        open("/etc/ld.so.preload", "w").close()
    step("ld.so.preload", preload)
    step("system unit", lambda: open("/etc/systemd/system/unbrick-lab.service", "w").write("[Unit]\nDescription=Unbrick lab (inert)\n[Service]\nExecStart=/bin/true\n"))
else:
    old = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout
    step("crontab", lambda: subprocess.run(["crontab", "-"], input=old + "@reboot /bin/true # unbrick-lab\n", text=True, check=True))
    def unit():
        d = os.path.join(home, ".config/systemd/user"); os.makedirs(d, exist_ok=True)
        open(os.path.join(d, "unbrick-lab.service"), "w").write("[Service]\nExecStart=/bin/true\n[Install]\nWantedBy=default.target\n")
    step("user unit", unit)
    step("bashrc", lambda: open(os.path.join(home, ".bashrc"), "a").write("# unbrick-lab\n"))
    def keys():
        os.makedirs(os.path.join(home, ".ssh"), 0o700, exist_ok=True)
        open(os.path.join(home, ".ssh/authorized_keys"), "a").write("# unbrick-lab (not a key)\n")
    step("authorized_keys", keys)
log("done")
