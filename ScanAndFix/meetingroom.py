#!/usr/bin/env python3
"""Unbrick meeting-room and video-call doctor: "they can't see me / hear me" in Teams, Zoom, Meet or Webex,
and meeting-room gear (conference cameras, speakerphones, Teams/Zoom Rooms kits).
  1 devices    cameras, microphones and speakers seen (USB conference gear by name)
  2 privacy    is the camera / microphone blocked for apps (Windows privacy switches, macOS permissions)
  3 who        another app holding the camera (only one app can use it at a time)
  4 apps       Teams / Zoom / Webex installed; caches that grow and cause trouble
MODE=scan explains only. MODE=auto (Fix) clears the Teams and Zoom caches (only while they are closed; they are
moved to a backup folder, not deleted) and restarts the camera service on Mac.
Undo: the cache folders are moved to Reports/meetingroom-backup; move them back to undo.
"""
import re, shutil
from doctorkit import *

ROOMGEAR = r"logitech (rally|meetup|group|conferencecam|brio|c9\d\d)|poly|polycom|jabra|yealink|owl|aver|huddly|neat|bose videobar|epos|sennheiser|shure|cisco|crestron|ptz|speak ?\d|conference"
CACHES_MAC = ["~/Library/Containers/com.microsoft.teams2/Data/Library/Caches", "~/Library/Application Support/Microsoft/Teams/Cache",
              "~/Library/Application Support/zoom.us/data/AppCache"]
CACHES_WIN = [r"%LOCALAPPDATA%\Packages\MSTeams_8wekyb3d8bbwe\LocalCache\Microsoft\MSTeams", r"%APPDATA%\Microsoft\Teams\Cache",
              r"%APPDATA%\Zoom\data\AppCache"]

UNREAD = []
def busy_procs(p):
    return [n for n in ("zoom.us", "Teams", "MSTeams", "Zoom", "Webex", "FaceTime", "Photo Booth", "obs", "Skype", "Discord", "Slack", "Google Chrome", "firefox")
            if re.search(rf"\b{re.escape(n)}\b", p, re.I)]

def mac():
    say("[1/4] Cameras, microphones, speakers")
    how("we list cameras (system_profiler SPCameraDataType) and audio devices (SPAudioDataType).")
    co = run(["system_profiler", "SPCameraDataType"], 40); cams = re.findall(r"^\s{4}(\S.*):$", co, re.M)
    aud = re.findall(r"^\s{8}(\S.*):$", run(["system_profiler", "SPAudioDataType"], 40), re.M)
    say(f"  Cameras: {', '.join(cams) or 'none'}"); say(f"  Sound devices: {', '.join(aud) or 'none'}")
    for g in set(cams + aud):
        if re.search(ROOMGEAR, g, re.I): ok(f"meeting-room device found: {g}")
    if not cams and not co.strip() and not aud: say("  couldn't read the device list, so the camera was NOT checked. Try again in a minute."); UNREAD.append("the camera")
    elif not cams: problem("no camera found", "plug in the USB camera (try another port, avoid unpowered hubs for room cameras), or check the lens cover / privacy shutter.")
    say("[2/4] Permissions")
    say("  Each app needs System Settings > Privacy & Security > Camera AND Microphone switched on (and Screen Recording to share the screen). Quit and reopen the app after allowing.")
    say("[3/4] Who is using the camera")
    p = run(["ps", "-axo", "comm"]); users = busy_procs(p)
    say(f"  Video apps running now: {', '.join(users) or 'none'}")
    if len(users) > 1: say("  Tip: if one app shows a black camera, quit the others; on older macOS only one app can use the camera at a time.")
    say("[4/4] Call apps")
    for a in ("zoom.us", "Microsoft Teams", "Microsoft Teams classic", "Webex", "Slack"):
        if os.path.isdir(f"/Applications/{a}.app"): ok(f"installed: {a}")
    caches(CACHES_MAC, p)

def windows():
    say("[1/4] Cameras, microphones, speakers")
    how("we ask Windows for camera and audio devices (Get-PnpDevice) and whether they work.")
    devs = ps_json("Get-PnpDevice -PresentOnly -Class Camera,Image,AudioEndpoint,MEDIA -EA SilentlyContinue | Select-Object FriendlyName,Status,Class", 60)
    cams = [d for d in devs if d.get("Class") in ("Camera", "Image")]
    if not devs: say("  Windows didn't answer, so cameras and sound devices were NOT checked."); UNREAD.append("cameras and sound devices")
    for d in devs:
        n = d.get("FriendlyName") or "?"
        if d.get("Status") != "OK" and d.get("Class") != "AudioEndpoint": problem(f"{n} has a problem (status {d.get('Status')})", "unplug and replug it; reinstall its driver (Unbrick > Missing drivers).")
        elif re.search(ROOMGEAR, n, re.I): ok(f"meeting-room device found: {n}")
    say(f"  Cameras: {', '.join(d.get('FriendlyName') or '?' for d in cams) or 'none'}")
    if devs and not cams: problem("no camera found", "plug the camera in, open its privacy shutter, check for a camera key (F8/F10 on many laptops) or BIOS switch.")
    say("[2/4] Privacy switches")
    for kind in ("webcam", "microphone"):
        v = ps(f"(Get-ItemProperty 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\CapabilityAccessManager\\ConsentStore\\{kind}' -EA SilentlyContinue).Value", 20).strip()
        m = ps(f"(Get-ItemProperty 'HKLM:\\Software\\Microsoft\\Windows\\CurrentVersion\\CapabilityAccessManager\\ConsentStore\\{kind}' -EA SilentlyContinue).Value", 20).strip()
        d = ps(f"(Get-ItemProperty 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\CapabilityAccessManager\\ConsentStore\\{kind}\\NonPackaged' -EA SilentlyContinue).Value", 20).strip()
        if "Deny" in (v, m, d): problem(f"the {kind} is switched off for apps in Windows privacy settings", f"Settings > Privacy & security > {'Camera' if kind == 'webcam' else 'Microphone'}: turn on access and 'Let desktop apps access'.")
        elif v == "Allow": ok(f"{kind} access allowed")
        else: say(f"  couldn't read the {kind} switch; look in Settings > Privacy & security > {'Camera' if kind == 'webcam' else 'Microphone'}.")
    say("[3/4] Who is using the camera")
    p = ps("Get-Process | Select-Object -ExpandProperty ProcessName", 30); users = busy_procs(p)
    say(f"  Video apps running now: {', '.join(users) or 'none'}")
    if len(users) > 1: say("  Tip: on Windows only one app can use a camera at a time: quit the others (check the tray) if the camera is black or 'in use'.")
    say("[4/4] Call apps")
    caches([os.path.expandvars(c) for c in CACHES_WIN], p)

def size(c):
    t = 0
    for r, _, fs in os.walk(c):
        for f in fs:
            try: t += os.path.getsize(os.path.join(r, f))
            except OSError: pass        # apps delete cache files while we count
    return t

def caches(paths, procs=""):
    total = 0; found = []
    for c in paths:
        c = os.path.expanduser(c)
        if os.path.isdir(c):
            s = size(c); total += s; found.append(c); say(f"  cache: {c} ({s // 1000**2} MB)")
    if total > 500 * 1000**2: problem(f"Teams/Zoom caches are {total // 1000**2} MB", "Fix moves them out of the way (quit Teams and Zoom first). This can cure 'stuck loading' and black video; you may have to sign in again.")
    if wants_fix() and found:
        say(""); say("Fixing (you pressed Fix):")
        live = [n for n, pat in (("Teams", r"teams"), ("Zoom", r"zoom")) if re.search(pat, procs, re.I)]
        if live or not procs.strip():     # moving a cache from under a running app can leave it half moved, and could cut a call
            say(f"  {' and '.join(live) + ' still running' if live else 'Could not tell if Teams or Zoom is running'}: nothing was changed. Leave any call, quit the app completely (also from the menu bar or tray), then press Fix again."); return
        free = shutil.disk_usage(reports_dir()).free
        if free < total + 200 * 1000**2: say(f"  Not enough space to keep a copy ({total // 1000**2} MB needed), so nothing was moved."); return
        bk = os.path.join(reports_dir(), "meetingroom-backup", time.strftime("%Y%m%d-%H%M%S")); os.makedirs(bk, exist_ok=True)
        for i, c in enumerate(found):
            try: shutil.move(c, os.path.join(bk, f"{i}-" + os.path.basename(c))); fixed(f"moved {c} to {bk}")
            except Exception as e: say(f"  could not move {c}: {e}")
        say(f"  Undo note: move the folders in {bk} back to where they were.")
    if wants_fix() and OS == "Darwin" and not busy_procs(procs):
        if sudo_ok(["killall", "VDCAssistant"]) or sudo_ok(["killall", "AppleCameraAssistant"]): fixed("restarted the camera service")
        else: say("  To restart the camera service: run  sudo killall VDCAssistant AppleCameraAssistant  in Terminal.")

def main():
    header("meeting-room and video-call doctor")
    {"Windows": windows, "Darwin": mac}.get(OS, lambda: say("  On Linux: check  v4l2-ctl --list-devices  and  pactl list short sources."))()
    say(""); say("Meeting-room kits (Teams Rooms, Zoom Rooms, Logitech, Poly, Yealink, Neat):")
    for t in ("Room camera/speakerphone over USB: plug it into the room PC directly (not a hub), and pick it in the call app's Settings > Devices.",
              "Teams Rooms / Zoom Rooms console says 'device disconnected': restart the room PC from the console's settings, then power-cycle the camera hub.",
              "Echo in the room: use only ONE microphone and speaker (the speakerphone); mute the laptop mic of anyone joining from the room.",
              "Firmware: use the maker's own updater (Logitech Sync, Poly Lens, Yealink RoomConnect, Jabra Direct). Do not unplug during an update.",
              "Step-by-step guide: Fix assistant > 'camera microphone'."):
        say(f"  - {t}")
    if OS not in ("Windows", "Darwin"): say(""); say("Summary: nothing was checked here; this check works on Windows and Mac."); return
    if UNREAD and not PROBLEMS: say(""); say(f"Summary: no problems found, but {', '.join(UNREAD)} could not be checked."); return
    summary()

if __name__ == "__main__": main()
