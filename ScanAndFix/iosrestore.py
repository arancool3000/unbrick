#!/usr/bin/env python3
"""Unbrick: update or restore an iPhone/iPad that won't start, WITHOUT a Mac (Linux, Unbrick's rescue system, or Windows).

Uses idevicerestore (open source, libimobiledevice), which speaks Apple's own restore protocol and gets the software
from Apple; Apple's servers must approve every install, so only genuine, signed iOS versions can go on. It never
bypasses Activation Lock or a passcode: after an erase the phone still asks for its owner's Apple Account.
  python3 iosrestore.py              find the iPhone/iPad and explain its state
  MODE=auto python3 iosrestore.py update     reinstall the latest iOS KEEPING data (try this first)
  python3 iosrestore.py erase --confirm ERASE    erase and reinstall (last resort; data not in iCloud is lost)
"""
import glob, os, platform, shutil, subprocess, sys, time

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
def say(s=""): print(s, flush=True)
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
def run(c, t=60):
    try: return subprocess.run(c, capture_output=True, text=True, timeout=t, errors="replace")
    except Exception: return subprocess.CompletedProcess(c, 1, "", "")

MODES = {"1281": "Recovery mode (cable + computer picture on screen)", "1227": "DFU mode (screen stays black)"}

COUNT = 0   # how many iPhones/iPads are connected (idevicerestore would pick one by itself)
def usb_linux():
    if shutil.which("lsusb"): return run(["lsusb"]).stdout
    out = ""
    for d in glob.glob("/sys/bus/usb/devices/*/idVendor"):   # no lsusb here: read the same numbers from Linux itself
        try: out += open(d).read().strip() + ":" + open(d[:-len("idVendor")] + "idProduct").read().strip() + "\n"
        except OSError: pass
    return out

def find():
    global COUNT
    if OS == "Linux":
        out = usb_linux(); COUNT = out.count("05ac:12")
        for pid, label in MODES.items():
            if f"05ac:{pid}" in out: return label
        if "05ac:12" in out: return "normal (switched on)"
    elif OS == "Darwin":
        out = run(["ioreg", "-p", "IOUSB", "-l", "-w0"]).stdout
        for pid, label in MODES.items():
            if f'"idProduct" = {int(pid, 16)}' in out: return label
        if "iPhone" in out or "iPad" in out: return "normal (switched on)"
    elif OS == "Windows":
        out = run(["powershell", "-NoProfile", "-Command", "Get-PnpDevice -PresentOnly | Where-Object InstanceId -match 'VID_05AC' | ForEach-Object InstanceId"]).stdout
        for pid, label in MODES.items():
            if f"PID_{pid}" in out.upper(): return label
        if "PID_12" in out.upper(): return "normal (switched on)"   # not every Apple gadget: keyboards are PID_02xx
    return None

def main(a):
    say("[1/3] iPhone or iPad")
    say("  (How it works: an iPhone that won't start can still talk to a computer in Recovery or DFU mode.)")
    state = find()
    if not state:
        say("  No iPhone/iPad found. Connect it with a data cable, then put it in Recovery mode:")
        say("  iPhone 8 and newer: press Volume Up, press Volume Down, then hold the Side button until the cable-and-computer screen.")
        say("  iPhone 7: hold Volume Down + Side.  iPhone 6s and older / iPads with a Home button: hold Home + Side/Top.")
        return 1
    say(f"  Found one: {state}")
    say("[2/3] Restore tool")
    tool = shutil.which("idevicerestore")
    if not tool:
        if OS == "Darwin": say("  On a Mac use Finder: select the iPhone in the sidebar, then Update (keeps data) or Restore."); return 0
        if OS == "Windows": say("  On Windows use Apple's own 'Apple Devices' app (Microsoft Store): it shows Update and Restore for a phone in Recovery mode."); return 0
        say("  idevicerestore isn't on this computer. In Unbrick's rescue system it's built in; on Debian/Ubuntu: sudo apt install idevicerestore usbmuxd"); return 1
    say("  ok: idevicerestore (Apple's restore protocol; Apple approves every install)")
    say("[3/3] Fix, gentlest first")
    cmd = a[0] if a else ("update" if MODE == "auto" else "check")
    if cmd not in ("check", "update", "erase"):
        say("  Nothing was changed. Use: iosrestore.py, iosrestore.py update, or iosrestore.py erase --confirm ERASE"); return 2
    if cmd == "update" and os.environ.get("MODE", "").lower() == "scan": cmd = "check"   # looking only
    if cmd == "check":
        say("  1 Update: reinstalls iOS and KEEPS your data. Choose Fix.  2 Erase: only if update fails (iosrestore.py erase --confirm ERASE).")
        return 0
    if cmd == "erase" and (len(a) < 3 or a[1:3] != ["--confirm", "ERASE"]):
        say("  Erasing removes everything not in iCloud. To go ahead: iosrestore.py erase --confirm ERASE"); return 1
    if COUNT > 1: say(f"  {COUNT} iPhones/iPads are connected. Unplug all but the one to repair, then try again. Nothing was changed."); return 1
    args = [tool, "--latest"] + (["--erase"] if cmd == "erase" else [])
    say(f"  {'ERASING everything on it and reinstalling iOS' if cmd == 'erase' else 'Reinstalling iOS, keeping data'}. Keep the cable in; this takes 10-30 minutes.")
    r = subprocess.run(args)
    if r.returncode == 0: fixed("iOS reinstalled. The phone restarts by itself."); return 0
    say("  The restore didn't finish. Try DFU mode (Apple's guide: support.apple.com/118106) and run Fix again."); return 1

if __name__ == "__main__":
    try: sys.exit(main(sys.argv[1:]))
    except Exception: say("  The iPhone restore tool hit something unexpected and stopped."); sys.exit(2)
