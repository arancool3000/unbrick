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
REPORTS = os.path.join(STICK, "Reports")
LOG = os.path.join(REPORTS, "peripherals.log")
UNDO = os.path.join(REPORTS, "peripherals-undo.json")
MOCK = os.environ.get("PERIPH_MOCK")   # folder of canned command outputs for tests: <name>.txt

def say(s=""): print(s, flush=True)
def note(s): say(f"  - {s}")
def how(s): say(f"  (How it works: {s})")
def problem(s): PROBLEMS.append(s); say(f"  PROBLEM {s}")
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
PROBLEMS = []

def log(s):
    try:
        os.makedirs(REPORTS, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f: f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + s + "\n")
    except OSError: pass

def run(cmd, t=20, name=None):
    if MOCK:
        p = os.path.join(MOCK, (name or os.path.basename(cmd[0])) + ".txt")
        try: return open(p, encoding="utf-8").read()
        except OSError: return ""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace")
        if r.returncode and r.stderr.strip(): log(f"{cmd[0]} rc={r.returncode}: {r.stderr.strip()[:400]}")
        return r.stdout
    except Exception as e: log(f"{cmd[0]} failed: {e}"); return ""

def act(cmd, t=40):   # a command that changes something; never mocked away silently
    if MOCK: log("MOCK act: " + " ".join(cmd)); return True
    try: r = subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace")
    except Exception as e: log(f"act {cmd[0]} failed: {e}"); return False
    log(f"act {' '.join(cmd)} rc={r.returncode} {r.stderr.strip()[:300]}"); return r.returncode == 0

def ps(script, t=40, name=None): return run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], t, name)
def have(tool):
    from shutil import which
    return bool(MOCK) or which(tool) is not None

def load_undo():
    try: return json.load(open(UNDO, encoding="utf-8"))
    except Exception: return []
def remember(kind, **kw):
    u = load_undo(); u.append(dict(kind=kind, when=time.strftime("%Y-%m-%d %H:%M:%S"), **kw))
    try: os.makedirs(REPORTS, exist_ok=True); json.dump(u, open(UNDO, "w", encoding="utf-8"), indent=1)
    except OSError: pass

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

# ---------------------------------------------------------------------------------------------- Mac
def sp(kind):
    o = run(["system_profiler", "-json", kind], 60, name=kind)
    try: return json.loads(o).get(kind, [])
    except Exception: return []

def walk(items, depth=0):
    for it in items or []:
        if isinstance(it, dict):
            yield it, depth
            yield from walk(it.get("_items"), depth + 1)

def mac(fix):
    say("[1/7] USB devices")
    how("the computer lists everything plugged into its USB ports; if a device isn't in the list, the computer never saw it")
    usb = [d for d, _ in walk(sp("SPUSBDataType")) if d.get("_name") and not d["_name"].endswith(" Bus")]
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
    blob = json.dumps(usb).lower() + json.dumps(sp("SPBluetoothDataType")).lower() + json.dumps(sp("SPSPIDataType")).lower()
    kb = "keyboard" in blob; ptr = any(w in blob for w in ("mouse", "trackpad"))
    note("keyboard: " + ("found" if kb else "none seen")); note("mouse/trackpad: " + ("found" if ptr else "none seen"))
    if not kb: problem("no keyboard seen. Try another port or cable; a wireless one may need charging or pairing again (step 3).")
    how("built-in keyboards and trackpads show up as internal devices; wireless ones appear under Bluetooth")

    say("[3/7] Bluetooth")
    bt = sp("SPBluetoothDataType"); bjs = bt[0] if bt else {}
    ctrl = bjs.get("controller_properties", {})
    state = str(ctrl.get("controller_state", "")).lower()
    if bt and "off" in state:
        problem("Bluetooth is switched off. Turn it on in System Settings > Bluetooth.")
    elif bt: note("Bluetooth is on")
    else: note("no Bluetooth found (or couldn't read it)")
    con = [list(x.keys())[0] for x in bjs.get("device_connected", []) or [] if isinstance(x, dict)]
    notcon = [list(x.keys())[0] for x in bjs.get("device_not_connected", []) or [] if isinstance(x, dict)]
    for n in con: note(f"connected: {n}")
    for n in notcon: note(f"paired but not connected: {n}")
    if notcon:
        how("a paired device is remembered but only connects when it's switched on, charged and nearby; turn it off and on, or press its connect button")
    if fix and bt and "off" not in state and notcon and con == []:
        note("tip: switching Bluetooth off and on in System Settings re-wakes the radio (needs an admin to restart it fully)")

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
    if not ins: problem("no microphone found. A headset's mic needs a 4-pole plug or a USB/Bluetooth headset.")
    if "inputvolume:0" in vol.replace(" ", ""):
        problem("the microphone volume is at zero.")
        if fix and act(["osascript", "-e", "set volume input volume 75"]): remember("mac_input", level=0); fixed("set microphone volume to 75%")
    how("each app must be allowed to use the mic: System Settings > Privacy & Security > Microphone, switch the app on (then quit and reopen it)")

    say("[6/7] Webcam")
    cams = [d.get("_name") for d in sp("SPCameraDataType")]
    for n in cams: note(f"camera: {n}")
    if not cams: problem("no camera seen. On a MacBook this points to a hardware fault; an external one needs another port or cable.")
    how("each app must be allowed: System Settings > Privacy & Security > Camera; if the green light comes on but the picture is black, another app is holding the camera, so quit video apps")

    say("[7/7] Displays")
    dn = sorted({d.get("_name", "screen") for g in sp("SPDisplaysDataType") for d in (g.get("spdisplays_ndrvs") or [])})
    for n in dn: note(f"screen: {n}")
    note(f"{len(dn)} screen(s) detected")
    if len(dn) <= 1:
        how("a second screen must be powered on, on the right input, and joined with a cable/adapter that carries video (many USB-C cables only charge)")
        note("if one is plugged in: in System Settings > Displays, hold Option and click 'Detect Displays'")

# --------------------------------------------------------------------------------------------- Linux
def linux(fix):
    say("[1/7] USB devices")
    how("the computer lists everything plugged into its USB ports; if a device isn't in the list, the computer never saw it")
    lsusb = run(["lsusb"])
    devs = [l.split(" ", 6)[-1] for l in lsusb.splitlines() if "root hub" not in l and l.strip()]
    for d in devs[:30]: note(d)
    if not lsusb.strip(): note("couldn't list USB devices (lsusb missing)")
    elif not devs: note("nothing extra plugged in by USB")
    dm = run(["dmesg"], name="dmesg") or run(["journalctl", "-k", "-b", "--no-pager", "-n", "3000"], name="journalctl")
    bad = re.findall(r"usb (\S+): (device descriptor read.*|device not accepting address.*|unable to enumerate.*|over-current.*|Cannot enable.*)", dm)
    for port, why in sorted(set(bad))[-8:]:
        why_txt = "too much power drawn (over-current); unplug things or use a powered hub" if "over-current" in why else 'a device was plugged in but would not answer ("not recognised"); try another cable or port'
        problem(f"USB port {port}: {why_txt}")
    if bad and fix and have("udevadm"):
        if act(["udevadm", "trigger", "--subsystem-match=usb"]) and act(["udevadm", "settle"]): fixed("asked the computer to re-scan USB devices")

    say("[2/7] Keyboard and mouse/trackpad")
    inp = open("/proc/bus/input/devices").read() if os.path.exists("/proc/bus/input/devices") and not MOCK else run(["inputdevs"])
    kb = bool(re.search(r"EV=1[0-9a-f]*\n.*\n?.*kbd", inp)) or "keyboard" in inp.lower()
    ptr = any(w in inp.lower() for w in ("mouse", "touchpad", "trackpad", "pointer"))
    note("keyboard: " + ("found" if kb else "none seen")); note("mouse/trackpad: " + ("found" if ptr else "none seen"))
    if not ptr and not MOCK and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"): note("(no screen session here, so a missing mouse may be normal)")
    how("the kernel lists every input device; one missing here never reached the computer (cable, receiver, battery)")

    say("[3/7] Bluetooth")
    if not have("bluetoothctl"): note("no Bluetooth tools on this system")
    else:
        rf = run(["rfkill", "list", "bluetooth"])
        if "Soft blocked: yes" in rf:
            problem("Bluetooth is switched off (blocked).")
            if fix and act(["rfkill", "unblock", "bluetooth"]): remember("rfkill_block"); fixed("switched Bluetooth back on")
        show = run(["bluetoothctl", "show"], name="bluetoothctl-show")
        if not show.strip() or "No default controller" in show:
            problem("no Bluetooth radio answers.")
            if fix and act(["systemctl", "restart", "bluetooth"]): fixed("restarted the Bluetooth service"); time.sleep(3)
        elif "Powered: no" in show:
            problem("Bluetooth is off.")
            if fix and act(["bluetoothctl", "power", "on"]): remember("bt_power_off"); fixed("switched Bluetooth on")
        else: note("Bluetooth is on")
        paired = re.findall(r"Device (\S+) (.+)", run(["bluetoothctl", "devices", "Paired"], name="bluetoothctl-paired") or run(["bluetoothctl", "paired-devices"], name="bluetoothctl-paired"))
        for mac_, name in paired:
            info = run(["bluetoothctl", "info", mac_], name="bluetoothctl-info-" + mac_.replace(":", ""))
            if "Connected: yes" in info: note(f"connected: {name}")
            else:
                note(f"paired but not connected: {name}")
                if fix and act(["bluetoothctl", "connect", mac_], 20): fixed(f"reconnected {name}")
        if paired: how("a paired device is remembered but only connects when it's on, charged and nearby")

    say("[4/7] Sound out (speakers and headphones)")
    how("the computer sends sound to one 'default' output; if that's muted, at zero, or a device you can't hear, you hear nothing")
    if not have("pactl"): note("no sound server tools (pactl) here")
    elif not run(["pactl", "info"], name="pactl-info").strip():
        note("couldn't reach the sound server from here (run as the signed-in user to check sound)")
    else:
        default = run(["pactl", "get-default-sink"], name="pactl-default").strip()
        sinks = [l.split("\t") for l in run(["pactl", "list", "short", "sinks"], name="pactl-sinks").splitlines() if "\t" in l]
        names = [s[1] for s in sinks]
        for n in names: note(f"output: {n}" + (" (in use)" if n == default else ""))
        if not names: problem("no sound output found (no sound card, or the sound service isn't running).")
        if names and (default not in names or default == "auto_null"):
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
                act(["systemctl", "--user", "restart", svc], 15)
            fixed("restarted the sound service")

    say("[5/7] Microphone")
    if have("pactl") and run(["pactl", "info"], name="pactl-info").strip():
        srcs = [l.split("\t")[1] for l in run(["pactl", "list", "short", "sources"], name="pactl-sources").splitlines() if "\t" in l and ".monitor" not in l]
        for s in srcs: note(f"input: {s}")
        if not srcs: problem("no microphone found.")
        dsrc = run(["pactl", "get-default-source"], name="pactl-defsrc").strip()
        if dsrc in srcs and "yes" in run(["pactl", "get-source-mute", dsrc], name="pactl-srcmute"):
            problem("the microphone is muted.")
            if fix and act(["pactl", "set-source-mute", dsrc, "0"]): remember("pa_srcmute", src=dsrc); fixed("unmuted the microphone")
    how("sandboxed apps (Flatpak, Snap) need permission: Settings > Privacy > Microphone, or the app's permissions page")

    say("[6/7] Webcam")
    cams = sorted(f for f in os.listdir("/dev") if f.startswith("video")) if not MOCK and os.path.isdir("/dev") else run(["lsvideo"]).split()
    note(f"camera devices: {', '.join(cams) if cams else 'none'}")
    if not cams: problem("no camera seen. Built-in ones can be switched off by a key (F-key with a camera icon) or in the BIOS.")
    how("only one app can use the camera at a time; close other video apps if it says 'busy'")

    say("[7/7] Displays")
    st = {}
    for f in (sorted(os.listdir("/sys/class/drm")) if os.path.isdir("/sys/class/drm") and not MOCK else []):
        try: st[f.split("-", 1)[-1]] = open(f"/sys/class/drm/{f}/status").read().strip()
        except OSError: pass
    xr = run(["xrandr", "--query"]) if os.environ.get("DISPLAY") or MOCK else ""
    for l in xr.splitlines():
        m = re.match(r"(\S+) (connected|disconnected)", l)
        if m: st[m.group(1)] = m.group(2)
    on = [k for k, v in st.items() if v == "connected"]
    note(f"screens connected: {', '.join(on) if on else 'none read'}")
    how("a second screen must be on, on the right input, and joined with a cable that carries video")
    if fix and xr and len(on) > 1 and have("xrandr"): act(["xrandr", "--auto"]); fixed("asked the graphics to switch on every connected screen")

# ------------------------------------------------------------------------------------------- Windows
def windows(fix):
    say("[1/7] Devices with a problem (Device Manager)")
    how("Windows gives every device a status; anything not 'OK' has a number that says why")
    o = ps("Get-CimInstance Win32_PnPEntity | Where-Object { $_.ConfigManagerErrorCode -ne 0 } | "
           "Select-Object Name,PNPClass,ConfigManagerErrorCode,PNPDeviceID | ConvertTo-Json -Compress", 60, name="pnp-errors")
    try: errs = json.loads(o) if o.strip() else []
    except ValueError: errs = []
    if isinstance(errs, dict): errs = [errs]
    stuck = []
    for e in errs:
        code = e.get("ConfigManagerErrorCode"); name = e.get("Name") or e.get("PNPDeviceID")
        if code == 45: continue   # just a memory of an unplugged device
        problem(f"{name} [{e.get('PNPClass') or 'device'}, code {code}]: {WIN_CODES.get(code, 'has a problem Windows did not explain')}")
        if code in RESETTABLE: stuck.append(e)
        if code == 22: stuck.append(e)
    if not [e for e in errs if e.get("ConfigManagerErrorCode") != 45]: note("every device reports OK")
    if fix:
        if act(["pnputil", "/scan-devices"], 90): fixed("re-scanned for devices (like unplugging and plugging back in)")
        for e in stuck:
            iid = e["PNPDeviceID"].replace("'", "''")
            if e.get("ConfigManagerErrorCode") == 22:
                if act(["powershell", "-NoProfile", "-Command", f"Enable-PnpDevice -InstanceId '{iid}' -Confirm:$false"]):
                    remember("win_enabled", id=e["PNPDeviceID"]); fixed(f"switched {e['Name']} back on")
                continue
            remember("win_reset", id=e["PNPDeviceID"])   # if the enable half fails, undo switches it back on
            if act(["powershell", "-NoProfile", "-Command", f"Disable-PnpDevice -InstanceId '{iid}' -Confirm:$false; Start-Sleep 3; Enable-PnpDevice -InstanceId '{iid}' -Confirm:$false"], 60):
                fixed(f"switched {e['Name']} off and on again")

    say("[2/7] USB, keyboard and mouse")
    o = ps("Get-PnpDevice -PresentOnly -Class Keyboard,Mouse,USB,HIDClass -ErrorAction SilentlyContinue | Select-Object Class,FriendlyName,Status | ConvertTo-Json -Compress", 60, name="pnp-input")
    try: inp = json.loads(o) if o.strip() else []
    except ValueError: inp = []
    if isinstance(inp, dict): inp = [inp]
    kb = [d for d in inp if d.get("Class") == "Keyboard"]; ms = [d for d in inp if d.get("Class") == "Mouse"]
    note(f"keyboards: {len(kb)}, mice/touchpads: {len(ms)}, USB items: {len([d for d in inp if d.get('Class') == 'USB'])}")
    if not kb: problem("no keyboard seen. Try another port; a wireless one may need a fresh battery or pairing.")
    how("'Unknown USB device (Device Descriptor Request Failed)' means the device didn't answer: usually the cable, a hub without its own power, or a worn port")

    say("[3/7] Bluetooth")
    o = ps("$s=Get-Service bthserv -ErrorAction SilentlyContinue; if($s){$s.Status}; "
           "Get-PnpDevice -Class Bluetooth -PresentOnly -ErrorAction SilentlyContinue | Select-Object FriendlyName,Status | ConvertTo-Json -Compress", 40, name="bt")
    lines = o.strip().splitlines()
    svc = lines[0].strip() if lines else ""
    if not svc: note("no Bluetooth on this computer (or it's switched off in the BIOS)")
    else:
        note(f"Bluetooth service: {svc}")
        if svc.lower() != "running":
            problem("the Bluetooth service isn't running.")
            if fix and act(["powershell", "-NoProfile", "-Command", "Set-Service bthserv -StartupType Manual; Start-Service bthserv"]): fixed("started the Bluetooth service")
    how("a paired device only connects when on, charged and nearby; if it stays 'Paired' but not 'Connected', remove it in Settings > Bluetooth and pair it again")

    say("[4/7] Sound out")
    o = ps("$a=Get-Service audiosrv,AudioEndpointBuilder -ErrorAction SilentlyContinue | ForEach-Object { $_.Name+'='+$_.Status }; $a; "
           "Get-PnpDevice -Class AudioEndpoint -PresentOnly -ErrorAction SilentlyContinue | ForEach-Object { 'EP|'+$_.Status+'|'+$_.FriendlyName }", 40, name="audio")
    for l in o.splitlines():
        if l.startswith("EP|"): _, s, n = l.split("|", 2); note(f"{n} ({'ready' if s == 'OK' else s})")
        elif "=" in l and "Running" not in l:
            problem(f"the Windows sound service ({l.split('=')[0]}) isn't running.")
            if fix and act(["powershell", "-NoProfile", "-Command", "Restart-Service AudioEndpointBuilder -Force; Start-Service audiosrv"]): fixed("restarted the sound service")
    how("Windows sends sound to one 'default' output; click the speaker icon by the clock, open the arrow next to the volume bar, and pick the speakers you want")

    say("[5/7] Microphone and 6/7 webcam privacy")
    for cap, label in (("microphone", "Microphone"), ("webcam", "Camera")):
        v = ps(f"(Get-ItemProperty 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\CapabilityAccessManager\\ConsentStore\\{cap}' -ErrorAction SilentlyContinue).Value", name=f"privacy-{cap}").strip()
        m = ps(f"(Get-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\CapabilityAccessManager\\ConsentStore\\{cap}' -ErrorAction SilentlyContinue).Value", name=f"privacy-m-{cap}").strip()
        if "Deny" in (v, m):
            problem(f"the {label.lower()} is blocked for apps by a privacy setting. Allow it: Settings > Privacy & security > {label}, switch on access and the app you want.")
        else: note(f"{label.lower()}: apps are allowed to use it")
    o = ps("Get-PnpDevice -PresentOnly -Class Camera,Image -ErrorAction SilentlyContinue | ForEach-Object { $_.Status+'|'+$_.FriendlyName }", name="cams")
    cams = [l.split("|", 1)[1] for l in o.splitlines() if "|" in l]
    for c in cams: note(f"camera: {c}")
    if not cams: problem("no camera seen. Some laptops have a camera switch or a key (F-key with a camera icon), or a sliding shutter.")

    say("[7/7] Displays")
    o = ps("(Get-CimInstance -Namespace root\\wmi -ClassName WmiMonitorBasicDisplayParams -ErrorAction SilentlyContinue | Measure-Object).Count", name="monitors").strip()
    note(f"screens detected: {o or 'unknown'}")
    how("press Windows+P to choose 'Extend' or 'Duplicate'; Settings > Display > 'Detect' looks again. A second screen needs a cable that carries video")

# ------------------------------------------------------------------------------------------------ undo
def undo():
    u = load_undo()
    if not u: say("Nothing to undo: the peripheral doctor hasn't changed anything."); return 0
    for e in reversed(u):
        k = e["kind"]; ok = True; qid = str(e.get("id", "")).replace("'", "''")
        if k == "mac_volume": ok = act(["osascript", "-e", f"set volume output volume {e.get('level') or 0}"] + (["-e", "set volume with output muted"] if e.get("muted") else []))
        elif k == "mac_input": ok = act(["osascript", "-e", "set volume input volume 0"])
        elif k == "pa_default_sink" and e.get("old"): ok = act(["pactl", "set-default-sink", e["old"]])
        elif k == "pa_mute": ok = act(["pactl", "set-sink-mute", e["sink"], "1"])
        elif k == "pa_srcmute": ok = act(["pactl", "set-source-mute", e["src"], "1"])
        elif k == "pa_vol": ok = act(["pactl", "set-sink-volume", e["sink"], e["old"]])
        elif k == "rfkill_block": ok = act(["rfkill", "block", "bluetooth"])
        elif k == "bt_power_off": ok = act(["bluetoothctl", "power", "off"])
        elif k == "win_enabled": ok = act(["powershell", "-NoProfile", "-Command", f"Disable-PnpDevice -InstanceId '{qid}' -Confirm:$false"])
        elif k == "win_reset": ok = act(["powershell", "-NoProfile", "-Command", f"Enable-PnpDevice -InstanceId '{qid}' -Confirm:$false"])
        say(f"  {'put back' if ok else 'could not put back'}: {k} from {e['when']}")
    try: os.replace(UNDO, UNDO + ".done-" + time.strftime("%Y%m%d-%H%M%S"))
    except OSError: pass
    say("Undo finished."); return 0

def main():
    if len(sys.argv) > 1 and sys.argv[1] == "undo": return undo()
    say("Peripheral doctor: checking keyboard, mouse, Bluetooth, sound, microphone, camera, screens and USB devices.")
    if MODE != "auto": say("(Checking only. Run Fix to let it apply the safe fixes.)")
    body = {"Darwin": mac, "Linux": linux}.get(OS, windows)
    body(MODE == "auto")
    if MODE == "auto" and PROBLEMS:
        say(""); say("Checking again after the fixes...")
        first = list(PROBLEMS); PROBLEMS.clear(); body(False)
        gone = len(first) - len(PROBLEMS)
        say(f"{gone} of {len(first)} problem(s) cleared." + (" Undo is available." if os.path.exists(UNDO) else ""))
    say("")
    if PROBLEMS: say(f"{len(PROBLEMS)} thing(s) need attention; each one above says what to do."); return 1
    say("No problems found with the connected devices."); return 0

if __name__ == "__main__":
    try: sys.exit(main())
    except Exception:
        log(traceback.format_exc()); say("The peripheral doctor hit something unexpected and stopped. Details are in Reports/peripherals.log."); sys.exit(2)
