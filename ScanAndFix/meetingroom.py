#!/usr/bin/env python3
"""Unbrick meeting-room and video-call doctor: "they can't see me / hear me" in Teams, Zoom, Meet or Webex,
and meeting-room gear (conference cameras, speakerphones, Teams/Zoom Rooms kits).
  1 devices    cameras, microphones and speakers seen (USB conference gear by name)
  2 privacy    is the camera / microphone blocked for apps (Windows privacy switches, macOS permissions)
  3 who        another app holding the camera (only one app can use it at a time)
  4 apps       Teams / Zoom / Webex installed; caches that grow and cause trouble
MODE=scan explains only. MODE=auto (Fix) sets the Teams and Zoom caches aside (only while the apps are closed; they are
renamed where they are, never deleted or copied to the stick, because they can hold sign-ins) and restarts the camera
service on Mac. "meetingroom.py undo" puts the caches back.
"""
import re
import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # Windows' small Python does not look beside the script
from doctorkit import *

ROOMGEAR = r"logitech (rally|meetup|group|conferencecam|brio|c9\d\d)|poly|polycom|jabra|yealink|owl|aver|huddly|neat|bose videobar|epos|sennheiser|shure|cisco|crestron|ptz|speak ?\d|conference"
CACHES_MAC = ["~/Library/Containers/com.microsoft.teams2/Data/Library/Caches", "~/Library/Application Support/Microsoft/Teams/Cache",
              "~/Library/Application Support/zoom.us/data/AppCache"]
CACHES_WIN = [r"%LOCALAPPDATA%\Packages\MSTeams_8wekyb3d8bbwe\LocalCache\Microsoft\MSTeams", r"%APPDATA%\Microsoft\Teams\Cache",
              r"%APPDATA%\Zoom\data\AppCache"]

VIDEO = {"Zoom": r"\bzoom(\.us)?\b", "Teams": r"\b(ms-?)?teams\b", "Webex": r"\bwebex", "FaceTime": r"\bfacetime\b", "Photo Booth": r"\bphoto booth\b", "OBS": r"\bobs(64)?\b",
         "Skype": r"\bskype\b", "Discord": r"\bdiscord\b", "Slack": r"\bslack\b", "Chrome": r"\b(google )?chrome\b", "Firefox": r"\bfirefox\b"}
def programs(p):
    """Mac: the programs that are open. macOS keeps small parts of FaceTime and others running all the time, and those hold no camera."""
    return "\n".join(l.strip().rsplit("/", 1)[-1] for l in p.splitlines() if re.search(r"\.app/Contents/MacOS/[^/]+$", l.strip()) and not re.search(r"\.(appex|framework|xpc|bundle)/", l))
def busy_procs(p): return [n for n, rx in VIDEO.items() if re.search(rx, p, re.I)]
GEAR = []
def gear(names):
    for g in dict.fromkeys(names):
        if re.search(ROOMGEAR, g, re.I): GEAR.append(g); ok(f"meeting-room device found: {g}")

def mac():
    say("[1/4] Cameras, microphones, speakers")
    co, au = mac_page("SPCameraDataType"), mac_page("SPAudioDataType")
    cams = [str(x.get("_name")) for x in co or [] if isinstance(x, dict) and x.get("_name")]
    aud = [str(d.get("_name")) for x in au or [] if isinstance(x, dict) for d in x.get("_items") or [] if d.get("_name")]
    if co is None: unchecked("the Mac didn't give its device list, so the camera was NOT checked")
    else: say(f"  Cameras: {', '.join(cams) or 'none'}")
    if aud: say(f"  Sound devices: {', '.join(dict.fromkeys(aud))}")      # the Mac lists one that both plays and hears twice
    gear(cams + aud)
    if co is not None and not cams: problem("no camera found", "plug in the USB camera (try another port, not a hub), or check for a cover over the lens.")
    say("[2/4] Permissions")
    say("  Each call app needs Camera and Microphone switched on in System Settings > Privacy & Security. Quit and reopen the app after changing it.")
    say("[3/4] Who is using the camera")
    p = run(["ps", "-axo", "comm"]); users = busy_procs(programs(p))
    say(f"  Video apps running now: {', '.join(users) or 'none'}")
    if len(users) > 1: say("  If one of them shows a black camera, quit the others and try again.")
    say("[4/4] Call apps")
    apps = [a for a in ("zoom.us", "Microsoft Teams", "Microsoft Teams classic", "Webex", "Slack") if os.path.isdir(f"/Applications/{a}.app")]
    say(f"  Installed: {', '.join(apps) or 'none of Zoom, Teams, Webex or Slack'}")
    caches([c.replace("~", HOME, 1) for c in CACHES_MAC], p)

PS_ALL = r"""$ErrorActionPreference='SilentlyContinue'; $k='Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore'
function V($p) { [string](Get-ItemProperty $p).Value }
[pscustomobject]@{ Devs=@(Get-PnpDevice -PresentOnly -Class Camera,Image,AudioEndpoint,MEDIA | ForEach-Object { [pscustomobject]@{ FriendlyName=[string]$_.FriendlyName; Status=[string]$_.Status; Class=[string]$_.Class } })
  webcam=@((V "HKCU:\$k\webcam"), (V "HKLM:\$k\webcam"), (V "HKCU:\$k\webcam\NonPackaged")); microphone=@((V "HKCU:\$k\microphone"), (V "HKLM:\$k\microphone"), (V "HKCU:\$k\microphone\NonPackaged"))
  Procs=(@(Get-Process | Select-Object -ExpandProperty ProcessName -Unique) -join ' ') }"""

def windows():
    say("[1/4] Cameras, microphones, speakers")
    j = next((x for x in ps_json(PS_ALL, 90) if isinstance(x, dict)), {}); devs = j.get("Devs") or []       # one question: starting PowerShell is the slow part
    paper = lambda d: d.get("Class") == "Image" and re.search(r"scan|print|laserjet|officejet|deskjet|envy|epson|canon|brother", d.get("FriendlyName") or "", re.I)
    cams = [d for d in devs if d.get("Class") in ("Camera", "Image") and not paper(d)]
    if not j: unchecked("Windows didn't answer, so cameras and sound devices were NOT checked")
    else: say(f"  Cameras: {', '.join(d.get('FriendlyName') or '?' for d in cams) or 'none'}")
    for d in devs:
        n = d.get("FriendlyName") or "?"
        if d.get("Status") != "OK" and d.get("Class") != "AudioEndpoint" and not paper(d): problem(f"{n} has a problem (status {d.get('Status')})", "unplug it and plug it back in; if that fails, use Missing drivers in Unbrick.")
    gear([d.get("FriendlyName") or "" for d in devs if d.get("Status") == "OK"])
    if j and not any(d.get("Class") in ("AudioEndpoint", "MEDIA") for d in devs): problem("no speakers or microphone found", "plug the headset or speakers in, or use Missing drivers in Unbrick if they are built in.")
    if j and not cams: problem("no camera found", "plug the camera in, open the cover over its lens, and look for a camera key (F8 or F10 on many laptops).")
    say("[2/4] Privacy switches")
    for kind, name in (("webcam", "Camera"), ("microphone", "Microphone")):
        v = [str(x or "") for x in j.get(kind) or []]; where = f"Settings > Privacy & security > {name}"
        if "Deny" in v: problem(f"the {name.lower()} is switched off for apps", f"open {where} and turn on access, including 'Let desktop apps access your {name.lower()}'.")
        elif v[:1] == ["Allow"]: ok(f"{name.lower()} access allowed")
        else: say(f"  Couldn't read the {name.lower()} switch; look in {where}.")
    say("[3/4] Who is using the camera")
    p = j.get("Procs") or ""; users = busy_procs(p)
    say(f"  Video apps running now: {', '.join(users) or 'none'}" if p else "  Couldn't read which apps are running.")
    if len(users) > 1: say("  Only one app can use a camera at a time: quit the others if the camera is black or 'in use' (look by the clock too).")
    say("[4/4] Call apps")
    caches([os.path.expandvars(c) for c in CACHES_WIN], p)

def size(c):
    t = 0
    for r, _, fs in os.walk(c):
        for f in fs:
            try: t += os.path.getsize(os.path.join(r, f))
            except OSError: pass        # apps delete cache files while we count
    return t

def app_of(path): return "Teams" if "teams" in path.lower() else "Zoom"
def running(procs, apps): return [n for n in sorted(set(apps)) if re.search(n, procs, re.I)]

def caches(paths, procs=""):
    found = [(c, size(c)) for c in (os.path.expanduser(c) for c in paths) if os.path.isdir(c)]
    total = sum(s for _, s in found); big = f"Teams and Zoom temporary files have grown to {total // 1000**2} MB"
    for c, s in found: say(f"  {app_of(c)} temporary files: {s // 1000**2} MB")
    if total > 500 * 1000**2: problem(big, "leave any call, quit Teams and Zoom, then press Fix. This can cure 'stuck loading' and black video; you may have to sign in again.")
    if not wants_fix(): return
    say("")
    if found:
        live = running(procs, [app_of(c) for c, _ in found])
        if live or not procs.strip():     # moving a cache from under a running app can leave it half moved, and could cut a call
            say(f"  {' and '.join(live) + ' still running' if live else 'Could not tell if Teams or Zoom is running'}: nothing was changed. Leave any call, quit the app completely (also from the menu bar or tray), then press Fix again."); return
        done = load_undo("meetingroom"); new = []
        for c, _ in found:
            aside = c + time.strftime(".unbrick-%Y%m%d-%H%M%S")
            try: os.rename(c, aside)
            except OSError as e: say(f"  Couldn't set the {app_of(c)} temporary files aside ({e.strerror or 'refused'}); left as they were."); continue
            new.append({"from": c, "to": aside}); save_undo("meetingroom", done + new)
            fixed(f"set {app_of(c)} temporary files aside; it makes fresh ones when it opens", big)
        if new: say("  Open the app again; you may have to sign in. The old files are kept beside the new ones, and Undo puts them back.")
    if OS == "Darwin" and not busy_procs(programs(procs)):
        if restart("VDCAssistant") or restart("AppleCameraAssistant"): fixed("restarted the camera service")
        else: say("  If the camera is still black, restart the Mac.")

def undo():
    items = load_undo("meetingroom")
    if not items: say("Nothing to undo: no temporary files were set aside from this stick."); return 0
    procs = run(["ps", "-axo", "comm"]) if OS != "Windows" else ps("(Get-Process | Select-Object -ExpandProperty ProcessName -Unique) -join ' '", 30)
    live = running(procs, [app_of(i["from"]) for i in items])
    if live or not procs.strip(): say(f"Quit {' and '.join(live) or 'Teams and Zoom'} completely first, then press Undo again. Nothing was changed."); return 1
    left = []
    for i in reversed(items):
        try:
            if os.path.isdir(i["from"]): os.rename(i["from"], i["from"] + time.strftime(".unbrick-newer-%Y%m%d-%H%M%S"))
            os.rename(i["to"], i["from"]); say(f"  Put back {app_of(i['from'])} temporary files.")
        except OSError as e: left.insert(0, i); say(f"  Couldn't put back {i['to']}: {e.strerror or 'refused'}")
    save_undo("meetingroom", left) if left else os.remove(undo_file("meetingroom"))
    say("Undo is not finished: see above." if left else "Undone: the temporary files are back as they were."); return 1 if left else 0

def main():
    if sys.argv[1:2] == ["undo"]: return undo()
    header("meeting-room and video-call doctor")
    if OS not in ("Windows", "Darwin"): say(""); say("Summary: nothing was checked here. This check works on Windows and Mac."); return 0
    mac() if OS == "Darwin" else windows()
    if GEAR:
        say(""); say("For your meeting-room kit:")
        for t in ("Plug it straight into the room's computer, not into a hub, and choose it in the call app's Settings > Devices.",
                  "Echo in the room: use only one microphone and speaker, and mute the laptops of people sitting in the room.",
                  "Update it with the maker's own program, and don't unplug it while it updates."): say(f"  - {t}")
    finish(); return 0

if __name__ == "__main__": sys.exit(main())
