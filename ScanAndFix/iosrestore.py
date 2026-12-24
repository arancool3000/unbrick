#!/usr/bin/env python3
"""Unbrick: update or restore an iPhone/iPad that won't start, WITHOUT a Mac (Linux, Unbrick's rescue system, or Windows).

Uses idevicerestore (open source, libimobiledevice), which speaks Apple's own restore protocol and gets the software
from Apple; Apple's servers must approve every install, so only genuine, signed iOS versions can go on. It never
bypasses Activation Lock or a passcode: after an erase the phone still asks for its owner's Apple Account.
  python3 iosrestore.py              find the iPhone/iPad and explain its state
  MODE=auto python3 iosrestore.py update     reinstall the latest iOS KEEPING data (try this first)
  python3 iosrestore.py erase --confirm ERASE    erase and reinstall (last resort; data not in iCloud is lost)
Both need about 20 GB free for Apple's download: --dir <folder> says where, if your own Downloads folder is too full.
"""
import glob, os, platform, queue, re, shutil, subprocess, sys, threading, time

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
HERE = os.path.dirname(os.path.abspath(__file__)); STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
NEED = int(os.environ.get("UNBRICK_IOS_ROOM") or 20 * 10 ** 9)      # (tests set it) Apple's download is about 10 GB, and older versions are unpacked next to it
def say(s=""): print(s, flush=True)
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
def run(c, t=60):
    try: return subprocess.run(c, capture_output=True, text=True, timeout=t, errors="replace")
    except Exception: return subprocess.CompletedProcess(c, 1, "", "")

RECOVERY = "in recovery mode (its screen shows a cable and a computer)"; NORMAL = "switched on and running"
MODES = {"1280": RECOVERY, "1281": RECOVERY, "1282": RECOVERY, "1283": RECOVERY, "1227": "in DFU mode, the deepest repair mode (its screen stays black)"}
BUTTONS = ("   iPhone 8 or later: press Volume Up, press Volume Down, then hold the Side button until a cable and computer show.",
           "   iPhone 7: hold Side + Volume Down. Older ones, and iPads with a Home button: hold Home + the top or side button.")

COUNT = 0   # how many iPhones/iPads are connected (idevicerestore would pick one by itself)
def usb_linux():
    if shutil.which("lsusb"): return run(["lsusb"]).stdout
    out = ""
    for d in glob.glob("/sys/bus/usb/devices/*/idVendor"):   # no lsusb here: read the same numbers from Linux itself
        try: out += open(d).read().strip() + ":" + open(d[:-len("idVendor")] + "idProduct").read().strip() + "\n"
        except OSError: pass
    return out

def find():
    global COUNT
    if OS == "Linux":
        out = usb_linux(); COUNT = out.count("05ac:12")
        for pid, label in MODES.items():
            if f"05ac:{pid}" in out: return label
        if "05ac:12" in out: return NORMAL
    elif OS == "Darwin":
        out = run(["ioreg", "-p", "IOUSB", "-l", "-w0"]).stdout
        for pid, label in MODES.items():
            if re.search(rf'"idProduct" = {int(pid, 16)}\b', out): return label
        if "iPhone" in out or "iPad" in out: return NORMAL
    elif OS == "Windows":
        out = run(["powershell", "-NoProfile", "-Command", "Get-PnpDevice -PresentOnly | Where-Object InstanceId -match 'VID_05AC' | ForEach-Object InstanceId"]).stdout
        for pid, label in MODES.items():
            if f"PID_{pid}" in out.upper(): return label
        if "PID_12" in out.upper(): return NORMAL   # not every Apple gadget: keyboards are PID_02xx
    return None

def free(folder):
    while not os.path.isdir(folder): folder = os.path.dirname(folder)
    return shutil.disk_usage(folder).free

def work_folder(asked):
    """Where Apple's 10 GB go. Left alone, idevicerestore puts them in the current folder: the stick, which usually can't hold them."""
    home = os.environ.get("UNBRICK_HOME") or os.path.expanduser("~")
    places = [asked] if asked else [os.path.join(home, "Downloads"), os.path.join(STICK, "Recovered")]
    for p in places:
        fat = OS == "Linux" and run(["findmnt", "-no", "FSTYPE", "-T", p if os.path.isdir(p) else os.path.dirname(p)]).stdout.strip() in ("vfat", "msdos")
        if free(p) >= NEED and not fat: return os.path.join(p, "Unbrick iPhone software")
    say(f"  Apple's software for the phone needs about {NEED // 10 ** 9} GB of room, and there's only {free(places[0]) / 1e9:.0f} GB free in {places[0]}. Nothing was changed.")
    say("Next step: free some room and press Fix again, or plug in a big USB drive and add  --dir <its folder>  in a Terminal.")
    return None

STEPS = ((r"Downloading .*firmware", "Downloading the phone's software from Apple (about 10 GB)", "downloading"), (r"Verifying", "Checking the download", "checking"),
         (r"Extracting filesystem", "Unpacking it", "unpacking"), (r"restore mode|Sending .*(Filesystem|OS)", "Installing it on the phone. Don't unplug it", "installing"))

def restore(args, folder):
    """Runs idevicerestore and turns its hundreds of technical lines into a few plain ones. Returns (exit code, its last complaint)."""
    q = queue.Queue(); why = ""; now = "getting ready"; pct = ""; told = time.monotonic(); pending = b""; seen = set()
    p = subprocess.Popen(args, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    def read():
        for chunk in iter(lambda: p.stdout.read1(65536), b""): q.put(chunk)
        q.put(None)
    threading.Thread(target=read, daemon=True).start()
    while True:
        try: chunk = q.get(timeout=5)
        except queue.Empty: chunk = b""
        if chunk is None: break
        *lines, pending = re.split(rb"[\r\n]", pending + chunk)
        for ln in (x.decode("utf-8", "replace") for x in lines):
            for pat, text, short in STEPS:
                if short not in seen and re.search(pat, ln): seen.add(short); now = short; pct = ""; told = time.monotonic(); say(f"  {text}...")
            m = re.search(r"(\d+)(\.\d+)?%", ln); pct = f", {m.group(1)}%" if m else pct
            if re.search(r"\bERROR\b|Unable to|Could not", ln): why = ln.strip()[:200]
        if time.monotonic() - told > 60: told = time.monotonic(); say(f"  Still {now}{pct}...")
    return p.wait(), why

def give_back(top):
    """What an administrator run leaves in the person's own folder belongs to them."""
    if OS == "Windows" or os.geteuid() != 0: return
    try:
        st = os.stat(os.path.dirname(top))
        for d, _, fs in os.walk(top):
            for f in [d] + [os.path.join(d, x) for x in fs]: os.lchown(f, st.st_uid, st.st_gid)
    except OSError: pass

def main(a):
    asked = ""
    if "--dir" in a: i = a.index("--dir"); asked = os.path.abspath(os.path.expanduser(a[i + 1])) if i + 1 < len(a) else ""; a = a[:i] + a[i + 2:]
    cmd = a[0] if a else ("update" if MODE == "auto" else "check")
    if cmd not in ("check", "update", "erase"):
        say("  Nothing was changed. Use: iosrestore.py, iosrestore.py update, or iosrestore.py erase --confirm ERASE"); return 2
    if cmd == "update" and os.environ.get("MODE", "").lower() == "scan": cmd = "check"   # looking only
    say("Looking for an iPhone or iPad on the USB ports...")
    state = find()
    if not state:
        say("  None answered. A phone that won't start still answers in recovery mode, which erases nothing by itself:")
        for b in BUTTONS: say(b)
        say("Next step: connect it with a cable that carries data, put it in recovery mode, then press Check again."); return 1
    say(f"  Found one. It is {state}.")
    tool = shutil.which("idevicerestore")
    if not tool:
        if OS in ("Darwin", "Windows") and "DFU" in state:
            say("  In DFU mode the computer usually only offers Restore, which erases the phone, so go to recovery mode first:")
            for b in BUTTONS: say(b)
            say("Next step: do that, then press Check again. In recovery mode the computer offers Update, which keeps your data."); return 0
        if OS == "Darwin": say("Next step: open Finder, click the iPhone in the list on the left and choose Update. It keeps your data. Restore erases everything."); return 0
        if OS == "Windows": say("Next step: open Apple's free 'Apple Devices' app (Microsoft Store), click the iPhone and choose Update. It keeps your data. Restore erases everything."); return 0
        say("  The program that repairs iPhones (idevicerestore) isn't on this computer. Unbrick's rescue system has it built in.")
        say("Next step: in a Terminal:  sudo apt install idevicerestore usbmuxd  then press Fix again."); return 1
    if COUNT > 1: say(f"Next step: {COUNT} iPhones or iPads are connected. Unplug all but the one to repair, then try again. Nothing was changed."); return 1
    if state == NORMAL and cmd != "erase":        # a phone that works needs no reinstall, and only in this mode is a step back from a beta silent
        say("  If it keeps restarting or crashing, put it in recovery mode first. That erases nothing by itself:")
        for b in BUTTONS: say(b)
        say("Next step: if the phone works, there's nothing to do. If not, put it in recovery mode, then press Fix. Nothing was changed."); return 0
    if cmd == "check":
        say("  Update reinstalls iOS and keeps your photos and apps. If the phone had a beta (test) version of iOS, ask Apple first:")
        say("  going back from a beta can lose your data. Erasing is only for when Update fails:  iosrestore.py erase --confirm ERASE")
        say("Next step: press Fix to run the Update. It downloads about 10 GB from Apple, so allow an hour or two."); return 0
    if cmd == "erase" and (len(a) < 3 or a[1:3] != ["--confirm", "ERASE"]):
        say("  Erasing removes everything on the phone that isn't in iCloud or a backup. Nothing was changed.")
        say("Next step: only if Update failed, and only if you can lose what's on it:  iosrestore.py erase --confirm ERASE"); return 1
    folder = work_folder(asked)
    if not folder: return 1
    os.makedirs(folder, exist_ok=True)
    args = [tool, "--latest", "--cache-path", folder]
    say("  ERASING everything on it, then installing a fresh iOS." if cmd == "erase" else "  Reinstalling iOS. Your photos and apps stay.")
    say("  Keep the cable in until this ends. It downloads about 10 GB first, so it can take an hour or two.")
    if cmd == "erase" and sys.stdin.isatty() and sys.stdout.isatty(): rc, why = subprocess.call(args + ["--erase"], cwd=folder), ""   # in a terminal idevicerestore asks once more itself
    else: rc, why = restore(args + (["--erase"] if cmd == "erase" else []), folder)
    if rc == 0:
        shutil.rmtree(folder, ignore_errors=True); fixed("iOS was reinstalled. The phone restarts by itself, which can take 15 minutes.")
        say("Next step: " + ("set the phone up with the Apple Account that was on it, and put your data back from iCloud or a backup." if cmd == "erase" else
                             "wait for the Lock Screen, unlock the phone and check your photos are there.")); return 0
    give_back(folder)
    say("  !! It didn't finish" + (f". The repair program said: {why}" if why else ".") + f"\n  What was downloaded is kept in {folder}, so another try is quicker.")
    say("Next step: put the phone in recovery mode again and press Fix once more. If it fails twice, use another cable, then ask Apple (support.apple.com/118106)."); return 1

if __name__ == "__main__":
    try: sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt: say("  Stopped."); sys.exit(130)
    except Exception: say("  The iPhone tool hit something unexpected and stopped."); sys.exit(2)
