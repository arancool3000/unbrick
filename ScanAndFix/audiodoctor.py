#!/usr/bin/env python3
"""Unbrick audio doctor: "no sound" or "my microphone doesn't work". Mac and Windows (Linux: basic).
  1 output   which speaker/headphones the sound goes to, volume, mute
  2 input    which microphone is used, input level
  3 service  is the sound service running (coreaudiod / Windows Audio)
MODE=scan explains only. MODE=auto (Fix) unmutes, raises a zero volume, and restarts the sound service.
"audiodoctor.py undo" puts the volume, the microphone level and the mute back. A service restart needs no undo.
"""
import re
import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # Windows' small Python does not look beside the script
from doctorkit import *
from slowpc import this_pc

MUTED, SILENT, MIC0, STOPPED = "the sound is muted", "the volume is at zero", "the microphone level is at zero", "the part of the system that plays sound has stopped"

def mac():
    say("[1/3] Where the sound goes")
    how("we ask macOS which speakers and microphone it uses, and how loud they are.")
    page = mac_page("SPAudioDataType")
    if page is None: unchecked("macOS didn't list its sound devices")
    devs = [d for g in page or [] for d in g.get("_items") or []]
    out, inp = (next((d.get("_name") for d in devs if d.get(f"coreaudio_default_audio_{k}_device") == "spaudio_yes"), None) for k in ("output", "input"))
    say(f"  Sound goes to: {out or 'unknown'}")
    if out and re.search(r"display|hdmi|monitor|tv\b", out, re.I):
        problem(f"sound goes to {out} (a screen or TV), not the speakers", "if you hear nothing, pick the speakers in System Settings > Sound > Output, or turn up the screen's own volume.")
    v = run(["osascript", "-e", "get volume settings"])
    vol = re.search(r"output volume:(\d+)", v); muted = "output muted:true" in v
    iv = re.search(r"input volume:(\d+)", v)
    if vol: say(f"  Volume: {vol.group(1)} out of 100" + (", muted" if muted else ""))
    elif v.strip(): say("  This output has no volume setting on the Mac: use the buttons on the screen or speaker itself.")
    else: unchecked("macOS didn't say how loud the sound is")
    if muted: problem(MUTED, "press the mute key, or press Fix.")
    if vol and vol.group(1) == "0": problem(SILENT, "turn it up, or press Fix to set it to half.")
    say("[2/3] Microphone")
    say(f"  Microphone in use: {inp or 'none found'}" + (f", level {iv.group(1)} out of 100" if inp and iv else ""))
    if not inp and page is not None:
        if "InternalBattery" in run(["pmset", "-g", "batt"]): problem("no microphone found", "pick one in System Settings > Sound > Input. If the list is empty, restart the Mac.")
        else: say("  A Mac mini, Studio or Pro has no microphone of its own: plug one in.")
    if inp and iv and iv.group(1) == "0": problem(MIC0, "raise Input volume in System Settings > Sound, or press Fix.")
    say("  If only one app can't hear you: System Settings > Privacy & Security > Microphone, and switch that app on.")
    say("[3/3] Sound service")
    if run(["pgrep", "coreaudiod"]).strip(): ok("the sound service is running")
    else: problem(STOPPED, "press Fix to restart it.")
    if wants_fix():
        say(""); say("Fixing:")
        say(f"  Before: volume {vol.group(1) if vol else 'unknown'}, {'muted' if muted else 'not muted'}, microphone level {iv.group(1) if iv else 'unknown'}.")
        def setvol(cmd, now, msg, cures):   # FIXED only if macOS says it took
            run(["osascript", "-e", cmd])
            if re.search(now, run(["osascript", "-e", "get volume settings"])): fixed(msg, cures)
            else: say("  macOS didn't change it: use System Settings > Sound.")
        old = {k: x for k, x, on in (("muted", True, muted), ("out", 0, vol and vol.group(1) == "0"), ("mic", 0, inp and iv and iv.group(1) == "0")) if on}
        if old: note(old)
        if muted: setvol("set volume output muted false", r"output muted:false", "unmuted the sound", MUTED)
        if vol and vol.group(1) == "0": setvol("set volume output volume 50", r"output volume:[1-9]", "volume set to 50", SILENT)
        if inp and iv and iv.group(1) == "0": setvol("set volume input volume 75", r"input volume:[1-9]", "microphone level set to 75", MIC0)
        if restart("coreaudiod"): fixed("restarted the sound service", STOPPED)
        else: say("  Unbrick couldn't restart the sound service here. Restarting the Mac does the same.")

def win():
    say("[1/3] Sound devices")
    how("we ask Windows for its sound devices, and whether its sound service is running.")
    devs = ps_json("Get-CimInstance Win32_SoundDevice | Select-Object Name,Status")
    svcs = ps_json("Get-Service Audiosrv,AudioEndpointBuilder | Select-Object Name,Status")
    if not svcs: unchecked("Windows didn't answer about its sound service")
    if not devs and svcs: problem("no sound device found", "install the sound driver with Missing drivers.")
    for d in devs:
        good = d.get("Status") in ("OK", None); say(f"  {d.get('Name')}: {'ready' if good else 'not working'}")
        if not good: problem(f"{d.get('Name')} isn't working", "install its driver again with Missing drivers or Windows Update.")
    say("[2/3] Volume and microphone")
    say("  Windows doesn't tell Unbrick the volume. Click the speaker icon by the clock: is it muted, and are the right speakers picked?")
    say("  Microphone not heard: Settings > Privacy & security > Microphone, and switch it on for the app.")
    say("[3/3] Sound service")
    if svcs and any(str(s.get("Status")) not in ("4", "Running") for s in svcs): problem(STOPPED, "press Fix to restart it.")
    elif svcs: ok("the sound service is running")
    if wants_fix():
        say(""); say("Fixing:")
        if "DONE" in ps("$ErrorActionPreference='Stop'; Restart-Service AudioEndpointBuilder -Force; Start-Service Audiosrv; if((Get-Service Audiosrv).Status -eq 'Running'){'DONE'}"): fixed("restarted the sound service", STOPPED)
        else: say("  Windows didn't let Unbrick restart the sound service. Restart the computer, or open Unbrick as administrator.")

def lin():
    say("[1/1] Sound")
    P = ["env", "LC_ALL=C", "pactl"]; o = run(P + ["get-sink-mute", "@DEFAULT_SINK@"]); v = re.search(r"(\d+)%", run(P + ["get-sink-volume", "@DEFAULT_SINK@"]))   # in English, whatever the system language
    if not o.strip(): unchecked("the sound system didn't answer (sign in to the desktop first)"); return
    say(f"  {'Muted' if 'yes' in o else 'Not muted'}" + (f", volume {v.group(1)}%" if v else ""))
    if "yes" in o: problem(MUTED, "press the mute key, or press Fix.")
    if v and v.group(1) == "0": problem(SILENT, "turn it up with the volume keys, or in Settings > Sound.")
    if wants_fix() and "yes" in o:
        note({"muted": True}); run(P + ["set-sink-mute", "@DEFAULT_SINK@", "0"])
        if "no" in run(P + ["get-sink-mute", "@DEFAULT_SINK@"]): fixed("unmuted the sound", MUTED)
        else: say("  The sound system didn't unmute. Try the mute key.")

def undo_name(): return "-".join(filter(None, ("audio", this_pc())))   # one record per computer: the stick moves between them
def note(old):
    """What was there before, written down before it changes. The first record of a setting is the original."""
    was = load_undo(undo_name()); save_undo(undo_name(), {**old, **(was if isinstance(was, dict) else {})})
def undo():
    was = load_undo(undo_name()); left = {}
    if not was: say("Nothing to undo: the audio doctor hasn't changed the sound here."); return 0
    settings = lambda: run(["osascript", "-e", "get volume settings"])
    for k, x in was.items():
        if OS == "Linux":
            run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1"]); back = "yes" in run(["env", "LC_ALL=C", "pactl", "get-sink-mute", "@DEFAULT_SINK@"])
        else:
            cmd, now = {"muted": ("output muted true", "output muted:true"), "out": ("output volume 0" + ("" if "muted" in was else " output muted false"), "output volume:0"), "mic": ("input volume 0", "input volume:0")}[k]
            run(["osascript", "-e", "set volume " + cmd]); back = now in settings()
        what = {"muted": "muted the sound again", "out": "put the volume back at zero", "mic": "put the microphone level back at zero"}[k]
        if back: fixed(what)
        else: left[k] = x; say(f"  WARNING: couldn't do this: {what}")
    save_undo(undo_name(), left or []); say("")
    say("Summary: " + ("some of it couldn't be put back. Use the volume keys, or Sound in the settings." if left else "done. The sound is as it was.")); return 2 if left else 0

if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")   # a device name Windows can't print must not stop the tool
    if sys.argv[1:] == ["undo"]: say("Unbrick audio doctor: putting the sound back"); sys.exit(undo())
    header("audio doctor"); {"Darwin": mac, "Windows": win}.get(OS, lin)(); finish()
