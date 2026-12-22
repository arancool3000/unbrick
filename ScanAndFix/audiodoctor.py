#!/usr/bin/env python3
"""Unbrick audio doctor: "no sound" or "my microphone doesn't work". Mac and Windows (Linux: basic).
  1 output   which speaker/headphones the sound goes to, volume, mute
  2 input    which microphone is used, input level
  3 service  is the sound service running (coreaudiod / Windows Audio)
MODE=scan explains only. MODE=auto (Fix) unmutes, raises a zero volume, and restarts the sound service.
Undo: the old volume is printed before any change; set it back in Sound settings. A service restart needs no undo.
"""
import re
from doctorkit import *

UNCHECKED = []
def unchecked(s): UNCHECKED.append(s); say(f"  Couldn't check: {s}")   # never counts as "all good"
def finish():
    if UNCHECKED and not PROBLEMS: say(""); say("Summary: some checks couldn't run, so this isn't an all-clear.")
    else: summary()

def default_dev(sp, kind):
    cur = None
    for line in sp.splitlines():
        m = re.match(r"^ {8}(\S.*):$", line)
        if m: cur = m.group(1)
        elif f"Default {kind} Device: Yes" in line and cur: return cur
    return None

def mac():
    say("[1/3] Sound output")
    how("we ask macOS for the default output device (system_profiler) and the volume (osascript).")
    sp = run(["system_profiler", "SPAudioDataType"], 40)
    if not sp.strip(): unchecked("macOS didn't list its sound devices")
    out, inp = default_dev(sp, "Output"), default_dev(sp, "Input")
    say(f"  Sound goes to: {out or 'unknown'}")
    if out and re.search(r"display|hdmi|monitor|tv\b", out, re.I):
        problem(f"sound goes to {out} (a screen or TV), not the speakers", "pick the speakers in System Settings > Sound > Output, or turn up the screen's own volume.")
    v = run(["osascript", "-e", "get volume settings"])
    vol = re.search(r"output volume:(\d+)", v); muted = "output muted:true" in v
    iv = re.search(r"input volume:(\d+)", v)
    say(f"  Volume: {vol.group(1) if vol else '?'} / 100, muted: {'yes' if muted else 'no'}")
    if muted: problem("the sound is muted", "press the mute key, or Fix unmutes it.")
    if vol and vol.group(1) == "0": problem("the volume is at zero", "turn it up, or Fix sets it to 50.")
    say("[2/3] Microphone")
    say(f"  Microphone in use: {inp or 'none found'}; input level: {iv.group(1) if iv else '?'} / 100")
    if not inp and sp.strip(): problem("no microphone found", "plug one in, or check System Settings > Sound > Input.")
    if iv and iv.group(1) == "0": problem("the microphone level is zero", "raise Input volume in System Settings > Sound, or Fix sets it to 75.")
    say("  Tip: if only one app cannot hear you, allow it in System Settings > Privacy & Security > Microphone.")
    say("[3/3] Sound service (coreaudiod)")
    if run(["pgrep", "coreaudiod"]).strip(): ok("coreaudiod is running")
    else: problem("the sound service coreaudiod is not running", "Fix restarts it.")
    if wants_fix():
        say(""); say("Fixing (you pressed Fix):")
        say(f"  Undo note: volume was {vol.group(1) if vol else '?'}, muted={muted}, mic level {iv.group(1) if iv else '?'}.")
        def setvol(cmd, now, msg):   # FIXED only if macOS says it took
            run(["osascript", "-e", cmd])
            if re.search(now, run(["osascript", "-e", "get volume settings"])): fixed(msg)
            else: say(f"  macOS didn't do that: {msg}. Use System Settings > Sound.")
        if muted: setvol("set volume output muted false", r"output muted:false", "unmuted the sound")
        if vol and vol.group(1) == "0": setvol("set volume output volume 50", r"output volume:[1-9]", "volume set to 50")
        if iv and iv.group(1) == "0": setvol("set volume input volume 75", r"input volume:[1-9]", "microphone level set to 75")
        if sudo_ok(["killall", "coreaudiod"]): fixed("restarted coreaudiod (macOS starts it again by itself)")
        else: say("  Restarting coreaudiod needs an administrator: run  sudo killall coreaudiod  in Terminal.")

def win():
    say("[1/3] Sound devices")
    how("we ask Windows for sound devices and whether the Windows Audio services are running.")
    devs = ps_json("Get-CimInstance Win32_SoundDevice | Select-Object Name,Status")
    svcs = ps_json("Get-Service Audiosrv,AudioEndpointBuilder | Select-Object Name,Status")
    if not svcs: unchecked("Windows didn't answer about its sound services")
    if not devs and svcs: problem("no sound device found", "install the sound driver (Missing drivers tool).")
    for d in devs:
        say(f"  {d.get('Name')}: {d.get('Status')}")
        if d.get("Status") not in ("OK", None): problem(f"{d.get('Name')} reports {d.get('Status')}", "reinstall its driver in Device Manager.")
    say("[2/3] Volume, mute, microphone: open Settings > System > Sound (start ms-settings:sound); check Output, Input and")
    say("  Settings > Privacy > Microphone. Windows does not let scripts read the mute switch safely.")
    say("[3/3] Sound services")
    bad = []
    for s in svcs:
        st = str(s.get("Status")); say(f"  {s.get('Name')}: {st}")
        if st not in ("4", "Running"): bad.append(s.get("Name"))
    if bad: problem("the Windows Audio service is not running", "Fix restarts it.")
    if wants_fix():
        say(""); say("Fixing (you pressed Fix):")
        if "DONE" in ps("$ErrorActionPreference='Stop'; Restart-Service AudioEndpointBuilder -Force; Start-Service Audiosrv; if((Get-Service Audiosrv).Status -eq 'Running'){'DONE'}"): fixed("restarted Windows Audio (nothing to undo; same as a reboot for sound)")
        else: say("  Windows didn't let Unbrick restart the sound service. Restart the computer, or open Unbrick as administrator.")

def lin():
    say("[1/1] Sound (PulseAudio/PipeWire)")
    P = ["env", "LC_ALL=C", "pactl"]; o = run(P + ["get-sink-mute", "@DEFAULT_SINK@"])   # in English, whatever the system language
    if o.strip(): say(f"  {o.strip()}")
    else: unchecked("the sound system didn't answer. Run this as yourself, not as root, while signed in to the desktop")
    if "yes" in o: problem("the sound is muted", "Fix unmutes it.")
    if wants_fix() and "yes" in o:
        run(P + ["set-sink-mute", "@DEFAULT_SINK@", "0"])
        if "no" in run(P + ["get-sink-mute", "@DEFAULT_SINK@"]): fixed("unmuted")
        else: say("  The sound system didn't unmute. Try the mute key.")

if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")   # a device name Windows can't print must not stop the tool
    header("audio doctor"); {"Darwin": mac, "Windows": win}.get(OS, lin)(); finish()
