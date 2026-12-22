#!/usr/bin/env python3
"""Unbrick display doctor: blurry or tiny picture, external monitor not detected, odd colours. Mac and Windows.
  1 screens     every screen the computer sees, its resolution and whether it runs at its native resolution
  2 external    is an external monitor detected; steps when it is not
  3 colour      Night Shift / Night light, colour filters, inverted colours
Read-only: display settings are personal, so this tool only explains and gives exact steps.
"""
import re
from doctorkit import *

UNCHECKED = []
def unchecked(s): UNCHECKED.append(s); say(f"  Couldn't check: {s}")   # never counts as "all good"
def finish():
    if UNCHECKED and not PROBLEMS: say(""); say("Summary: some checks couldn't run, so this isn't an all-clear.")
    else: summary()

def mac():
    say("[1/3] Screens")
    how("we read System Information's Graphics/Displays page (system_profiler SPDisplaysDataType).")
    sp = run(["system_profiler", "SPDisplaysDataType"], 40)
    if not sp.strip(): unchecked("macOS didn't list its screens")
    parts = re.split(r"(?m)^ {8}(\S.*):$", sp)[1:]; screens = list(zip(parts[::2], parts[1::2]))
    for n, blk in screens:   # each screen's own lines only
        res = re.search(r"Resolution:\s*(.*)", blk); ui = re.search(r"UI Looks like:\s*(.*)", blk)
        say(f"  {n}: {res.group(1).strip() if res else '?'}" + (f", looks like {ui.group(1).strip()}" if ui else ""))
        if res and ui and "Retina" not in res.group(1):
            r = re.findall(r"\d+", res.group(1)); u = re.findall(r"\d+", ui.group(1))
            if r and u and int(u[0]) and int(r[0]) % int(u[0]):   # exactly 2 pixels per point is sharp
                problem(f"{n} is not at its sharpest setting (scaled)", "System Settings > Displays: choose the resolution marked Default for a sharp picture.")
    say("[2/3] External monitor")
    ext = [n for n, b in screens if not re.search(r"built-in|color lcd|^imac", n, re.I) and not re.search(r"Display Type: Built-?in|Connection Type: Internal", b, re.I)]
    if ext: ok(f"external screen(s) detected: {', '.join(ext)}")
    elif sp.strip():
        say("  No external screen detected. If one is plugged in: check the monitor's input (HDMI1/2/DP), try another cable")
        say("  or adapter, open System Settings > Displays and hold Option to show Detect Displays, and note many M1/M2")
        say("  MacBook Air/Pro models only support ONE external screen.")
    say("[3/3] Colour")
    ns = run(["defaults", "read", "com.apple.universalaccess", "invertColors"]).strip()
    if ns == "1": problem("colours are inverted (Accessibility)", "System Settings > Accessibility > Display: turn off Invert colours (Cmd+Option+F5 opens shortcuts).")
    gs = run(["defaults", "read", "com.apple.universalaccess", "grayscale"]).strip()
    if gs == "1": problem("the screen is set to greyscale", "System Settings > Accessibility > Display > Colour Filters: turn off.")
    say("  A yellow/orange tint in the evening is Night Shift: System Settings > Displays > Night Shift.")
    if ns != "1" and gs != "1": say("  No inverted or grey colours found.")

def win():
    say("[1/3] Screens")
    how("we ask Windows for the video adapters and connected monitors (Win32_VideoController, WmiMonitorID).")
    cards = ps_json("Get-CimInstance Win32_VideoController | Select-Object Name,Status,CurrentHorizontalResolution,CurrentVerticalResolution")
    if not cards: unchecked("Windows didn't list its graphics")
    for v in cards:
        res = f"{v.get('CurrentHorizontalResolution')}x{v.get('CurrentVerticalResolution')}" if v.get("CurrentHorizontalResolution") else "no screen on this one"; say(f"  {v.get('Name')}: {res} ({v.get('Status')})")
        if "Basic Display" in str(v.get("Name")): problem("Windows is using the Microsoft Basic Display driver", "install the real graphics driver (Missing drivers tool or Windows Update); resolution and second screens will then work.")
    mons = ps_json("Get-CimInstance -Namespace root\\wmi WmiMonitorBasicDisplayParams | Select-Object InstanceName,Active")
    say("[2/3] Monitors connected: " + str(len(mons)))
    if len(mons) < 2: say("  If a second screen is plugged in: press Win+P and pick Extend, Settings > System > Display > Detect, check the monitor input and cable.")
    say("[3/3] Colour: a warm tint is Night light (Settings > System > Display); grey or odd colours: Settings > Accessibility > Colour filters (Win+Ctrl+C toggles).")
    say("  Blurry text: Settings > System > Display: set Display resolution to the one marked (Recommended).")

if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")   # a device name Windows can't print must not stop the tool
    header("display doctor")
    if OS == "Darwin": mac()
    elif OS == "Windows": win()
    else:
        x = [l for l in run(["xrandr", "--query"]).splitlines() if " connected" in l]
        for l in x[:10]: say("  " + l)
        if not x: unchecked("the screens can't be listed here (xrandr didn't answer)")
    finish()
