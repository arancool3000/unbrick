#!/usr/bin/env python3
"""Unbrick for Chromebooks (ChromeOS) and ChromeOS Flex. Runs on any computer (a Chromebook can't run Unbrick itself).

  python3 chromeos.py find "<model or the code on the recovery screen>"   which recovery image, and until when it gets updates
  python3 chromeos.py make "<model or code>" [--drive DEV] [--dir DIR]       download Google's official recovery image,
                                                                            check it, and write it to a separate USB stick
  python3 chromeos.py flex [--drive DEV]                                    the same for ChromeOS Flex (old PCs/Macs -> Chromebook)
  python3 chromeos.py guide                                                 what to do when a Chromebook won't start / misbehaves
Images come only from Google's own recovery list (the one Chromebook Recovery Utility uses) and are checked against
Google's SHA-1 before use. Writing needs a separate stick of at least 8 GB (16 GB for Flex): it's erased.
"""
import hashlib, json, os, platform, re, shutil, subprocess, sys, time, urllib.request, zipfile

OS = platform.system()
LISTS = {"chromebook": "https://dl.google.com/dl/edgedl/chromeos/recovery/recovery2.json",
         "flex": "https://dl.google.com/dl/edgedl/chromeos/recovery/cloudready_recovery2.json"}
HERE = os.path.dirname(os.path.abspath(__file__)); STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)

def say(s=""): print(s, flush=True)
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")

def entries(kind):
    cache = os.path.join(STICK, "Tools", "ChromeOS", f"{kind}.json")
    try:
        data = urllib.request.urlopen(urllib.request.Request(LISTS[kind], headers={"User-Agent": "Unbrick"}), timeout=30).read()
        os.makedirs(os.path.dirname(cache), exist_ok=True); open(cache, "wb").write(data)
    except Exception:
        if not os.path.isfile(cache): raise SystemExit("  No internet, and no saved copy of Google's recovery list on the stick yet.")
        say("  (no internet: using the copy of Google's list saved on the stick)"); data = open(cache, "rb").read()
    return json.loads(data)

def match(query):
    q = query.strip().upper(); out = []
    for e in entries("chromebook"):
        hw = e.get("hwidmatch") or ""
        try: hit = bool(re.match(hw, q)) if hw else False
        except re.error: hit = False
        if hit or q in (e.get("name") or "").upper() or q in (e.get("model") or "").upper():
            out.append(e)
    best = {}
    for e in out: best.setdefault(e["name"], e)       # the list is newest first
    return list(best.values())

def describe(e):
    end = e.get("extended_support_date") or e.get("aue") or ""
    left = ""
    if end:
        try:
            months = (time.mktime(time.strptime(end, "%Y-%m-%d")) - time.time()) / (30.4 * 86400)
            left = f"gets updates until {end}" + (" (updates have ended: it still works; see 'guide')" if months < 0 else f" (~{int(months)} months left)")
        except ValueError: left = f"updates until {end}"
    say(f"  {e['name']}  ({e.get('manufacturer','')}) ChromeOS {e['version']}, download {e['zipfilesize'] >> 20} MB; {left}")

def safe_drive(dev):
    """A removable, non-system, non-Unbrick drive (Mac/Linux). Returns its raw path."""
    if OS == "Darwin":
        info = subprocess.run(["diskutil", "info", dev], capture_output=True, text=True).stdout
        if "Internal:                  Yes" in info or "Removable Media:           Fixed" in info and "External" not in info:
            raise SystemExit("  That's an internal disk. Pick the separate USB stick.")
        if re.search(r"Volume Name:\s+Unbrick", info): raise SystemExit("  That's the Unbrick stick itself. Use a separate stick.")
        return dev.replace("/dev/disk", "/dev/rdisk")
    if OS == "Linux":
        name = os.path.basename(dev)
        if open(f"/sys/block/{name}/removable").read().strip() != "1": raise SystemExit("  That isn't a removable drive.")
        root = subprocess.run(["findmnt", "-no", "SOURCE", "/"], capture_output=True, text=True).stdout
        if name in root: raise SystemExit("  That's the disk this computer runs from.")
        return dev
    raise SystemExit("  On Windows, use Google's Chromebook Recovery Utility (Chrome extension) with the image Unbrick downloaded.")

def download(e, folder):
    os.makedirs(folder, exist_ok=True)
    z = os.path.join(folder, os.path.basename(e["url"])); img = os.path.join(folder, e["file"])
    if not (os.path.isfile(img) and os.path.getsize(img) == e["filesize"]):
        say(f"  Downloading Google's official image ({e['zipfilesize'] >> 20} MB)...")
        with urllib.request.urlopen(e["url"], timeout=60) as r, open(z + ".part", "wb") as f: shutil.copyfileobj(r, f, 1 << 20)
        os.replace(z + ".part", z)
        with zipfile.ZipFile(z) as zf: zf.extract(e["file"], folder)
        os.remove(z)
    say("  Checking it matches Google's fingerprint (SHA-1)...")
    h = hashlib.sha1()
    with open(img, "rb") as f:
        for b in iter(lambda: f.read(8 << 20), b""): h.update(b)
    if h.hexdigest() != e["sha1"]: os.remove(img); raise SystemExit("  The download doesn't match Google's fingerprint: deleted. Try again.")
    fixed("image downloaded and verified against Google's fingerprint"); return img

def write(img, dev, typed):
    raw = safe_drive(dev)
    if typed != os.path.basename(dev): raise SystemExit(f"  To erase {dev}, type its name ({os.path.basename(dev)}) as --confirm.")
    if OS == "Darwin": subprocess.run(["diskutil", "unmountDisk", dev], capture_output=True)
    else: subprocess.run(["sh", "-c", f"umount {dev}?* 2>/dev/null"], capture_output=True)
    say(f"  Writing to {dev} (several minutes)...")
    r = subprocess.run(["dd", f"if={img}", f"of={raw}", "bs=4m" if OS == "Darwin" else "bs=4M"], capture_output=True, text=True)
    if r.returncode: raise SystemExit("  Writing failed (it needs administrator rights). Run Unbrick as administrator and try again.")
    subprocess.run(["sync"]); fixed(f"recovery stick ready on {dev}")

def guide():
    for t in ("Chromebook won't start or says 'ChromeOS is missing or damaged':",
              "  1. Enter Recovery: hold Esc + Refresh (the circular-arrow key) and press Power. Tablets/convertibles: hold",
              "     Volume Up + Volume Down + Power for 10 s. Chromeboxes: a paper clip in the recovery hole while powering on.",
              "  2. The screen shows a model code. Run:  chromeos.py make \"<that code>\" --drive <stick>  on any computer.",
              "  3. Plug that stick into the Chromebook at the recovery screen. Recovery erases the Chromebook; files in Google",
              "     Drive are safe, files only in 'Downloads' are not (copy them first if it still starts).",
              "Slow, buggy, or won't sign in: Powerwash (factory reset) at the sign-in screen with Ctrl+Alt+Shift+R.",
              "Linux apps (Crostini) broken: in the browser press Ctrl+Alt+T for crosh, then:  vmc stop termina ;",
              "  vmc start termina ; exit ; then reopen Terminal. Still broken: Settings > Developers > Linux > remove and",
              "  restore from a backup (Settings > Developers > Linux > Backup & restore).",
              "Updates ended (past its update date): it still works, but switch to ChromeOS Flex only on a PC/Mac; on a",
              "  Chromebook, keep using it for low-risk browsing or install a Linux system via the developer firmware tools",
              "  the maker documents. 'chromeos.py find' shows each model's update end date.",
              "Old PC or Mac too slow for its own system: ChromeOS Flex (free from Google) turns it into a Chromebook:",
              "  chromeos.py flex --drive <stick> , then start the old computer from that stick and choose 'Install'."):
        say(t)

def main(a):
    if not a or a[0] in ("-h", "--help", "help"): say(__doc__); return 0
    cmd = a[0]; opt = lambda k, d=None: a[a.index(k) + 1] if k in a and a.index(k) + 1 < len(a) else d
    if cmd == "guide": guide(); return 0
    if cmd in ("find", "make"):
        if len(a) < 2: say("  Give the model name or the code shown on the recovery screen."); return 2
        hits = match(a[1])
        if not hits: say("  No Chromebook in Google's list matches that. Check the code on the recovery screen."); return 1
        say(f"  {len(hits)} match(es) in Google's official list:"); [describe(e) for e in hits[:10]]
        if cmd == "find": return 0
        if len(hits) > 1: say("  More than one model matches: use the exact code from the recovery screen."); return 1
        img = download(hits[0], opt("--dir", os.path.join(STICK, "Tools", "ChromeOS")))
    elif cmd == "flex":
        e = entries("flex")[0]; describe(e); img = download(e, opt("--dir", os.path.join(STICK, "Tools", "ChromeOS")))
    else: say("  Commands: find, make, flex, guide."); return 2
    if opt("--drive"): write(img, opt("--drive"), opt("--confirm", ""))
    else: say(f"  Image saved: {img}. Add --drive <stick> --confirm <name> to write it, or use Chromebook Recovery Utility.")
    return 0

if __name__ == "__main__":
    try: sys.exit(main(sys.argv[1:]))
    except SystemExit as e:
        if isinstance(e.code, str): say(e.code); sys.exit(1)
        raise
    except Exception: say("  The Chromebook tool hit something unexpected and stopped."); sys.exit(2)
