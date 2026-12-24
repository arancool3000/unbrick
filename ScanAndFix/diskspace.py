#!/usr/bin/env python3
"""Unbrick disk space doctor: "my disk is full", explained as a plain ranked list, then safely cleaned. Mac, Linux, Windows.

  1 disk        how full is each disk?
  2 big things  which folders in your home folder are biggest?
  3 kinds       what kind of stuff fills it: photos, videos, apps, caches, downloads, installers, phone backups...
  4 hidden      space used outside your files: Time Machine snapshots, Windows.old, update leftovers, Docker, trash
  5 duplicates  exact copies of the same file (same size, then same fingerprint)
  6 clean       MODE=auto only: empty app caches (apps rebuild them), move old installers aside for review,
                Windows update leftovers. Personal files are never deleted.
MODE=scan explains only. "diskspace.py undo" puts every moved installer back where it was.
"""
import os, sys, time, json, shutil, hashlib, platform, subprocess, html, traceback

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
HOME = os.path.abspath(os.environ.get("UNBRICK_HOME") or os.path.expanduser("~"))      # with admin rights "~" is the administrator's
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REVIEW = os.path.join(HOME, "Unbrick clean-up")
MANIFEST = os.path.join(REVIEW, "moved.json")
GB = 1024 ** 3; DAY = 86400
LOG = []
def say(s=""): print(s, flush=True)
def log(s): LOG.append(f"{time.strftime('%H:%M:%S')} {s}")
def run(cmd, t=60):
    try: r = subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace"); log(f"ran {cmd} rc={r.returncode}"); return r.stdout
    except Exception as e: log(f"ran {cmd} failed: {e}"); return ""
def ps(c, t=600): return run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", c], t)
def hum(n):
    for u, d in (("GB", GB), ("MB", 1024 ** 2), ("KB", 1024)):
        if n >= d: return f"{n / d:.1f} {u}"
    return f"{n} bytes"

def cloud(st):
    """Online-only (iCloud, OneDrive): it takes no room here, and reading it would download it."""
    return bool(getattr(st, "st_flags", 0) & 0x40000000 or getattr(st, "st_file_attributes", 0) & (0x400000 | 0x40000 | 0x1000))
def elsewhere(p):
    """A link, a Windows junction or a mounted drive: what's inside belongs to another place."""
    try: return os.path.islink(p) or os.path.ismount(p) or bool(getattr(os.lstat(p), "st_file_attributes", 0) & 0x400)
    except OSError: return True

def taken(st):
    """The room a file really takes: a virtual disk (Docker, a VM) can say 64 GB and use 5."""
    return min(st.st_size, st.st_blocks * 512) if hasattr(st, "st_blocks") else st.st_size
def outside(e, dev):
    """A folder that isn't on this disk: a Windows junction, a drive or server opened inside the home folder, or an online-only folder."""
    st = e.stat(follow_symlinks=False)
    return getattr(st, "st_reparse_tag", 0) == 0xA0000003 or bool(dev and st.st_dev and st.st_dev != dev) or bool(getattr(st, "st_flags", 0) & 0x40000000)
def give_back(p):
    """With admin rights, what we create in someone's home folder must still belong to them."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        try: st = os.stat(HOME); os.chown(p, st.st_uid, st.st_gid)
        except OSError: pass

def size_of(path, deadline=None):
    """Total bytes under path (symlinks not followed)."""
    tot = 0; stack = [path]
    try: dev = os.stat(path).st_dev
    except OSError: return 0
    while stack:
        if deadline and time.time() > deadline: break
        p = stack.pop()
        try:
            with os.scandir(p) as it:
                for e in it:
                    try:
                        if e.is_symlink(): continue
                        if e.is_dir(): outside(e, dev) or stack.append(e.path)
                        else: tot += taken(e.stat())
                    except OSError: pass
        except OSError: pass
    return tot

KINDS = {
    "Photos": {".jpg", ".jpeg", ".png", ".heic", ".gif", ".raw", ".cr2", ".nef", ".arw", ".dng", ".tif", ".tiff", ".webp"},
    "Videos": {".mp4", ".mov", ".avi", ".mkv", ".m4v", ".wmv", ".mts", ".webm"},
    "Music": {".mp3", ".m4a", ".flac", ".wav", ".aac", ".aiff"},
    "Installers": {".dmg", ".pkg", ".exe", ".msi", ".iso", ".deb", ".rpm", ".appimage"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".xz"},
    "Documents": {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".pages", ".numbers", ".key", ".txt"},
}
EXT2KIND = {x: k for k, s in KINDS.items() for x in s}

def places():
    """Named places that are not 'kinds of files' but known space users. (label, path, safe_to_clear)"""
    L = lambda *p: os.path.join(HOME, *p)
    if OS == "Darwin":
        return [("App caches", L("Library", "Caches"), True), ("Downloads", L("Downloads"), False),
                ("Apps", "/Applications", False), ("iPhone/iPad backups", L("Library", "Application Support", "MobileSync", "Backup"), False),
                ("Xcode leftovers", L("Library", "Developer", "Xcode", "DerivedData"), True),
                ("Docker images", L("Library", "Containers", "com.docker.docker"), False), ("Trash", L(".Trash"), False),
                ("Mail downloads", L("Library", "Containers", "com.apple.mail", "Data", "Library", "Mail Downloads"), False)]
    if OS == "Linux":
        return [("App caches", L(".cache"), True), ("Downloads", L("Downloads"), False), ("Trash", L(".local", "share", "Trash"), False),
                ("Docker images", "/var/lib/docker", False), ("Flatpak apps", "/var/lib/flatpak", False), ("Snap apps", "/var/lib/snapd", False),
                ("System logs", "/var/log", False), ("Package downloads", "/var/cache/apt/archives", False)]
    la = os.environ.get("LOCALAPPDATA", L("AppData", "Local")); sd = os.environ.get("SystemDrive", "C:") + "\\"
    return [("Temporary files", os.path.join(la, "Temp"), True), ("Downloads", L("Downloads"), False),
            ("iPhone/iPad backups", os.path.join(os.environ.get("APPDATA", ""), "Apple Computer", "MobileSync", "Backup"), False),
            ("iPhone/iPad backups (Store iTunes)", L("Apple", "MobileSync", "Backup"), False),
            ("Windows.old (previous Windows)", os.path.join(sd, "Windows.old"), False),
            ("Update leftovers", os.path.join(sd, "Windows", "SoftwareDistribution", "Download"), False),
            ("Docker images", os.path.join(la, "Docker"), False), ("Apps", os.path.join(sd, "Program Files"), False),
            ("Recycle Bin", os.path.join(sd, "$Recycle.Bin"), False)]

def step_disks():
    """-> (share free, bytes free) of the fullest disk."""
    say("[1/6] How full is the disk")
    say("  (How it works: asks the system how big each disk is and how much is free.)")
    roots = [("your disk", HOME), ("the system disk", "/")] if OS != "Windows" else [("your disk", os.environ.get("SystemDrive", "C:") + "\\")]
    seen = []; worst = (1.0, 0)
    for name, r in roots:
        try: u = shutil.disk_usage(r)
        except OSError: continue
        if any(u.total == t and abs(u.free - f) < u.total / 100 for t, f in seen): continue      # one disk under two names
        seen.append((u.total, u.free)); fr = u.free / u.total if u.total else 1; worst = min(worst, (fr, u.free))
        tag = "VERY FULL" if fr < 0.05 else "getting full" if fr < 0.15 else "ok"
        say(f"  {tag}: {name} has {hum(u.free)} free of {hum(u.total)} ({fr * 100:.0f}%)")
    if worst[0] < 0.10: say("  Below about 10% free, computers slow down, updates fail and apps crash. Freeing space is worth it.")
    return worst

PACKAGES = (".app", ".photoslibrary", ".imovielibrary", ".fcpbundle", ".aplibrary", ".musiclibrary", ".tvlibrary", ".bundle")
CACHE_KEEP = {"com.apple.Safari.SafeBrowsing", "CloudKit", "com.apple.bird", "Unbrick", "rclone"}  # live sync state (rclone: files not uploaded yet); leave alone
SHUT = []      # folders the computer wouldn't let us look in

def walk_home(deadline, spots=()):
    """One pass over the home folder: size per top folder, per kind, biggest files, files for duplicate checking, and the size
    of the named places inside it (inside: label -> [bytes, bytes old enough for Fix to clear]). Each file counts once: in its place, or else by its kind."""
    tops, kinds, big, bysize = {}, {}, [], {}
    named = {os.path.normcase(p): (label, safe) for label, p, safe in spots}; inside = {}; cutoff = time.time() - DAY
    try: entries = list(os.scandir(HOME)); dev = os.stat(HOME).st_dev
    except OSError: entries = []; dev = 0; SHUT.append("your home folder")
    skip = {os.path.normcase(REVIEW)}; links = set(); told = time.time(); tops[""] = 0
    for top in entries:
        try:
            if top.is_symlink(): continue
            if not top.is_dir(): tops[""] += taken(top.stat()); continue
            if outside(top, dev): continue
        except OSError: continue
        # apps' own folders: their files are nobody's "duplicates" to tidy up
        tot = 0; stack = [(top.path, None, top.name in ("Library", "AppData") or top.name.startswith("."), False)]
        while stack and time.time() < deadline:
            p, spot, hands_off, keep = stack.pop(); q = os.path.normcase(p)
            if q in skip: continue
            if q in named: spot = named[q]; inside.setdefault(spot[0], [0, 0])
            if time.time() - told > 15: told = time.time(); say(f"  ... {hum(sum(tops.values()) + tot)} counted so far")
            try:
                with os.scandir(p) as it:
                    for e in it:
                        try:
                            if e.is_symlink(): continue
                            if e.is_dir():
                                if not outside(e, dev): stack.append((e.path, spot, hands_off or e.name.startswith(".") or e.name.lower().endswith(PACKAGES), keep or e.name in CACHE_KEEP))
                                continue
                            st = e.stat(); n = taken(st)
                            if cloud(st): continue
                        except OSError: continue
                        if st.st_nlink > 1 and st.st_ino:      # one file under two names takes its room once
                            if (st.st_dev, st.st_ino) in links: continue
                            links.add((st.st_dev, st.st_ino))
                        tot += n
                        k = EXT2KIND.get(os.path.splitext(e.name)[1].lower())
                        if spot:
                            inside[spot[0]][0] += n
                            if spot[1] and not keep and st.st_mtime <= cutoff: inside[spot[0]][1] += n
                        else: kinds[k or "Other files"] = kinds.get(k or "Other files", 0) + n
                        if st.st_size >= 1024 ** 2 and k and not hands_off: bysize.setdefault(st.st_size, []).append(e.path)
                        if n >= 100 * 1024 ** 2: big.append((n, e.path))
            except OSError:
                if q in named or p == top.path: SHUT.append(spot[0] if spot else top.name)
        tops[top.name] = tot
    loose = tops.pop("")
    if loose: tops["(files not in any folder)"] = loose
    return tops, kinds, sorted(big, reverse=True)[:15], bysize, inside

def step_big(tops):
    say(""); say("[2/6] Biggest folders in your home folder")
    say("  (How it works: adds up the size of every file inside each folder.)")
    rows = [(name, n) for name, n in sorted(tops.items(), key=lambda x: -x[1])[:12] if n >= 50 * 1024 ** 2]
    for name, n in rows: say(f"  {hum(n):>9}  {name}")
    if not rows: say("  Nothing over 50 MB.")
    if SHUT:
        say(f"  Not counted, because the computer wouldn't let Unbrick look inside: {', '.join(SHUT[:6])}."
            + (" To include them, allow Unbrick in System Settings > Privacy & Security > Full Disk Access." if OS == "Darwin" else ""))

def step_kinds(kinds, big, place_sizes):
    say(""); say("[3/6] What kind of stuff fills it")
    say("  (How it works: sorts files by their type, so .jpg is a photo and .dmg an installer, and adds them up. Each file counts once.)")
    rows = [(k, n) for k, n in sorted(list(kinds.items()) + [(l, n) for l, n, _ in place_sizes], key=lambda x: -x[1]) if n >= 10 * 1024 ** 2]
    for k, n in rows: say(f"  {hum(n):>9}  {k}")
    if not rows: say("  Nothing over 10 MB.")
    if big:
        say("  Biggest single files:")
        for n, p in big[:10]: say(f"  {hum(n):>9}  {p}")

def step_hidden():
    say(""); say("[4/6] Space used outside your own files")
    say("  (How it works: asks the system about snapshots, old Windows copies, update downloads and Docker.)")
    found = False
    if OS == "Darwin":
        snaps = [l for l in run(["tmutil", "listlocalsnapshots", "/"]).splitlines() if "com.apple" in l]
        if snaps:
            found = True
            say(f"  {len(snaps)} Time Machine local snapshot(s). macOS deletes these by itself when space runs low;")
            say("  'Purgeable' space in About This Mac is mostly these. Nothing to do unless an app refuses to install.")
    if OS == "Windows":
        say("  Asking Windows about old update files (this can take a few minutes)...")
        out = ps("Dism.exe /English /Online /Cleanup-Image /AnalyzeComponentStore", 300)
        if "Cleanup Recommended : Yes" in out: say("  Windows is keeping old update files it no longer needs. Fix clears them."); found = True
    if shutil.which("docker"):
        out = run(["docker", "system", "df"], 30).strip()
        if out:
            found = True; say("  Docker:")
            for l in out.splitlines(): say("    " + l)
            say("  To free it yourself: 'docker system prune' (removes stopped containers and unused images).")
    if not found: say("  ok: nothing big found here.")

def fingerprint(p, full=False, deadline=None):
    h = hashlib.sha256()
    try:
        with open(p, "rb") as f:
            if not full: h.update(f.read(65536)); return h.hexdigest()
            for b in iter(lambda: f.read(1 << 20), b""):
                if deadline and time.time() > deadline: return None
                h.update(b)
    except OSError: return None
    return h.hexdigest()

def step_dupes(bysize, deadline):
    say(""); say("[5/6] Exact duplicate files")
    say("  (How it works: files of the same size are compared by a fingerprint of their contents; matching fingerprints mean identical copies.)")
    groups = []; told = time.time()
    for n, paths in sorted(bysize.items(), reverse=True):
        if len(paths) < 2 or time.time() > deadline: continue
        if time.time() - told > 15: told = time.time(); say("  ... still comparing")
        quick = {}
        for p in paths: quick.setdefault(fingerprint(p), []).append(p)
        for q, ps_ in quick.items():
            if q is None or len(ps_) < 2: continue
            full = {}
            for p in ps_: full.setdefault(fingerprint(p, True, deadline), []).append(p)
            groups += [(n, g) for h, g in full.items() if h and len(g) > 1]
    waste = sum(n * (len(g) - 1) for n, g in groups)
    if time.time() > deadline: say("  (Stopped comparing after 3 minutes, so there may be more.)")
    if not groups: say("  ok: no large duplicate files found."); return groups, 0
    say(f"  {len(groups)} set{'s' if len(groups) != 1 else ''} of identical files; the extra copies use {hum(waste)}.")
    groups.sort(key=lambda x: -x[0] * (len(x[1]) - 1))
    for n, g in groups[:5]:
        say(f"  {hum(n)} x {len(g)}:"); [say(f"      {p}") for p in g[:4]]
    if len(groups) > 5: say(f"  ... and {len(groups) - 5} more sets")
    say("  These are your files, so Unbrick doesn't touch them. Keep one copy of each and delete the others yourself if you like.")
    return groups, waste

def load_manifest():
    try:
        with open(MANIFEST) as f: return json.load(f)
    except Exception: return []

def save_manifest(m):
    """In one step, so a full disk can't leave a half-written list and lose the way back."""
    os.makedirs(REVIEW, exist_ok=True); give_back(REVIEW)
    with open(MANIFEST + ".tmp", "w") as f: json.dump(m, f, indent=1); f.flush(); os.fsync(f.fileno())
    give_back(MANIFEST + ".tmp"); os.replace(MANIFEST + ".tmp", MANIFEST)

def clear_cache(path, older_than_days=1):
    """Delete files inside an app cache folder (not the folder itself). Apps rebuild caches on demand."""
    freed = 0; cutoff = time.time() - older_than_days * DAY
    if elsewhere(path): return 0
    for root, dirs, files in os.walk(path, topdown=True):
        dirs[:] = [d for d in dirs if d not in CACHE_KEEP and not elsewhere(os.path.join(root, d))]
        for fn in files:
            p = os.path.join(root, fn)
            try:
                st = os.lstat(p)
                if st.st_mtime > cutoff: continue
                os.remove(p); freed += taken(st)
            except OSError: pass
    return freed

def trash_contents():
    p = {"Darwin": os.path.join(HOME, ".Trash"), "Linux": os.path.join(HOME, ".local", "share", "Trash", "files")}.get(OS)
    if not p or not os.path.isdir(p): return []
    try: return sorted(((size_of(e.path) if e.is_dir(follow_symlinks=False) else taken(e.stat(follow_symlinks=False)), e.name) for e in os.scandir(p)), reverse=True)
    except OSError: return []

def old_installers():
    """Installers that have sat in Downloads for over a month -> [(entry, size)]."""
    dl = os.path.join(HOME, "Downloads"); cutoff = time.time() - 30 * DAY; out = []
    try:
        if not os.path.isdir(dl) or os.stat(dl).st_dev != os.stat(HOME).st_dev: return []      # on another drive: moving them here would fill this one
        entries = list(os.scandir(dl))
    except OSError: say("  Couldn't look in Downloads (no permission)."); return []
    for e in entries:
        try:
            ext = os.path.splitext(e.name)[1].lower(); st = e.stat(follow_symlinks=False)
            if not e.is_file(follow_symlinks=False) or cloud(st) or ext not in KINDS["Installers"]: continue
            if max(st.st_mtime, st.st_ctime) > cutoff: continue             # a download can carry the maker's old date: the other date says when it arrived
            if ext == ".appimage" and os.access(e.path, os.X_OK): continue   # not an installer: the app itself, in use
            out.append((e, taken(st)))
        except OSError: continue
    return sorted(out, key=lambda x: -x[1])

def step_clean(inside):
    """-> (bytes freed or that Fix would free, old installers, their bytes)"""
    say(""); say("[6/6] Safe clean-up" + ("" if MODE == "auto" else " (check only: nothing is changed)"))
    main = HOME if OS != "Windows" else os.environ.get("SystemDrive", "C:") + "\\"
    before = shutil.disk_usage(main).free; freed = 0
    # caches
    for label, path, safe in [x for x in places() if x[2]]:
        if not os.path.isdir(path): continue
        if MODE == "auto":
            n = clear_cache(path); freed += n
            say(f"{time.strftime('%H:%M:%S')} FIXED emptied {label}: {hum(n)} (apps rebuild these as needed)" if n else f"  {label}: nothing old enough to clear")
            log(f"cleared cache {path} {n}")
        else:
            n = inside.get(label, [0, 0])[1]; freed += n
            if n: say(f"  Fix would empty {label}: {hum(n)} (apps rebuild these as needed)")
    # old installers in Downloads
    old = old_installers(); moved = load_manifest(); setaside = count = 0
    dest_dir = os.path.join(REVIEW, "Old installers " + time.strftime("%Y-%m-%d"))
    for e, n in old:
        if MODE != "auto":
            count += 1; setaside += n
            if count <= 5: say(f"  Fix would set aside old installer {e.name} ({hum(n)})")
            continue
        dest = os.path.join(dest_dir, e.name); i = 1
        while os.path.lexists(dest): dest = os.path.join(dest_dir, f"{i}-{e.name}"); i += 1
        note = {"from": e.path, "to": dest, "size": n, "when": time.time()}
        try: os.makedirs(dest_dir, exist_ok=True); give_back(dest_dir); save_manifest(moved + [note])      # noted first: a move nobody wrote down can't be undone
        except OSError as x: log(f"manifest: {x}"); say("  WARNING: couldn't note where the old installers came from (is the disk completely full?), so they were left alone."); break
        try: shutil.move(e.path, dest)
        except OSError as x: log(f"move failed {e.path}: {x}"); continue
        moved.append(note); setaside += n; count += 1
        if count <= 5: say(f"{time.strftime('%H:%M:%S')} FIXED set aside old installer {e.name} ({hum(n)})")
    if count > 5: say(f"  ... and {count - 5} more")
    # trash: show only; emptying is the person's choice
    t = trash_contents()
    if t:
        say(f"  Trash holds {len(t)} item(s), {hum(sum(n for n, _ in t))}. Biggest:")
        for n, name in t[:5]: say(f"      {hum(n):>9}  {name}")
        say("  Unbrick never empties it for you: look through it, then empty it yourself.")
    if OS == "Windows":
        if MODE == "auto":
            say("  Clearing old Windows update files and Disk Cleanup's safe categories. This can take from a few minutes to over an hour...")
            done = "UNBRICK-OK" in ps("Dism.exe /Online /Cleanup-Image /StartComponentCleanup; if($LASTEXITCODE -in 0,3010){'UNBRICK-OK'}", 1800)
            cats = ["Temporary Files", "Temporary Setup Files", "Downloaded Program Files", "Internet Cache Files", "Thumbnail Cache",
                    "Update Cleanup", "Windows Upgrade Log Files", "Delivery Optimization Files", "Windows Error Reporting Files", "Setup Log Files", "D3D Shader Cache"]
            keys = ",".join(f"'{c}'" for c in cats)
            done = "UNBRICK-OK" in ps("$ErrorActionPreference='Stop'; $b='HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Explorer\\VolumeCaches'; foreach($c in @(" + keys + "))"
               "{ if(Test-Path \"$b\\$c\"){ Set-ItemProperty -Path \"$b\\$c\" -Name StateFlags0777 -Value 2 -Type DWord } }; "
               "Start-Process cleanmgr.exe -ArgumentList '/sagerun:777' -Wait; 'UNBRICK-OK'", 3600) and done
            if not done: say("  WARNING: Windows clean-up didn't finish (it needs admin rights, and can take over an hour). Run Unbrick as administrator and try again.")
            else: say(time.strftime("%H:%M:%S") + " FIXED ran Windows component clean-up and Disk Cleanup (temporary files, update leftovers, thumbnails; not Downloads, not Recycle Bin).")
            say("  Windows.old, if present, is your previous Windows; remove it only via Settings > System > Storage > Temporary files once you're sure you won't go back.")
        else: say("  Fix would also clear old Windows update files and Disk Cleanup's safe categories")
    if MODE == "auto":
        if OS == "Windows": freed = max(freed, shutil.disk_usage(main).free - before)      # Windows' own clean-up doesn't say how much it cleared
        if count: say(f"  The old installers ({hum(setaside)}) are in '{REVIEW}'. Look through it, then delete that folder to free the room. Undo puts them back.")
    return freed, count, setaside

def undo():
    m = load_manifest(); left = []; back = 0
    if not m: say("Nothing to undo: Disk space doctor hasn't moved anything."); return 0
    for r in m:
        if not os.path.exists(r["to"]): continue
        dest = r["from"]
        i = 1
        while os.path.lexists(dest): dest = os.path.splitext(r["from"])[0] + (" (restored)" if i == 1 else f" (restored {i})") + os.path.splitext(r["from"])[1]; i += 1
        try: os.makedirs(os.path.dirname(dest), exist_ok=True); shutil.move(r["to"], dest); say(f"{time.strftime('%H:%M:%S')} FIXED put back {dest}"); back += 1
        except OSError: left.append(r); say(f"  WARNING: could not put back {r['to']}")
    if left: save_manifest(left); say("Some files could not be put back; they are still in 'Unbrick clean-up'."); return 1
    os.remove(MANIFEST)
    for d in sorted({os.path.dirname(r["to"]) for r in m}) + [REVIEW]:
        try: os.rmdir(d)                          # only goes when empty: anything else in there is the person's
        except OSError: pass
    say(f"Done: {back} file{'s' if back != 1 else ''} put back." if back else "Nothing to put back: the files that were set aside are no longer in 'Unbrick clean-up'."); return 0

def treemap(rows, path):
    """Simple slice-and-dice treemap: one box per item, area proportional to size."""
    rows = [(l, n) for l, n in rows if n > 0][:24]; tot = sum(n for _, n in rows) or 1
    def lay(items, x, y, w, h, horiz, out):
        if not items: return
        if len(items) == 1: out.append((items[0], x, y, w, h)); return
        s = sum(n for _, n in items); acc = 0; half = []
        for it in items:
            if acc and acc + it[1] > s / 2: break
            half.append(it); acc += it[1]
        rest = items[len(half):]; f = acc / s
        if horiz: lay(half, x, y, w * f, h, not horiz, out); lay(rest, x + w * f, y, w * (1 - f), h, not horiz, out)
        else: lay(half, x, y, w, h * f, not horiz, out); lay(rest, x, y + h * f, w, h * (1 - f), not horiz, out)
    out = []; lay(sorted(rows, key=lambda r: -r[1]), 0, 0, 100, 100, True, out)
    cols = ["#8db4da", "#f6b26b", "#93c98a", "#f09a9b", "#9fd4cf", "#f2d975", "#d0a8c6", "#ffbfc6", "#c9a88f", "#d3ccc8"]      # light, so black text reads on all
    boxes = "".join(f'<div class="b" style="left:{x}%;top:{y}%;width:{w}%;height:{h}%;background:{cols[i % 10]}" title="{html.escape(l)} {hum(n)}">'
                    f'{html.escape(l)}<br>{hum(n)}</div>' for i, ((l, n), x, y, w, h) in enumerate(out))
    page = ("<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'><title>Disk space</title><style>body{font:14px system-ui;margin:16px;background:#fff;color:#222}"
            ".m{position:relative;width:100%;height:70vh}.b{position:absolute;box-sizing:border-box;border:2px solid #fff;color:#111;"
            "padding:4px;overflow:hidden;font-size:12px}</style><h1>What fills the disk</h1><p>Each box's size matches how much space it uses "
            f"({hum(tot)} shown).</p><div class=m>{boxes}</div>")
    with open(path, "w", encoding="utf-8") as f: f.write(page)

def main():
    if len(sys.argv) > 1 and sys.argv[1] == "undo": return undo()
    say("Disk space doctor: finding what fills the disk" + (", then cleaning only safe things." if MODE == "auto" else " (check only, nothing is changed)."))
    share, free = step_disks()
    say(""); say("  Adding up your files. With a lot of files this can take a few minutes...")
    t0 = time.time(); spots = places(); tops, kinds, big, bysize, inside = walk_home(t0 + 240, spots)
    if time.time() - t0 > 239: say("  (Stopped counting after 4 minutes; numbers below are lower than the real totals.)")
    step_big(tops)
    place_sizes = []
    for label, p, safe in spots:
        if label in inside: place_sizes.append((label, inside[label][0], safe))
        elif not os.path.normcase(p).startswith(os.path.normcase(HOME + os.sep)) and os.path.isdir(p) and not elsewhere(p): place_sizes.append((label, size_of(p, time.time() + 60), safe))
    step_kinds(kinds, big, place_sizes)
    step_hidden()
    step_dupes(bysize, time.time() + 180)
    n, count, aside = step_clean(inside)
    rep = os.path.join(STICK, "Reports"); rows = sorted(list(kinds.items()) + [(l, x) for l, x, _ in place_sizes], key=lambda x: -x[1])
    say("")
    try:
        os.makedirs(rep, exist_ok=True); stamp = time.strftime("%Y%m%d-%H%M%S")
        hp = os.path.join(rep, f"diskspace-{stamp}.html"); treemap(rows, hp); say(f"Picture of what fills the disk: {hp}")
        with open(os.path.join(rep, f"diskspace-{stamp}.log"), "w") as f: f.write("\n".join(LOG))
    except OSError: pass
    top = next(((l, x) for l, x in rows if l != "Other files" and x >= GB // 2), None)
    fill = f" What takes the most room: {top[0]}, {hum(top[1])}." if top else ""
    if MODE == "auto":
        u = shutil.disk_usage(HOME)
        say(f"Result: {'freed ' + hum(n) if n else 'nothing old enough to clear'}. Your disk now has {hum(u.free)} free ({u.free / u.total * 100:.0f}%).{fill}")
        return 0
    can = [x for x in (f"free about {hum(n)}" if n >= 50 * 1024 ** 2 else "", f"set aside {count} old installer{'s' if count != 1 else ''} ({hum(aside)})" if count else "") if x]
    state = "your disk is very full" if share < 0.05 else "your disk is getting full" if share < 0.15 else "your disk has enough room"
    say(f"Result: {state} ({hum(free)} free).{fill} " + (f"Next: press Fix to {' and '.join(can)}." if can else "Next: move or delete what you don't need from the lists above." if share < 0.15 else "Nothing needs doing."))
    return 0

if __name__ == "__main__":
    try: sys.exit(main())
    except KeyboardInterrupt: sys.exit(1)
    except Exception:
        LOG.append(traceback.format_exc())
        try:
            os.makedirs(os.path.join(STICK, "Reports"), exist_ok=True)
            with open(os.path.join(STICK, "Reports", "diskspace-error.log"), "w") as f: f.write("\n".join(LOG))
        except OSError: pass
        say("The disk space doctor hit something unexpected and stopped. Details are in Reports/diskspace-error.log."); sys.exit(2)
