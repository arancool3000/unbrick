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
import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # Windows' small Python does not look beside the script
from doctorkit import *

def mac_screens():
    """[(name, resolution, inside, main, mirrored)], or None if the Mac didn't answer. Read as data first: the plain text is
    in the Mac's own language."""
    j = mac_page("SPDisplaysDataType")
    if j is not None:
        yes = lambda d, k: str(d.get(k, "")).endswith("_yes")
        def size(d):
            r, px = d.get("_spdisplays_resolution") or "", d.get("_spdisplays_pixels") or ""
            return f"{r} (sent as {px})" if r and px and px not in r else r or px or "?"
        return [(d.get("_name") or "screen", size(d),
                 "internal" in str(d.get("spdisplays_connection_type", "")) or "built-in" in str(d.get("spdisplays_display_type", "")),
                 yes(d, "spdisplays_main"), str(d.get("spdisplays_mirror", "")).endswith("_on")) for g in j for d in g.get("spdisplays_ndrvs") or []]
    t = run(["system_profiler", "SPDisplaysDataType"], 60)
    if not t.strip(): return None
    out = []
    for b in re.split(r"\n(?=\s{8}\S.*:\n)", t):
        m = re.match(r"\s{8}(\S.*):", b); res = re.search(r"Resolution: (.*)", b)
        if m and res: out.append((m.group(1), res.group(1), bool(re.search(r"Connection Type: Internal|Built-?in|^\s{8}Color LCD:", b)), "Main Display: Yes" in b, "Mirror: On" in b))
    return out

def mac():
    say("[1/3] Screens the Mac sees")
    screens = mac_screens()
    for name, res, inside, main_, mirror in screens or []:
        say(f"  {name}: {res}{', the built-in screen' if inside else ''}{', main' if main_ else ''}{', mirrored' if mirror else ''}")
        if not inside and any(int(w) >= 3840 for w in re.findall(r"(\d{4}) x \d{4}", res)):
            say("    Note: an older projector can't always show 4K. If it says 'No signal' or 'Out of range', pick 1920 x 1080 in Displays settings.")
    outside = [s for s in screens or [] if not s[2]]
    if screens is None: unchecked("the Mac didn't list its screens. Try again in a minute")
    elif not outside:   # a Mac mini, or a closed laptop, has only the outside screen
        problem("the Mac sees no projector or TV", "check the cable and the adapter (USB-C adapters are the usual culprit, so try another), then "
                "press Source or Input on the projector until it shows the right HDMI number.")
    say("[2/3] Mirror or extend")
    say("  Same picture on both: System Settings > Displays > (the projector) > Use as > Mirror. Or press Cmd+F1 (Cmd+brightness-down).")
    say("[3/3] Sound")
    out = next((d.get("_name") for g in mac_page("SPAudioDataType") or [] for d in g.get("_items") or [] if d.get("coreaudio_default_audio_output_device") == "spaudio_yes"), None)
    say(f"  Sound goes to: {out or 'unknown'}")
    if out and outside and not re.search(r"hdmi|display|tv|projector", out, re.I):
        say("  Tip: for sound through the projector/TV, choose it in System Settings > Sound > Output (only HDMI / DisplayPort carry sound; VGA never does).")
    if wants_fix():
        say(""); say("Fixing (you pressed Fix):")
        run(["open", "x-apple.systempreferences:com.apple.Displays-Settings.extension"])
        say("  Opened Displays settings. If the projector is missing there, hold the Option key and click 'Detect Displays'.")

def windows():
    say("[1/3] Screens Windows sees")
    mons = ps_json("Get-CimInstance -Namespace root\\wmi -ClassName WmiMonitorID -EA SilentlyContinue | ForEach-Object { [pscustomobject]@{Name=(($_.UserFriendlyName|?{$_}) | % {[char]$_}) -join ''; Active=$_.Active} }", 40)
    for m in mons: say(f"  {m.get('Name') or 'screen'}{' (active)' if m.get('Active') else ''}")
    vc = ps_json("Get-CimInstance Win32_VideoController | Select-Object Name,CurrentHorizontalResolution,CurrentVerticalResolution,Status", 40)
    for v in vc: say(f"  Graphics: {v.get('Name')} at {v.get('CurrentHorizontalResolution')} x {v.get('CurrentVerticalResolution')} ({v.get('Status')})")
    if any(str(v.get("Status")) not in ("OK", "None") for v in vc): problem("the graphics driver reports a problem", "update or reinstall the graphics driver (Unbrick > Missing drivers).")
    one = "Windows sees only one screen: the projector/TV is not detected"
    if not mons: unchecked("Windows didn't say which screens are connected. Press Win+P and pick Duplicate")
    elif len(mons) < 2:
        problem(one, "check the cable/adapter, press Source/Input on the projector, then Fix switches to Duplicate (like Win+P) and looks again.")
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
            if len(now) >= 2: fixed("switched to Duplicate: Windows sees the second screen now (Undo: Win+P and pick the old mode)", one)
            else: say("  Tried Duplicate, but Windows still sees one screen. Check the cable, the adapter and the projector's Source button.")

def linux():
    say("[1/1] Screens this computer sees")
    x = run(["xrandr", "--query"], 20)
    for l in x.splitlines():
        if " connected" in l or " disconnected" in l: say("  " + l)
    if not x.strip(): unchecked("this desktop doesn't tell Unbrick which screens are connected. Look in Settings > Displays"); return
    one = "only one screen is connected"
    if x.count(" connected") < 2: problem(one, "check the cable, then press Fix to look for the screen again.")
    if wants_fix():
        off = [l.split()[0] for l in x.splitlines() if " connected" in l and not re.search(r"\d+x\d+\+", l)]
        if not off: say("  Every connected screen is already on, so your screen layout was left alone."); return
        run(["xrandr", "--auto"]); y = run(["xrandr", "--query"], 20)
        still = [l.split()[0] for l in y.splitlines() if " connected" in l and not re.search(r"\d+x\d+\+", l)]
        if y.strip() and not still: fixed(f"switched on {', '.join(off)}", one)
        else: say(f"  Tried to switch on {', '.join(off)}, but it didn't work. Use Settings > Displays.")

def main():
    header("projector and No signal doctor")
    say("Looking at the screens. This takes a few seconds...")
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
    if PROBLEMS or UNCHECKED or DONE: finish()
    else: say(""); say("Summary: this computer sees the screen. If it is still black, press Source on it until it shows the HDMI number the cable is in.")

if __name__ == "__main__": main()
