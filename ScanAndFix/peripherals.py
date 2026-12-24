#!/usr/bin/env python3
"""Unbrick peripheral doctor: "my keyboard / mouse / webcam / mic / sound / second screen / Bluetooth / USB thing
doesn't work". Mac, Linux, Windows.

Checks each kind of device in turn, says what is connected and what is wrong:
  1 USB devices      is it seen at all? errors like "not recognised", too little power, a tired hub
  2 keyboard, mouse  is there a keyboard and a pointer (mouse or trackpad)?
  3 Bluetooth        is Bluetooth on? devices paired but not connected?
  4 sound out        is the sound muted, or going to the wrong speaker?
  5 microphone       is there a microphone, is it muted, is it blocked by a privacy setting?
  6 webcam           is a camera seen, is it blocked by a privacy setting?
  7 displays         is the second screen detected?
  8 driver errors    (Windows) devices with an error code, explained in plain words
MODE=scan explains only. MODE=auto also applies the safe fixes (unmute, pick a working speaker, restart the
Bluetooth or sound service, reconnect paired devices, re-scan for devices, switch a stuck device off and on),
then checks again. Anything changed is written down; "peripherals.py undo" puts it back.
"""
import os, sys, re, json, time, platform, subprocess, traceback

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
def reports_dir():   # a read-only or full stick must not cost anyone their undo
    import tempfile
    for d in (os.path.join(STICK, "Reports"), os.path.join(tempfile.gettempdir(), "unbrick-reports")):
        try:
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, ".w"), "w") as f: f.write("x")
            os.remove(os.path.join(d, ".w")); return d
        except OSError: continue
    return tempfile.gettempdir()
REPORTS = reports_dir()
LOG = os.path.join(REPORTS, "peripherals.log")
OLD_UNDO = os.path.join(REPORTS, "peripherals-undo.json")   # saved by older versions
sys.path.insert(0, HERE)
from slowpc import this_pc
from doctorkit import as_user, person, session, personal, ahead, asked, mac_bluetooth, things, upper1, PS_UTF8
UNDO = os.path.join(REPORTS, "-".join(filter(None, ("peripherals", this_pc(), "undo.json"))))   # one per computer: the stick moves between them
MOCK = os.environ.get("PERIPH_MOCK")   # folder of canned command outputs for tests: <name>.txt

QUIET = False   # the second look, after the fixes, only needs its verdict
def say(s=""):
    if not QUIET: print(s, flush=True)
def note(s):
    if s.startswith("couldn't"): UNSEEN.append(s)   # not looked at is not "fine"
    say(f"  - {s}")
def how(s): say(f"  (How it works: {s})")
def problem(s): PROBLEMS.append(s); say(f"  PROBLEM {s}")
def fixed(s): FIXES.append(s); say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
PROBLEMS, UNSEEN, FIXES = [], [], []

def log(s):
    try:
        os.makedirs(REPORTS, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f: f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + s + "\n")
    except OSError: pass

def run(cmd, t=20, name=None, enc=None):
    a = asked(cmd); return run_now(cmd, t, name, enc) if a is None else a
def run_now(cmd, t=20, name=None, enc=None):
    if MOCK:
        p = os.path.join(MOCK, (name or os.path.basename(cmd[0])) + ".txt")
        try: return open(p, encoding="utf-8").read()
        except OSError: return ""
    try:
        r = subprocess.run(personal(cmd), capture_output=True, text=True, timeout=t, encoding=enc, errors="replace")
        if r.returncode and r.stderr.strip(): log(f"{cmd[0]} rc={r.returncode}: {r.stderr.strip()[:400]}")
        return r.stdout
    except Exception as e: log(f"{cmd[0]} failed: {e}"); return ""

def act(cmd, t=40):   # a command that changes something; never mocked away silently
    if MOCK: log("MOCK act: " + " ".join(cmd)); return True
    try: r = subprocess.run(personal(cmd), capture_output=True, text=True, timeout=t, errors="replace")
    except Exception as e: log(f"act {cmd[0]} failed: {e}"); return False
    log(f"act {' '.join(cmd)} rc={r.returncode} {r.stderr.strip()[:300]}"); return r.returncode == 0

def ps_cmd(script): return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", PS_UTF8 + script]
def ps(script, t=40, name=None): return run(ps_cmd(script), t, name, "utf-8")
def have(tool):
    from shutil import which
    return bool(MOCK) or which(tool) is not None

def load_undo(p=None):
    try:
        with open(p or UNDO, encoding="utf-8") as f: return json.load(f)
    except Exception: return []
def remember(kind, **kw):
    u = load_undo(); u.append(dict(kind=kind, when=time.strftime("%Y-%m-%d %H:%M:%S"), **kw))
    try:
        os.makedirs(REPORTS, exist_ok=True)   # written beside it first: a stick pulled out halfway must not cost anyone their undo
        with open(UNDO + ".new", "w", encoding="utf-8") as f: json.dump(u, f, indent=1); f.flush(); os.fsync(f.fileno())
        os.replace(UNDO + ".new", UNDO)
    except OSError as e: log(f"undo note not saved: {e}")

# Windows Device Manager error codes, in plain words
WIN_CODES = {
    1: "isn't set up properly; its driver needs reinstalling",
    3: "its driver may be damaged, or the computer is low on memory",
    10: "can't start (often a driver that doesn't fit this device, or the device itself is struggling)",
    12: "can't find enough free resources; another device is in the way",
    14: "needs the computer restarted to work",
    18: "its driver needs reinstalling",
    19: "its settings in the registry are damaged",
    21: "is being removed by Windows; restart the computer",
    22: "was switched off in Device Manager",
    24: "isn't present, isn't working, or doesn't have all its drivers",
    28: "has no driver installed (the stick's driver tool or Windows Update can find one)",
    29: "is switched off in the computer's firmware (BIOS/UEFI)",
    31: "isn't working because Windows can't load its driver",
    32: "has its driver service switched off",
    37: "driver failed to start",
    38: "driver is still held by an earlier copy; restart the computer",
    39: "driver is damaged or missing",
    41: "driver loaded but the device can't be found (unplugged or broken connection)",
    43: "was stopped by Windows because it reported a problem (common with USB devices: try another port or cable)",
    45: "isn't plugged in at the moment (this is just a memory of it)",
    47: "was prepared for safe removal; unplug it and plug it back in",
    48: "driver was blocked because it's known to cause problems; get a newer one from the maker",
    52: "driver isn't signed, so Windows refused it",
}
RESETTABLE = {10, 31, 37, 41, 43, 47}   # a disable/enable can clear these
NEVER_RESET = re.compile(r"^(Display|SCSIAdapter|HDC|DiskDrive|Volume|System|Computer|Processor|Firmware)$", re.I)   # switching these off, even briefly, can black out or crash Windows

# ---------------------------------------------------------------------------------------------- Mac
UNREAD = set()   # pages macOS didn't give us: "not there" can't be claimed from those
MAC_PAGES = ("SPUSBDataType", "SPUSBHostDataType", "SPBluetoothDataType", "SPSPIDataType", "SPAudioDataType", "SPCameraDataType", "SPDisplaysDataType")
def sp(kind):
    o = run(["system_profiler", "-json", kind], 60, name=kind)
    try: r = json.loads(o).get(kind, []); UNREAD.discard(kind); return r
    except Exception: UNREAD.add(kind); return []

def walk(items, depth=0):
    for it in items or []:
        if isinstance(it, dict):
            yield it, depth
            yield from walk(it.get("_items"), depth + 1)

def mac(fix):
    ahead(run_now, *[(["system_profiler", "-json", k], 60, k) for k in MAC_PAGES])   # each can take seconds
    laptop = "InternalBattery" in run(["pmset", "-g", "batt"], name="pmset")
    say("[1/7] USB devices")
    how("if a device isn't in this list, the computer never saw it")
    usb = [d for d, _ in walk(sp("SPUSBDataType")) if d.get("_name") and not d["_name"].endswith("Bus")]   # "USB31Bus" is the computer's own
    usb += [d for d, _ in walk(sp("SPUSBHostDataType")) if d.get("_name") and "host" not in str(d.get("_name")).lower()]
    names = sorted({d["_name"] for d in usb})
    for n in names[:30]: note(n)
    if not names: note("nothing extra plugged in by USB")
    for d in usb:
        need = d.get("bus_power_used") or d.get("USBKeyPowerUsed"); avail = d.get("bus_power") or d.get("USBKeyPowerAvailable")
        try:
            if need and avail and int(need) > int(avail):
                problem(f"{d['_name']} wants more power ({need} mA) than its port gives ({avail} mA). Use a powered hub or plug it straight into the computer.")
        except ValueError: pass
    say("[2/7] Keyboard and mouse/trackpad")
    bt = sp("SPBluetoothDataType")
    blob = json.dumps(usb).lower() + json.dumps(bt).lower() + json.dumps(sp("SPSPIDataType")).lower() + run(["hidutil", "list"], name="hidutil").lower()   # newer MacBooks list the built-in keyboard only in hidutil
    kb = "keyboard" in blob; ptr = any(w in blob for w in ("mouse", "trackpad"))
    note("keyboard: " + ("found" if kb else "none seen")); note("mouse/trackpad: " + ("found" if ptr else "none seen"))
    if not kb and not UNREAD & {"SPBluetoothDataType", "SPSPIDataType"} and not {"SPUSBDataType", "SPUSBHostDataType"} <= UNREAD: problem("no keyboard seen. Try another port or cable; a wireless one may need charging or pairing again (step 3).")
    how("built-in keyboards and trackpads show up as internal devices; wireless ones appear under Bluetooth")

    say("[3/7] Bluetooth")
    on, devs = mac_bluetooth(bt)
    if on is False: problem("Bluetooth is switched off. Turn it on in System Settings > Bluetooth.")
    elif on: note("Bluetooth is on")
    else: note("couldn't tell whether Bluetooth is on" if bt else "couldn't read about Bluetooth" if "SPBluetoothDataType" in UNREAD else "no Bluetooth found")
    for n, linked, low in devs:
        note(("connected: " if linked else "paired but not connected: ") + n)
        if low is not None and low < 15: problem(f"the battery of {n} is at {low}%. Charge it.")
    if not all(l for _, l, _ in devs): how("a paired device only connects when it's switched on, charged and nearby; turn it off and on, or press its connect button")

    say("[4/7] Sound out (speakers and headphones)")
    audio = [d for d, _ in walk(sp("SPAudioDataType"))]
    outs = [d["_name"] for d in audio if d.get("coreaudio_device_output")]
    ins = [d["_name"] for d in audio if d.get("coreaudio_device_input")]
    dout = [d["_name"] for d in audio if d.get("coreaudio_default_audio_output_device") == "spaudio_yes"]
    for n in outs: note(f"output: {n}" + (" (in use)" if n in dout else ""))
    vol = run(["osascript", "-e", "get volume settings"], name="osascript")
    muted = "output muted:true" in vol.replace(" ", ""); m = re.search(r"output volume:(\d+)", vol.replace(" ", ""))
    level = int(m.group(1)) if m else None
    how("the computer sends sound to one 'default' output; if that's muted, at zero, or a device you can't hear (a TV, unplugged headphones), you hear nothing")
    if muted or level == 0:
        problem("the sound is muted or turned all the way down.")
        if fix and act(["osascript", "-e", "set volume without output muted", "-e", "if output volume of (get volume settings) < 10 then set volume output volume 40"]):
            remember("mac_volume", muted=muted, level=level); fixed("unmuted the sound (undo puts the old volume back)")
    if dout and any(w in dout[0].lower() for w in ("display", "hdmi", "tv", "airplay")):
        note(f"sound is going to {dout[0]}; if you can't hear it, pick another in System Settings > Sound > Output")

    say("[5/7] Microphone")
    for n in ins: note(f"input: {n}")
    if not ins and "SPAudioDataType" in UNREAD: note("couldn't read the sound devices")
    elif not ins and not laptop: note("no microphone found: desktop Macs like the mini and Studio have none, so plug one in")
    elif not ins: problem("no microphone found. A headset's mic needs a 4-pole plug or a USB/Bluetooth headset.")
    if "inputvolume:0" in vol.replace(" ", ""):
        problem("the microphone volume is at zero.")
        if fix and act(["osascript", "-e", "set volume input volume 75"]): remember("mac_input", level=0); fixed("set microphone volume to 75%")
    how("each app must be allowed to use the mic: System Settings > Privacy & Security > Microphone, switch the app on (then quit and reopen it)")

    say("[6/7] Webcam")
    cams = [d.get("_name") for d in sp("SPCameraDataType")]
    for n in cams: note(f"camera: {n}")
    if not cams and "SPCameraDataType" in UNREAD: note("couldn't read the cameras")
    elif not cams and not laptop: note("no camera seen: normal on a desktop Mac without one; an external one needs another port or cable")
    elif not cams: problem("no camera seen. Is the lid closed? With it open, restart the Mac; if the camera stays missing it may be a hardware fault.")
    how("each app must be allowed: System Settings > Privacy & Security > Camera; if the green light comes on but the picture is black, another app is holding the camera, so quit video apps")

    say("[7/7] Displays")
    dn = sorted({d.get("_name", "screen") for g in sp("SPDisplaysDataType") for d in (g.get("spdisplays_ndrvs") or [])})
    for n in dn: note(f"screen: {n}")
    note(f"{len(dn)} screen(s) detected")
    if len(dn) <= 1:
        how("a second screen must be powered on, on the right input, and joined with a cable/adapter that carries video (many USB-C cables only charge)")
        note("if one is plugged in: in System Settings > Displays, hold Option and click 'Detect Displays'")

# --------------------------------------------------------------------------------------------- Linux
LAPTOP = lambda: any(f.startswith("BAT") for f in (os.listdir("/sys/class/power_supply") if os.path.isdir("/sys/class/power_supply") else []))
def linux(fix):
    screen = os.environ.get("DISPLAY") or (session(person()).get("DISPLAY") if person() else "")   # as admin we have no screen of our own: the person's
    os.environ["LC_ALL"] = "C"   # the tools below must answer in English, whatever the system language
    say("[1/7] USB devices")
    how("if a device isn't in this list, the computer never saw it")
    lsusb = run(["lsusb"])
    devs = [l.split(" ", 6)[-1] for l in lsusb.splitlines() if "root hub" not in l and l.strip()]
    for d in devs[:30]: note(d)
    if not lsusb.strip(): note("couldn't list USB devices here")
    elif not devs: note("nothing extra plugged in by USB")
    dm = run(["dmesg"], name="dmesg") or run(["journalctl", "-k", "-b", "--no-pager", "-n", "3000"], name="journalctl")
    bad = re.findall(r"usb (\S+): (unable to enumerate.*|over-current.*|Cannot enable.*)", dm)
    w = lambda why: "too much power drawn (over-current); unplug things or use a powered hub" if "over-current" in why else 'a device was plugged in but would not answer ("not recognised"); try another cable or port'
    # (single "descriptor read" errors aren't counted: Linux tries again, and most devices then work)
    for port, why_txt in sorted({(p, w(y)) for p, y in bad})[-8:]:
        problem(f"USB port {port}: {why_txt}")
    if bad and fix and have("udevadm"):
        if act(["udevadm", "trigger", "--subsystem-match=usb"]) and act(["udevadm", "settle"]): fixed("asked the computer to re-scan USB devices")

    say("[2/7] Keyboard and mouse/trackpad")
    inp = open("/proc/bus/input/devices").read() if os.path.exists("/proc/bus/input/devices") and not MOCK else run(["inputdevs"])
    kb = bool(re.search(r"EV=1[0-9a-f]*\n.*\n?.*kbd", inp)) or "keyboard" in inp.lower()
    ptr = any(w in inp.lower() for w in ("mouse", "touchpad", "trackpad", "pointer"))
    note("keyboard: " + ("found" if kb else "none seen")); note("mouse/trackpad: " + ("found" if ptr else "none seen"))
    if not ptr and not MOCK and not screen and not os.environ.get("WAYLAND_DISPLAY"): note("(no screen session here, so a missing mouse may be normal)")
    how("a keyboard or mouse missing here never reached the computer: check its cable, receiver or battery")

    say("[3/7] Bluetooth")
    if not have("bluetoothctl"): note("couldn't check Bluetooth here")
    else:
        rf = run(["rfkill", "list", "bluetooth"])
        if "Soft blocked: yes" in rf:
            problem("Bluetooth is switched off (blocked).")
            if fix and act(["rfkill", "unblock", "bluetooth"]): remember("rfkill_block"); fixed("switched Bluetooth back on")
        show = run(["bluetoothctl", "show"], name="bluetoothctl-show")
        if not MOCK and not (os.path.isdir("/sys/class/bluetooth") and os.listdir("/sys/class/bluetooth")): note("no Bluetooth radio on this computer. Normal on many desktop PCs; on a laptop, look for a wireless switch or key")
        elif not show.strip() or "No default controller" in show:
            problem("no Bluetooth radio answers.")
            if fix and act(["systemctl", "restart", "bluetooth"]): fixed("restarted the Bluetooth service"); time.sleep(3)
        elif "Powered: no" in show:
            problem("Bluetooth is off.")
            if fix and act(["bluetoothctl", "power", "on"]): remember("bt_power_off"); fixed("switched Bluetooth on")
        else: note("Bluetooth is on")
        paired = re.findall(r"Device (\S+) (.+)", run(["bluetoothctl", "devices", "Paired"], name="bluetoothctl-paired") or run(["bluetoothctl", "paired-devices"], name="bluetoothctl-paired"))
        tries = 3   # each can take 15 seconds, and most of what isn't connected is simply switched off
        for mac_, name in paired:
            info = run(["bluetoothctl", "info", mac_], name="bluetoothctl-info-" + mac_.replace(":", ""))
            if "Connected: yes" in info: note(f"connected: {name}")
            else:
                note(f"paired but not connected: {name}")
                if fix and tries: tries -= 1; say(f"    trying to connect it (up to 15 seconds)")
                elif fix: continue
                if fix and act(["bluetoothctl", "connect", mac_], 15) and (MOCK or "Connected: yes" in run(["bluetoothctl", "info", mac_])): fixed(f"reconnected {name}")
        if paired: how("a paired device is remembered but only connects when it's on, charged and nearby")

    say("[4/7] Sound out (speakers and headphones)")
    how("the computer sends sound to one 'default' output; if that's muted, at zero, or a device you can't hear, you hear nothing")
    if not have("pactl"): note("couldn't check the sound here")
    elif not run(["pactl", "info"], name="pactl-info").strip():
        note("couldn't check the sound: nobody seems to be signed in to the desktop")
    else:
        default = run(["pactl", "get-default-sink"], name="pactl-default").strip() or (re.search(r"^Default Sink: (\S+)", run(["pactl", "info"], name="pactl-info"), re.M) or [0, ""])[1]   # pactl before 14 can't say it directly
        sinks = [l.split("\t") for l in run(["pactl", "list", "short", "sinks"], name="pactl-sinks").splitlines() if "\t" in l]
        names = [s[1] for s in sinks if s[1] != "auto_null"]   # auto_null is a stand-in for "no sound card"
        for n in names: note(f"output: {n}" + (" (in use)" if n == default else ""))
        if not names: problem("no sound output found (no sound card, or the sound service isn't running).")
        if names and default and default not in names:
            pick = next((n for n in names if "hdmi" not in n.lower()), names[0])
            problem(f"sound is set to go to a device that isn't there ({default or 'none'}).")
            if fix and act(["pactl", "set-default-sink", pick]): remember("pa_default_sink", old=default); fixed(f"sound now goes to {pick}")
        if default in names:
            mute = run(["pactl", "get-sink-mute", default], name="pactl-mute")
            vol = re.search(r"(\d+)%", run(["pactl", "get-sink-volume", default], name="pactl-vol"))
            if "yes" in mute:
                problem("the sound is muted.")
                if fix and act(["pactl", "set-sink-mute", default, "0"]): remember("pa_mute", sink=default); fixed("unmuted the sound")
            if vol and int(vol.group(1)) == 0:
                problem("the volume is at zero.")
                if fix and act(["pactl", "set-sink-volume", default, "50%"]): remember("pa_vol", sink=default, old="0%"); fixed("set volume to 50%")
        if not names and fix:
            for svc in ("pipewire", "pipewire-pulse", "wireplumber", "pulseaudio"):
                act(as_user(["systemctl", "--user", "try-restart", svc]), 15)   # only what's already in use: PipeWire and PulseAudio must not both run
            say("  Restarted the sound service; checking again below.")

    say("[5/7] Microphone")
    if have("pactl") and run(["pactl", "info"], name="pactl-info").strip():
        srcs = [l.split("\t")[1] for l in run(["pactl", "list", "short", "sources"], name="pactl-sources").splitlines() if "\t" in l and ".monitor" not in l]
        for s in srcs: note(f"input: {s}")
        if not srcs and LAPTOP(): problem("no microphone found. Look for a mute key or switch, or a setting in the BIOS.")
        elif not srcs: note("no microphone found: most desktop PCs have none, so plug one in")
        dsrc = run(["pactl", "get-default-source"], name="pactl-defsrc").strip()
        if dsrc in srcs and "yes" in run(["pactl", "get-source-mute", dsrc], name="pactl-srcmute"):
            problem("the microphone is muted.")
            if fix and act(["pactl", "set-source-mute", dsrc, "0"]): remember("pa_srcmute", src=dsrc); fixed("unmuted the microphone")
    how("some apps need your permission first: Settings > Privacy > Microphone")

    say("[6/7] Webcam")
    cams = sorted(f for f in os.listdir("/dev") if f.startswith("video")) if not MOCK and os.path.isdir("/dev") else run(["lsvideo"]).split()
    note(f"camera devices: {', '.join(cams) if cams else 'none'}")
    if not cams and LAPTOP(): problem("no camera seen. Built-in ones can be switched off by a key (F-key with a camera icon) or in the BIOS.")
    elif not cams: note("most desktop PCs have no camera; one you plugged in needs another port or cable")
    how("only one app can use the camera at a time; close other video apps if it says 'busy'")

    say("[7/7] Displays")
    st = {}
    for f in (sorted(os.listdir("/sys/class/drm")) if os.path.isdir("/sys/class/drm") and not MOCK else []):
        try: st[f.split("-", 1)[-1]] = open(f"/sys/class/drm/{f}/status").read().strip()
        except OSError: pass
    xr = run(["xrandr", "--query"]) if screen or MOCK else ""
    if " connected" in xr: st = {}   # the same screens under other names
    for l in xr.splitlines():
        m = re.match(r"(\S+) (connected|disconnected)", l)
        if m: st[m.group(1)] = m.group(2)
    on = [k for k, v in st.items() if v == "connected"]
    note(f"screens connected: {', '.join(on) if on else 'none read'}")
    how("a second screen must be on, on the right input, and joined with a cable that carries video")
    # only screens that are plugged in but off: "xrandr --auto" on its own resets everyone's own layout. The laptop's own panel may be off on purpose.
    for o in re.findall(r"^(\S+) connected (?!primary \d|\d)", xr, re.M):
        if re.match(r"eDP|LVDS|DSI", o, re.I): continue
        note(f"{o} is plugged in but switched off")
        if fix and act(["xrandr", "--output", o, "--auto"]): remember("xrandr_on", output=o); fixed(f"switched on the screen on {o}")

# ------------------------------------------------------------------------------------------- Windows
# each question starts Windows' own command program, which takes about a second: they are put side by side
PS_DEVICES = ("Get-CimInstance Win32_PnPEntity | Where-Object { $_.ConfigManagerErrorCode -ne 0 } | "
              "Select-Object Name,PNPClass,ConfigManagerErrorCode,PNPDeviceID | ConvertTo-Json -Compress; if($?){'DONE'}")
PS_INPUT = "Get-PnpDevice -PresentOnly -Class Keyboard,Mouse,USB,HIDClass -ErrorAction SilentlyContinue | Select-Object Class,FriendlyName,Status | ConvertTo-Json -Compress"
PS_BT = ("$s=Get-Service bthserv -ErrorAction SilentlyContinue; if($s){$s.Status}; "
         "Get-PnpDevice -Class Bluetooth -PresentOnly -ErrorAction SilentlyContinue | Select-Object FriendlyName,Status | ConvertTo-Json -Compress; 'DONE'")
PS_SOUND = ("$a=Get-Service audiosrv,AudioEndpointBuilder -ErrorAction SilentlyContinue | ForEach-Object { $_.Name+'='+$_.Status }; $a; "
            "Get-PnpDevice -Class AudioEndpoint -PresentOnly -ErrorAction SilentlyContinue | ForEach-Object { 'EP|'+$_.Status+'|'+$_.FriendlyName }")
# the switch for everyone, the one for this person, and the one for ordinary desktop programs (Zoom, Teams, browsers)
PS_PRIVACY = (r"$c=':\Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore'; foreach($d in 'microphone','webcam'){ foreach($h in 'HKLM','HKCU','HKCU+'){ "
              r"$k=$h.Trim('+')+$c+'\'+$d; if($h -eq 'HKCU+'){ $k+='\NonPackaged' }; $d+'|'+(Get-ItemProperty $k -ErrorAction SilentlyContinue).Value } }")
PS_CAMERAS = ("Get-PnpDevice -PresentOnly -Class Camera,Image -ErrorAction SilentlyContinue | ForEach-Object { $_.Status+'|'+$_.FriendlyName }; "
              "'DONE'; if(@(Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue).Count){'LAPTOP'}")
PS_SCREENS = "(Get-CimInstance -Namespace root\\wmi -ClassName WmiMonitorBasicDisplayParams -ErrorAction SilentlyContinue | Measure-Object).Count"
def windows(fix):
    ahead(run_now, *[(ps_cmd(q), 60, n, "utf-8") for q, n in ((PS_DEVICES, "pnp-errors"), (PS_INPUT, "pnp-input"), (PS_BT, "bt"), (PS_SOUND, "audio"), (PS_PRIVACY, "privacy"), (PS_CAMERAS, "cams"), (PS_SCREENS, "monitors"))])
    say("[1/7] Devices with a problem (Device Manager)")
    how("Windows gives every device a status; anything not 'OK' has a number that says why")
    o = ps(PS_DEVICES, 60, name="pnp-errors")
    read_ok = "DONE" in o; o = o.replace("DONE", "")
    try: errs = json.loads(o) if o.strip() else []
    except ValueError: errs = []
    if isinstance(errs, dict): errs = [errs]
    stuck = []
    for e in errs:
        code = e.get("ConfigManagerErrorCode"); name = e.get("Name") or "A device Windows has no name for"
        if not e.get("Name"): log(f"unnamed: {e.get('PNPDeviceID')}")
        if code == 45: continue   # just a memory of an unplugged device
        if code == 22: note(f"{name} was switched off in Device Manager. If that wasn't on purpose: open Device Manager, right-click it, Enable device"); continue   # someone's choice: never undone
        problem(f"{name} [{e.get('PNPClass') or 'device'}, code {code}]: {WIN_CODES.get(code, 'has a problem Windows did not explain')}")
        if code in RESETTABLE and not NEVER_RESET.search(e.get("PNPClass") or ""): stuck.append(e)
    if not read_ok and not errs: note("couldn't read Device Manager, so device problems weren't checked")
    elif not [e for e in errs if e.get("ConfigManagerErrorCode") not in (22, 45)]: note("every device reports OK")
    if fix:
        if act(["pnputil", "/scan-devices"], 90): fixed("re-scanned for devices (like unplugging and plugging back in)")
        for e in stuck:
            iid = e["PNPDeviceID"].replace("'", "''")
            remember("win_reset", id=e["PNPDeviceID"])   # if the enable half fails, undo switches it back on
            if act(["powershell", "-NoProfile", "-Command", f"$ErrorActionPreference='Stop'; try {{ Disable-PnpDevice -InstanceId '{iid}' -Confirm:$false; Start-Sleep 3 }} finally {{ Enable-PnpDevice -InstanceId '{iid}' -Confirm:$false }}"], 60):
                fixed(f"switched {e.get('Name') or 'a device'} off and on again")

    say("[2/7] USB, keyboard and mouse")
    o = ps(PS_INPUT, 60, name="pnp-input")
    try: inp = json.loads(o) if o.strip() else []
    except ValueError: inp = []
    if isinstance(inp, dict): inp = [inp]
    kb = [d for d in inp if d.get("Class") == "Keyboard"]; ms = [d for d in inp if d.get("Class") == "Mouse"]
    if inp: note(f"keyboards: {len(kb)}, mice/touchpads: {len(ms)}, USB items: {len([d for d in inp if d.get('Class') == 'USB'])}")
    if not inp: note("couldn't read the keyboard and mouse list")
    elif not kb: problem("no keyboard seen. Try another port; a wireless one may need a fresh battery or pairing.")
    how("'Unknown USB device (Device Descriptor Request Failed)' means the device didn't answer: usually the cable, a hub without its own power, or a worn port")

    say("[3/7] Bluetooth")
    o = ps(PS_BT, name="bt")
    lines = [l for l in o.strip().splitlines() if l.strip() != "DONE"]
    svc = lines[0].strip() if lines else ""
    if not svc: note("no Bluetooth on this computer (or it's switched off in the BIOS)" if "DONE" in o else "couldn't read about Bluetooth")
    else:
        note(f"Bluetooth service: {svc}")
        if svc.lower() != "running" and not lines[1:]: note("no Bluetooth radio seen, so the service is resting (normal on many desktop PCs)")
        elif svc.lower() != "running":
            problem("the Bluetooth service isn't running.")
            if fix and act(["powershell", "-NoProfile", "-Command", "$ErrorActionPreference='Stop'; if((Get-Service bthserv).StartType -eq 'Disabled'){ Set-Service bthserv -StartupType Manual }; Start-Service bthserv"]): fixed("started the Bluetooth service")
    how("a paired device only connects when on, charged and nearby; if it stays 'Paired' but not 'Connected', remove it in Settings > Bluetooth and pair it again")

    say("[4/7] Sound out")
    o = ps(PS_SOUND, name="audio")
    if not o.strip(): note("couldn't read the sound devices")
    for l in o.splitlines():
        if l.startswith("EP|"): _, s, n = l.split("|", 2); note(f"{n} ({'ready' if s == 'OK' else s})")
        elif "=" in l and "Running" not in l:
            problem(f"the Windows sound service ({l.split('=')[0]}) isn't running.")
            if fix and act(["powershell", "-NoProfile", "-Command", "Restart-Service AudioEndpointBuilder -Force; Start-Service audiosrv"]): fixed("restarted the sound service")
    how("Windows sends sound to one 'default' output; click the speaker icon by the clock, open the arrow next to the volume bar, and pick the speakers you want")

    said = [l.split("|", 1) for l in ps(PS_PRIVACY, name="privacy").splitlines() if "|" in l]
    def allowed(cap, label):
        v = [x.strip() for c, x in said if c == cap]
        if "Deny" in v: problem(f"the {label.lower()} is blocked for apps by a privacy setting. Open Settings > Privacy & security > {label}, and switch on access, 'Let desktop apps access' and the app you want.")
        elif "Allow" in v: note("apps are allowed to use it")
        else: note("couldn't read whether apps are allowed to use it")
    say("[5/7] Microphone")
    allowed("microphone", "Microphone")
    say("[6/7] Webcam")
    allowed("webcam", "Camera")
    o = ps(PS_CAMERAS, name="cams"); cams = [l.split("|", 1)[1] for l in o.splitlines() if "|" in l]
    for c in cams: note(f"camera: {c}")
    if not cams and "DONE" not in o: note("couldn't read the cameras")
    elif not cams and "LAPTOP" not in o: note("no camera seen: most desktop PCs have none, and one you plugged in needs another port or cable")
    elif not cams: problem("no camera seen. Some laptops have a camera switch, a key (F-key with a camera icon) or a sliding cover.")

    say("[7/7] Displays")
    o = ps(PS_SCREENS, name="monitors").strip()
    note(f"screens detected: {o}" if o not in ("", "0") else "couldn't count the screens")
    how("press Windows+P to choose 'Extend' or 'Duplicate'; Settings > Display > 'Detect' looks again. A second screen needs a cable that carries video")

# ------------------------------------------------------------------------------------------------ undo
UNDO_WORDS = {"mac_volume": "the volume", "mac_input": "the microphone volume", "pa_default_sink": "where the sound goes", "pa_mute": "the mute switch", "pa_srcmute": "the microphone's mute switch",
              "pa_vol": "the volume", "rfkill_block": "Bluetooth's off switch", "bt_power_off": "Bluetooth's off switch", "xrandr_on": "a second screen", "win_enabled": "a device that was off", "win_reset": "a device that was restarted"}
def undo():
    path = UNDO if load_undo() else OLD_UNDO; u = load_undo(path); left = []
    if not u: say("Nothing to undo: the peripheral doctor hasn't changed anything."); return 0
    for e in reversed(u):
        k = e["kind"]; ok = True; qid = str(e.get("id", "")).replace("'", "''")
        if k == "mac_volume": ok = act(["osascript"] + (["-e", f"set volume output volume {e['level']}"] if e.get("level") is not None else []) + (["-e", "set volume with output muted"] if e.get("muted") else ["-e", "get volume settings"]))
        elif k == "mac_input": ok = act(["osascript", "-e", "set volume input volume 0"])
        elif k == "pa_default_sink" and e.get("old"): ok = act(["pactl", "set-default-sink", e["old"]])
        elif k == "pa_mute": ok = act(["pactl", "set-sink-mute", e["sink"], "1"])
        elif k == "pa_srcmute": ok = act(["pactl", "set-source-mute", e["src"], "1"])
        elif k == "pa_vol": ok = act(["pactl", "set-sink-volume", e["sink"], e["old"]])
        elif k == "rfkill_block": ok = act(["rfkill", "block", "bluetooth"])
        elif k == "bt_power_off": ok = act(["bluetoothctl", "power", "off"])
        elif k == "xrandr_on": ok = act(["xrandr", "--output", e["output"], "--off"])
        elif k == "win_enabled": ok = act(["powershell", "-NoProfile", "-Command", f"Disable-PnpDevice -InstanceId '{qid}' -Confirm:$false"])
        elif k == "win_reset": ok = act(["powershell", "-NoProfile", "-Command", f"Enable-PnpDevice -InstanceId '{qid}' -Confirm:$false"])
        say(f"  {'put back' if ok else 'could not put back'}: {UNDO_WORDS.get(k, k)} from {e['when']}")
        if not ok: left.insert(0, e)
    try:
        os.replace(path, path + ".done-" + time.strftime("%Y%m%d-%H%M%S"))
        if left:
            with open(path, "w", encoding="utf-8") as f: json.dump(left, f, indent=1)
    except OSError: pass
    if left: say(f"{len(left)} thing(s) couldn't be put back. They're still in the undo list: press Undo again, with admin rights if it's about a device."); return 2
    say("Undo finished."); return 0

def main():
    global QUIET
    if len(sys.argv) > 1 and sys.argv[1] == "undo": return undo()
    say("Unbrick peripheral doctor: keyboard, mouse, Bluetooth, sound, microphone, camera, screens and USB (" + ("check and fix)" if MODE == "auto" else "check only, nothing is changed)"))
    body = {"Darwin": mac, "Linux": linux}.get(OS, windows)
    body(MODE == "auto"); first = list(PROBLEMS)
    if FIXES and first:
        say(""); say("Checking again after the fixes...")
        PROBLEMS.clear(); QUIET = True
        try: body(False)
        finally: QUIET = False
        gone = [p for p in first if p not in PROBLEMS]
        say(f"  {len(gone)} of {len(first)} put right." + (" Undo is available." if load_undo() else ""))
    say("")
    if len(PROBLEMS) > 1:
        say("Also found:")
        for p in PROBLEMS[1:]: say(f"  - {p}")
    # finding something isn't a failure: the app shows anything else as "stopped before finishing"
    if PROBLEMS: say(f"Summary: {things(len(PROBLEMS))} to look at. {'Start with: ' if len(PROBLEMS) > 1 else ''}" + (PROBLEMS[0] if len(PROBLEMS) > 1 else upper1(PROBLEMS[0])))
    elif first: say("Summary: done, no problems left.")
    elif UNSEEN: say(f"Summary: nothing wrong seen, but {UNSEEN[0]}, so this isn't an all-clear.")
    else: say("Summary: no problems found with the connected devices.")
    return 0

if __name__ == "__main__":
    try: sys.stdout.reconfigure(errors="replace"); sys.exit(main())   # a device name Windows can't print must not stop the tool
    except Exception:
        log(traceback.format_exc()); say("The peripheral doctor hit something unexpected and stopped. Details are in Reports/peripherals.log."); sys.exit(2)
