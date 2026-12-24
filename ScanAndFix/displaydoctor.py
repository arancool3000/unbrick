#!/usr/bin/env python3
"""Unbrick display doctor: blurry or tiny picture, external monitor not detected, odd colours. Mac, Windows (Linux: basic).
  1 screens     every screen the computer sees, its resolution and whether it runs at its native resolution
  2 external    is an external monitor detected; steps when it is not
  3 colour      colour filters, inverted colours, and where Night Shift / Night light is
Read-only: display settings are personal, so this tool only explains and gives exact steps.
"""
import re
import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # Windows' small Python does not look beside the script
from doctorkit import *

def mac():
    say("[1/3] Screens")
    how("we ask macOS for its list of screens.")
    page = mac_page("SPDisplaysDataType")
    if page is None: unchecked("macOS didn't list its screens")
    screens = [d for g in page or [] for d in g.get("spdisplays_ndrvs") or []]
    nums = lambda s: [int(x) for x in re.findall(r"\d+", str(s or ""))[:2]]
    for d in screens:
        n = d.get("_name", "screen"); real = nums(d.get("_spdisplays_pixels")); ui = nums(d.get("_spdisplays_resolution"))
        say(f"  {n}: " + (f"{real[0]} x {real[1]} dots" if len(real) == 2 else "size not given") + (f", shown as {ui[0]} x {ui[1]}" if len(ui) == 2 and ui != real else ""))
        if len(real) == 2 and len(ui) == 2 and ui[0] and "retina" not in (str(d.get("spdisplays_pixelresolution")) + str(d.get("spdisplays_display_type"))).lower() and real[0] % ui[0]:   # exactly 2 dots per point is sharp
            problem(f"{n} is not at its sharpest setting", "open System Settings > Displays and choose the size marked Default.")
    say("[2/3] Second screen")
    ext = [d.get("_name", "screen") for d in screens if d.get("spdisplays_connection_type") != "spdisplays_internal" and not re.search("built-?in", str(d.get("spdisplays_display_type")), re.I) and not re.search(r"built-in|color lcd|^imac", str(d.get("_name")), re.I)]
    if ext: ok(f"found: {', '.join(ext)}")
    elif page is not None:
        say("  No second screen seen. If one is plugged in: pick the right input on the screen (HDMI 1, HDMI 2, DP), try another")
        say("  cable or adapter, then open System Settings > Displays and hold Option to see Detect Displays.")
        say("  Many MacBook Air and Pro models with a plain M1 or M2 chip can only use one extra screen.")
    say("[3/3] Colour")
    d = run(["defaults", "read", "com.apple.universalaccess"]); on = lambda *k: re.search(rf'^\s*"?({"|".join(k)})"?\s*=\s*1;', d, re.M)
    if not d.strip(): unchecked("macOS didn't say whether the colours are inverted or grey")
    if on("whiteOnBlack", "invertColors", "classicInvertColor"): problem("the colours are inverted", "open System Settings > Accessibility > Display and switch off Invert colours.")
    if on("grayscale"): problem("the screen is set to grey", "open System Settings > Accessibility > Display and switch off Colour filters.")
    say("  A yellow or orange tint in the evening is Night Shift: System Settings > Displays > Night Shift.")

FILTERS = {0: "grey", 1: "inverted colours", 2: "grey and inverted"}   # the others are for colour blindness
def win():
    say("[1/3] Screens")
    how("we ask Windows for its graphics chips and screens.")
    cards = ps_json("Get-CimInstance Win32_VideoController | Select-Object Name,Status,CurrentHorizontalResolution,CurrentVerticalResolution")
    if not cards: unchecked("Windows didn't list its graphics")
    for v in cards:
        say(f"  {v.get('Name')}: " + (f"{v.get('CurrentHorizontalResolution')} x {v.get('CurrentVerticalResolution')}" if v.get("CurrentHorizontalResolution") else "no screen on this one"))
        if "Basic Display" in str(v.get("Name")): problem("Windows is using a stand-in for the real graphics driver", "install the real one with Missing drivers or Windows Update. Sharp pictures and second screens then work.")
        elif v.get("Status") not in ("OK", None): problem(f"{v.get('Name')} isn't working properly", "install its driver again with Missing drivers or Windows Update.")
    mons = ps_json("Get-CimInstance -Namespace root\\wmi WmiMonitorBasicDisplayParams | Select-Object InstanceName,Active")
    say("[2/3] Second screen")
    if mons: say(f"  {things(len(mons)).replace('thing', 'screen')} connected")
    else: say("  Windows didn't say how many screens are connected.")
    if len(mons) < 2: say("  If a second screen is plugged in: press Win+P and pick Extend, then check the screen's input and its cable.")
    say("[3/3] Colour and sharpness")
    f = (ps_json("Get-ItemProperty 'HKCU:\\Software\\Microsoft\\ColorFiltering' -ErrorAction SilentlyContinue | Select-Object Active,FilterType") or [{}])[0]
    if f.get("Active") == 1: problem(f"a colour filter is on ({FILTERS.get(f.get('FilterType') or 0, 'for colour blindness')})", "if you didn't choose it, press Win+Ctrl+C, or switch it off in Settings > Accessibility > Colour filters.")
    say("  A warm tint in the evening is Night light: Settings > System > Display.")
    say("  Blurry text: Settings > System > Display, and pick the resolution marked Recommended.")

def lin():
    say("[1/1] Screens")
    x = [l for l in run(["xrandr", "--query"]).splitlines() if " connected" in l]
    for l in x[:10]:
        m = re.match(r"(\S+) connected (?:primary )?(\d+)x(\d+)", l); say("  " + (f"{m.group(1)}: {m.group(2)} x {m.group(3)}" if m else f"{l.split()[0]}: plugged in but switched off"))
    if not x: unchecked("the screens can't be listed here")
    else: say("  Blurry or tiny: open Settings > Displays and pick the biggest resolution offered.")

if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")   # a device name Windows can't print must not stop the tool
    say("Unbrick display doctor (check only, nothing is changed)")
    {"Darwin": mac, "Windows": win}.get(OS, lin)(); finish()
