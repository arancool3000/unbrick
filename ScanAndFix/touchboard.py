#!/usr/bin/env python3
"""Unbrick smart touch board doctor: interactive classroom / meeting panels and whiteboards
(SMART Board, Promethean ActivPanel, BenQ, ViewSonic, Clevertouch, Newline, Boxlight, Hitachi, Epson...).
  1 touch      is the panel's USB touch device seen by the computer (HID digitizer / touchscreen)
  2 screens    how many screens; is touch mapped to the right one
  3 software   the maker's drivers and their services (SMART Product Drivers, ActivDriver, ...)
  4 android    panels with built-in Android: ADB over USB or network (only if adb is installed)
MODE=scan explains only. MODE=auto (Fix) restarts the touch services and opens calibration / touch-to-screen mapping.
  touchboard.py android [IP]                    list apps, storage, Android version
  touchboard.py android [IP] clear PACKAGE       clear a frozen app's cache (needs MODE=auto)
  touchboard.py android [IP] reboot              restart the panel (needs MODE=auto)
Undo: restarting a service needs no undo. Calibration: Windows "Reset" in Tablet PC Settings puts the old one back.
"""
import re, shutil
import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # Windows' small Python does not look beside the script
from doctorkit import *
import projector

BRANDS = r"smart\s*tech|smart board|promethean|activ|benq|viewsonic|clevertouch|boxlight|newline|hitachi|egalax|eeti|ilitek|pqlabs|pq labs|irtouch|ugtouch|lg touch|sharp|hitevision|tpv|touchscreen|touch screen|digitizer|multi-?touch|elo\b|elotouch|genovation|weida|goodix|g2touch"
VENDORS = {"0b8c": "SMART Technologies", "2575": "Weida (many panels)", "0eef": "eGalax (many panels)", "222a": "ILITEK (many panels)", "0dfc": "GeneralTouch", "04e7": "Elo Touch",
           "04a5": "BenQ", "1b96": "N-trig",}
SERVICES_WIN = ["SMART Board Service", "SMARTBoardService", "SMART Technologies*", "ActivDriver*", "Promethean*", "PrmActivMgr*", "BenQ*", "EasyWrite*",
                "TabletInputService", "TouchKeyboard*", "eGalax*", "Clevertouch*", "Lynx*"]

def mac_usb():
    """[(name, vendor number)] of everything on USB, or None if the Mac didn't answer. Read as data: the plain text is in the Mac's own language."""
    out = []; answered = False
    def walk(items):
        for d in items or []:
            if not isinstance(d, dict): continue
            v = next((m.group(1).lower() for k, x in d.items() if "vendor" in k.lower() for m in [re.search(r"0x([0-9a-f]{4})\b", str(x), re.I)] if m), "")
            if v: out.append((str(d.get("_name") or "USB device"), v))
            walk(d.get("_items"))
    for page in ("SPUSBDataType", "SPUSBHostDataType"):   # the second is the name newer macOS uses
        j = mac_page(page); answered |= j is not None; walk(j)
        if out: break
    return out if answered else None

def mac():
    say("[1/4] Touch connection (USB)")
    say("  A board needs two cables: HDMI for the picture and USB for the touch.")
    usb = mac_usb(); found = []
    for name, vid in usb or []:
        if vid in VENDORS or re.search(BRANDS, name, re.I): found.append(name + (f" ({VENDORS[vid]})" if vid in VENDORS else ""))
    found = sorted(set(found))
    for f in found: ok(f"touch device: {f}")
    names = [s[0] for s in projector.mac_screens() or []]
    big = [n for n in names if re.search(r"smart|promethean|activ|benq|viewsonic|clevertouch|newline|boxlight|hitachi|ifp|ipd|board|panel|tv", n, re.I)]
    if not found:
        if usb is None: unchecked("the Mac didn't list its USB devices. Try again in a minute")
        elif big: problem(f"the panel's picture is connected ({', '.join(big)}) but its touch is not", "plug the panel's USB touch cable (USB-B / 'Touch' port, matching the HDMI input you use) into the Mac. Long runs need an active USB extender.")
        else: problem("no touch board found on USB", "connect the USB touch cable from the panel's 'Touch' port to the Mac and check the panel's input is the same one as the HDMI cable.")
    say("[2/4] Screens")
    say(f"  Screens: {', '.join(names) if names else 'unknown'}")
    if len(names) > 1 and found:
        say("  More than one screen: on a Mac touch goes to the screen whose driver claims it. If touching the board moves the pointer on the laptop screen,")
        say("  use System Settings > Displays > Arrange (or mirror the displays), and in the maker's app choose the board's screen.")
    say("[3/4] Maker's software")
    apps = [a for a in (os.listdir("/Applications") if os.path.isdir("/Applications") else []) if re.search(r"smart|promethean|activ|benq|easywrite|viewsonic|myviewboard|clevertouch|lynx|newline|boxlight|mimio", a, re.I)]
    for a in apps: ok(f"installed: {a}")
    if found and any("SMART" in f for f in found) and not any("SMART" in a for a in apps):
        problem("a SMART Board is plugged in but SMART Product Drivers are not installed", "basic touch works without them, but for pens and the eraser install SMART Product Drivers (part of SMART Notebook) from smarttech.com/downloads.")
    procs = run(["ps", "-axo", "comm"])
    for n in ("SMART Board Tools", "SMARTBoardService", "ActivManager", "ActivDriver"):
        if n.lower() in procs.lower(): ok(f"running: {n}")
    say("  Privacy: some touch tools need System Settings > Privacy & Security > Accessibility and Input Monitoring allowed, or touch only moves the pointer.")
    if wants_fix():
        say(""); say("Fixing (you pressed Fix):")
        for n in ("SMART Board Tools", "ActivManager"):
            if n.lower() in procs.lower():
                run(["killall", n]); time.sleep(2); run(["open", "-a", n]); time.sleep(3)
                if n.lower() in run(["ps", "-axo", "comm"]).lower(): fixed(f"restarted {n}")
                else: say(f"  {n} was closed but didn't start again. Open it from the Applications folder.")
        run(["open", "x-apple.systempreferences:com.apple.Displays-Settings.extension"]); say("  Opened Displays settings, where you can arrange or mirror the board's screen.")

def windows():
    say("[1/4] Touch connection (USB)")
    how("we ask Windows for touch screens and HID digitizers (Get-PnpDevice) and whether they work.")
    devs = ps_json("Get-PnpDevice -PresentOnly | Where-Object { $_.Class -in 'HIDClass','Mouse','Monitor','USB' -or $_.FriendlyName -match 'touch' } | "
                   "Select-Object FriendlyName,Status,Class,InstanceId", 60)
    touch = [d for d in devs if re.search(r"touch(?!\s*-?pad)|digitizer|\bpen\b", d.get("FriendlyName") or "", re.I) or any(f"VID_{v.upper()}" in (d.get("InstanceId") or "").upper() for v in VENDORS)]
    for d in touch:
        vid = re.search(r"VID_([0-9A-F]{4})", d.get("InstanceId") or "", re.I); who = VENDORS.get(vid.group(1).lower(), "") if vid else ""
        if d.get("Status") == "OK": ok(f"{d.get('FriendlyName')} {('(' + who + ')') if who else ''}")
        else: problem(f"{d.get('FriendlyName')} is in trouble (status {d.get('Status')})", "Fix restarts the touch services; if it stays, unplug and replug the USB touch cable, or reinstall the maker's driver.")
    mons = [d for d in devs if d.get("Class") == "Monitor"]
    if not devs: unchecked("Windows didn't list its devices. Try again, or run Unbrick as administrator")
    elif not touch:
        problem("no touch screen or digitizer found", "connect the panel's USB 'Touch' cable (the one beside the HDMI input you use) to this PC. "
                + ("The board's picture IS connected, so only the USB cable is missing." if len(mons) > 1 else ""))
    say("[2/4] Screens and touch mapping")
    say(f"  Screens connected: {len(mons)}")
    if len(mons) > 1 and touch:
        say("  More than one screen: if touching the board moves the pointer on the laptop screen, touch is mapped to the wrong screen.")
        say("  Fix opens 'Tablet PC Settings > Setup': touch the board when it says so (MultiDigiMon -touch).")
    say("[3/4] Maker's drivers and services")
    svcs = ps_json("Get-Service -Name " + ",".join(f"'{s}'" for s in SERVICES_WIN) + " -ErrorAction SilentlyContinue | Select-Object Name,DisplayName,Status,StartType", 40)
    for s in svcs:
        if str(s.get("Status")) in ("4", "Running"): ok(f"service running: {s.get('DisplayName')}")
        elif str(s.get("StartType")) in ("2", "Automatic"): problem(   # "manual" ones start when they are needed: stopped is normal
            f"the service '{s.get('DisplayName')}' is stopped", "Fix starts it.")
    sw = ps_json("Get-ItemProperty HKLM:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*,HKLM:\\Software\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\* -EA SilentlyContinue | "
                 "Where-Object { $_.DisplayName -match 'SMART|Promethean|\\bActiv(Driver|Inspire|Manager|Panel|Board|Connect|Wall)|BenQ|EZWrite|EasyWrite|myViewBoard|Clevertouch|Lynx|Newline|Boxlight|MimioStudio' } | Select-Object DisplayName,DisplayVersion", 40)
    for s in sw: ok(f"installed: {s.get('DisplayName')} {s.get('DisplayVersion') or ''}")
    if any(f"VID_0B8C" in (d.get("InstanceId") or "").upper() for d in touch) and not any("SMART" in (s.get("DisplayName") or "") for s in sw):
        problem("a SMART Board is plugged in but SMART Product Drivers are not installed", "touch works without them, but pens and eraser need SMART Product Drivers (smarttech.com/downloads).")
    if any(re.search("Promethean|Activ", d.get("FriendlyName") or "") for d in touch) and not any(re.search("Activ|Promethean", s.get("DisplayName") or "") for s in sw):
        say("  Note: older Promethean ActivBoards need ActivDriver (support.prometheanworld.com); ActivPanels work without it.")
    if wants_fix():
        say(""); say("Fixing (you pressed Fix):")
        for s in svcs:
            if str(s.get("Status")) not in ("4", "Running") and str(s.get("StartType")) not in ("2", "Automatic"): continue
            now = ps(f"try {{ Restart-Service -Name '{s.get('Name')}' -Force -ErrorAction Stop; (Get-Service -Name '{s.get('Name')}').Status }} catch {{ 'failed' }}", 60)
            if "Running" in now: fixed(f"restarted {s.get('DisplayName')}")
            else: say(f"  {s.get('DisplayName')} could not be restarted (run Unbrick as administrator, or restart the PC).")
        if not touch: return
        try:
            if len(mons) > 1:
                subprocess.Popen(["MultiDigiMon.exe", "-touch"]); say("  Opened touch-to-screen setup: touch the board when its screen turns white, press Enter on the others.")
            else:
                subprocess.Popen(["tabcal.exe"]); say("  Opened touch calibration (Undo: Tablet PC Settings > Reset).")
        except OSError: say("  The touch setup screen isn't on this PC. Search the Start menu for 'Tablet PC Settings'.")

def linux():
    say("[1/4] Touch connection (USB)")
    x = run(["sh", "-c", "grep -iE 'Name=' /proc/bus/input/devices"])
    t = [l.split("=", 1)[1].strip('"') for l in x.splitlines() if re.search(BRANDS, l, re.I)]
    for n in t: ok(f"touch device: {n}")
    if not t: problem("no touch board found on USB", "connect the USB touch cable from the panel's 'Touch' port to this computer.")
    elif wants_fix(): say("  There is nothing for Fix to do on Linux: touch works as soon as the USB cable is in.")
    say("[2/4] If touching the board moves the pointer on another screen, run this in a terminal:")
    say(f"  xinput map-to-output \"{t[0] if t else 'touch name from: xinput list'}\" HDMI-1     (screen names come from: xrandr)")

# ---------- Android panels (ADB) ----------
def adb(*a, t=30): return run(["adb"] + (["-s", SERIAL] if SERIAL else []) + list(a), t)
SERIAL = None
def android(args):
    global SERIAL
    say("Unbrick touch board doctor: built-in Android" + (" (fix mode)" if wants_fix() else " (check only)"))
    if not shutil.which("adb"):
        problem("adb (Android Platform Tools) is not installed", "get it from developer.android.com/tools/releases/platform-tools, or use the Tool shop (search: adb)."); return
    ip = next((a for a in args if re.fullmatch(r"\d+\.\d+\.\d+\.\d+(:\d+)?", a)), None)
    if ip:
        SERIAL = ip if ":" in ip else ip + ":5555"; say(f"  Connecting to {SERIAL} ..."); say("  " + run(["adb", "connect", SERIAL], 20).strip())
    devs = [l.split()[0] for l in run(["adb", "devices"], 20).splitlines()[1:] if l.strip().endswith("device")]
    if not devs:
        problem("no Android panel answers over ADB", "on the panel: Settings > About > tap Build number 7 times, then Developer options > USB debugging (and 'ADB over network' for Wi-Fi). "
                "Many panels hide this behind an admin password; see the maker's manual. Connect the panel's USB service port, or type its IP."); return
    if SERIAL and SERIAL not in devs: problem(f"the panel at {SERIAL} doesn't answer", "check the IP address, and allow this computer on the panel's screen if it asks."); return
    if not SERIAL and len(devs) > 1:   # never restart somebody's phone instead of the panel
        problem("more than one Android device is connected", "unplug the others (phones too), or type the panel's IP address."); return
    SERIAL = SERIAL or devs[0]
    say(f"  Panel: {adb('shell', 'getprop', 'ro.product.manufacturer').strip()} {adb('shell', 'getprop', 'ro.product.model').strip()}, Android {adb('shell', 'getprop', 'ro.build.version.release').strip()}")
    say("  Storage:")
    for l in adb("shell", "df", "-h", "/data").splitlines(): say(f"    {l}")
    m = re.search(r"(\d+)%", adb("shell", "df", "/data"))
    if m and int(m.group(1)) > 90: problem(f"the panel's storage is {m.group(1)}% full", "uninstall unused apps or clear caches; a full panel freezes and stops updating.")
    pk = sorted(l.replace("package:", "") for l in adb("shell", "pm", "list", "packages", "-3").splitlines() if l.startswith("package:"))
    say(f"  Apps added to the panel ({len(pk)}): " + (", ".join(pk) or "none"))
    act = re.search(r"mResumedActivity.*? ([\w.]+)/", adb("shell", "dumpsys", "activity", "activities", t=30))
    if act: say(f"  App on screen now: {act.group(1)}")
    if "clear" in args:
        p = args[args.index("clear") + 1] if args.index("clear") + 1 < len(args) else (act.group(1) if act else "")
        if not re.fullmatch(r"[\w.]+", p or ""): say("  Say which app: android clear com.example.app"); return
        if not adb("shell", "pm", "path", p).strip().startswith("package:"): problem(f"there is no app called {p} on this panel", "copy the name exactly from the list above."); return
        if wants_fix():
            adb("shell", "am", "force-stop", p); adb("shell", "pm", "trim-caches", "999G")
            fixed(f"stopped {p} and trimmed app caches (its data and sign-ins are kept)")
        else: say(f"  Would stop {p} and clear caches. Press Fix to do it.")
    if "reboot" in args:
        if wants_fix():
            adb("reboot"); time.sleep(5)
            gone = not any(l.split()[0] == SERIAL and l.strip().endswith("device") for l in run(["adb", "devices"], 20).splitlines()[1:] if l.strip())
            if gone: fixed("the panel is restarting (1 to 2 minutes)")
            else: problem("the panel didn't restart when asked", "hold its power button until it switches off, wait 30 seconds, then switch it on.")
        else: say("  Would restart the panel. Press Fix to do it.")

def main():
    a = sys.argv[1:]
    if a and a[0] == "android": android(a[1:]); summary(); return
    header("touch board doctor")
    say("Looking for the board. This takes a few seconds...")
    {"Windows": windows, "Darwin": mac}.get(OS, linux)()
    say("[4/4] Built-in Android panel?")
    if shutil.which("adb"): say("  To check it from here, type the panel's IP address (or plug in its USB service port) and press 'Android'.")
    else: say("  Checking it from here needs a free program called adb (find it in the Tool shop).")
    if PROBLEMS or UNCHECKED or DONE: finish()
    else: say(""); say("Summary: this computer sees the board's touch. If it still misbehaves, open Fix assistant and type 'touch board' for the steps.")

if __name__ == "__main__": main()
