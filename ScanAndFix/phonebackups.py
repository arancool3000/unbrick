#!/usr/bin/env python3
"""Unbrick phone backups: find the phone backups already on this computer and get the photos back out. Mac, Windows, Linux.

  1 find      look in the places iPhone/iPad backups (Finder, iTunes, Apple Devices) and Android backups
              (adb .ab files, Google Takeout zips, Samsung Smart Switch folders) are kept
  2 list      for each one: which phone, when, how big, and whether it is locked with a backup password
  3 photos    for unlocked iPhone backups: count the camera-roll photos and videos inside
  4 extract   (MODE=auto) copy those photos and videos out, with their real names and dates, into a folder
MODE=scan only explains. MODE=auto copies photos out; the backup itself is never changed.
"undo" moves the last copied-out folder to Unbrick's quarantine (nothing is deleted).
Encrypted backups need the owner's own backup password; Unbrick does not try to break it.
Usage: phonebackups.py [undo] [--root DIR ...] [--out DIR]
"""
import os, sys, re, glob, time, json, shutil, sqlite3, plistlib, platform, traceback, zipfile, pathlib

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPORTS = os.path.join(STICK, "Reports"); LOG = os.path.join(REPORTS, "details", "phonebackups.log")
STATE = os.path.join(REPORTS, "details", "phonebackups-last.json")
MEDIA_EXT = {".jpg", ".jpeg", ".heic", ".heif", ".png", ".gif", ".mov", ".mp4", ".m4v", ".dng", ".aae", ".webp", ".3gp"}

for _s in (sys.stdout, sys.stderr):   # a name the console can't show must not stop the job half-way
    try: _s.reconfigure(errors="replace")
    except Exception: pass
def say(s=""): print(s, flush=True)
def log(s):
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8", errors="replace") as f: f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + s + "\n")
    except OSError: pass
def human(n):
    for u in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB": return f"{n:.0f} {u}" if u == "bytes" else f"{n:.1f} {u}"
        n /= 1024.0
def dirsize(p):
    t = 0
    for d, _, fs in os.walk(p):
        for f in fs:
            try: t += os.path.getsize(os.path.join(d, f))
            except OSError: pass
    return t

def home_dirs():
    if OS == "Windows":
        base = os.path.join(os.environ.get("SystemDrive", "C:") + "\\", "Users")
    elif OS == "Darwin": base = "/Users"
    else: base = "/home"
    hs = [h for h in glob.glob(os.path.join(base, "*")) if os.path.isdir(h)]
    me = os.path.expanduser("~")
    return list(dict.fromkeys([me] + hs + (["/root"] if OS == "Linux" else [])))

def ios_roots(homes):
    r = []
    for h in homes:
        r += [os.path.join(h, "Library", "Application Support", "MobileSync", "Backup"),          # Mac Finder/iTunes
              os.path.join(h, "AppData", "Roaming", "Apple Computer", "MobileSync", "Backup"),     # iTunes for Windows
              os.path.join(h, "Apple", "MobileSync", "Backup")]                                    # Apple Devices / Store iTunes
        r += glob.glob(os.path.join(h, "AppData", "Local", "Packages", "AppleInc.*", "LocalCache", "Roaming", "Apple Computer", "MobileSync", "Backup"))
    return [p for p in dict.fromkeys(r) if os.path.isdir(p)]

def find_ios(roots):
    out = []
    for root in roots:
        try: os.listdir(root)
        except OSError as e:      # a Mac hides this folder without Full Disk Access: that is not "no backups"
            NOLOOK.append(root); log(f"list {root}: {e!r}"); continue
        for d in sorted(glob.glob(os.path.join(root, "*"))):
            if os.path.isdir(d) and (os.path.exists(os.path.join(d, "Manifest.db")) or os.path.exists(os.path.join(d, "Manifest.plist"))):
                out.append(d)
    return out

NOLOOK = []

def readplist(p):
    try:
        with open(p, "rb") as f: return plistlib.load(f)
    except Exception as e: log(f"plist {p}: {e!r}"); return {}

def ios_info(d):
    info, man = readplist(os.path.join(d, "Info.plist")), readplist(os.path.join(d, "Manifest.plist"))
    when = info.get("Last Backup Date") or man.get("Date")
    if hasattr(when, "strftime"): when = when.strftime("%Y-%m-%d %H:%M")
    else: when = time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(d)))
    return {"path": d, "kind": "iPhone/iPad (Finder/iTunes)",
            "name": info.get("Device Name") or info.get("Display Name") or "an Apple device",
            "model": info.get("Product Type", ""), "ios": info.get("Product Version", ""), "date": when,
            "size": dirsize(d), "encrypted": bool(man.get("IsEncrypted", False)),
            "modern": os.path.exists(os.path.join(d, "Manifest.db"))}

def file_mtime(blob):
    """The 'file' column is a small archived record; LastModified holds the original date."""
    try:
        p = plistlib.loads(blob)
        for o in p.get("$objects", []):
            if isinstance(o, dict) and "LastModified" in o: return int(o["LastModified"])
    except Exception: pass
    return None

def ios_media(d):
    """Camera-roll files: Manifest.db maps each hashed file name (fileID) to its real path on the phone."""
    con = sqlite3.connect(pathlib.Path(os.path.abspath(os.path.join(d, "Manifest.db"))).as_uri() + "?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT fileID, domain, relativePath, flags, file FROM Files WHERE flags=1 AND "
                           "(domain='CameraRollDomain' OR domain LIKE 'AppDomainGroup-group.com.apple.%' OR domain='MediaDomain')").fetchall()
    finally: con.close()
    out = []
    for fid, dom, rel, _, blob in rows:
        ext = os.path.splitext(rel or "")[1].lower()
        if ext not in MEDIA_EXT: continue
        if dom != "CameraRollDomain" and "DCIM" not in rel and "Recordings" not in rel: continue
        if "/Thumbnails/" in rel or "/Caches/" in rel or "PhotoData/Metadata" in rel: continue
        src = os.path.join(d, fid[:2], fid)
        if not os.path.exists(src): src = os.path.join(d, fid)          # very old layout: flat
        if ".." in re.split(r"[\\/]", rel): continue
        if os.path.exists(src): out.append((src, rel, file_mtime(blob) if blob else None))
        else: MISSING[d] = MISSING.get(d, 0) + 1; log(f"in the index but not in the backup: {rel}")
    return out

MISSING = {}

def find_android(homes, extra):
    hits = []
    for h in homes + extra:
        for sub in ("", "Desktop", "Downloads", "Documents"):
            base = os.path.join(h, sub) if sub else h
            if not os.path.isdir(base): continue
            for f in glob.glob(os.path.join(base, "*.ab")):
                try:
                    with open(f, "rb") as fh: head = fh.read(64).split(b"\n")
                    if head[0] == b"ANDROID BACKUP":
                        enc = len(head) > 3 and head[3].strip() != b"none"
                        hits.append({"path": f, "kind": "Android (adb backup)", "name": os.path.basename(f), "size": os.path.getsize(f),
                                     "date": time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(f))), "encrypted": enc})
                except OSError: pass
            for f in glob.glob(os.path.join(base, "takeout-*.zip")):
                n = 0
                try:
                    with zipfile.ZipFile(f) as z: n = sum(1 for i in z.namelist() if "Google Photos" in i and os.path.splitext(i)[1].lower() in MEDIA_EXT)
                except Exception as e: log(f"takeout {f}: {e!r}")
                hits.append({"path": f, "kind": "Google Takeout", "name": os.path.basename(f), "size": os.path.getsize(f), "encrypted": False,
                             "date": time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(f))), "photos": n})
        for ss in [os.path.join(h, "Documents", "Samsung", "SmartSwitch", "backup"), os.path.join(h, "Documents", "Samsung Smart Switch", "backup"),
                   os.path.join(h, "Documents", "Samsung", "Smart Switch", "backup")]:
            for d in glob.glob(os.path.join(ss, "*")):
                if os.path.isdir(d):
                    hits.append({"path": d, "kind": "Samsung Smart Switch", "name": os.path.basename(d), "size": dirsize(d), "encrypted": False,
                                 "date": time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(d)))})
    seen, out = set(), []
    for x in hits:
        if x["path"] not in seen: seen.add(x["path"]); out.append(x)
    return out

def default_out():
    desk = os.path.join(os.path.expanduser("~"), "Desktop")
    return os.path.join(desk if os.path.isdir(desk) else os.path.expanduser("~"), "Photos from phone backups")

def same(a, b):
    if os.path.getsize(a) != os.path.getsize(b): return False
    with open(a, "rb") as x, open(b, "rb") as y:
        while True:
            p, q = x.read(1 << 20), y.read(1 << 20)
            if p != q: return False
            if not p: return True

def extract(b, files, out_root, done):
    """Copies files out; every copy is added to done (path -> [size, mtime]) for undo. Returns folder, copied, already there, failed."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", f"{b['name']} {b['date'][:10]}")
    dest = os.path.join(out_root, name)
    n = skipped = failed = 0; last = time.time()
    for src, rel, mt in files:
        target = os.path.join(dest, rel.replace("Media/DCIM/", "").replace("/", os.sep))
        part = target + ".unbrick-part"
        try:
            base, ext = os.path.splitext(target); i = 2; there = False
            while os.path.exists(target):       # already copied, or another phone's photo (or half a copy) with the same name?
                if same(src, target): there = True; break
                target = f"{base} ({i}){ext}"; i += 1
            if there: skipped += 1; continue
            os.makedirs(os.path.dirname(target), exist_ok=True); shutil.copyfile(src, part)
            if not same(src, part): raise OSError("the copy differs")
            if mt: os.utime(part, (mt, mt))
            os.rename(part, target); n += 1
            st = os.stat(target); done[target] = [st.st_size, st.st_mtime]
            if time.time() - last > 5: save_state(done, out_root); last = time.time()   # so a copy that is cut off can be undone
        except OSError as e:
            failed += 1; log(f"copy {src} -> {target}: {e!r}")
            try: os.remove(part)                 # our own unfinished copy
            except OSError: pass
        except KeyboardInterrupt:
            try: os.remove(part)
            except OSError: pass
            save_state(done, out_root); raise
    return dest, n, skipped, failed

def save_state(files, top):
    try:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        with open(STATE + ".tmp", "w") as f: json.dump({"files": files, "top": top}, f)
        os.replace(STATE + ".tmp", STATE); return True
    except OSError as e: log(f"state: {e!r}"); return False

def undo():
    try:
        with open(STATE) as f: st = json.load(f)
    except Exception: say("Nothing to undo: Unbrick has not copied photos out of a backup yet."); return 0
    files = st.get("files")
    if files is None:      # made by an older Unbrick, which only noted the folder
        files = {os.path.join(d, x): None for top in st.get("folders", []) for d, _, fs in os.walk(top) for x in fs}
    q = os.path.join(REPORTS, "quarantine", "phonebackups-" + time.strftime("%Y%m%d-%H%M%S"))
    top = st.get("top") or os.path.dirname(os.path.commonpath([os.path.dirname(f) for f in files])) if files else ""
    n = edited = 0; left = {}
    for f, was in files.items():
        if not os.path.isfile(f): continue
        now = os.stat(f)
        if was and (now.st_size != was[0] or abs(now.st_mtime - was[1]) > 2): edited += 1; continue     # the person has edited it since
        to = os.path.join(q, os.path.relpath(f, top))
        try: os.makedirs(os.path.dirname(to), exist_ok=True); shutil.move(f, to); n += 1
        except OSError as e:
            left[f] = was; log(f"undo {f}: {e!r}")
            if os.path.exists(f) and os.path.exists(to):
                try: os.remove(to)               # half a copy on a full stick; the photo itself is untouched
                except OSError: pass
    for d in sorted({os.path.dirname(f) for f in files}, key=len, reverse=True):      # folders this left empty
        try:
            while d and d != top: os.rmdir(d); d = os.path.dirname(d)
        except OSError: pass
    if n: say(f"  Moved {n} copied photos/videos to {q} (not deleted; move them back any time).")
    if edited: say(f"  Left {edited} where they are, because they were edited since.")
    if left:
        save_state(left, top); say(f"  WARNING: {len(left)} could not be moved and are still where they were (is the stick full?). Make room and run undo again."); return 1
    os.remove(STATE); say("Undo done. The phone backups themselves were never touched."); return 0

def main():
    a = sys.argv[1:]
    if a and a[0] == "undo": return undo()
    roots, out = [], None
    while a:
        x = a.pop(0)
        if x == "--root" and a: roots.append(a.pop(0))
        elif x == "--out" and a: out = a.pop(0)
    say("Phone backups on this computer" + ("  (checking only: nothing will be copied)" if MODE != "auto" else ""))
    say("\n[1/4] Find  How it works: phone backups live in a few fixed folders; we look in each, for every user on this computer.")
    homes = [] if roots else home_dirs()
    ios = find_ios(roots + ios_roots(homes)); andr = find_android(homes, roots)
    if NOLOOK:
        say(f"  WARNING: could not look inside {len(NOLOOK)} backup folder(s), so this list may be missing backups: " + ", ".join(NOLOOK[:3]))
        say("  On a Mac, give Terminal (or Unbrick) Full Disk Access in System Settings > Privacy & Security, then check again.")
    if not ios and not andr and NOLOOK: return 1
    if not ios and not andr:
        say("  No phone backups found on this computer. If the phone is still alive, make a backup first (Finder, iTunes, Apple Devices, or Smart Switch)."); return
    say(f"  Found {len(ios)} iPhone/iPad backup(s) and {len(andr)} Android backup/export(s).")
    say("\n[2/4] List  How it works: each backup carries a small label file saying which phone it is, when it was made and whether it is locked.")
    infos = [ios_info(d) for d in ios]
    for b in infos + andr:
        extra = f", {b['model']} iOS {b['ios']}" if b.get("model") else ""
        say(f"  - {b['name']}{extra}: {b['kind']}, {b['date']}, {human(b['size'])}, {'LOCKED with a backup password' if b['encrypted'] else 'not encrypted'}")
        say(f"      {b['path']}")
    say("\n[3/4] Photos  How it works: an iPhone backup stores files under scrambled names; its index (Manifest.db) says which scrambled file is which photo.")
    todo = []
    for b in infos:
        if b["encrypted"]:
            say(f"  {b['name']}: this backup is locked with the owner's own backup password. The photos can only be opened with that password")
            say("      (Finder/iTunes/Apple Devices > Restore Backup on an iPhone). Unbrick does not try to break it. If the password is forgotten,")
            say("      Apple's only option is to reset it on the phone itself (Settings > General > Transfer or Reset > Reset All Settings) and make a new backup.")
            continue
        if not b["modern"]:
            say(f"  {b['name']}: very old backup format (before iOS 10). Restore it to a phone with Finder/iTunes to get the photos."); continue
        try: files = ios_media(b["path"])
        except Exception as e:
            log(f"manifest {b['path']}: {traceback.format_exc()}"); say(f"  {b['name']}: the backup's index could not be read (it may be damaged or still being written)."); continue
        size = sum(os.path.getsize(f[0]) for f in files)
        say(f"  {b['name']}: {len(files)} photos and videos ({human(size)}) can be copied out.")
        if MISSING.get(b["path"]): say(f"      WARNING: {MISSING[b['path']]} more are listed in the backup but their files are missing, so the backup is not complete.")
        if files: todo.append((b, files))
    for b in andr:
        if b["kind"] == "Google Takeout": say(f"  {b['name']}: Google Takeout zip with {b.get('photos', 0)} photos/videos; open it like any zip (Google Photos folder).")
        elif b["encrypted"]: say(f"  {b['name']}: adb backup locked with a password set on the phone; Unbrick does not try to break it.")
        elif b["kind"].startswith("Android"): say(f"  {b['name']}: adb backups hold app data, not the camera roll; restore with 'adb restore' on the phone.")
        else: say(f"  {b['name']}: Smart Switch backup; restore it with Samsung Smart Switch (official, samsung.com) to get the photos back.")
    say("\n[4/4] Copy out  How it works: each photo is copied (never moved) to a normal folder with its real name and its original date.")
    if not todo: say("  Nothing to copy out."); return
    if MODE != "auto": say("  Press Fix to copy them out. The backup itself is never changed."); return
    out = os.path.abspath(out or default_out()); done = {}; bad = 0
    need = sum(os.path.getsize(f[0]) for _, files in todo for f in files); there = 0
    p = out
    while not os.path.isdir(p): p = os.path.dirname(p)
    for d, _, fs in os.walk(out):
        for f in fs: there += os.path.getsize(os.path.join(d, f)) if os.path.isfile(os.path.join(d, f)) else 0
    if need - there + 500e6 > shutil.disk_usage(p).free:      # never fill the computer's own disk to the brim
        say(f"  WARNING: not enough room for {human(need)} of photos in \"{out}\", so nothing was copied. Make room, or choose a bigger drive with --out."); return 1
    for b, files in todo:
        dest, n, sk, failed = extract(b, files, out, done); bad += failed
        if n or not failed: say(f"  {time.strftime('%H:%M:%S')} FIXED copied {n} photos/videos from {b['name']} to \"{dest}\"" + (f" ({sk} already there, skipped)" if sk else ""))
        if failed: say(f"  WARNING: {failed} photos/videos from {b['name']} could NOT be copied (disk full, or a damaged backup). Names are in Reports/details/phonebackups.log.")
    if done and not save_state(done, out): say("  WARNING: the list for Undo could not be saved (is the stick full?). To undo, delete the copied folder yourself.")
    elif done: say("  Undo moves the copied photos to Unbrick's quarantine; the backups stay as they were.")
    return 1 if bad else 0

if __name__ == "__main__":
    try: sys.exit(main())
    except KeyboardInterrupt: say("Stopped.")
    except Exception:
        log(traceback.format_exc()); say("Something went wrong reading the backups. Details were saved in Reports/details/phonebackups.log.")
