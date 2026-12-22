#!/usr/bin/env python3
"""Unbrick disk space doctor: "my disk is full", explained as a plain ranked list, then safely cleaned. Mac, Linux, Windows.

  1 disk        how full is each disk?
  2 big things  which folders in your home folder are biggest?
  3 kinds       what kind of stuff fills it: photos, videos, apps, caches, downloads, installers, phone backups...
  4 hidden      space used outside your files: Time Machine snapshots, Windows.old, update leftovers, Docker, trash
  5 duplicates  exact copies of the same file (same size, then same fingerprint)
  6 clean       MODE=auto only: empty app caches (apps rebuild them), move old installers aside for review,
                Windows component clean-up. Personal files are never deleted.
MODE=scan explains only. "diskspace.py undo" puts every moved installer back where it was.
"""
import os, sys, time, json, shutil, hashlib, platform, subprocess, html, traceback

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
HOME = os.path.expanduser("~")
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

def size_of(path, deadline=None):
    """Total bytes under path (symlinks not followed)."""
    tot = 0; stack = [path]
    while stack:
        if deadline and time.time() > deadline: break
        p = stack.pop()
        try:
            with os.scandir(p) as it:
                for e in it:
                    try:
                        if e.is_symlink(): continue
                        if e.is_dir(): stack.append(e.path)
                        else: tot += e.stat().st_size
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
    say("[1/6] How full is the disk")
    say("  (How it works: asks the system how big each disk is and how much is free.)")
    roots = [HOME, "/"] if OS != "Windows" else [os.environ.get("SystemDrive", "C:") + "\\"]
    seen = set(); worst = 1.0
    for r in roots:
        try: u = shutil.disk_usage(r)
        except OSError: continue
        if (u.total, u.free) in seen: continue
        seen.add((u.total, u.free)); fr = u.free / u.total if u.total else 1; worst = min(worst, fr)
        tag = "VERY FULL" if fr < 0.05 else "getting full" if fr < 0.15 else "ok"
        say(f"  {tag}: {r}  {hum(u.free)} free of {hum(u.total)} ({fr * 100:.0f}% free)")
    if worst < 0.10: say("  Below about 10% free, computers slow down, updates fail and apps crash. Freeing space is worth it.")
    return worst

def walk_home(deadline):
    """One pass over the home folder: size per top folder, per kind, biggest files, and files for duplicate checking."""
    tops, kinds, big, bysize = {}, {}, [], {}
    try: entries = list(os.scandir(HOME))
    except OSError: entries = []
    skip = {os.path.realpath(REVIEW)}; links = set()
    for top in entries:
        try:
            if top.is_symlink(): continue
            if not top.is_dir(): tops[top.name] = top.stat().st_size; continue
        except OSError: continue
        tot = 0; stack = [top.path]
        while stack and time.time() < deadline:
            p = stack.pop()
            if os.path.realpath(p) in skip: continue
            try:
                with os.scandir(p) as it:
                    for e in it:
                        try:
                            if e.is_symlink(): continue
                            if e.is_dir(): stack.append(e.path); continue
                            st = e.stat(); n = st.st_size
                            if cloud(st): continue
                        except OSError: continue
                        if st.st_nlink > 1 and st.st_ino:      # one file under two names takes its room once
                            if (st.st_dev, st.st_ino) in links: continue
                            links.add((st.st_dev, st.st_ino))
                        tot += n
                        k = EXT2KIND.get(os.path.splitext(e.name)[1].lower())
                        if k: kinds[k] = kinds.get(k, 0) + n
                        if n >= 1024 ** 2 and k and "Library" not in p.split(os.sep)[:4]:
                            bysize.setdefault(n, []).append(e.path)
                        if n >= 100 * 1024 ** 2: big.append((n, e.path))
            except OSError: pass
        tops[top.name] = tot
    return tops, kinds, sorted(big, reverse=True)[:15], bysize

def step_big(tops):
    say(""); say("[2/6] Biggest folders in your home folder")
    say("  (How it works: adds up the size of every file inside each folder.)")
    for name, n in sorted(tops.items(), key=lambda x: -x[1])[:12]:
        if n >= 50 * 1024 ** 2: say(f"  {hum(n):>9}  {name}")

def step_kinds(kinds, big, place_sizes):
    say(""); say("[3/6] What kind of stuff fills it")
    say("  (How it works: sorts files by their type - .jpg is a photo, .mov a video, .dmg an installer - and adds them up.)")
    rows = sorted(list(kinds.items()) + [(l, n) for l, n, _ in place_sizes], key=lambda x: -x[1])
    for k, n in rows:
        if n >= 10 * 1024 ** 2: say(f"  {hum(n):>9}  {k}")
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
        out = ps("Dism.exe /Online /Cleanup-Image /AnalyzeComponentStore", 300)
        for l in out.splitlines():
            if "Reclaimable" in l or "Recommended" in l: say("  Windows component store: " + l.strip()); found = True
    if shutil.which("docker"):
        out = run(["docker", "system", "df"], 30).strip()
        if out:
            found = True; say("  Docker:")
            for l in out.splitlines(): say("    " + l)
            say("  To free it yourself: 'docker system prune' (removes stopped containers and unused images).")
    if not found: say("  ok: nothing big found here.")

def fingerprint(p, full=False):
    h = hashlib.sha256()
    try:
        with open(p, "rb") as f:
            if not full: h.update(f.read(65536)); return h.hexdigest()
            for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    except OSError: return None
    return h.hexdigest()

def step_dupes(bysize, deadline):
    say(""); say("[5/6] Exact duplicate files")
    say("  (How it works: files of the same size are compared by a fingerprint of their contents; matching fingerprints mean identical copies.)")
    groups = []
    for n, paths in sorted(bysize.items(), reverse=True):
        if len(paths) < 2 or time.time() > deadline: continue
        quick = {}
        for p in paths: quick.setdefault(fingerprint(p), []).append(p)
        for q, ps_ in quick.items():
            if q is None or len(ps_) < 2: continue
            full = {}
            for p in ps_: full.setdefault(fingerprint(p, True), []).append(p)
            groups += [(n, g) for h, g in full.items() if h and len(g) > 1]
    waste = sum(n * (len(g) - 1) for n, g in groups)
    if not groups: say("  ok: no large duplicate files found."); return groups, 0
    say(f"  {len(groups)} set(s) of identical files; the extra copies use {hum(waste)}.")
    for n, g in groups[:10]:
        say(f"  {hum(n)} x {len(g)}:"); [say(f"      {p}") for p in g[:4]]
    say("  These are your files, so Unbrick doesn't touch them. Keep one copy of each and delete the others yourself if you like.")
    return groups, waste

def load_manifest():
    try:
        with open(MANIFEST) as f: return json.load(f)
    except Exception: return []

def save_manifest(m):
    os.makedirs(REVIEW, exist_ok=True)
    with open(MANIFEST, "w") as f: json.dump(m, f, indent=1)

def clear_cache(path, older_than_days=1):
    """Delete files inside an app cache folder (not the folder itself). Apps rebuild caches on demand."""
    freed = 0; cutoff = time.time() - older_than_days * DAY
    skip = {"com.apple.Safari.SafeBrowsing", "CloudKit", "com.apple.bird", "Unbrick", "rclone"}  # live sync state (rclone: files not uploaded yet); leave alone
    if elsewhere(path): return 0
    for root, dirs, files in os.walk(path, topdown=True):
        dirs[:] = [d for d in dirs if d not in skip and not elsewhere(os.path.join(root, d))]
        for fn in files:
            p = os.path.join(root, fn)
            try:
                st = os.lstat(p)
                if st.st_mtime > cutoff: continue
                os.remove(p); freed += st.st_size
            except OSError: pass
    return freed

def trash_contents():
    p = {"Darwin": os.path.join(HOME, ".Trash"), "Linux": os.path.join(HOME, ".local", "share", "Trash", "files")}.get(OS)
    if not p or not os.path.isdir(p): return []
    try: return sorted(((size_of(e.path) if e.is_dir() else e.stat().st_size, e.name) for e in os.scandir(p)), reverse=True)
    except OSError: return []

def step_clean(place_sizes):
    say(""); say("[6/6] Safe clean-up")
    if MODE != "auto":
        say("  (Scan only. Run Fix to empty app caches and move old installers to 'Unbrick clean-up' for review.)")
    before = shutil.disk_usage(HOME if OS != "Windows" else os.environ.get("SystemDrive", "C:") + "\\").free
    # caches
    for label, path, safe in [x for x in places() if x[2]]:
        if not os.path.isdir(path): continue
        if MODE == "auto":
            n = clear_cache(path); say(f"  FIXED emptied {label}: {hum(n)} (apps rebuild these as needed)" if n else f"  {label}: nothing old enough to clear")
            log(f"cleared cache {path} {n}")
        else: say(f"  would empty {label} ({path})")
    # old installers in Downloads
    dl = os.path.join(HOME, "Downloads"); cutoff = time.time() - 30 * DAY; moved = load_manifest(); setaside = 0
    try: entries = list(os.scandir(dl)) if os.path.isdir(dl) else []
    except OSError: entries = []; say("  Couldn't look in Downloads (no permission).")
    if entries:
        shown = 0
        for e in entries:
            try:
                if not e.is_file(follow_symlinks=False) or cloud(e.stat()) or os.path.splitext(e.name)[1].lower() not in KINDS["Installers"] or e.stat().st_mtime > cutoff: continue
                n = e.stat().st_size
            except OSError: continue
            shown += 1
            if MODE != "auto":
                if shown <= 10: say(f"  would set aside old installer {e.name} ({hum(n)})")
                continue
            dest_dir = os.path.join(REVIEW, "Old installers " + time.strftime("%Y-%m-%d")); os.makedirs(dest_dir, exist_ok=True)
            dest = os.path.join(dest_dir, e.name); i = 1
            while os.path.exists(dest): dest = os.path.join(dest_dir, f"{i}-{e.name}"); i += 1
            try: shutil.move(e.path, dest)
            except OSError as x: log(f"move failed {e.path}: {x}"); continue
            moved.append({"from": e.path, "to": dest, "size": n, "when": time.time()}); save_manifest(moved); setaside += n
            if shown <= 10: say(f"  FIXED moved old installer {e.name} ({hum(n)}) to {dest_dir}")
        if shown > 10: say(f"  ... and {shown - 10} more")
    # trash: show only; emptying is the person's choice
    t = trash_contents()
    if t:
        say(f"  Trash holds {len(t)} item(s), {hum(sum(n for n, _ in t))}. Biggest:")
        for n, name in t[:8]: say(f"      {hum(n):>9}  {name}")
        say("  Trash is already a holding place, so Unbrick doesn't empty it for you: look through it and empty it yourself if nothing there is needed.")
    if OS == "Windows":
        if MODE == "auto":
            say("  Windows clean-up: removing superseded update files (DISM) and running Disk Cleanup's safe categories. This can take a while.")
            done = "UNBRICK-OK" in ps("Dism.exe /Online /Cleanup-Image /StartComponentCleanup; if($LASTEXITCODE -in 0,3010){'UNBRICK-OK'}", 1800)
            cats = ["Temporary Files", "Temporary Setup Files", "Downloaded Program Files", "Internet Cache Files", "Thumbnail Cache",
                    "Update Cleanup", "Windows Upgrade Log Files", "Delivery Optimization Files", "Windows Error Reporting Files", "Setup Log Files", "D3D Shader Cache"]
            keys = ",".join(f"'{c}'" for c in cats)
            done = "UNBRICK-OK" in ps("$ErrorActionPreference='Stop'; $b='HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Explorer\\VolumeCaches'; foreach($c in @(" + keys + "))"
               "{ if(Test-Path \"$b\\$c\"){ Set-ItemProperty -Path \"$b\\$c\" -Name StateFlags0777 -Value 2 -Type DWord } }; "
               "Start-Process cleanmgr.exe -ArgumentList '/sagerun:777' -Wait; 'UNBRICK-OK'", 3600) and done
            if not done: say("  WARNING: Windows clean-up didn't finish (it needs admin rights, and can take over an hour). Run Unbrick as administrator and try again.")
            else: say("  FIXED ran Windows component clean-up and Disk Cleanup (temporary files, update leftovers, thumbnails; not Downloads, not Recycle Bin).")
            say("  Windows.old, if present, is your previous Windows; remove it only via Settings > System > Storage > Temporary files once you're sure you won't go back.")
        else: say("  would run Windows component clean-up (DISM) and Disk Cleanup's safe categories")
    if MODE == "auto":
        time.sleep(1)
        after = shutil.disk_usage(HOME if OS != "Windows" else os.environ.get("SystemDrive", "C:") + "\\").free
        say(""); say(f"Freed {max(0, after - before) / GB:.2f} GB.")
        if setaside: say(f"Set aside {hum(setaside)} of old installers in '{REVIEW}'. Look through it, then delete the folder to free that too.")
        if setaside: say("To put them back: run Disk space doctor > Undo.")

def undo():
    m = load_manifest(); left = []
    if not m: say("Nothing to undo: Disk space doctor hasn't moved anything."); return 0
    for r in m:
        if not os.path.exists(r["to"]): continue
        dest = r["from"]
        i = 1
        while os.path.lexists(dest): dest = os.path.splitext(r["from"])[0] + (" (restored)" if i == 1 else f" (restored {i})") + os.path.splitext(r["from"])[1]; i += 1
        try: os.makedirs(os.path.dirname(dest), exist_ok=True); shutil.move(r["to"], dest); say(f"  put back {dest}")
        except OSError: left.append(r); say(f"  could not put back {r['to']}")
    save_manifest(left); say("Done." if not left else "Some files could not be put back; they are still in 'Unbrick clean-up'."); return 0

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
    cols = ["#4e79a7", "#f28e2b", "#59a14f", "#e15759", "#76b7b2", "#edc948", "#b07aa1", "#ff9da7", "#9c755f", "#bab0ac"]
    boxes = "".join(f'<div class="b" style="left:{x}%;top:{y}%;width:{w}%;height:{h}%;background:{cols[i % 10]}" title="{html.escape(l)} {hum(n)}">'
                    f'{html.escape(l)}<br>{hum(n)}</div>' for i, ((l, n), x, y, w, h) in enumerate(out))
    page = ("<!doctype html><meta charset=utf-8><title>Disk space</title><style>body{font:14px system-ui;margin:16px;background:#fff;color:#222}"
            ".m{position:relative;width:100%;height:70vh}.b{position:absolute;box-sizing:border-box;border:2px solid #fff;color:#fff;"
            "padding:4px;overflow:hidden;font-size:12px}</style><h1>What fills the disk</h1><p>Each box's size matches how much space it uses "
            f"({hum(tot)} shown).</p><div class=m>{boxes}</div>")
    with open(path, "w", encoding="utf-8") as f: f.write(page)

def main():
    if len(sys.argv) > 1 and sys.argv[1] == "undo": return undo()
    say("Disk space doctor: finding what fills the disk" + (", then cleaning only safe things." if MODE == "auto" else " (scan only, nothing is changed)."))
    step_disks()
    t0 = time.time(); tops, kinds, big, bysize = walk_home(t0 + 240)
    if time.time() - t0 > 239: say("  (Stopped counting after 4 minutes; numbers below are lower than the real totals.)")
    step_big(tops)
    place_sizes = []
    for label, p, safe in places():
        if os.path.isdir(p): place_sizes.append((label, size_of(p, time.time() + 60), safe))
    step_kinds(kinds, big, place_sizes)
    step_hidden()
    groups, waste = step_dupes(bysize, time.time() + 180)
    step_clean(place_sizes)
    rep = os.path.join(STICK, "Reports")
    try:
        os.makedirs(rep, exist_ok=True); stamp = time.strftime("%Y%m%d-%H%M%S")
        rows = list(kinds.items()) + [(l, n) for l, n, _ in place_sizes] + ([("Duplicate copies", waste)] if waste else [])
        hp = os.path.join(rep, f"diskspace-{stamp}.html"); treemap(rows, hp); say(""); say(f"Picture of what fills the disk: {hp}")
        with open(os.path.join(rep, f"diskspace-{stamp}.log"), "w") as f: f.write("\n".join(LOG))
    except OSError: pass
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
