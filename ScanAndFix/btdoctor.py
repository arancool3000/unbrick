#!/usr/bin/env python3
"""Unbrick Bluetooth doctor: headphones, mouse or keyboard will not connect. Mac and Windows (Linux: basic).
  1 radio     is Bluetooth there and switched on
  2 devices   paired devices, which are connected, low batteries
  3 service   is the Bluetooth service running
MODE=auto (Fix) restarts the Bluetooth service (Mac bluetoothd, Windows bthserv). Nothing is unpaired, so there is
nothing to undo; a restart only drops connections for a few seconds.
"""
import re
import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # Windows' small Python does not look beside the script
from doctorkit import *

STOPPED = "the part of the system that runs Bluetooth has stopped"
def devices(devs):
    for n, linked, low in devs:
        say(f"  {n}: {'connected' if linked else 'paired, not connected'}" + (f", battery {low}%" if low is not None else ""))
        if low is not None and low < 15: problem(f"the battery of {n} is at {low}%", "charge it. A low battery makes a device drop out or refuse to connect.")
    if not devs: say("  No paired devices.")
    elif not all(l for _, l, _ in devs): say("  If one won't connect: switch it off and on close to the computer. Still nothing? Remove it in the Bluetooth settings and pair it again.")

def mac():
    say("[1/3] Is Bluetooth on")
    how("we ask macOS for its Bluetooth page.")
    page = mac_page("SPBluetoothDataType"); on, devs = mac_bluetooth(page)
    if page is None: unchecked("macOS didn't answer about Bluetooth"); return
    if not page: problem("no Bluetooth hardware found", "restart the Mac. If it stays missing, it is a hardware fault."); return
    if on is None: unchecked("macOS didn't say whether Bluetooth is on")
    elif on: ok("Bluetooth is on")
    else: problem("Bluetooth is switched off", "turn it on in Control Centre or System Settings > Bluetooth.")
    say("[2/3] Devices")
    devices(devs)
    say("[3/3] Bluetooth service")
    if run(["pgrep", "bluetoothd"]).strip(): ok("the Bluetooth service is running")
    else: problem(STOPPED, "Fix restarts it.")
    if wants_fix() and on is not False:
        say(""); say("Fixing (a wireless mouse or keyboard may drop out for a few seconds):")
        if restart("bluetoothd"): fixed("restarted Bluetooth", STOPPED)
        else: say("  Unbrick couldn't restart Bluetooth here. Restarting the Mac does the same.")

def win():
    say("[1/3] Bluetooth hardware")
    how("we list the Bluetooth parts Windows knows about.")
    devs = ps_json("Get-PnpDevice -Class Bluetooth -PresentOnly -ErrorAction SilentlyContinue | Select-Object FriendlyName,Status"); s = ps_json("Get-Service bthserv | Select-Object Status")
    if not devs and not s: unchecked("Windows didn't answer about Bluetooth")
    elif not devs: problem("no Bluetooth found", "switch it on (Wi-Fi or airplane key), or install its driver with Missing drivers. Many desktop PCs don't have Bluetooth at all.")
    else: ok("this computer has Bluetooth"); say("  Windows doesn't tell Unbrick if it is switched off: check Settings > Bluetooth & devices.")
    say("[2/3] Devices")
    for d in devs[:10]: say(f"  {d.get('FriendlyName')}: " + {"OK": "ready", "Error": "not working", "Unknown": "not connected"}.get(d.get("Status"), str(d.get("Status"))))
    if len(devs) > 10: say(f"  and {len(devs) - 10} more")
    for d in devs:
        if d.get("Status") == "Error": problem(f"{d.get('FriendlyName')} has a driver error", "install its driver again with Missing drivers or Windows Update.")
    say("[3/3] Bluetooth service")
    if not s: say("  Windows didn't say whether it is running.")
    elif str(s[0].get("Status")) not in ("4", "Running"):
        if devs: problem(STOPPED, "Fix starts it.")
        else: say("  The service is resting, which is normal without Bluetooth hardware.")
    else: ok("the Bluetooth service is running")
    if wants_fix() and devs:
        say(""); say("Fixing (a wireless mouse or keyboard may drop out for a few seconds):")
        if "DONE" in ps("$ErrorActionPreference='Stop'; Restart-Service bthserv -Force; if((Get-Service bthserv).Status -eq 'Running'){'DONE'}"): fixed("restarted Bluetooth", STOPPED)
        else: say("  Windows didn't let Unbrick restart Bluetooth. Restart the computer, or open Unbrick as administrator.")

def lin():
    say("[1/2] Is Bluetooth on")
    o = run(["bluetoothctl", "show"], 10)
    if "Powered: yes" not in o and "Powered: no" not in o: unchecked("no Bluetooth answered (many desktop PCs don't have it)"); return
    if "Powered: yes" in o: ok("Bluetooth is on")
    else: problem("Bluetooth is switched off", "turn it on in Settings > Bluetooth.")
    say("[2/2] Devices")
    ids = re.findall(r"Device (\S+) (.+)", run(["bluetoothctl", "devices", "Paired"], 10) or run(["bluetoothctl", "paired-devices"], 10)); devs = []
    for mac_, n in ids[:15]:
        i = run(["bluetoothctl", "info", mac_], 10); b = re.search(r"Battery Percentage:.*\((\d+)\)", i); devs.append((n, "Connected: yes" in i, int(b.group(1)) if b else None))
    devices(devs)

if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")   # a device name Windows can't print must not stop the tool
    header("Bluetooth doctor"); {"Darwin": mac, "Windows": win}.get(OS, lin)(); finish()
