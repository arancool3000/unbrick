"""Shared safety guard for the HARMLESS lab actors used to test behaviour.py.
They only ever run inside the throw-away test VM: /etc/unbrick-lab must exist (lab.py setup creates it in the VM)
and every folder they touch must carry a .unbrick-lab-target marker. Anywhere else they refuse and exit."""
import os, sys, json, time, platform

def require(*folders):
    if platform.system() != "Linux" or not os.path.exists("/etc/unbrick-lab"):
        print("lab actor: not the Unbrick test VM, refusing to run"); sys.exit(2)
    for f in folders:
        if not os.path.exists(os.path.join(f, ".unbrick-lab-target")):
            print(f"lab actor: {f} is not a lab folder, refusing to run"); sys.exit(2)

def logger(name):
    os.makedirs("/tmp/ag-behaviour-lab", exist_ok=True)
    path = f"/tmp/ag-behaviour-lab/{name}.jsonl"
    def log(ev, **k):
        with open(path, "a") as f: f.write(json.dumps(dict(t=time.time(), pid=os.getpid(), ev=ev, **k)) + "\n")
    return log
