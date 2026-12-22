#!/usr/bin/env python3
"""Unbrick phone reviver: an Android phone that won't start, keeps restarting or keeps crashing, brought back
with the official tools only (Google's adb and fastboot). An iPhone is recognised and the right Apple step explained.

It never gets around Factory Reset Protection, a screen lock or a locked bootloader. Those are the owner's locks.

The doctor works in layers and stops explaining at the first one that answers:
  1 connection  which mode is the phone in? (normal, recovery, sideload, fastboot, or a factory mode we can't use)
  2 trust       has the phone said "Allow USB debugging" to this computer?
  3 evidence    why did it restart? (boot reason, crash log, last kernel log where the phone lets us read it)
  4 backup      photos and files copied to the stick first, while the phone still talks
  5 repair      the ladder, gentlest first: clear cache -> safe mode -> turn off the crashing app ->
                remove the newest app update -> reinstall the maker's official update -> factory reset (last)
MODE=scan explains only. MODE=auto backs up, then turns off the app that keeps crashing (reversible with
"undo") and checks again. Removing an app, sideloading an update and factory reset are never automatic:
  phonereviver.py uninstall-recent --confirm <package>     (the app's file is saved first, so undo puts it back)
  phonereviver.py sideload /path/to/ota.zip --confirm SIDELOAD
  phonereviver.py undo
"""
import os, sys, re, json, time, shutil, zipfile, platform, subprocess, traceback

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOME = os.path.join(STICK, "Reports") if os.access(STICK, os.W_OK) else os.path.expanduser("~/.unbrick")
LOG = os.path.join(HOME, "phonereviver.log"); STATE = os.path.join(HOME, "phonereviver-undo.json")

def say(s=""): print(s, flush=True)
def log(s):
    try:
        os.makedirs(HOME, exist_ok=True)
        with open(LOG, "a", errors="replace") as f: f.write(time.strftime("%F %T ") + s.rstrip() + "\n")
    except OSError: pass
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}"); log("FIXED " + s)
class Nope(Exception): pass

def tool(name):
    d = {"Darwin": "Mac", "Windows": "Windows"}.get(OS, "Linux")
    p = os.path.join(STICK, "Tools", d, "platform-tools", name + (".exe" if OS == "Windows" else ""))
    return p if os.path.isfile(p) and os.access(p, os.X_OK) else shutil.which(name)
ADB, FASTBOOT = tool("adb"), tool("fastboot")

def run(cmd, t=20, merge=False):
    log("$ " + " ".join(cmd))
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace")
        if r.stderr.strip(): log(r.stderr.strip()[:2000])
        return r.returncode, r.stdout + (r.stderr if merge else "")   # fastboot getvar answers on stderr
    except Exception as e:
        log(f"failed: {e!r}"); return 1, ""
def adb(serial, *a, t=20): return run([ADB, "-s", serial, *a], t) if ADB else (1, "")
def sh(serial, cmd, t=20): return adb(serial, "shell", cmd, t=t)[1]

# ---------- 1 connection ----------
MODES = {
    "device": "normal: Android is running and talking to this computer",
    "recovery": "recovery: the phone's own repair menu (clear cache, apply update, factory reset)",
    "sideload": "sideload: recovery is waiting for an update file from this computer",
    "rescue": "rescue: Pixel rescue mode, waiting for Google's official repair tool",
    "unauthorized": "normal, but the phone has not yet allowed this computer",
    "no permissions": "connected, but this Linux user may not talk to it",
    "offline": "connected but not answering (often a cable or a stuck USB setting)",
    "fastboot": "fastboot (bootloader): the start-up screen below Android, used to load official images",
    "fastbootd": "fastbootd: the newer fastboot built into recovery",
}
APPLE = {"1281": "recovery", "1227": "dfu"}
FACTORY = {("05c6", "9008"): "Qualcomm emergency download (EDL)", ("0e8d", "0003"): "MediaTek boot ROM",
           ("0e8d", "2000"): "MediaTek preloader", ("1782", "4d00"): "Unisoc download mode"}

def usb_ids():
    """(vendor, product) of every USB device, lower-case hex. UNBRICK_USB_IDS="05ac:1281,..." overrides (for tests)."""
    if os.environ.get("UNBRICK_USB_IDS") is not None:
        return [tuple(x.strip().lower().split(":")[:2]) for x in os.environ["UNBRICK_USB_IDS"].split(",") if ":" in x]
    out = []
    if OS == "Linux":
        base = "/sys/bus/usb/devices"
        for d in (os.listdir(base) if os.path.isdir(base) else []):
            try:
                v = open(f"{base}/{d}/idVendor").read().strip(); p = open(f"{base}/{d}/idProduct").read().strip(); out.append((v, p))
            except OSError: pass
    elif OS == "Darwin":
        o = run(["ioreg", "-p", "IOUSB", "-l", "-w0"])[1]
        for blk in o.split("+-o ")[1:]:
            v = re.search(r'"idVendor" = (\d+)', blk); p = re.search(r'"idProduct" = (\d+)', blk)
            if v and p: out.append((f"{int(v.group(1)):04x}", f"{int(p.group(1)):04x}"))
    else:
        o = run(["powershell", "-NoProfile", "-Command", "Get-PnpDevice -PresentOnly | ForEach-Object InstanceId"])[1]
        out = [(m.group(1).lower(), m.group(2).lower()) for m in re.finditer(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", o, re.I)]
    return out

def find_phones():
    phones = []
    if ADB:
        for ln in run([ADB, "devices", "-l"], 15)[1].splitlines()[1:]:
            m = re.match(r"(\S+)\s+(no permissions|\S+)(.*)", ln.strip())
            if m and not ln.startswith("*"): phones.append({"serial": m.group(1), "mode": m.group(2), "info": dict(re.findall(r"(\w+):(\S+)", m.group(3)))})
    if FASTBOOT:
        for ln in run([FASTBOOT, "devices"], 15)[1].splitlines():
            m = re.match(r"(\S+)\s+(fastbootd?)", ln.strip())
            if m:
                ud = run([FASTBOOT, "-s", m.group(1), "getvar", "is-userspace"], 10, merge=True)
                mode = "fastbootd" if "is-userspace: yes" in ud[1] else m.group(2)
                phones.append({"serial": m.group(1), "mode": mode, "info": {}})
    return phones

def connection():
    say("[1/5] Connection: which mode is the phone in?")
    say("  How it works: adb and fastboot (Google's own tools) ask the USB cable who is there, and the USB ID says the rest.")
    if not ADB: say("  adb is not on this stick or computer. Run finish-stick to add Google's platform-tools.")
    ids = usb_ids(); log(f"usb ids {ids}")
    iphone = [APPLE.get(p, "normal") for v, p in ids if v == "05ac" and (p in APPLE or p.startswith("12"))]
    factory = [FACTORY[k] for k in ids if k in FACTORY]
    phones = find_phones()
    for p in phones: say(f"  OK Android phone {p['serial']}: {MODES.get(p['mode'], p['mode'])}.")
    for f in factory:
        say(f"  !! A phone is in {f}. That is a factory flashing mode that needs the maker's signed service files;")
        say("     Unbrick does not use it. Hold the power button for 30 seconds to leave it, then start recovery with the buttons for your brand.")
    if not ADB and not iphone and not factory: say("  Without it Unbrick can't tell whether an Android phone is connected, so none was checked.")
    elif not phones and not iphone and not factory:
        say("  No phone found. Try: a cable that carries data (many only charge), another USB port, unlock the phone,")
        say("  and on Android pull down the notification and set USB to 'File transfer'.")
    return phones, iphone, bool(factory)

# ---------- iPhone ----------
def iphone_help(modes):
    say("[iPhone] An iPhone is connected.")
    m = "dfu" if "dfu" in modes else "recovery" if "recovery" in modes else "normal"
    say({"recovery": "  It is in recovery mode (the screen shows a computer and a cable).",
         "dfu": "  It is in DFU mode (the screen is black). This is the deepest restore mode.",
         "normal": "  It is running normally."}[m])
    say("  How it works: only Apple's own software can repair an iPhone. On a Mac open Finder (macOS 10.15 or later)")
    say("  or iTunes on Windows/older Macs, and click the iPhone. You will be offered two buttons:")
    say("    Update  - reinstalls iOS and KEEPS your photos, apps and data. Always try this first.")
    say("    Restore - erases the iPhone and installs a fresh iOS. Only if Update fails twice; your data then comes")
    say("              back from iCloud or a computer backup. Activation Lock will ask for the Apple ID afterwards.")
    say("  Forgot the passcode? Restore is Apple's only official way: it erases the iPhone, then asks for the Apple ID")
    say("  that was on it. Forgot that too? Only Apple can help (iforgot.apple.com, or an Apple Store with proof of purchase).")
    if m == "normal":
        say("  To enter recovery: press volume up, press volume down, then hold the side button until the cable")
        say("  screen appears (iPhone 8 and later). iPhone 7: hold side + volume down. Older: hold Home + side.")
    if m == "dfu": say("  If Update is not offered in DFU, hold side + volume down for 10 s to leave DFU, then use recovery mode.")
    say("  If the download takes over 15 minutes the iPhone leaves recovery on its own: just repeat the buttons.")

# ---------- 3 evidence ----------
REASONS = {"kernel_panic": "the core of Android crashed (a kernel panic)", "watchdog": "the phone froze and a safety timer restarted it",
           "reboot": "a normal restart", "cold": "power was cut or the battery ran flat", "thermal": "it got too hot",
           "oem_": "the maker's firmware restarted it", "bootloop": "it was caught restarting over and over",
           "shutdown,battery": "the battery was too low", "hw_reset": "a hardware reset (held power button)"}

def props(serial):
    o = sh(serial, "getprop")
    return dict(re.findall(r"^\[([^\]]+)\]: \[([^\]]*)\]", o, re.M))

def crashing_apps(serial):
    o = adb(serial, "logcat", "-b", "crash", "-d", "-t", "400", t=30)[1]
    log("crash buffer:\n" + o[-6000:])
    counts = {}
    for m in re.finditer(r"Process: ([\w.]+)", o): counts[m.group(1)] = counts.get(m.group(1), 0) + 1
    for m in re.finditer(r">>> ([\w.]+) <<<", o): counts[m.group(1)] = counts.get(m.group(1), 0) + 1   # native crashes
    return sorted(counts.items(), key=lambda kv: -kv[1])

def evidence(serial, p):
    say("[3/5] Evidence: why does it restart or crash?")
    say("  How it works: Android writes down why it last restarted and keeps a log of app crashes; we read both.")
    br = p.get("sys.boot.reason") or p.get("ro.boot.bootreason") or ""
    if br:
        why = next((v for k, v in REASONS.items() if k in br.lower()), "")
        say(f"  Last restart reason: {br}" + (f" ({why})." if why else "."))
    else: say("  The phone does not report a restart reason.")
    for f in ("/sys/fs/pstore/console-ramoops-0", "/sys/fs/pstore/console-ramoops", "/proc/last_kmsg"):
        o = sh(serial, f"cat {f} 2>/dev/null | tail -n 60")
        if o.strip():
            log(f"{f}:\n{o}"); hit = re.search(r"(Kernel panic[^\n]*|Unable to handle[^\n]*|watchdog[^\n]*)", o, re.I)
            say(f"  Last kernel log is readable" + (f": {hit.group(1).strip()[:100]}" if hit else " (no panic in it).")); break
    else: say("  The last kernel log is locked on this phone (normal for retail phones).")
    apps = crashing_apps(serial)
    sysapps = {"system_server", "com.android.systemui", "com.android.phone", "android"}
    third = set(re.findall(r"package:([\w.]+)", sh(serial, "pm list packages -3")))   # only apps the owner downloaded
    for name, n in apps[:3]: say(f"  !! {name} crashed {n} time(s)" + (" - that is part of Android itself." if name in sysapps else "."))
    if not apps: say("  OK No app crashes in the crash log.")
    # one crash happens to every app, and turning off part of Android (home screen, Play services) breaks a working phone
    return [a for a, n in apps if n >= 2 and a in third and a not in sysapps]

def recent_updates(serial):
    third = set(re.findall(r"package:([\w.]+)", sh(serial, "pm list packages -3")))
    o = sh(serial, "dumpsys package packages", t=60); res = []
    for blk in re.split(r"\n  Package \[", o)[1:]:
        name = blk.split("]", 1)[0]; m = re.search(r"lastUpdateTime=(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", blk)
        if m and name in third: res.append((m.group(1), name))
    return sorted(res, reverse=True)

# ---------- 4 backup ----------
def backup(serial):
    say("[4/5] Backup: photos and files to the stick first")
    say("  How it works: adb copies the phone's shared storage (camera, pictures, downloads, documents) over the cable.")
    safe = re.sub(r"[^\w.-]", "_", serial)
    dest = os.path.join(HOME, "phone-backup", safe + "-" + time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(dest, exist_ok=True); got = 0
    for d in ("DCIM", "Pictures", "Download", "Documents", "Movies", "Recordings"):
        if sh(serial, f"[ -d /sdcard/{d} ] && echo yes").strip() != "yes": continue
        rc, o = adb(serial, "pull", "-a", f"/sdcard/{d}", dest, t=3600)
        if rc == 0: got += 1; say(f"  OK copied {d}")
        else: say(f"  !! could not copy all of {d} (see the log)")
    say(f"  Saved to {dest}" if got else "  Nothing could be copied (the phone may be locked: unlock it and try again).")
    say("  Contacts, messages and app data are not reachable over adb: turn on Google backup in Settings if the phone allows.")
    return dest if got else None

# ---------- 5 repair ladder ----------
COMBOS = {
    "samsung": "Turn off. Plug into a computer, then hold Volume Up + Power (older models with a Home button: Volume Up + Home + Power; with a Bixby key: Volume Up + Bixby + Power). Let go when the logo shows.",
    "google": "Turn off. Hold Volume Down + Power to reach the bootloader, use the volume keys to pick 'Recovery mode', press Power. At 'No command' hold Power and tap Volume Up once.",
    "xiaomi": "Turn off. Hold Volume Up + Power until the Mi logo, then let go. Use the volume keys and Power to choose.",
    "oneplus": "Turn off. Hold Volume Down + Power, choose your language, then 'Advanced' or the recovery menu.",
    "motorola": "Turn off. Hold Volume Down + Power to reach the bootloader, pick 'Recovery mode' with volume keys and Power. At 'No command' hold Power and tap Volume Up.",
}
def brand_of(p, phone):
    b = (p.get("ro.product.brand") or p.get("ro.product.manufacturer") or phone["info"].get("product", "")).lower()
    for k, alias in (("samsung", ()), ("google", ("pixel",)), ("xiaomi", ("redmi", "poco")), ("oneplus", ()), ("motorola", ("moto", "lenovo"))):
        if k in b or any(a in b for a in alias): return k
    return ""

def ladder(serial, p, phone, crashers, updates):
    say("[5/5] Repair ladder, gentlest first (stop as soon as the phone works)")
    brand = brand_of(p, phone)
    say("  a) Clear cache partition (recovery). Deletes only temporary files, never your data.")
    say("     How it works: recovery is a tiny second system on the phone that can repair the main one.")
    if phone["mode"] == "device": say(f"     From here: run 'adb -s {serial} reboot recovery', or by buttons:")
    for b, c in COMBOS.items():
        if not brand or b == brand: say(f"     {b.title()}: {c}")
    say("     Then pick 'Wipe cache partition' (newer phones may not have it; skip to b).")
    say("  b) Safe mode: starts Android without downloaded apps, so you can remove one that crashes it.")
    say("     Hold Power until the power-off menu, then touch and hold 'Power off' until 'Safe mode' appears.")
    say("     If it works in safe mode, an app is to blame: Settings > Apps, remove the newest one, restart.")
    if crashers: say(f"  c) Turn off the crashing app {crashers[0]} (Fix does this; Undo turns it back on).")
    if updates:
        when, pkg = updates[0]
        say(f"  d) Most recently updated app: {pkg} ({when}). Remove it (its file is saved first) with:")
        say(f"     phonereviver.py uninstall-recent --confirm {pkg}")
    say("  e) Reinstall the official update: download the FULL update (OTA) for your exact model from the maker's site")
    say("     (Pixel: developers.google.com/android/ota). In recovery pick 'Apply update from ADB', then:")
    say("     phonereviver.py sideload /path/to/update.zip --confirm SIDELOAD   (the phone checks the maker's signature)")
    say("  f) Factory reset, LAST: erases everything on the phone. Back up first (Fix does). In recovery pick")
    say("     'Wipe data/factory reset'. Afterwards the phone asks for the Google account that was on it")
    say("     (Factory Reset Protection). Have that password ready; Unbrick cannot and will not skip it.")
    say("     Forgot the screen lock? This reset is the official way back in. Forgot the Google password? Reset it at")
    say("     accounts.google.com/signin/recovery before resetting the phone (wait 24 h after changing it).")

def fastboot_help(phone):
    say("  The phone is at the bootloader. It starts here if Android or recovery is damaged, or if a button was held.")
    rc, o = run([FASTBOOT, "-s", phone["serial"], "getvar", "unlocked"], 10, merge=True)
    locked = "unlocked: no" in o
    say("  How it works: from here fastboot can restart the phone or open recovery; nothing is written.")
    say("  Try: 'fastboot reboot' to start normally, or use the volume keys to pick 'Recovery mode' and press Power.")
    if locked: say("  The bootloader is locked (as it should be). Unbrick never unlocks it: that erases the phone.")
    say("  Pixel and some Motorola phones can be fully reinstalled with the maker's official web flasher"
        " (flash.android.com), which keeps the phone's security locks in place.")

# ---------- undo state ----------
def load_state():
    try: return json.load(open(STATE))
    except (OSError, ValueError): return []
def save_state(s):
    os.makedirs(HOME, exist_ok=True); json.dump(s, open(STATE, "w"), indent=1)

def disable_app(serial, pkg):
    s = load_state(); s.append({"serial": serial, "action": "disable", "pkg": pkg, "time": time.time()}); save_state(s)
    rc, o = adb(serial, "shell", "pm", "disable-user", "--user", "0", pkg)
    if "disabled" in o: fixed(f"turned off {pkg}. Restart the phone; Undo turns it back on."); return True
    s.pop(); save_state(s); say(f"  !! The phone did not allow turning off {pkg}."); return False

def uninstall_recent(serial, confirm):
    updates = recent_updates(serial)
    if not updates: raise Nope("No downloaded apps found on the phone.")
    pkg = updates[0][1]
    if confirm != pkg: raise Nope(f"The newest app is {pkg}. To remove it type exactly: uninstall-recent --confirm {pkg}")
    dest = os.path.join(HOME, "phone-apps", f"{pkg}-{time.strftime('%Y%m%d-%H%M%S')}"); os.makedirs(dest, exist_ok=True)
    paths = re.findall(r"package:(\S+)", sh(serial, f"pm path {pkg}"))
    for i, ap in enumerate(paths):
        if adb(serial, "pull", ap, os.path.join(dest, f"{i:02d}-{os.path.basename(ap)}"), t=600)[0] != 0:
            raise Nope(f"Could not save a copy of {pkg} first, so it was not removed.")
    if not paths: raise Nope(f"Could not find {pkg}'s file to save, so it was not removed.")
    s = load_state(); s.append({"serial": serial, "action": "uninstall", "pkg": pkg, "apks": dest, "time": time.time()}); save_state(s)
    rc, o = adb(serial, "uninstall", pkg, t=60)
    if "Success" in o and pkg not in sh(serial, "pm list packages -3"): fixed(f"removed {pkg}; its file is saved in {dest} (Undo reinstalls it, its settings are gone).")
    else: s.pop(); save_state(s); say(f"  !! The phone refused to remove {pkg}.")

def undo(serial):
    s = load_state()
    if not s: say("Nothing to undo."); return
    if not ADB: raise Nope("adb is not on this stick or computer, so nothing was put back. Run finish-stick to add Google's platform-tools.")
    last = s[-1]
    if serial and last["serial"] != serial: raise Nope(f"The last change was on phone {last['serial']}; connect that phone.")
    if last["action"] == "disable":
        o = adb(last["serial"], "shell", "pm", "enable", last["pkg"])[1]
        if "enabled" not in o: raise Nope(f"The phone did not turn {last['pkg']} back on. Connect it and unlock it, then try again.")
        fixed(f"turned {last['pkg']} back on.")
    else:
        apks = sorted(os.path.join(last["apks"], f) for f in os.listdir(last["apks"]))
        o = adb(last["serial"], "install-multiple" if len(apks) > 1 else "install", *apks, t=600)[1]
        if "Success" not in o: raise Nope(f"Reinstalling {last['pkg']} did not work (see the log).")
        fixed(f"reinstalled {last['pkg']}.")
    s.pop(); save_state(s)

# ---------- sideload ----------
def check_ota(path):
    """Checks it's a full OTA from a maker, not an incremental one or some other zip. The phone verifies the signature."""
    try: z = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile): raise Nope("That file is not a readable zip. Download the update again.")
    names = set(z.namelist())
    if "META-INF/com/android/metadata" not in names:
        raise Nope("That zip is not an Android update package (it has no update metadata). Use the maker's official OTA file.")
    meta = dict(l.split("=", 1) for l in z.read("META-INF/com/android/metadata").decode("utf-8", "replace").splitlines() if "=" in l)
    if "pre-build" in meta or "pre-device" not in meta and "pre-build-incremental" in meta:
        raise Nope("That is an incremental update (it only works on top of one exact version). Download the FULL OTA instead.")
    if "META-INF/com/android/otacert" not in names and "META-INF/CERT.RSA" not in names:
        raise Nope("That update has no signing certificate. Only signed updates from the maker can be used.")
    if not ({"payload.bin", "META-INF/com/google/android/update-binary"} & names):
        raise Nope("That update is missing its contents (no payload). Download it again.")
    return meta

def sideload(path, confirm):
    path = os.path.abspath(os.path.expanduser(path or ""))
    if not os.path.isfile(path): raise Nope("Give the path of the update zip you downloaded from the maker.")
    meta = check_ota(path)
    dev = [d.strip() for d in re.split(r"[|,]", meta.get("pre-device", ""))]   # Android's own tools join several models with |
    say(f"  Update is a full OTA for {', '.join(dev) or 'an unknown model'} (build {meta.get('post-build', '?')}).")
    phones = [p for p in find_phones() if p["mode"] in ("sideload", "recovery")]
    if not phones: raise Nope("Put the phone in recovery and pick 'Apply update from ADB' first.")
    if len(phones) > 1: raise Nope("More than one phone is waiting. Unplug the others so the update can't go to the wrong one.")
    ph = phones[0]; model = ph["info"].get("device", "")
    if model and dev[0] and model not in dev: raise Nope(f"This update is for {', '.join(dev)} but the phone is a {model}. Download the one for your model.")
    if ph["mode"] != "sideload": raise Nope("The phone is in recovery: pick 'Apply update from ADB' so it waits for the file.")
    if confirm != "SIDELOAD": raise Nope("This reinstalls Android. Type: sideload <zip> --confirm SIDELOAD")
    if not (model and dev[0]): say("  !! Unbrick can't confirm the model from here: check yourself that this update is for exactly this phone.")
    say("  Sending the update; the phone checks it is signed by the maker and refuses it if not. Do not unplug.")
    rc, o = adb(ph["serial"], "sideload", path, t=3600)
    if rc == 0: say("  Update sent. If the phone's screen says it installed, pick 'Reboot system now'. If it shows an error, it refused the update.")
    else: say("  !! The phone refused the update (wrong model, older than what's installed, or not signed by the maker).")

# ---------- main ----------
def doctor():
    phones, iphone, factory = connection()
    if iphone: iphone_help(iphone)
    for ph in phones:
        s, m = ph["serial"], ph["mode"]
        say(f"\n== Phone {s} ==")
        say("[2/5] Trust")
        if m == "unauthorized":
            say("  !! Unlock the phone and tap 'Allow' on 'Allow USB debugging?'. If the phone can't show it (black screen),")
            say("     use recovery instead (step a below)."); ladder(s, {}, ph, [], []); continue
        if m == "offline": say("  !! Unplug, replug, and try another cable or port."); continue
        if m in ("fastboot", "fastbootd"): say("  OK fastboot answers."); fastboot_help(ph); continue
        if m == "no permissions":
            say("  !! Linux doesn't let this user talk to the phone. Install the phone rules (Debian/Ubuntu: sudo apt install")
            say("     android-sdk-platform-tools-common), unplug and replug the phone, or run Unbrick as administrator."); continue
        if m == "rescue": say("  Pixel rescue mode: open flash.android.com in Chrome to reinstall Android officially."); continue
        if m in ("recovery", "sideload"):
            say("  OK the phone is in recovery. Pick 'Wipe cache partition' first, then 'Reboot system now'.")
            say("  If it still won't start, the full official update (step e) reinstalls Android and keeps your data on most phones.")
            ladder(s, {}, ph, [], []); continue
        if m != "device": say(f"  !! The phone isn't ready ({m}). Unplug it, plug it back in and try again."); continue
        say("  OK USB debugging allowed.")
        p = props(s); say(f"  {p.get('ro.product.manufacturer', '?')} {p.get('ro.product.model', '?')}, Android {p.get('ro.build.version.release', '?')}")
        crashers = evidence(s, p)
        updates = recent_updates(s)
        if MODE == "auto":
            backup(s)
            if crashers and disable_app(s, crashers[0]):
                say("  Checking again: watching the crash log for 20 seconds...")
                adb(s, "logcat", "-b", "crash", "-c"); time.sleep(int(os.environ.get("UNBRICK_RETEST_WAIT", "20")))
                again = [a for a, _ in crashing_apps(s)]
                say("  OK No crashes since." if crashers[0] not in again else f"  !! {crashers[0]} still crashes.")
        else: say("[4/5] Backup: Fix copies photos and files to the stick before changing anything.")
        ladder(s, p, ph, crashers, updates)

def main():
    global MODE
    a = sys.argv[1:]; confirm = ""
    if "--confirm" in a: i = a.index("--confirm"); confirm = a[i + 1] if i + 1 < len(a) else ""; del a[i:i + 2]
    cmd = a[0] if a else "doctor"
    log(f"start {cmd} mode={MODE}")
    try:
        if cmd in ("doctor", "scan", "auto"):
            MODE = "auto" if cmd == "auto" else MODE; doctor()
        elif cmd == "undo": undo(None)
        elif cmd == "uninstall-recent":
            ph = [p for p in find_phones() if p["mode"] == "device"]
            if not ph: raise Nope("Connect the phone, unlock it and allow USB debugging first.")
            uninstall_recent(ph[0]["serial"], confirm)
        elif cmd == "sideload": sideload(a[1] if len(a) > 1 else "", confirm)
        else: raise Nope("Use: phonereviver.py [scan|auto|undo|uninstall-recent --confirm PKG|sideload ZIP --confirm SIDELOAD]")
    except Nope as e: say(f"  {e}"); return 2
    except KeyboardInterrupt: say("  Stopped."); return 130
    except Exception:
        log(traceback.format_exc()); say(f"  Something unexpected went wrong; nothing more was changed. Details are in {LOG}"); return 1
    return 0

if __name__ == "__main__": sys.exit(main())
