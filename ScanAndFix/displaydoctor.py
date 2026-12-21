#!/usr/bin/env python3
"""Unbrick display doctor: blurry or tiny picture, external monitor not detected, odd colours. Mac and Windows.
  1 screens     every screen the computer sees, its resolution and whether it runs at its native resolution
  2 external    is an external monitor detected; steps when it is not
  3 colour      Night Shift / Night light, colour filters, inverted colours
Read-only: display settings are personal, so this tool only explains and gives exact steps.
"""
import re
from doctorkit import *

def mac():
    say("[1/3] Screens")
    how("we read System Information's Graphics/Displays page (system_profiler SPDisplaysDataType).")
    sp = run(["system_profiler", "SPDisplaysDataType"], 40)
    names = re.findall(r"^ {8}(\S.*):$", sp, re.M)
    shown = [n for n in names if n not in ("Displays",)]
    for n in shown:
        blk = sp.split(n + ":", 1)[1]
        res = re.search(r"Resolution:\s*(.*)", blk); ui = re.search(r"UI Looks like:\s*(.*)", blk)
        say(f"  {n}: {res.group(1).strip() if res else '?'}" + (f", looks like {ui.group(1).strip()}" if ui else ""))
        if res and ui and "Retina" not in res.group(1):
            r = re.findall(r"\d+", res.group(1)); u = re.findall(r"\d+", ui.group(1))
            if r and u and int(u[0]) != int(r[0]):
                problem(f"{n} is not at its sharpest setting (scaled)", "System Settings > Displays: choose the resolution marked Default for a sharp picture.")
    say("[2/3] External monitor")
    ext = [n for n in shown if not re.search(r"built-in|color lcd|^imac", n, re.I)]
    if ext: ok(f"external screen(s) detected: {', '.join(ext)}")
    else:
        say("  No external screen detected. If one is plugged in: check the monitor's input (HDMI1/2/DP), try another cable")
        say("  or adapter, open System Settings > Displays and hold Option to show Detect Displays, and note many M1/M2")
        say("  MacBook Air/Pro models only support ONE external screen.")
    say("[3/3] Colour")
    ns = run(["defaults", "read", "com.apple.universalaccess", "invertColors"]).strip()
    if ns == "1": problem("colours are inverted (Accessibility)", "System Settings > Accessibility > Display: turn off Invert colours (Cmd+Option+F5 opens shortcuts).")
    gs = run(["defaults", "read", "com.apple.universalaccess", "grayscale"]).strip()
    if gs == "1": problem("the screen is set to greyscale", "System Settings > Accessibility > Display > Colour Filters: turn off.")
    say("  A yellow/orange tint in the evening is Night Shift: System Settings > Displays > Night Shift.")
    if not PROBLEMS: ok("no colour filters switched on")

def win():
    say("[1/3] Screens")
    how("we ask Windows for the video adapters and connected monitors (Win32_VideoController, WmiMonitorID).")
    for v in ps_json("Get-CimInstance Win32_VideoController | Select-Object Name,Status,CurrentHorizontalResolution,CurrentVerticalResolution"):
        say(f"  {v.get('Name')}: {v.get('CurrentHorizontalResolution')}x{v.get('CurrentVerticalResolution')} ({v.get('Status')})")
        if "Basic Display" in str(v.get("Name")): problem("Windows is using the Microsoft Basic Display driver", "install the real graphics driver (Missing drivers tool or Windows Update); resolution and second screens will then work.")
    mons = ps_json("Get-CimInstance -Namespace root\\wmi WmiMonitorBasicDisplayParams | Select-Object InstanceName,Active")
    say("[2/3] Monitors connected: " + str(len(mons)))
    if len(mons) < 2: say("  If a second screen is plugged in: press Win+P and pick Extend, Settings > System > Display > Detect, check the monitor input and cable.")
    say("[3/3] Colour: a warm tint is Night light (Settings > System > Display); grey or odd colours: Settings > Accessibility > Colour filters (Win+Ctrl+C toggles).")
    say("  Blurry text: Settings > System > Display: set Display resolution to the one marked (Recommended).")

if __name__ == "__main__":
    header("display doctor")
    if OS == "Darwin": mac()
    elif OS == "Windows": win()
    else: say(run(["xrandr", "--query"]) or "xrandr not found")
    summary()
