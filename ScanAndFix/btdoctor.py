#!/usr/bin/env python3
"""Unbrick Bluetooth doctor: headphones, mouse or keyboard will not connect. Mac and Windows (Linux: basic).
  1 radio     is Bluetooth there and switched on
  2 devices   paired devices, which are connected, low batteries
  3 service   is the Bluetooth service running
MODE=auto (Fix) restarts the Bluetooth service (Mac bluetoothd, Windows bthserv). Nothing is unpaired, so there is
nothing to undo; a restart only drops connections for a few seconds.
"""
import re
from doctorkit import *

UNCHECKED = []
def unchecked(s): UNCHECKED.append(s); say(f"  Couldn't check: {s}")   # never counts as "all good"
def finish():
    if UNCHECKED and not PROBLEMS: say(""); say("Summary: some checks couldn't run, so this isn't an all-clear.")
    else: summary()

def mac():
    say("[1/3] Bluetooth radio")
    how("we read System Information's Bluetooth page (system_profiler SPBluetoothDataType).")
    sp = run(["system_profiler", "SPBluetoothDataType"], 40)
    if not sp.strip():
        problem("no Bluetooth hardware found", "try restarting the Mac; if it stays missing it is a hardware fault."); return
    st = re.search(r"State:\s*(\w+)", sp); say(f"  Bluetooth is: {st.group(1) if st else 'unknown'}")
    if st and st.group(1).lower() == "off": problem("Bluetooth is switched off", "turn it on in Control Centre or System Settings > Bluetooth.")
    say("[2/3] Devices")
    section, n = None, 0
    for line in sp.splitlines():
        s = line.strip()
        if s in ("Connected:", "Not Connected:"): section = "connected" if s == "Connected:" else "paired, not connected"; continue
        if section and re.match(r"^ {10}\S.*:$", line): say(f"  {s[:-1]}: {section}"); n += 1
        elif section and re.match(r"^ {0,8}\S", line): section = None
        b = re.search(r"Battery Level[^:]*:\s*(\d+)%", s)
        if b and int(b.group(1)) < 15: problem(f"a Bluetooth device's battery is at {b.group(1)}%", "charge it; a low battery causes drop-outs.")
    if not n: say("  No paired devices.")
    say("  Tip: if a device will not reconnect, remove it in System Settings > Bluetooth and pair it again.")
    say("[3/3] Bluetooth service")
    if run(["pgrep", "bluetoothd"]).strip(): ok("bluetoothd is running")
    else: problem("bluetoothd is not running", "Fix restarts it.")
    if wants_fix():
        say(""); say("Fixing (you pressed Fix):")
        if sudo_ok(["pkill", "bluetoothd"]): fixed("restarted bluetoothd (macOS starts it again by itself)")
        else: say("  Needs an administrator: run  sudo pkill bluetoothd  in Terminal.")

def win():
    say("[1/3] Bluetooth adapter and devices")
    how("we list the Bluetooth devices Windows knows (Get-PnpDevice -Class Bluetooth).")
    devs = ps_json("Get-PnpDevice -Class Bluetooth -PresentOnly -ErrorAction SilentlyContinue | Select-Object FriendlyName,Status"); s = ps_json("Get-Service bthserv | Select-Object Status")
    if not devs and not s: unchecked("Windows didn't answer about Bluetooth")
    elif not devs: problem("no Bluetooth adapter found", "switch it on (Wi-Fi/airplane key), or install its driver (Missing drivers tool).")
    for d in devs[:10]: say(f"  {d.get('FriendlyName')}: {d.get('Status')}")
    if len(devs) > 10: say(f"  and {len(devs) - 10} more")
    for d in devs:
        if d.get("Status") == "Error": problem(f"{d.get('FriendlyName')} has a driver error", "update or reinstall its driver in Device Manager.")
    say("[3/3] Bluetooth service")
    if not s: say("  Windows didn't say whether it is running.")
    elif str(s[0].get("Status")) not in ("4", "Running"):
        if devs: problem("the Bluetooth Support Service is stopped", "Fix starts it.")
        else: say("  The service is resting, which is normal without a Bluetooth adapter.")
    else: ok("Bluetooth Support Service is running")
    if wants_fix():
        say(""); say("Fixing (you pressed Fix):")
        if "DONE" in ps("$ErrorActionPreference='Stop'; Restart-Service bthserv -Force; if((Get-Service bthserv).Status -eq 'Running'){'DONE'}"): fixed("restarted the Bluetooth Support Service")
        else: say("  Windows didn't let Unbrick restart Bluetooth. Restart the computer, or open Unbrick as administrator.")

if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")   # a device name Windows can't print must not stop the tool
    header("Bluetooth doctor")
    if OS == "Darwin": mac()
    elif OS == "Windows": win()
    else:
        o = run(["bluetoothctl", "show"], 10); say(o.rstrip())
        if "Powered: no" in o: problem("Bluetooth is switched off", "turn it on in Settings > Bluetooth.")
        elif "Powered: yes" not in o: unchecked("no Bluetooth adapter answered (many desktop PCs don't have one)")
    finish()
