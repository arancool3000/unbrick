#!/usr/bin/env python3
"""Unbrick for Chromebooks (ChromeOS) and ChromeOS Flex. Runs on any computer (a Chromebook can't run Unbrick itself).

  python3 chromeos.py find "<model or the code on the recovery screen>"   which recovery image, and until when it gets updates
  python3 chromeos.py make "<model or code>" [--drive DEV] [--dir DIR]       download Google's official recovery image,
                                                                            check it, and write it to a separate USB stick
  python3 chromeos.py flex [--drive DEV]                                    the same for ChromeOS Flex (old PCs/Macs -> Chromebook)
  python3 chromeos.py guide                                                 what to do when a Chromebook won't start / misbehaves
Images come only from Google's own recovery list (the one Chromebook Recovery Utility uses) and are checked against
Google's SHA-1 before use. Writing needs a separate stick, usually 8 GB or more (16 GB for Flex): it's erased.
"""
import hashlib, http.client, json, os, platform, plistlib, re, shutil, subprocess, sys, time, types, urllib.request, zipfile

OS = platform.system()
LISTS = {"chromebook": "https://dl.google.com/dl/edgedl/chromeos/recovery/recovery2.json",
         "flex": "https://dl.google.com/dl/edgedl/chromeos/recovery/cloudready_recovery2.json"}
HERE = os.path.dirname(os.path.abspath(__file__)); STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)

def say(s=""): print(s, flush=True)
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")

def entries(kind):
    cache = os.path.join(STICK, "Tools", "ChromeOS", f"{kind}.json"); say("  Asking Google for its list of recovery images...")
    try: data = json.loads(urllib.request.urlopen(urllib.request.Request(LISTS[kind], headers={"User-Agent": "Unbrick"}), timeout=30).read())
    except (OSError, ValueError, http.client.HTTPException):      # ValueError: a hotel or cafe sign-in page came back instead
        try:
            with open(cache, "rb") as f: data = json.loads(f.read())
        except (OSError, ValueError): raise SystemExit("  Google's list couldn't be reached, and there's no copy on the stick yet.\nNext step: check the internet connection, then try again.")
        say("  (no internet: using the copy of Google's list saved on the stick)"); return data
    try:        # kept for when there's no internet; a stick that can't be written to is no reason to stop
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        with open(cache + ".new", "w") as f: json.dump(data, f)
        os.replace(cache + ".new", cache)
    except OSError: pass
    return data

def match(query):
    q = " ".join(query.upper().split()); out, exact, part = [], [], []
    for e in entries("chromebook"):
        hw = e.get("hwidmatch") or ""; names = [(e.get("name") or "").upper(), (e.get("model") or "").upper()]
        try: hit = bool(re.match(hw, q)) if hw else False
        except re.error: hit = False
        if hit or q in names: exact.append(e)
        elif any(q in n for n in names): out.append(e)
        elif len(q) >= 4 and any(x.startswith(q) for x in re.sub(r"[()^]", "", hw).upper().split("|")): part.append(e)      # only the first word of the code
    best = {}
    for e in sorted(exact or out or part, key=channel): best.setdefault((e["name"], e.get("hwidmatch")), e)
    return list({(e["name"], e["url"]): e for e in best.values()}.values())     # same name, different image: both are shown

def channel(e):
    """The normal (stable) image first, then the long-term ones; test versions (beta, dev) only if there's nothing else."""
    return {"STABLE": 0, "LTR": 1, "LTC": 2}.get((e.get("channel") or "").upper(), 3)

def describe(e):
    end = e.get("extended_support_date") or e.get("aue") or ""
    left = "Google's list doesn't say how long it gets updates"
    if end:
        try:
            months = (time.mktime(time.strptime(end, "%Y-%m-%d")) - time.time()) / (30.4 * 86400)
            left = f"gets updates until {end}" + (", which has passed (it still works)" if months < 0 else f" (about {int(months)} months left)" if months < 24 else f" (about {int(months / 12)} years left)")
        except ValueError: left = f"updates until {end}"
    name = e["name"] if len(e["name"]) <= 90 else e["name"][:87] + "..."
    say(f"  {name}: download {e['zipfilesize'] / 1e9:.1f} GB, {left}")

def stick_size(e): return next((n for n in (8, 16, 32, 64) if e["filesize"] <= n * 0.97e9), 128)     # sold as "16 GB", holds a little less

def mac_info(target):
    try: return plistlib.loads(subprocess.run(["diskutil", "info", "-plist", target], capture_output=True, timeout=60).stdout)
    except Exception: return {}

def big_enough(size, need):
    if size < need: raise SystemExit(f"  That stick is too small ({size / 1e9:.1f} GB; the image needs {need / 1e9:.1f} GB). Nothing was erased.")

def mac_disks(target):
    """The real disk(s) behind a folder or volume: an APFS volume names a made-up disk and lists the real ones apart."""
    i = mac_info(target)
    return {re.sub(r"(?<=\d)s\d+$", "", str(x)) for x in [i.get("ParentWholeDisk")] + [p.get("APFSPhysicalStore") for p in i.get("APFSPhysicalStores") or []] if x}

def safe_drive(dev, need=0):
    """A removable, non-system, non-Unbrick drive (Mac/Linux). Returns (its /dev name, the fast name to write to)."""
    if OS == "Darwin":
        info = mac_info(dev); name = str(info.get("DeviceIdentifier") or "")
        if not info.get("WholeDisk") or not name or info.get("VirtualOrPhysical") == "Virtual":
            raise SystemExit("  That isn't a whole drive. Give the stick's name as diskutil shows it, like /dev/disk4. Nothing was erased.")
        if name in mac_disks("/"): raise SystemExit("  That's the disk this Mac runs from. Nothing was erased.")
        if info.get("Internal", True) or not (info.get("Removable") or info.get("RemovableMedia") or info.get("Ejectable")):
            raise SystemExit("  That's an internal disk. Pick the separate USB stick. Nothing was erased.")
        if name in mac_disks(STICK): raise SystemExit("  That's the Unbrick stick itself. Use a separate stick. Nothing was erased.")
        big_enough(int(info.get("TotalSize") or info.get("Size") or 0), need)
        return "/dev/" + name, "/dev/r" + name
    if OS == "Linux":
        name = os.path.basename(dev)
        try:
            with open(f"/sys/block/{name}/removable") as f: removable = f.read().strip()
        except OSError: raise SystemExit("  That isn't a whole drive that is plugged in. Give the stick's name, like /dev/sdb. Nothing was erased.")
        if removable != "1": raise SystemExit("  That isn't a removable drive. Nothing was erased.")
        used = open_at(name); src = subprocess.run(["findmnt", "-no", "SOURCE", "--target", STICK], capture_output=True, text=True).stdout.strip()
        if any(os.path.realpath(STICK) == m or os.path.realpath(STICK).startswith(m + "/") for m in used if m != "/") or re.fullmatch(re.escape(name) + r"p?\d*", os.path.basename(src)):
            raise SystemExit("  That's the Unbrick stick itself. Use a separate stick. Nothing was erased.")
        root = subprocess.run(["findmnt", "-no", "SOURCE", "/"], capture_output=True, text=True).stdout
        if name in root or {"/", "/usr", "/boot", "/boot/efi", "/home", "/var", "[SWAP]"} & set(used): raise SystemExit("  That's the disk this computer runs from. Nothing was erased.")
        with open(f"/sys/block/{name}/size") as f: big_enough(int(f.read()) * 512, need)
        return "/dev/" + name, "/dev/" + name
    raise SystemExit("  On Windows, Google's free Chromebook Recovery Utility (a Chrome extension) writes the stick: " + UTILITY)

def open_at(name):
    """Where a drive, or anything on it at any depth, is open right now (Linux)."""
    o = subprocess.run(["lsblk", "-nro", "MOUNTPOINT", "/dev/" + name], capture_output=True, text=True).stdout
    return [re.sub(r"\\x([0-9a-f]{2})", lambda m: chr(int(m.group(1), 16)), x) for x in o.split("\n") if x.strip()]

UTILITY = "press its gear, choose 'Use local image' and pick that file."

def person_home():
    if os.environ.get("UNBRICK_HOME"): return os.environ["UNBRICK_HOME"]            # the app says whose computer this is
    return os.path.expanduser("~" + (os.environ.get("SUDO_USER") or "") if OS != "Windows" else "~")

def give_back(top):
    """What an administrator run puts in the person's own folder belongs to them."""
    home = os.path.abspath(person_home())
    if OS == "Windows" or os.geteuid() != 0 or not os.path.abspath(top).startswith(home + os.sep): return
    try:
        st = os.stat(home)
        for d, _, fs in os.walk(top):
            for p in [d] + [os.path.join(d, f) for f in fs]: os.lchown(p, st.st_uid, st.st_gid)
    except OSError: pass

def folder_for(e):
    """The stick, unless the image is one file too big for it: a FAT32 stick can't hold 4 GB, and most images are bigger."""
    d = os.path.join(STICK, "Tools", "ChromeOS"); img = os.path.join(d, e["file"])
    if e["filesize"] < (4 << 30) - 1 or os.path.isfile(img) and os.path.getsize(img) == e["filesize"]: return d
    d = os.path.join(person_home(), "Downloads", "Unbrick-ChromeOS"); say(f"  The image is too big for a normal stick, so it's kept on this computer: {d}")
    return d

def download(e, folder):
    try: return fetch(e, folder)
    except (OSError, EOFError, KeyError, zipfile.BadZipFile, http.client.HTTPException) as x:
        for f in (os.path.basename(e["url"]) + ".part", os.path.basename(e["url"]), e["file"] + ".part", e["file"]):   # half-made copies only
            try: os.remove(os.path.join(folder, f))
            except OSError: pass
        why = "the disk is full, or can't hold a file this big" if getattr(x, "errno", None) in (27, 28) else "the internet connection may have dropped"
        raise SystemExit(f"  The image couldn't be downloaded and unpacked ({why}). No stick was touched.\nNext step: check that, then try again.")

def copy(a, b, total, word):
    """Copies a to b and says how far it is, at most every 20 seconds."""
    done, told = 0, time.monotonic()
    while True:
        x = a.read(4 << 20)
        if not x: return done
        left = memoryview(x)
        while len(left): left = left[b.write(left) or 0:]        # a drive may take less than it was given
        done += len(x)
        if time.monotonic() - told >= 20: told = time.monotonic(); say(f"  {word} {done * 100 // max(total, 1)}% ({done / 1e9:.1f} of {total / 1e9:.1f} GB)...")

def fetch(e, folder):
    os.makedirs(folder, exist_ok=True)
    z = os.path.join(folder, os.path.basename(e["url"])); img = os.path.join(folder, e["file"])
    if not (os.path.isfile(img) and os.path.getsize(img) == e["filesize"]):
        need = e["zipfilesize"] + e["filesize"] + (500 << 20); free = shutil.disk_usage(folder).free
        if free < need: raise SystemExit(f"  Not enough room in {folder}: {need / 1e9:.1f} GB needed, {free / 1e9:.1f} GB free.\nNext step: free some room and try again, or choose another folder with --dir.")
        say(f"  Downloading Google's official image ({e['zipfilesize'] / 1e9:.1f} GB)...")
        with urllib.request.urlopen(e["url"], timeout=60) as r, open(z + ".part", "wb") as f: copy(r, f, e["zipfilesize"], "Downloaded")
        if os.path.getsize(z + ".part") != e["zipfilesize"]: raise OSError("cut short")
        os.replace(z + ".part", z); say("  Unpacking it...")
        with zipfile.ZipFile(z) as zf, zf.open(e["file"]) as a, open(img + ".part", "wb") as b: copy(a, b, e["filesize"], "Unpacked")
        os.replace(img + ".part", img); os.remove(z)
    say("  Checking it matches Google's fingerprint (SHA-1)...")
    h = hashlib.sha1()
    with open(img, "rb") as f: copy(f, types.SimpleNamespace(write=lambda x: h.update(x) or len(x)), e["filesize"], "Checked")
    if h.hexdigest() != e["sha1"]: os.remove(img); raise SystemExit("  The download doesn't match Google's fingerprint, so it was deleted.\nNext step: try again.")
    give_back(folder); fixed("the recovery image is here and matches Google's fingerprint."); return img

def write(img, dev, typed):
    dev, raw = safe_drive(dev, os.path.getsize(img)); size = os.path.getsize(img)
    if typed != os.path.basename(dev): raise SystemExit(f"  To erase {dev}, type its name ({os.path.basename(dev)}) as --confirm.")
    if OS == "Darwin": shut = subprocess.run(["diskutil", "unmountDisk", dev], capture_output=True).returncode == 0
    else:
        for m in reversed(open_at(os.path.basename(dev))): subprocess.run(["umount", m], capture_output=True)
        shut = not open_at(os.path.basename(dev))
    if not shut: raise SystemExit("  The stick is in use. Close any windows and programs that show its files, then try again. Nothing was erased.")
    say(f"  Erasing {dev} and writing {size / 1e9:.1f} GB to it. Don't unplug it...")
    try:
        with open(img, "rb") as a, open(raw, "r+b", buffering=0) as b: copy(a, b, size, "Written"); wait_written(b)
    except PermissionError: raise SystemExit("  Writing needs administrator rights. Run Unbrick as administrator and try again. Nothing was erased.")
    except OSError: raise SystemExit("  Writing stopped part way (the stick may be failing, locked or unplugged). It can't be used yet: try again, or use another stick.")
    if OS == "Linux": subprocess.run(["blockdev", "--flushbufs", dev], capture_output=True)   # read the stick, not the memory copy
    say("  Reading it back to check every byte...")
    if not same(img, raw): raise SystemExit("  The stick doesn't hold what was written to it (it may be failing or fake). Don't use it: try another stick.")
    fixed(f"the recovery stick is ready ({dev}).")
    say("Next step: start the Chromebook in recovery mode (hold Esc + Refresh, press Power) and plug the stick in. For ChromeOS Flex, start the old computer from it.")

def wait_written(f):
    try: os.fsync(f.fileno())           # a Mac's raw disks have nothing to flush and may refuse
    except OSError:
        if OS != "Darwin": raise

def same(img, raw):
    try:
        with open(img, "rb") as a, open(raw, "rb") as b:
            def check(x):
                if b.read(len(x)) != x: raise OSError("differs")
                return len(x)
            copy(a, types.SimpleNamespace(write=check), os.path.getsize(img), "Checked"); return True
    except OSError: return False

def guide():
    for t in ("Won't start, or says 'ChromeOS is missing or damaged':",
              "  1. Hold Esc + Refresh (the round arrow) and press Power. Tablets: hold both volume buttons and Power for 10 seconds.",
              "     Chromeboxes: push a paper clip into the small recovery hole while switching on.",
              "  2. Type the code from the bottom of that screen into Unbrick's box and press Fix. It says how big a spare stick you need.",
              "  3. Plug that stick into the Chromebook at the same screen. This erases the Chromebook: Google Drive is safe, 'Downloads' isn't.",
              "Slow, odd or won't sign in: at the sign-in screen press Ctrl + Alt + Shift + R (Powerwash). It erases the Chromebook too.",
              "Linux apps broken: restart it. Still broken: search Settings for Linux, make a backup there, then remove Linux and set it up again.",
              "Updates have ended: it still works, but don't use it for banking or anything private.",
              "An old PC or Mac that's too slow can become a Chromebook: type  ChromeOS Flex  in the box and press Fix. Installing it erases that computer.",
              "Next step: type the model or the code from the recovery screen in the box, and press Check."):
        say(t)

def main(a):
    if not a or a[0] in ("-h", "--help", "help"): say(__doc__); return 0
    cmd = a[0]; opt = lambda k, d=None: a[a.index(k) + 1] if k in a and a.index(k) + 1 < len(a) else d
    if cmd == "guide": guide(); return 0
    if cmd in ("find", "make") and len(a) > 1 and " ".join(a[1].lower().split()) in ("chromeos flex", "chrome os flex"):
        if cmd == "make": cmd = "flex"
        else: e = min(entries("flex"), key=channel); describe(e); say(f"Next step: press Fix to download it. You need a spare stick of {stick_size(e)} GB or more, which will be erased."); return 0
    if cmd in ("find", "make"):
        if len(a) < 2: say("  Give the model name or the code shown on the recovery screen."); return 2
        hits = match(a[1])
        if not hits: say("  No Chromebook in Google's list matches that.\nNext step: type the code shown at the bottom of its recovery screen, like KRANE-ZDKS, or the model name printed underneath."); return 1
        one = len({e["url"] for e in hits}) == 1
        say("  Found it in Google's official list:" if len(hits) == 1 else f"  {len(hits)} models match" + (", and the first 8 are:" if len(hits) > 8 else ":"))
        for e in hits[:8]: describe(e)
        if not one: say("Next step: type more of the model name, or the whole code from the recovery screen, so only one is left."); return 0 if cmd == "find" else 1
        if cmd == "find":
            say("Next step: if the Chromebook says 'ChromeOS is missing or damaged', press Fix to download its recovery image. "
                f"You need a spare stick of {stick_size(hits[0])} GB or more."); return 0
        e = hits[0]; img = download(e, opt("--dir") or folder_for(e))
    elif cmd == "flex":
        e = min(entries("flex"), key=channel); describe(e); img = download(e, opt("--dir") or folder_for(e))
    else: say("  Commands: find, make, flex, guide."); return 2
    if opt("--drive"): write(img, opt("--drive"), opt("--confirm", ""))
    else:
        say(f"  Saved as {img}")
        say(f"Next step: get a spare stick of {stick_size(e)} GB or more (it will be erased). In Chrome, open Google's free Chromebook Recovery Utility, {UTILITY}")
    return 0

if __name__ == "__main__":
    try: sys.exit(main(sys.argv[1:]))
    except SystemExit as e:
        if isinstance(e.code, str): say(e.code); sys.exit(1)
        raise
    except KeyboardInterrupt: say("  Stopped."); sys.exit(130)
    except Exception: say("  The Chromebook tool hit something unexpected and stopped."); sys.exit(2)
