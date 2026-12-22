#!/usr/bin/env python3
"""Unbrick projector and "No signal" doctor: a projector, TV or meeting-room screen that says
No signal / No source, shows the wrong picture, the edge is cut off, or plays no sound over HDMI.
  1 outputs    which screens the computer sees on HDMI / DisplayPort / USB-C, and their resolution
  2 mode       mirrored or extended, resolution the projector can take
  3 sound      is the sound going to the projector instead of the speakers (or the other way)
MODE=scan explains only. MODE=auto (Fix) asks the computer to look for screens again and, on Windows,
switches to Duplicate (Win+P) so the picture shows on the projector. Undo: press Win+P and pick the old mode.
"""
import re
from doctorkit import *

def mac():
    say("[1/3] Screens the Mac sees")
    how("we ask macOS which displays are connected and at what resolution (system_profiler SPDisplaysDataType).")
    d = run(["system_profiler", "SPDisplaysDataType"], 60)
    blocks = re.split(r"\n(?=\s{8}\S.*:\n)", d)
    screens = []
    for b in blocks:
        m = re.match(r"\s{8}(\S.*):", b)
        if not m or "Displays:" in m.group(1): continue
        res = re.search(r"Resolution: (.*)", b); conn = re.search(r"Connection Type: (.*)", b)
        mirror = "Mirror: On" in b; main = "Main Display: Yes" in b
        screens.append(m.group(1)); say(f"  {m.group(1)}: {res.group(1) if res else '?'}{' (' + conn.group(1) + ')' if conn else ''}{' main' if main else ''}{' mirrored' if mirror else ''}")
        if res and re.search(r"(\d{4}) x (\d{4})", res.group(1)) and int(re.search(r"(\d{4})", res.group(1)).group(1)) >= 3840 and not main:
            say("    Note: 4K sent to an older projector can give 'No signal' or 'Out of range': pick 1920 x 1080 or 'Default for display'.")
    outside = [b for b in blocks if re.match(r"\s{8}\S.*:", b) and "Resolution:" in b and not re.search(r"Connection Type: Internal|Built-?in|^\s{8}Color LCD:", b)]
    if not d.strip(): problem("the screens were not checked: the Mac didn't answer", "try again in a minute.")
    elif len(screens) < 2 and not outside:   # a Mac mini, or a closed laptop, has only the outside screen
        problem("the Mac sees only its own screen: the projector/TV is not detected", "check the cable and the adapter (USB-C adapters are the usual culprit; try another), "
                "press the projector's Source/Input button until it shows the right HDMI, then Fix asks the Mac to look again.")
    say("[2/3] Mirror or extend")
    say("  Same picture on both: System Settings > Displays > (the projector) > Use as > Mirror. Or press Cmd+F1 (Cmd+brightness-down).")
    say("[3/3] Sound")
    sp = run(["system_profiler", "SPAudioDataType"], 40)
    out = None; cur = None
    for line in sp.splitlines():
        m = re.match(r"^ {8}(\S.*):$", line)
        if m: cur = m.group(1)
        elif "Default Output Device: Yes" in line: out = cur
    say(f"  Sound goes to: {out or 'unknown'}")
    if out and len(screens) > 1 and not re.search(r"hdmi|display|tv|projector", out, re.I):
        say("  Tip: for sound through the projector/TV, choose it in System Settings > Sound > Output (only HDMI / DisplayPort carry sound; VGA never does).")
    if wants_fix():
        say(""); say("Fixing (you pressed Fix):")
        run(["open", "x-apple.systempreferences:com.apple.Displays-Settings.extension"])
        fixed("opened Displays settings: hold Option and click 'Detect Displays' if the projector is missing")

def windows():
    say("[1/3] Screens Windows sees")
    how("we ask Windows for connected monitors (WmiMonitorBasicDisplayParams / Win32_VideoController).")
    mons = ps_json("Get-CimInstance -Namespace root\\wmi -ClassName WmiMonitorID -EA SilentlyContinue | ForEach-Object { [pscustomobject]@{Name=(($_.UserFriendlyName|?{$_}) | % {[char]$_}) -join ''; Active=$_.Active} }", 40)
    for m in mons: say(f"  {m.get('Name') or 'screen'}{' (active)' if m.get('Active') else ''}")
    vc = ps_json("Get-CimInstance Win32_VideoController | Select-Object Name,CurrentHorizontalResolution,CurrentVerticalResolution,Status", 40)
    for v in vc: say(f"  Graphics: {v.get('Name')} at {v.get('CurrentHorizontalResolution')} x {v.get('CurrentVerticalResolution')} ({v.get('Status')})")
    if any(str(v.get("Status")) not in ("OK", "None") for v in vc): problem("the graphics driver reports a problem", "update or reinstall the graphics driver (Unbrick > Missing drivers).")
    if not mons: problem("the screens were not checked: Windows didn't say which are connected", "press Win+P and pick Duplicate, or look in Settings > System > Display.")
    elif len(mons) < 2:
        problem("Windows sees only one screen: the projector/TV is not detected", "check the cable/adapter, press Source/Input on the projector, then Fix switches to Duplicate (like Win+P) and looks again.")
    say("[2/3] Mirror or extend: press Win+P. 'Duplicate' = same picture on both (best for presenting); 'Second screen only' if the laptop screen should go dark.")
    say("  'Out of range' / 'Not supported' on the projector: Settings > System > Display > (projector) > resolution 1920 x 1080 (or 1280 x 800 for old projectors), refresh 60 Hz.")
    say("[3/3] Sound: Settings > System > Sound > Output: pick the projector/TV for sound through it, or the speakers to get it back. VGA never carries sound.")
    if wants_fix():
        say(""); say("Fixing (you pressed Fix):")
        # two working screens already: switching would only undo the layout this person chose
        if len(mons) >= 2: say("  Both screens already work, so your screen layout was left alone. For the same picture on both, press Win+P and pick Duplicate.")
        elif not mons: say("  Press Win+P and pick Duplicate to show the same picture on the projector.")
        else:
            if ps("pnputil /scan-devices | Out-Null; $LASTEXITCODE", 60).strip() == "0": say("  Asked Windows to look for new screens.")
            run(["DisplaySwitch.exe", "/clone"], 20); time.sleep(4)
            now = ps_json("Get-CimInstance -Namespace root\\wmi -ClassName WmiMonitorID -EA SilentlyContinue | Select-Object Active", 40)
            if len(now) >= 2: fixed("switched to Duplicate: Windows sees the second screen now (Undo: Win+P and pick the old mode)")
            else: say("  Tried Duplicate, but Windows still sees one screen. Check the cable, the adapter and the projector's Source button.")

def linux():
    say("[1/1] Screens (xrandr)")
    x = run(["xrandr", "--query"], 20)
    for l in x.splitlines():
        if " connected" in l or " disconnected" in l: say("  " + l)
    if not x.strip(): problem("the screens could not be checked (xrandr is missing, or this desktop doesn't use it)", "look in Settings > Displays."); return
    if x.count(" connected") < 2: problem("only one screen is connected", "check the cable, then run  xrandr --auto  (Fix does it).")
    if wants_fix():
        off = [l.split()[0] for l in x.splitlines() if " connected" in l and not re.search(r"\d+x\d+\+", l)]
        if not off: say("  Every connected screen is already on, so your screen layout was left alone."); return
        run(["xrandr", "--auto"]); y = run(["xrandr", "--query"], 20)
        still = [l.split()[0] for l in y.splitlines() if " connected" in l and not re.search(r"\d+x\d+\+", l)]
        if y.strip() and not still: fixed(f"switched on {', '.join(off)}")
        else: say(f"  Tried to switch on {', '.join(off)}, but it didn't work. Use Settings > Displays.")

def main():
    header("projector and No signal doctor")
    {"Windows": windows, "Darwin": mac}.get(OS, linux)()
    say(""); say("Quick checks that fix most 'No signal' cases:")
    for t in ("Projector/TV: press Source / Input until it shows the HDMI number the cable is in (HDMI 1, HDMI 2...).",
              "Unplug the HDMI at both ends for 10 seconds, plug the projector end in first, then the computer end.",
              "USB-C / Thunderbolt adapters fail often: try another adapter or cable before anything else.",
              "Long HDMI runs (over ~10 m) and wall plates need powered/active cables; test with a short cable at the screen.",
              "HDCP: Netflix and other streaming may show a black picture through some splitters / capture boxes; that is copy protection, not a fault.",
              "Projector lamp or 'temperature' light on: let it cool, clean the air filter; see the maker's manual for the lamp hours.",
              "Step-by-step guide: Fix assistant > 'projector no signal'."):
        say(f"  - {t}")
    summary()

if __name__ == "__main__": main()
