#!/usr/bin/env python3
"""Unbrick phone reviver: an Android phone that won't start, keeps restarting or keeps crashing, brought back
with the official tools only (Google's adb and fastboot). An iPhone is recognised and the right Apple step explained.

It never gets around Factory Reset Protection, a screen lock or a locked bootloader. Those are the owner's locks.

The doctor works in layers and stops at the first one that answers, with one next step:
  1 connection  which mode is the phone in? (normal, recovery, sideload, fastboot, or a factory mode we can't use),
                and has it said "Allow USB debugging" to this computer?
  2 evidence    why did it restart? (boot reason, crash log, last kernel log where the phone lets us read it)
  3 repair      photos and files copied first, while the phone still talks; then, gentlest first: turn off the crashing
                app -> safe mode -> remove the newest app -> clear cache -> the maker's official update -> reset (last)
MODE=scan explains only. MODE=auto backs up, then turns off the app that keeps crashing (reversible with
"undo") and checks again. Removing an app, sideloading an update and factory reset are never automatic:
  phonereviver.py uninstall-recent --confirm <package>     (the app's file is saved first, so undo puts it back)
  phonereviver.py sideload /path/to/ota.zip --confirm SIDELOAD
  phonereviver.py undo
"""
import atexit, os, sys, re, json, time, shutil, socket, tempfile, zipfile, platform, subprocess, traceback

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def person_home(): return os.environ.get("UNBRICK_HOME") or os.path.expanduser("~")     # under the admin prompt "~" is root's
HOME = os.path.join(STICK, "Reports") if os.access(STICK, os.W_OK) else os.path.join(person_home(), ".unbrick")
LOG = os.path.join(HOME, "phonereviver.log"); STATE = os.path.join(HOME, "phonereviver-undo.json")

def say(s=""): print(s, flush=True)
def log(s):
    try:
        os.makedirs(HOME, exist_ok=True)
        with open(LOG, "a", encoding="utf-8", errors="replace") as f: f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + s.rstrip() + "\n")
    except OSError: pass
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}"); log("FIXED " + s)
class Nope(Exception): pass

def tool(name):
    d = {"Darwin": "Mac", "Windows": "Windows"}.get(OS, "Linux")
    p = os.path.join(STICK, "Tools", d, "platform-tools", name + (".exe" if OS == "Windows" else ""))
    # Google makes the Linux ones for ordinary PCs only: on a Raspberry Pi they can't run, so they must not count as found
    here = os.path.isfile(p) and (OS != "Linux" or platform.machine().lower() in ("x86_64", "amd64"))
    if here and os.access(p, os.X_OK): return p
    return shutil.which(name) or (runnable_copy(p) if here else None)

COPY = ""
def runnable_copy(p):
    """Linux opens a FAT32 stick so that nothing on it may run: use a copy in a private temporary folder."""
    global COPY
    try:
        if not COPY:
            COPY = tempfile.mkdtemp(prefix="unbrick-adb-"); atexit.register(shutil.rmtree, COPY, True)
            lib = os.path.join(os.path.dirname(p), "lib64")
            if os.path.isdir(lib): shutil.copytree(lib, os.path.join(COPY, "lib64"))
        c = shutil.copy(p, COPY); os.chmod(c, 0o755); return c
    except OSError: return None
ADB, FASTBOOT = tool("adb"), tool("fastboot")

def run(cmd, t=20, merge=False):
    log("$ " + " ".join(cmd))
    try:
        r = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, encoding="utf-8", timeout=t, errors="replace")
        if r.stderr.strip(): log(r.stderr.strip()[:2000])
        return r.returncode, r.stdout + (r.stderr if merge else "")   # fastboot getvar answers on stderr
    except Exception as e:
        log(f"failed: {e!r}"); return 1, ""

def run_long(cmd, t, beat, every=30):
    """run() for jobs that take minutes: calls beat() now and then, so the person can see it's alive."""
    log("$ " + " ".join(cmd)[:2000])
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
        end = time.monotonic() + t
        while True:
            try: o = p.communicate(timeout=every)[0] or ""; break
            except subprocess.TimeoutExpired:
                if time.monotonic() > end: p.kill(); p.communicate(); log("took too long"); return 1, "took too long"
                beat()
        if p.returncode: log(o[-2000:])
        return p.returncode, o
    except OSError as e: log(f"failed: {e!r}"); return 1, ""

def adb(serial, *a, t=20): return run([ADB, "-s", serial, *a], t) if ADB else (1, "")
def sh(serial, cmd, t=20): return adb(serial, "shell", cmd, t=t)[1].replace("\r", "")

def adb_server():
    """adb leaves a helper running. If this tool started it, it ends with this tool: otherwise the stick stays 'in use' and can't be ejected."""
    if not ADB or adb_server.seen: return
    adb_server.seen = True
    try: socket.create_connection(("127.0.0.1", 5037), 1).close()
    except OSError: atexit.register(run, [ADB, "kill-server"], 10)
adb_server.seen = False

# ---------- 1 connection ----------
MODES = {
    "device": "normal: Android is running and talking to this computer",
    "recovery": "recovery: the phone's own repair menu (clear cache, apply update, factory reset)",
    "sideload": "sideload: recovery is waiting for an update file from this computer",
    "rescue": "rescue: Pixel rescue mode, waiting for Google's official repair tool",
    "unauthorized": "normal, but the phone has not yet allowed this computer",
    "no permissions": "connected, but this Linux user isn't allowed to talk to it",
    "offline": "connected but not answering (often a cable or a stuck USB setting)",
    "fastboot": "fastboot (bootloader): the start-up screen below Android, used to load official images",
    "fastbootd": "fastbootd: the newer fastboot built into recovery",
}
APPLE = {"1280": "recovery", "1281": "recovery", "1282": "recovery", "1283": "recovery", "1227": "dfu"}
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
    phones = []; adb_server()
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
    say("[1/3] Looking for a phone on the USB ports")
    ids = usb_ids(); log(f"usb ids {ids}")
    iphone = [APPLE.get(p, "normal") for v, p in ids if v == "05ac" and (p in APPLE or p.startswith("12"))]
    factory = [FACTORY[k] for k in ids if k in FACTORY]
    phones = find_phones()
    for p in phones: say(f"  Found an Android phone ({p['serial']}): {MODES.get(p['mode'], p['mode'])}.")
    for f in factory: say(f"  !! Found a phone in {f}, a factory mode that only the maker's service tools can use. Unbrick doesn't touch it.")
    if not ADB: say("  The part that talks to Android phones (Google's adb) isn't on this stick or computer, so Android phones weren't checked.")
    elif not phones and not iphone and not factory:
        say("  No phone answered. That's common: a phone that keeps restarting can't answer, and a working one only answers")
        say("  if 'USB debugging' is on (Settings > About phone: tap 'Build number' 7 times; then System > Developer options).")
    return phones, iphone, bool(factory)

# ---------- iPhone ----------
def iphone_help(modes):
    """Says what the iPhone is doing. Returns the next step."""
    m = "dfu" if "dfu" in modes else "recovery" if "recovery" in modes else "normal"
    say("  Found an iPhone or iPad: " + {"recovery": "it is in recovery mode (its screen shows a cable and a computer).",
        "dfu": "it is in DFU mode, the deepest repair mode (its screen stays black).", "normal": "it is switched on and running."}[m])
    if m == "normal":
        say("  If it keeps restarting, is stuck on the Apple logo, or you forgot the passcode, put it in recovery mode:")
        say("   iPhone 8 or later: press Volume Up, press Volume Down, then hold the Side button until a cable and computer show.")
        say("   iPhone 7: hold Side + Volume Down. Older ones, and iPads with a Home button: hold Home + the top or side button.")
    say("  Update reinstalls iOS and keeps your photos and apps. Restore erases everything: your data then only comes back")
    say("  from iCloud or a backup, and the phone asks for the Apple Account that was on it. A forgotten passcode needs Restore.")
    if m == "normal": return "if the phone works, there's nothing to do. If not, put it in recovery mode as above, then press Check again."
    if m == "recovery": say("  If the phone leaves recovery mode by itself during a long download, do the buttons again and carry on.")
    if m == "dfu" and OS != "Linux":       # there, DFU only ever offers Restore
        say("  In DFU mode the computer usually only offers Restore, which erases the phone, so leave this mode first:")
        say("   iPhone 8 or later: press Volume Up, press Volume Down, then hold the Side button until a cable and computer show.")
        say("   iPhone 7: hold Side + Volume Down until they show. Older ones: hold Home + the top or side button.")
        return "do that, then press Check again. In recovery mode the computer offers Update, which keeps your data."
    return {"Darwin": "open Finder, click the iPhone in the list on the left and choose Update, not Restore.",
            "Windows": "open Apple's free 'Apple Devices' app (Microsoft Store), click the iPhone and choose Update, not Restore.",
            }.get(OS, "use 'iPhone and iPad restore' in More tools and press Fix. It runs the Update that keeps your data.")

# ---------- 3 evidence ----------
# first match wins, so the plain ones come last ("reboot,bootloop" is no normal restart)
REASONS = {"kernel_panic": "the core of Android crashed", "bootloop": "it was caught restarting over and over",
           "rescueparty": "Android's own rescue stepped in after repeated crashes", "watchdog": "the phone froze and a safety timer restarted it",
           "thermal": "it got too hot", "battery": "the battery was too low", "hw_reset": "somebody held the power button",
           "longkey": "somebody held the power button", "oem_": "the maker's own software restarted it",
           "cold": "it was switched off, or lost power, and on again", "reboot": "a normal restart"}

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
    say("[2/3] Why it restarts or crashes")
    br = p.get("sys.boot.reason") or p.get("ro.boot.bootreason") or ""
    why = next((v for k, v in REASONS.items() if k in br.lower()), "")
    if br: say("  Last restart: " + (f"{why}." if why else f"the phone gives the reason as '{br}'."))
    o = sh(serial, "for f in /sys/fs/pstore/console-ramoops-0 /sys/fs/pstore/console-ramoops /proc/last_kmsg; do cat $f 2>/dev/null; done | tail -n 60")
    if o.strip():       # most phones keep this log locked
        log("last kernel log:\n" + o); hit = re.search(r"(Kernel panic[^\n]*|Unable to handle[^\n]*|watchdog[^\n]*)", o, re.I)
        if hit: say(f"  The phone's own log says: {hit.group(1).strip()[:100]}")
    apps = crashing_apps(serial)
    sysapps = {"system_server", "com.android.systemui", "com.android.phone", "android"}
    third = set(re.findall(r"package:([\w.]+)", sh(serial, "pm list packages -3")))   # only apps the owner downloaded
    for name, n in apps[:3]: say(f"  !! {name} crashed {n} time{'s' * (n != 1)}" + ("." if name in third and name not in sysapps else ". It's part of the phone's own software."))
    if not apps: say("  No app crashes in the phone's crash log.")
    # one crash happens to every app, and turning off part of Android (home screen, Play services) breaks a working phone
    return [a for a, n in apps if n >= 2 and a in third and a not in sysapps]

def recent_updates(serial):
    third = set(re.findall(r"package:([\w.]+)", sh(serial, "pm list packages -3")))
    o = sh(serial, "dumpsys package packages", t=60); res = []
    for blk in re.split(r"\n  Package \[", o)[1:]:
        name = blk.split("]", 1)[0]; m = re.search(r"lastUpdateTime=(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", blk)
        if m and name in third: res.append((m.group(1), name))
    return sorted(res, reverse=True)

# ---------- 3 repair: copy first ----------
FOLDERS = ("DCIM", "Pictures", "Documents", "Download", "Movies", "Recordings")      # the things people miss most, first
def gb(n): return f"{n / 1e9:.1f} GB" if n >= 1e8 else f"{max(n, 1e5) / 1e6:.1f} MB"

def give_back(top):
    """What an administrator run puts in the person's own folder belongs to them."""
    if OS == "Windows" or os.geteuid() != 0 or not os.path.abspath(top).startswith(os.path.abspath(person_home()) + os.sep): return
    try:
        st = os.stat(person_home())
        for d, _, fs in os.walk(top):
            for p in [d] + [os.path.join(d, f) for f in fs]: os.lchown(p, st.st_uid, st.st_gid)
    except OSError: pass

def phone_files(serial):
    """[(size, path)] of everything in the phone's shared folders, or [] if this phone can't list them."""
    o = sh(serial, "cd /sdcard && find " + " ".join(FOLDERS) + " -type f -exec stat -c '%s %n' {} + 2>/dev/null", t=300)
    return [(int(m.group(1)), m.group(2)) for m in re.finditer(r"^(\d+) ((?:" + "|".join(FOLDERS) + r")/.+)$", o, re.M) if "/.thumbnails/" not in m.group(2)]

def room(folder):
    """(free bytes, biggest file it can hold)"""
    try: free = shutil.disk_usage(folder).free
    except OSError: return 0, 0
    fat = False
    if OS == "Linux": fat = run(["findmnt", "-no", "FSTYPE", "-T", folder])[1].strip() in ("vfat", "msdos")
    elif OS == "Darwin":
        at = re.search(r"%\s+(/.*)$", run(["df", "-P", folder])[1].strip())          # where that disk is opened
        fat = bool(at) and run(["mount"])[1].partition(f" on {at.group(1)} (")[2].startswith("msdos")
    elif OS == "Windows": fat = "FAT32" in run(["fsutil", "fsinfo", "volumeinfo", os.path.splitdrive(os.path.abspath(folder))[0] + "\\"])[1]
    return free, (4 << 30) - 1 if fat else 1 << 62

def backup(serial):
    """Photos and files, copied to the stick (or to this computer if they don't fit there). Returns the folder, or None."""
    say("  Copying photos and files off the phone first...")
    files = phone_files(serial)
    total = sum(n for n, _ in files); biggest = max((n for n, _ in files), default=0); name = re.sub(r"[^\w.-]", "_", serial)
    os.makedirs(HOME, exist_ok=True); base = os.path.join(HOME, "phone-backup"); free, limit = room(HOME)
    if free < total + (200 << 20) or biggest > limit:
        other = os.path.join(person_home(), "Unbrick phone backup"); f2, l2 = room(person_home())
        if f2 >= total + (2 << 30) and biggest <= l2: say("  They don't fit on the stick, so they go on this computer."); base = other
        elif free < total + (200 << 20):
            say(f"  !! There isn't enough room: {gb(total)} needed, {gb(free)} free on the stick and {gb(f2)} on this computer. Nothing was copied. Free some room here, then try again."); return None
    dest = os.path.join(base, name + "-" + time.strftime("%Y%m%d-%H%M%S")); os.makedirs(dest, exist_ok=True)
    if files: got, missed = copy_files(serial, files, total, dest, limit if base != os.path.join(person_home(), "Unbrick phone backup") else 1 << 62)
    else: got, missed = copy_folders(serial, dest)
    give_back(base)
    if not got:
        shutil.rmtree(dest, ignore_errors=True)
        say("  !! Nothing could be copied. Unlock the phone, keep its screen on and try again."); return None
    say(f"  {'Copied' if not missed else 'Copied only part of it:'} {got} to {dest}")
    if missed: say(f"  !! {missed} couldn't be copied. Don't erase the phone yet. The names are in {LOG}")
    say("  Contacts, messages and app data can't be copied this way. Google backup in the phone's Settings covers those.")
    return dest

def copy_files(serial, files, total, dest, limit):
    """Copies in small groups and checks every size, so one odd name or huge video can't stop the rest."""
    say(f"  {len(files)} files, {gb(total)}."); done = have = 0; told = time.monotonic(); groups, odd, bad, used = [], [], [], set()
    clean = lambda p: "/".join(re.sub(r'[<>:"|?*\\\x00-\x1f]', "_", x).rstrip(". ") or "_" for x in p.split("/"))
    for n, p in files:
        if n > limit: bad.append(p); continue
        c = clean(p); r, x = os.path.splitext(c); i = 1
        while c.lower() in used: i += 1; c = f"{r} ({i}){x}"
        used.add(c.lower())
        if c != p: odd.append((n, p, c))              # a name this disk can't hold (or already has): saved under a close one
        elif groups and os.path.dirname(groups[-1][-1][1]) == os.path.dirname(p) and len(groups[-1]) < 60: groups[-1].append((n, p, c))
        else: groups.append([(n, p, c)])
    def beat():
        nonlocal told
        if time.monotonic() - told >= 30: told = time.monotonic(); say(f"  Copied {gb(have)} of {gb(total)}...")
    for g in groups + [[x] for x in odd]:
        d = os.path.join(dest, *os.path.dirname(g[0][2]).split("/")); os.makedirs(d, exist_ok=True)
        to = os.path.join(dest, *g[0][2].split("/")) if len(g) == 1 else d + os.sep
        run_long([ADB, "-s", serial, "pull", "-a", *["/sdcard/" + p for _, p, _ in g], to], 3600, beat)
        for n, p, c in g:
            f = os.path.join(dest, *c.split("/"))
            if os.path.isfile(f) and os.path.getsize(f) == n: done += 1; have += n
            else: bad.append(p)
        if len(bad) >= 20 and not done: break         # the phone went away: don't try thousands more
        if len(bad) > 200 and adb(serial, "get-state")[0]: bad += ["(the phone was unplugged part way)"]; break
        beat()
    if bad: log("not copied:\n" + "\n".join(bad))
    missed = len(files) - done
    return (f"{done} file{'s' * (done != 1)}" if done else ""), (f"{missed} file{'s' * (missed != 1)}" if missed else "")

def copy_folders(serial, dest):
    """Older phones that can't list sizes: whole folders at a time."""
    got, missed = [], []
    for d in FOLDERS:
        if sh(serial, f"[ -d /sdcard/{d} ] && echo yes").strip() != "yes": continue
        rc, _ = run_long([ADB, "-s", serial, "pull", "-a", f"/sdcard/{d}", dest], 4 * 3600, lambda d=d: say(f"  Still copying {d}..."), 60)
        (missed if rc else got).append(d)
    return ", ".join(got), ", ".join(missed)

# ---------- 3 repair: the steps ----------
COMBOS = {
    "samsung": "turn it off, plug it into a computer, then hold Volume Up + Power until the logo shows (with a Home or Bixby button: hold that too)",
    "google": "turn it off, hold Volume Down + Power, pick 'Recovery mode' with the volume keys and press Power. At 'No command' hold Power and tap Volume Up",
    "xiaomi": "turn it off, then hold Volume Up + Power until the Mi logo shows",
    "oneplus": "turn it off, hold Volume Down + Power, then choose your language",
    "motorola": "turn it off, hold Volume Down + Power, pick 'Recovery mode' with the volume keys and press Power. At 'No command' hold Power and tap Volume Up",
}
ME = ("python" if OS == "Windows" else "python3") + f' "{os.path.abspath(__file__)}"'
def brand_of(p, phone):
    b = (p.get("ro.product.brand") or p.get("ro.product.manufacturer") or phone["info"].get("product", "")).lower()
    for k, alias in (("samsung", ()), ("google", ("pixel",)), ("xiaomi", ("redmi", "poco")), ("oneplus", ()), ("motorola", ("moto", "lenovo"))):
        if k in b or any(a in b for a in alias): return k
    return ""

def later_steps(p, phone, updates=()):
    """What to try after the next step, gentlest first."""
    brand = brand_of(p, phone); inside = phone["mode"] in ("recovery", "sideload"); n = 0
    def step(t):
        nonlocal n; n += 1; say(f"   {n}. {t}")
    say("  For later, if the next step below doesn't help. Go in this order; only the last one erases anything:")
    if not inside: step("Safe mode (starts without downloaded apps): hold Power, then touch and hold 'Power off' until 'Safe mode' shows. If the phone behaves there, an app is to blame.")
    if updates: step(f"Remove the app that changed last, {updates[0][1]} ({updates[0][0][:10]}). In a Terminal:  {ME} uninstall-recent")
    if not inside: step("Clear temporary files: " + (f"{COMBOS[brand]}." if brand else "open the phone's recovery menu ('Phone boot-loop rescue' has the buttons).") + " Then pick 'Wipe cache partition' if it's there.")
    step("Reinstall Android and keep your data: download the FULL update file (OTA) for your exact model from its maker, pick 'Apply update")
    say(f"      from ADB' in recovery, then in a Terminal:  {ME} sideload <file> --confirm SIDELOAD")
    step("'Wipe data/factory reset' in recovery ERASES the phone. It's also the only official way past a forgotten screen lock.")
    say("      Afterwards it asks for the Google account that was on it, and Unbrick can't skip that: check you know the password first.")

def fastboot_help(phone):
    rc, o = run([FASTBOOT, "-s", phone["serial"], "getvar", "unlocked"], 10, merge=True)
    say("  A phone stops here when Android is damaged, or when a button was held while it started.")
    if "unlocked: no" in o: say("  Its start-up lock is on, as it should be. Unbrick never unlocks it, because that erases the phone.")
    say("  If it comes back here every time: pick 'Recovery mode' instead. A Pixel can be reinstalled with Google's flash.android.com.")
    return "use the volume keys to pick 'Start' (or 'Reboot'), then press Power. If it starts, unplug it and use it as normal."

# ---------- undo state ----------
def load_state():
    try:
        with open(STATE) as f: return json.load(f)
    except (OSError, ValueError): return []
def save_state(s):
    os.makedirs(HOME, exist_ok=True)
    with open(STATE + ".new", "w") as f: json.dump(s, f, indent=1)
    os.replace(STATE + ".new", STATE)

def disable_app(serial, pkg):
    s = load_state(); s.append({"serial": serial, "action": "disable", "pkg": pkg, "time": time.time()}); save_state(s)
    rc, o = adb(serial, "shell", "pm", "disable-user", "--user", "0", pkg)
    if "disabled" in o: fixed(f"turned off {pkg}. Undo turns it back on."); return True
    s.pop(); save_state(s); say(f"  !! The phone did not allow turning off {pkg}."); return False

def uninstall_recent(serial, confirm):
    updates = recent_updates(serial)
    if not updates: raise Nope("No downloaded apps found on the phone.")
    pkg = updates[0][1]
    if confirm != pkg:
        raise Nope(f"The app that changed last is {pkg} ({updates[0][0][:10]}). Removing it also deletes what it keeps on the phone (its chats, saves and settings),\n"
                   f"  and Undo can only bring back the app itself. To remove it:  {ME} uninstall-recent --confirm {pkg}")
    dest = os.path.join(HOME, "phone-apps", f"{pkg}-{time.strftime('%Y%m%d-%H%M%S')}"); os.makedirs(dest, exist_ok=True)
    paths = re.findall(r"package:(\S+)", sh(serial, f"pm path {pkg}"))
    for i, ap in enumerate(paths):
        to = os.path.join(dest, f"{i:02d}-{os.path.basename(ap)}")
        rc, _ = run_long([ADB, "-s", serial, "pull", ap, to], 600, lambda: say("  Still saving a copy of the app..."))
        if rc or not os.path.isfile(to) or not os.path.getsize(to): raise Nope(f"Could not save a copy of {pkg} first, so it was not removed.")
    if not paths: raise Nope(f"Could not find {pkg}'s file to save, so it was not removed.")
    s = load_state(); s.append({"serial": serial, "action": "uninstall", "pkg": pkg, "apks": dest, "time": time.time()}); save_state(s)
    rc, o = adb(serial, "uninstall", pkg, t=60)
    if "Success" in o: fixed(f"removed {pkg}. The app is saved in {dest} and Undo reinstalls it, without its old settings.")
    elif f"package:{pkg}" in sh(serial, "pm list packages -3").split(): s.pop(); save_state(s); say(f"  !! The phone refused to remove {pkg}.")
    else: say(f"  !! The phone stopped answering, so Unbrick can't tell whether {pkg} was removed. If it's gone, Undo reinstalls it.")

def undo(serial):
    s = load_state()
    if not s: say("  Nothing to undo: Unbrick hasn't changed anything on a phone."); return
    if not ADB: raise Nope("The part that talks to Android phones (Google's adb) isn't on this stick or computer, so nothing was put back. " + GET_ADB)
    adb_server()
    last = s[-1]
    if serial and last["serial"] != serial: raise Nope(f"The last change was on phone {last['serial']}; connect that phone.")
    if last["action"] == "disable":
        o = adb(last["serial"], "shell", "pm", "enable", last["pkg"])[1]
        if "enabled" not in o: raise Nope(f"{last['pkg']} wasn't turned back on, because the phone didn't answer. Plug in the same phone, unlock it and try again.")
        fixed(f"turned {last['pkg']} back on.")
    else:
        apks = sorted(os.path.join(last["apks"], f) for f in os.listdir(last["apks"])) if os.path.isdir(last["apks"]) else []
        if not apks: raise Nope(f"The saved copy of {last['pkg']} isn't in {last['apks']} any more. Install the app from the phone's app shop instead.")
        say(f"  Putting {last['pkg']} back...")
        o = run_long([ADB, "-s", last["serial"], "install-multiple" if len(apks) > 1 else "install", "-r", *apks], 600, lambda: say("  Still installing..."))[1]
        if "Success" not in o: raise Nope(f"{last['pkg']} wasn't reinstalled. Plug in the same phone, unlock it and try again.")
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
    say("  Sending the update (up to 20 minutes). The phone checks that its maker signed it. Don't unplug it...")
    t0 = time.monotonic()
    rc, o = run_long([ADB, "-s", ph["serial"], "sideload", path], 3600, lambda: say(f"  Still sending, {int((time.monotonic() - t0) / 60)} minutes so far..."), 60)
    if rc == 0: say("  Update sent. If the phone's screen says it installed, pick 'Reboot system now'. If it shows an error, it refused the update.")
    elif "failed to read command" in o:      # adb ends this way on many phones even when the update worked
        say("  The phone ended the connection without saying how it went. Look at its screen: if there's no error, pick 'Reboot system now'.")
    elif re.search(r"not found|connection failed|no devices|closed|offline|took too long", o):
        say("  !! The connection to the phone broke. Plug it straight into the computer, pick 'Apply update from ADB' again and run this once more.")
    else: say("  !! The phone refused the update (wrong model, older than what's installed, or not signed by the maker).")

GET_ADB = ("In a Terminal:  sudo apt install adb fastboot" if OS == "Linux" and platform.machine().lower() not in ("x86_64", "amd64") else
           "Open Unbrick from its stick while this computer is online: it adds the missing part by itself in a few minutes.")

# ---------- main ----------
def doctor():
    phones, iphone, factory = connection(); nxt = ""
    if iphone: nxt = iphone_help(iphone)
    if len(phones) > 1: nxt = "unplug all but the phone you want to repair, then press Check again."      # never guess between phones
    elif phones: nxt = one_phone(phones[0])
    elif factory: nxt = "hold the phone's power button for 30 seconds to leave that mode, then try 'Phone boot-loop rescue'."
    elif not iphone:
        nxt = GET_ADB if not ADB else ("try another USB cable (many only charge) and unlock the phone. If it won't start at all, "
                                       "use 'Phone boot-loop rescue': it has the buttons for your phone.")
    say(f"Next step: {nxt}")

def one_phone(ph):
    """Everything about one phone. Returns the single best next step."""
    s, m = ph["serial"], ph["mode"]
    if m in ("fastboot", "fastbootd"): return fastboot_help(ph)
    if m == "rescue": return "open flash.android.com in Chrome on this computer. It is Google's own way to reinstall a Pixel."
    if m == "offline": return "unplug the phone, plug it into another USB port, and restart it if it still doesn't answer."
    if m == "no permissions":
        return "in a Terminal:  sudo apt install android-sdk-platform-tools-common  then unplug the phone and plug it back in."
    if m == "unauthorized":
        return ("unlock the phone, tap Allow on 'Allow USB debugging?', then press Check again. "
                "If its screen doesn't work, use 'Phone boot-loop rescue' instead.")
    if m in ("recovery", "sideload"):
        later_steps({}, ph); return "on the phone, pick 'Wipe cache partition' if it's there (it keeps your data), then 'Reboot system now'."
    if m != "device": return f"unplug the phone, plug it back in and press Check again (it answered '{m}')."
    p = props(s); maker = p.get("ro.product.manufacturer", "")
    say(f"  It's a {maker.title() if maker.islower() else maker} {p.get('ro.product.model', 'phone')}, Android {p.get('ro.build.version.release', '?')}.")
    crashers = evidence(s, p); updates = recent_updates(s)
    say("[3/3] Repair")
    if MODE != "auto":
        later_steps(p, ph, updates)
        if crashers: return f"press Fix. It copies your photos off first, then turns off {crashers[0]}, which keeps crashing. Undo turns it back on."
        return "no app you installed is the clear cause. If the phone still misbehaves, press Fix to copy your photos off, then try the steps above."
    backup(s)
    if not crashers:
        later_steps(p, ph, updates)
        return "restart the phone. No app you installed is the clear cause, so Unbrick changed nothing on it. If it still misbehaves, try the steps above."
    if not disable_app(s, crashers[0]): later_steps(p, ph, updates); return "restart the phone, then try the steps above."
    wait = int(os.environ.get("UNBRICK_RETEST_WAIT", "20")); say(f"  Watching for new crashes for {wait} seconds...")
    adb(s, "logcat", "-b", "crash", "-c"); time.sleep(wait); again = [a for a, _ in crashing_apps(s)]
    if again: say(f"  !! {again[0]} still crashes."); later_steps(p, ph, updates); return "restart the phone, then try the steps above."
    say("  No crashes since.")
    return f"restart the phone. If it stays on, update {crashers[0]} in the app shop, then press Undo to turn it back on."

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
            if not ADB: raise Nope("The part that talks to Android phones (Google's adb) isn't on this stick or computer. " + GET_ADB)
            ph = [p for p in find_phones() if p["mode"] == "device"]
            if not ph: raise Nope("Connect the phone, unlock it and allow USB debugging first.")
            if len(ph) > 1: raise Nope("More than one phone is plugged in. Unplug the others first.")
            uninstall_recent(ph[0]["serial"], confirm)
        elif cmd == "sideload": sideload(a[1] if len(a) > 1 else "", confirm)
        else: raise Nope("Use: phonereviver.py [scan|auto|undo|uninstall-recent --confirm PKG|sideload ZIP --confirm SIDELOAD]")
    except Nope as e: say(f"  {e}"); return 2
    except KeyboardInterrupt: say("  Stopped."); return 130
    except Exception:
        log(traceback.format_exc()); say(f"  Something unexpected went wrong; nothing more was changed. Details are in {LOG}"); return 1
    finally: give_back(HOME)
    return 0

if __name__ == "__main__": sys.exit(main())
