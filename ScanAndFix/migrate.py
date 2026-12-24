#!/usr/bin/env python3
"""Unbrick "Move to a new computer": copies a person's stuff off an old (or dying) computer. Mac, Windows, Linux.

Works from the old computer itself, from its disk plugged into another computer (mounted read-only), or from the
stick's rescue system. Windows -> Mac and Mac -> Windows both work: everything is saved in plain, standard formats.
  1 person     whose stuff is it? finds the home folders on the old computer or disk
  2 space      is there room where it is going?
  3 files      Documents, Desktop, Pictures, Videos, Music, Downloads, copied with a checksum for every file
  4 bookmarks  Chrome, Edge, Firefox and Safari bookmarks, saved as bookmarks.html, which every browser can import
  5 email      where the mail is kept, a copy of local mail files, and how to move it the official way
  6 fonts      fonts the person added
  7 apps       a list of installed apps and where to get each one on the new computer
  8 wifi       the names of Wi-Fi networks it knew (never the passwords)
  9 check      re-reads every copied file and compares its checksum
 10 guide      a plain step-by-step "now on the new computer" guide, saved next to the copy
MODE=scan explains only (nothing is written anywhere). MODE=auto copies. It never writes to the old computer.
A stopped copy carries on where it left off. Unreadable files are skipped and listed.
Usage: migrate.py [--from PATH] [--to PATH] [--user NAME]   |   migrate.py undo   (moves the last copy aside, on the same drive)
"""
import os, sys, re, json, time, errno, shutil, signal, stat, hashlib, sqlite3, plistlib, platform, tempfile, html, subprocess, glob

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPORTS = os.path.join(STICK, "Reports"); LOG = None; LAST = os.path.join(REPORTS, "migrate-last.json")
FOLDERS = ["Documents", "Desktop", "Pictures", "Videos", "Movies", "Music", "Downloads"]
SKIP_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini", ".localized"}

for _s in (sys.stdout, sys.stderr):   # a name the console can't show must not stop the job half-way
    try: _s.reconfigure(errors="replace")
    except Exception: pass
def say(s=""): print(s, flush=True)
def log(s):
    global LOG
    try:
        if LOG is None:
            os.makedirs(REPORTS, exist_ok=True); LOG = open(os.path.join(REPORTS, "migrate-log.txt"), "a", encoding="utf-8", errors="replace")
            LOG.write(f"\n==== {time.ctime()} MODE={MODE}\n")
        LOG.write(s + "\n"); LOG.flush()
    except Exception: pass
def human(n):
    for u in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB": return f"{n:.0f} {u}" if u == "bytes" else f"{n:.1f} {u}"
        n /= 1024

def person(): return os.environ.get("UNBRICK_HOME") or os.path.expanduser("~")     # as administrator "~" is not the person's own folder
def give_back(p):
    """Made as administrator: a new file belongs to whoever owns the folder it is in, or they couldn't change or delete it."""
    try:
        o = os.stat(os.path.dirname(p))
        if os.geteuid() == 0 and o.st_uid: os.lchown(p, o.st_uid, o.st_gid)
    except (OSError, AttributeError): pass
def mkdirs(d):
    if os.path.isdir(d): return
    if os.path.dirname(d) != d: mkdirs(os.path.dirname(d))
    os.mkdir(d); give_back(d)
def lp(p):
    """Windows refuses paths longer than about 250 letters unless they are written like this."""
    return p if OS != "Windows" or len(p) < 240 or p.startswith("\\\\?\\") else "\\\\?\\" + ("UNC" + p[1:] if p.startswith("\\\\") else p)

class Gone(Exception):
    """The drive with the copy, or the old disk, was unplugged half-way."""

class Meter:
    """A line now and then, so a long job is never silent: after 10 seconds, then less and less often."""
    def __init__(self, what, total=0): self.what, self.total, self.n, self.done, self.t0, self.gap, self.next = what, total, 0, 0, time.time(), 20, time.time() + 10
    def add(self, size, files=0):
        self.done += size; self.n += files; now = time.time()
        if now < self.next: return
        self.next = now + self.gap; self.gap = min(self.gap * 1.5, 300)
        if not self.total: say(f"  still {self.what}: {self.n:,} files so far"); return
        left = max(0, self.total - self.done) * (now - self.t0) / max(1, self.done) / 60
        say(f"  {self.what} {human(self.done)} of {human(self.total)}" + (f", about {left:.0f} minutes left" if 1.5 <= left < 120 else f", about {left / 60:.0f} hours left" if left >= 120 else ""))
METER = None

# ---------- 1 person ----------
def source_os(home):
    if os.path.isdir(os.path.join(home, "AppData")): return "Windows"
    if os.path.isdir(os.path.join(home, "Library")): return "Mac"
    return "Linux"

def find_homes(src):
    """src may be a home folder, or the root of a disk (C:\\, /Volumes/Old, /mnt/old)."""
    if not os.path.isdir(os.path.join(src, "Users")) and (any(os.path.isdir(os.path.join(src, f)) for f in ("Documents", "Desktop"))
            or any(os.path.isdir(os.path.join(src, f)) for f in linux_folders(src))): return [src]
    homes = []
    for base in ("Users", "home"):
        for h in sorted(glob.glob(os.path.join(src, base, "*"))):
            n = os.path.basename(h)
            if n in ("Public", "Default", "Default User", "All Users", "Shared", "Guest", "defaultuser0") or n.startswith("."): continue
            if os.path.isdir(h) and not os.path.islink(h): homes.append(h)
    return homes

def disk_root(home):
    """The top of the old system, for apps, fonts and Wi-Fi (the old disk's root, or / when running on it)."""
    p = os.path.dirname(os.path.dirname(os.path.abspath(home)))
    return p

# ---------- 3 files (copy with checksums, resumable) ----------
def sha256(path):
    h = hashlib.sha256()
    with open(lp(path), "rb") as f:
        try: os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)      # from the drive itself, not from what memory still holds
        except (AttributeError, OSError): pass
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
            if METER: METER.add(len(b))
    return h.hexdigest()

def flush():
    try: os.sync()      # really on the stick, before it is checked or pulled out
    except (AttributeError, OSError): pass

def walk(top):
    for d, dirs, files in os.walk(top, onerror=lambda e: SKIPPED.append((getattr(e, "filename", top), "folder could not be read: " + why(e)))):
        for x in list(dirs):
            if is_link(os.path.join(d, x)):
                dirs.remove(x)
                if x not in ("My Music", "My Pictures", "My Videos"): LINKS.append(os.path.join(d, x))   # Windows' own old shortcuts
        for f in files:
            if f in SKIP_NAMES or f in ("My Music", "My Pictures", "My Videos"): continue
            p = os.path.join(d, f)
            if os.path.islink(p): LINKS.append(p); continue
            if f.startswith(".") and f.endswith(".icloud"): SKIPPED.append((p, "only in iCloud, not on this computer: sign in to iCloud to get it")); continue
            yield p

def is_link(p):
    """A symlink, or a Windows junction."""
    try: return os.path.islink(p) or getattr(os.lstat(p), "st_reparse_tag", 0) == 0xA0000003
    except OSError: return False
LINKS = []; CLAIMED = {}; SAVE = None; RENAMED = []; PLACE = {}      # PLACE: where the copy goes and comes from, to notice an unplugged drive

SKIPPED = []
BAD = re.compile(r'[<>:"|?*\\\x00-\x1f]|[. ]$')
def storable(key):
    """A name with ? or : can't be stored on most sticks: the same name without them, plus a short mark so two can't clash."""
    out = []
    for x in key.split(os.sep):
        if BAD.search(x):
            b, e = os.path.splitext(x); x = f"{BAD.sub('_', b)} ({hashlib.sha256(x.encode('utf-8', 'surrogatepass')).hexdigest()[:4]}){BAD.sub('_', e)}"
        out.append(x)
    return os.sep.join(out)
def why(e, st=None):
    if getattr(e, "winerror", None) in (32, 33): return "in use by another program: close it and try again"
    n = getattr(e, "errno", None); big = st is not None and st.st_size >= 1 << 32
    if n == errno.EFBIG or (big and n == errno.EINVAL): return "too big for this stick: its format can't hold files over 4 GB, so use another drive for it"
    if n == errno.ENOSPC: return "no room left where the copy goes"
    if n in (errno.EPERM, errno.EACCES): HIDDEN.append(1); return "this computer didn't allow it to be read"
    if n == errno.EIO: return "a read or write error (a disk may be failing)"
    if n in (errno.EDEADLK, errno.ETIMEDOUT): return "only in the cloud, and it could not be downloaded"
    return str(e.strerror or e)
HIDDEN = []
def copy_tree(src, dst, manifest, apply, prefix):
    """Copies src into dst. manifest maps relative path -> [size, mtime, sha256]; files already there are skipped."""
    n = total = 0
    for p in walk(src):
        try: st = os.stat(p)
        except OSError as e: SKIPPED.append((p, why(e))); continue
        if not stat.S_ISREG(st.st_mode): continue      # a program's pipe or socket: nothing to copy, and reading it would hang
        if not apply:
            n += 1; total += st.st_size
            if METER: METER.add(0, 1)
            continue
        rel = os.path.relpath(p, src)
        if copy_file(p, st, os.path.join(dst, rel), os.path.join(prefix, rel), manifest): n += 1; total += st.st_size
    return n, total

LAST_SAVE = [0]
def copy_file(p, st, out, key, manifest):
    """Copies one file and records it. True when a good copy is there."""
    safe = storable(key); alt = os.path.join(out[:-len(key)], safe) if safe != key and out.endswith(key) else None
    for o, k in ((out, key), (alt, safe)):
        m = manifest.get(k) if o else None
        if m and m[0] == st.st_size and int(m[1]) == int(st.st_mtime) and os.path.isfile(lp(o)) and os.path.getsize(lp(o)) == st.st_size: return True
    try:
        try: h = _copy(p, st, out)
        except OSError as e:
            if e.errno != errno.EINVAL or not alt: raise
            h = _copy(p, st, alt); key = safe; RENAMED.append(p); log(f"renamed {p} -> {alt}")
        manifest[key] = [st.st_size, int(st.st_mtime), h]
        if SAVE and time.time() - LAST_SAVE[0] > 20: SAVE(); LAST_SAVE[0] = time.time()   # so a copy that is cut off carries on from here
        return True
    except OSError as e:
        if PLACE and not os.path.isdir(PLACE["from"]): raise Gone("The old computer's disk was unplugged, or stopped answering.")
        SKIPPED.append((p, why(e, st)))
        return False

def _copy(p, st, out):
    if PLACE:      # never carry on into an empty folder on the computer's own disk after the stick is pulled out
        try: there = os.stat(PLACE["to"]).st_dev == PLACE["dev"]
        except OSError: there = False
        if not there: raise Gone("The stick or drive with the copy was unplugged.")
    if OS == "Windows": os.makedirs(lp(os.path.dirname(out)), exist_ok=True)
    else: mkdirs(os.path.dirname(out))
    h = hashlib.sha256(); tmp = lp(out + ".unbrick-part")
    try:
        with open(p, "rb") as fi, open(tmp, "wb") as fo:
            for b in iter(lambda: fi.read(1 << 20), b""):
                h.update(b); fo.write(b)
                if METER: METER.add(len(b))
        os.replace(tmp, lp(out))
    except BaseException:
        try: os.remove(tmp)
        except OSError: pass
        raise
    try: os.utime(lp(out), (st.st_atime, st.st_mtime))
    except OSError: pass
    give_back(out)
    return h.hexdigest()

# ---------- 4 bookmarks ----------
def chromium_bookmarks(path):
    d = json.load(open(path, encoding="utf-8"))
    def conv(node):
        if node.get("type") == "url": return {"title": node.get("name", ""), "url": node.get("url", "")}
        return {"title": node.get("name", ""), "children": [conv(c) for c in node.get("children", [])]}
    return [conv(v) for k, v in d.get("roots", {}).items() if isinstance(v, dict) and v.get("children")]

def firefox_bookmarks(path):
    tmp = tempfile.mkdtemp(); db = os.path.join(tmp, "p.sqlite"); shutil.copy2(path, db)   # read a copy, never the original
    if os.path.isfile(path + "-wal"): shutil.copy2(path + "-wal", db + "-wal")               # the newest bookmarks, when Firefox is open
    try:
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        rows = c.execute("SELECT b.id, b.parent, b.type, b.title, p.url FROM moz_bookmarks b LEFT JOIN moz_places p ON b.fk=p.id ORDER BY b.parent, b.position").fetchall()
        c.close()
    finally: shutil.rmtree(tmp, ignore_errors=True)
    kids = {}
    for i, par, typ, title, url in rows: kids.setdefault(par, []).append((i, typ, title, url))
    def conv(i, typ, title, url):
        if typ == 1:
            return None if not url or url.startswith("place:") else {"title": title or url, "url": url}
        ch = [x for x in (conv(*k) for k in kids.get(i, [])) if x]
        return {"title": title or "Folder", "children": ch} if ch else None
    return [x for x in (conv(*k) for k in kids.get(1, [])) if x]

def safari_bookmarks(path):
    d = plistlib.load(open(path, "rb"))
    def conv(n):
        if n.get("WebBookmarkType") == "WebBookmarkTypeLeaf":
            return {"title": (n.get("URIDictionary") or {}).get("title") or n.get("URLString", ""), "url": n.get("URLString", "")}
        if n.get("WebBookmarkType") == "WebBookmarkTypeList":
            ch = [x for x in (conv(c) for c in n.get("Children", [])) if x]
            t = {"BookmarksBar": "Favourites", "BookmarksMenu": "Bookmarks Menu"}.get(n.get("Title"), n.get("Title") or "Folder")
            return {"title": t, "children": ch} if ch else None
        return None
    r = conv(d); return r["children"] if r else []

def to_html(tree):
    """The Netscape bookmarks.html format: Chrome, Edge, Firefox and Safari all import it."""
    out = ["<!DOCTYPE NETSCAPE-Bookmark-file-1>", '<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">',
           "<TITLE>Bookmarks</TITLE>", "<H1>Bookmarks</H1>", "<DL><p>"]; count = [0]
    def emit(nodes, ind):
        for n in nodes:
            if "url" in n:
                if not n["url"].lower().startswith(("http", "ftp", "file")): continue
                out.append(f'{ind}<DT><A HREF="{html.escape(n["url"], True)}">{html.escape(n["title"] or n["url"])}</A>'); count[0] += 1
            else:
                out.append(f"{ind}<DT><H3>{html.escape(n['title'])}</H3>"); out.append(f"{ind}<DL><p>"); emit(n["children"], ind + "    "); out.append(f"{ind}</DL><p>")
    emit(tree, "    "); out.append("</DL><p>")
    return "\n".join(out) + "\n", count[0]

def browser_sources(home):
    L = lambda *p: os.path.join(home, *p); found = []
    for name, base in (("Chrome", L("AppData", "Local", "Google", "Chrome", "User Data")), ("Edge", L("AppData", "Local", "Microsoft", "Edge", "User Data")),
                       ("Chrome", L("Library", "Application Support", "Google", "Chrome")), ("Edge", L("Library", "Application Support", "Microsoft Edge")),
                       ("Chrome", L(".config", "google-chrome")), ("Chromium", L(".config", "chromium")), ("Brave", L("AppData", "Local", "BraveSoftware", "Brave-Browser", "User Data")),
                       ("Brave", L("Library", "Application Support", "BraveSoftware", "Brave-Browser"))):
        for f in sorted(glob.glob(os.path.join(base, "*", "Bookmarks"))):
            found.append((f"{name} ({os.path.basename(os.path.dirname(f))})", "chromium", f))
    for base in (L("AppData", "Roaming", "Mozilla", "Firefox", "Profiles"), L("Library", "Application Support", "Firefox", "Profiles"), L(".mozilla", "firefox")):
        for f in sorted(glob.glob(os.path.join(base, "*", "places.sqlite"))):
            found.append((f"Firefox ({os.path.basename(os.path.dirname(f))})", "firefox", f))
    if os.path.isfile(L("Library", "Safari", "Bookmarks.plist")): found.append(("Safari", "safari", L("Library", "Safari", "Bookmarks.plist")))
    return found

# ---------- 5 email ----------
def email_stores(home):
    L = lambda *p: os.path.join(home, *p); r = []
    for p in glob.glob(L("Documents", "Outlook Files", "*.pst")) + glob.glob(L("AppData", "Local", "Microsoft", "Outlook", "*.pst")):
        r.append(("Outlook data file (.pst)", p, "file", "Outlook on the new computer: File > Open & Export > Open Outlook Data File. On a Mac, new Outlook: Tools > Import > Outlook for Windows archive file (.pst)."))
    for p in glob.glob(L("AppData", "Local", "Microsoft", "Outlook", "*.ost")):
        r.append(("Outlook offline copy (.ost)", p, "pointer", "This is only a copy of a mail server's mail. Just add the account in Outlook on the new computer and it comes back. Not copied."))
    for p in glob.glob(L("AppData", "Roaming", "Thunderbird", "Profiles", "*")) + glob.glob(L("Library", "Thunderbird", "Profiles", "*")) + glob.glob(L(".thunderbird", "*.default*")):
        if os.path.isdir(p): r.append(("Thunderbird profile", p, "dir", "Install Thunderbird, then: Tools > Import > Import from another Thunderbird installation, and pick this copied folder."))
    if os.path.isdir(L("Library", "Mail")):
        r.append(("Apple Mail", L("Library", "Mail"), "dir", "On a Mac: Mail > File > Import Mailboxes > Apple Mail, pick this folder. On Windows: install Thunderbird and use its ImportExportTools NG add-on to import the .mbox folders, or just add the account (mail kept on the server comes back by itself)."))
    if glob.glob(L("Library", "Group Containers", "UBF8T346G9.Office", "Outlook")):
        r.append(("Outlook for Mac", glob.glob(L("Library", "Group Containers", "UBF8T346G9.Office", "Outlook"))[0], "pointer",
                  "On the OLD Mac, Outlook: File > Export > save a .olm file, then on the new computer: Tools > Import. Not copied (only Outlook can read it)."))
    return r

def dir_size(p):
    t = os.path.getsize(p) if os.path.isfile(p) else 0
    for d, _, fs in os.walk(p):
        for f in fs:
            try: t += os.lstat(os.path.join(d, f)).st_size
            except OSError: pass
    return t

# ---------- 6 fonts ----------
def font_files(home, root, sos):
    dirs = [os.path.join(home, "Library", "Fonts"), os.path.join(home, "AppData", "Local", "Microsoft", "Windows", "Fonts"),
            os.path.join(home, ".fonts"), os.path.join(home, ".local", "share", "fonts")]
    if sos == "Mac": dirs.append(os.path.join(root, "Library", "Fonts"))   # added for all users (Apple's own are in /System)
    out = []
    for d in dirs:
        for dd, _, fs in os.walk(d):
            out += [os.path.join(dd, f) for f in fs if f.lower().endswith((".ttf", ".otf", ".ttc", ".otc", ".dfont", ".woff", ".woff2"))]
    return out

# ---------- 7 apps ----------
WHERE = [  # (pattern, name, where to get it) -- official places only
    (r"chrome", "Google Chrome", "google.com/chrome"), (r"firefox", "Firefox", "mozilla.org/firefox"), (r"edge", "Microsoft Edge", "microsoft.com/edge"),
    (r"brave", "Brave", "brave.com"), (r"office|word|excel|powerpoint|outlook|onenote|microsoft 365", "Microsoft Office / 365", "office.com (sign in, then Install apps)"),
    (r"teams", "Microsoft Teams", "microsoft.com/microsoft-teams/download-app"), (r"onedrive", "OneDrive", "onedrive.com (built into Windows)"),
    (r"zoom", "Zoom", "zoom.us/download"), (r"slack", "Slack", "slack.com/downloads"), (r"skype", "Skype", "replaced by Microsoft Teams"),
    (r"whatsapp", "WhatsApp", "whatsapp.com/download"), (r"spotify", "Spotify", "spotify.com/download"), (r"vlc", "VLC", "videolan.org"),
    (r"dropbox", "Dropbox", "dropbox.com/install"), (r"google drive|drive file stream", "Google Drive", "google.com/drive/download"),
    (r"icloud", "iCloud", "Built into Mac; on Windows from the Microsoft Store"), (r"itunes|apple music", "iTunes / Apple Music", "Built into Mac (Music app); on Windows from the Microsoft Store"),
    (r"acrobat|adobe reader", "Adobe Acrobat Reader", "get.adobe.com/reader"), (r"photoshop|lightroom|illustrator|premiere|creative cloud", "Adobe Creative Cloud apps", "adobe.com (sign in, Creative Cloud app)"),
    (r"steam", "Steam", "store.steampowered.com/about"), (r"discord", "Discord", "discord.com/download"), (r"telegram", "Telegram", "desktop.telegram.org"),
    (r"signal", "Signal", "signal.org/download"), (r"libreoffice", "LibreOffice", "libreoffice.org/download"), (r"gimp", "GIMP", "gimp.org/downloads"),
    (r"7-zip", "7-Zip (Windows only)", "7-zip.org; on a Mac, Archive Utility is built in, or The Unarchiver from the App Store"),
    (r"notepad\+\+", "Notepad++ (Windows only)", "notepad-plus-plus.org; on a Mac try BBEdit or TextEdit"), (r"visual studio code|vscode", "Visual Studio Code", "code.visualstudio.com"),
    (r"kindle", "Kindle", "amazon.com/kindle-dl-for-pc (Mac: App Store)"), (r"evernote", "Evernote", "evernote.com/download"), (r"1password", "1Password", "1password.com/downloads"),
    (r"bitwarden", "Bitwarden", "bitwarden.com/download"), (r"malwarebytes", "Malwarebytes", "malwarebytes.com"), (r"pages|numbers|keynote", "Pages / Numbers / Keynote", "Mac App Store; on Windows use icloud.com in a browser"),
    (r"garageband|imovie|final cut|logic", "Apple creative apps (Mac only)", "Mac App Store"),
]
NOISE = re.compile(r"^(common files|windows|microsoft\.net|internet explorer|windowsapps|modifiablewindowsapps|reference assemblies|uninstall|msbuild|windows (defender|mail|media player|nt|photo viewer|portable devices|security|sidebar)|package cache|dotnet|intel|amd|nvidia corporation|realtek|utilities|safari|app store|system preferences|system settings)$", re.I)

def installed_apps(home, root, sos):
    names = set()
    if sos == "Windows":
        for d in ("Program Files", "Program Files (x86)"):
            for p in glob.glob(os.path.join(root, d, "*")):
                if os.path.isdir(p): names.add(os.path.basename(p))
        for p in glob.glob(os.path.join(home, "AppData", "Local", "Programs", "*")): names.add(os.path.basename(p))
    elif sos == "Mac":
        for d in (os.path.join(root, "Applications"), os.path.join(home, "Applications")):
            for p in glob.glob(os.path.join(d, "*.app")) + glob.glob(os.path.join(d, "*", "*.app")): names.add(os.path.basename(p)[:-4])
    else:
        for p in glob.glob(os.path.join(root, "usr", "share", "applications", "*.desktop")) + glob.glob(os.path.join(home, ".local", "share", "applications", "*.desktop")):
            try: m = re.search(r"^Name=(.+)$", open(p, encoding="utf-8", errors="replace").read(), re.M); names.add(m.group(1).strip()) if m else None
            except OSError: pass
    out = []
    for n in sorted(names, key=str.lower):
        if NOISE.match(n): continue
        hit = next(((nm, w) for pat, nm, w in WHERE if re.search(pat, n, re.I)), None)
        out.append((n, hit[1] if hit else "the maker's own website, or the App Store / Microsoft Store"))
    return out

# ---------- 8 wifi names ----------
def wifi_names(root, sos):
    names = set()
    if sos == "Windows":
        for p in glob.glob(os.path.join(root, "ProgramData", "Microsoft", "Wlansvc", "Profiles", "Interfaces", "*", "*.xml")):
            try:
                m = re.search(r"<name>([^<]+)</name>", open(p, encoding="utf-8", errors="replace").read())
                if m: names.add(html.unescape(m.group(1)))
            except OSError: pass
    elif sos == "Mac":
        for p in (os.path.join(root, "Library", "Preferences", "com.apple.wifi.known-networks.plist"),
                  os.path.join(root, "Library", "Preferences", "SystemConfiguration", "com.apple.airport.preferences.plist")):
            try: d = plistlib.load(open(p, "rb"))
            except Exception: continue
            for k, v in d.items():
                if k.startswith("wifi.network.ssid."): names.add(k[len("wifi.network.ssid."):])
            for v in (d.get("KnownNetworks") or {}).values():
                s = v.get("SSIDString") if isinstance(v, dict) else None
                if s: names.add(s)
        if not names and root == "/" and OS == "Darwin":
            try: o = subprocess.run(["networksetup", "-listpreferredwirelessnetworks", "en0"], capture_output=True, text=True, errors="replace", timeout=20).stdout
            except (OSError, subprocess.SubprocessError): o = ""
            names |= {l.strip() for l in o.splitlines()[1:] if l.strip()}
    else:
        for p in glob.glob(os.path.join(root, "etc", "NetworkManager", "system-connections", "*")):
            try:
                m = re.search(r"^ssid=(.+)$", open(p, encoding="utf-8", errors="replace").read(), re.M)
                if m: names.add(m.group(1).strip())
            except OSError: pass
    return sorted(names, key=str.lower)

# ---------- 10 guide ----------
def guide(sos, dest, bm_files, mail, nfonts, apps, wifi, others=()):
    L = ["NOW ON THE NEW COMPUTER", "=" * 23, f"Your things were copied from a {sos} computer into this folder:", f"  {dest}", "",
         "1. Plug in the stick or drive with this folder on it.", "",
         "2. Your files: open the 'Files' folder. Drag Documents, Desktop, Pictures, Videos/Movies, Music and Downloads into the",
         "   folders with the same names on the new computer (on a Mac: Finder > your name; on Windows: File Explorer > This PC).",
         "   Videos from Windows go in Movies on a Mac, and the other way round.", ""]
    if bm_files:
        L += ["3. Bookmarks: in the 'Bookmarks' folder there is one bookmarks.html per browser. Import it:",
              "   Chrome / Edge: Settings > Import bookmarks and settings > 'Bookmarks HTML file'",
              "   Firefox: Bookmarks > Manage bookmarks > Import and Backup > Import Bookmarks from HTML",
              "   Safari: File > Import From > Bookmarks HTML File", ""]
    if mail:
        L += ["4. Email: most mail lives on the mail server, so just sign in to your email on the new computer first.", "   Then, for mail that was only on the old computer:"]
        L += [f"   - {k}: {h}" for k, _, _, h in mail] + [""]
    if nfonts: L += [f"5. Fonts ({nfonts}): open the 'Fonts' folder, select them all and double-click (Mac: Install in Font Book; Windows: right-click > Install).",
                     "   .ttf and .otf fonts work on both Mac and Windows; .dfont fonts are Mac only.", ""]
    if apps: L += ["6. Apps: apps can't be copied between computers; install each one fresh. 'Apps.txt' lists them with where to get each.", ""]
    if wifi: L += [f"7. Wi-Fi: 'WiFi networks.txt' lists the {len(wifi)} networks the old computer knew (names only). Join the ones you use; the",
                   "   password is usually on a sticker on the router.", ""]
    L += ["8. Sign in to your accounts (Microsoft, Apple, Google), and to OneDrive, iCloud, Dropbox or Google Drive if you used them:",
          "   anything kept there comes back by itself.", "",
          "9. Keep the old computer and this copy for a few weeks, until you're sure nothing is missing.",
          "   'Could not copy.txt' (if there is one) lists files that could not be copied."]
    if others: L += ["", "NOT copied: these are also in the person's folder on the old computer. Copy them yourself if you need them:"] + [f"   {x}" for x in others]
    return "\n".join(L) + "\n"

# ---------- main ----------
def main():
    a = sys.argv[1:]
    def opt(k):
        return a[a.index(k) + 1] if k in a and a.index(k) + 1 < len(a) else None
    apply = MODE == "auto"
    if a[:1] == ["undo"]: return undo()
    src = os.path.abspath(os.path.expanduser(opt("--from") or person())); user = opt("--user")
    if not opt("--from") and not find_homes(src):   # rescue system: look for the old computer's disk, mounted
        for c in sorted(glob.glob("/media/*/*") + glob.glob("/run/media/*/*") + glob.glob("/media/*") + glob.glob("/mnt/*") + glob.glob("/Volumes/*")):
            if os.path.isdir(os.path.join(c, "Users")) or os.path.isdir(os.path.join(c, "home")):
                if find_homes(c) and os.path.realpath(c) != os.path.realpath(STICK): src = c; break
    say("Move to a new computer" + ("" if apply else "  (check only: nothing is copied; press Fix to copy)"))
    say(f"[1/10] Whose stuff?\n  How it works: looks for the home folders on the old computer or disk ({src}).")
    if not os.path.isdir(src): say("  That folder or disk isn't there. Plug the old disk in, or start the old computer from the stick."); return 1
    homes = find_homes(src)
    if user: homes = [h for h in homes if os.path.basename(h).lower() == user.lower()]
    if not homes: say("  No home folders found there. Run Unbrick on the old computer itself, or plug its disk in and try again."); return 1
    if len(homes) > 1:
        say("  More than one person uses this computer: " + ", ".join(os.path.basename(h) for h in homes))
        say("  Each person gets their own folder in the copy.")
    dest_root = os.path.abspath(os.path.expanduser(opt("--to") or os.path.join(STICK, "Migrate")))
    if os.path.realpath(dest_root).startswith(os.path.realpath(src) + os.sep) and os.path.realpath(src) != "/" or os.path.realpath(dest_root) == os.path.realpath(src):
        say("  The copy can't go onto the old computer itself. Plug in the Unbrick stick, open Unbrick from it and try again."); return 1
    rc = 0; SUM.update(files=0, size=0, short=0, bad=0, dests=[])
    try:
        for home in homes: rc |= one(home, dest_root, apply)
    except Gone as e:
        say(f"\nSTOPPED: {e} Plug it back in and press Fix again: it carries on where it left off."); return 1
    if apply: flush()
    amount = f"{SUM['files']:,} files ({human(SUM['size'])})"
    if rc:
        say(f"\n  Details: {os.path.join(REPORTS, 'migrate-log.txt')}")
        if SUM["short"]: say(f"Nothing more was copied: there isn't enough room in {dest_root}. Make room there, or run Unbrick from a bigger drive, then press Fix again.")
        else: say("FINISHED, BUT NOT EVERYTHING WAS COPIED (see above). Keep the old computer; press Fix again to retry what is missing.")
        return rc
    if apply: say(f"\nDone. {amount} copied and checked. On the new computer, open 'Now on the new computer.txt' in {SUM['dests'][0]}.")
    elif SUM["short"]: say(f"\nNothing was copied. {amount} would not fit in {dest_root}. Make room there, or run Unbrick from a bigger drive.")
    elif SUM["bad"]: say(f"\nNothing was copied. {amount} can be copied, but {SUM['bad']} files or folders can't be read (see WARNING above). Sort that out first, or press Fix to copy the rest to {dest_root}.")
    else: say(f"\nNothing was copied. {amount} can be copied and there is room. Press Fix to copy them to {dest_root}.")
    return rc
SUM = {}

def one(home, dest_root, apply):
    global SAVE, METER
    SKIPPED.clear(); LINKS.clear(); CLAIMED.clear(); RENAMED.clear(); HIDDEN.clear(); PLACE.clear(); SAVE = None
    sos = source_os(home); root = disk_root(home); who = os.path.basename(home.rstrip(os.sep)) or "user"
    dest = pick_dest(dest_root, re.sub(r"[^\w.-]", "_", who), home, root); man_p = os.path.join(dest, ".unbrick-manifest.json")
    say(f"\n== {who} (a {sos} computer)"); log(f"home={home} os={sos} root={root} dest={dest}")
    manifest = {}
    if apply:
        mkdirs(dest); PLACE.update({"to": dest, "from": home, "dev": os.stat(dest).st_dev})
        try:
            with open(man_p) as f: manifest = json.load(f)
        except Exception: manifest = {}
        with open(os.path.join(dest, ".unbrick-source.json"), "w") as f: json.dump({"id": source_id(home, root)}, f)
        if manifest: say(f"  Carrying on from an earlier copy ({len(manifest)} files already done).")
        if not remember(dest): say(f"  WARNING: the list for Undo could not be saved. To undo this copy, delete the folder {dest} yourself.")
    def save():      # whole or not at all: a half-written list would lose track of the copy
        try:
            with open(man_p + ".tmp", "w") as f: json.dump(manifest, f)
            os.replace(man_p + ".tmp", man_p)
        except OSError as e: log(f"list of copied files: {e}")
    if apply: SAVE = save
    folders = [f for f in FOLDERS if os.path.isdir(os.path.join(home, f))]
    folders += [f for f in linux_folders(home) if f not in folders and os.path.isdir(os.path.join(home, f))] if sos == "Linux" else []

    say("[2/10] Room where it is going\n  How it works: adds up the size of the folders and compares it with the free space at the destination.")
    mail = email_stores(home); METER = Meter("counting")
    count = {f: copy_tree(os.path.join(home, f), "", {}, False, "") for f in folders}
    for _, p, how, _ in mail:      # on a Mac the mail folder is hidden without Full Disk Access: say so before copying, not after
        try:
            if how == "dir": os.listdir(p)
        except OSError as e: SKIPPED.append((p, "folder could not be read: " + why(e)))
    need = sum(t for _, t in count.values()) + sum(dir_size(p) for _, p, how, _ in mail if how != "pointer")
    for k, m in manifest.items():      # what an earlier, stopped copy already did needs no more room
        p = os.path.join(dest, k)
        if os.path.isfile(lp(p)) and os.path.getsize(lp(p)) == m[0]: need -= m[0]
    need = max(0, need)
    try: free = shutil.disk_usage(dest if os.path.isdir(dest) else dest_root if os.path.isdir(dest_root) else os.path.dirname(dest_root)).free
    except OSError: free = None
    say(f"  About {human(need)} to copy" + (f"; {human(free)} free there." if free is not None else "."))
    if free is not None and need > free:
        say(f"  Not enough room: {human(need - free)} more is needed."); SUM["short"] = 1
        if apply: return 1
    near = dest_root
    while not os.path.isdir(near) and os.path.dirname(near) != near: near = os.path.dirname(near)
    try:
        if os.stat(near).st_dev == os.stat(home).st_dev: say("  WARNING: the copy goes on the same disk as the originals, so both would be lost together. Better: run Unbrick from the stick.")
    except OSError: pass

    rc = 0
    say("[3/10] Your files\n  How it works: copies each file, with a checksum (a fingerprint) so the copy can be proved identical; a stopped copy carries on.")
    if apply: SKIPPED.clear(); LINKS.clear(); HIDDEN.clear(); METER = Meter("copied", need)      # counted above; now for real
    for f in folders:
        n, t = copy_tree(os.path.join(home, f), os.path.join(dest, "Files", f), manifest, apply, os.path.join("Files", f)) if apply else count[f]
        SUM["files"] += n; SUM["size"] += t
        say(f"  {f}: {n:,} files, {human(t)}" + (" copied" if apply else "")); log(f"{f} {n} {t}")
        if apply: save()
    if not folders: say("  None of the usual folders were found."); rc = 1 if apply else 0
    try: others = sorted(x for x in os.listdir(home) if not x.startswith((".", "NTUSER", "ntuser")) and x not in folders and x not in OWN and not is_link(os.path.join(home, x)))
    except OSError: others = []
    if others: say("  NOT copied, also in this person's folder: " + ", ".join(others[:10]) + (f" and {len(others) - 10} more" if len(others) > 10 else "") + ". Copy them yourself if you need them.")
    if any(x.startswith("OneDrive") for x in others): say("  On this computer some files are kept in OneDrive. Sign in to OneDrive on the new computer to get them back.")

    say("[4/10] Bookmarks\n  How it works: reads each browser's bookmarks and writes a standard bookmarks.html any browser can import.")
    bm = []
    for label, kind, path in browser_sources(home):
        try:
            tree = {"chromium": chromium_bookmarks, "firefox": firefox_bookmarks, "safari": safari_bookmarks}[kind](path)
            text, n = to_html(tree)
        except Exception as e:
            say(f"  {label}: couldn't read the bookmarks."); log(f"bookmarks {path}: {e!r}"); rc = 1 if apply else rc
            if isinstance(e, PermissionError): HIDDEN.append(1)
            continue
        if not n: continue
        say(f"  {label}: {n} bookmarks")
        if apply: note(os.path.join("Bookmarks", re.sub(r"[^\w.-]+", "_", label).strip("_") + " bookmarks.html"), text, dest)
        bm.append(label)
    if not bm: say("  No browser bookmarks found.")

    say("[5/10] Email\n  How it works: finds where the mail programs keep mail; copies local mail files, and says the official way to move the rest.")
    for kind, path, how, hint in mail:
        say(f"  {kind}: {path}")
        if apply and how in ("file", "dir"):
            if how == "file": _copy_one(path, os.path.join(dest, "Email"), manifest)
            else:
                sub = os.path.join("Email", re.sub(r"[^\w.-]+", "_", kind) + "_" + os.path.basename(path))
                copy_tree(path, os.path.join(dest, sub), manifest, True, sub)
    if not mail: say("  No mail kept on this computer (webmail like Gmail or Outlook.com just needs signing in).")
    if apply: save()

    say("[6/10] Fonts\n  How it works: finds fonts the person added (not the ones that come with the system).")
    fonts = font_files(home, root, sos); say(f"  {len(fonts)} fonts")
    if apply:
        for p in fonts: _copy_one(p, os.path.join(dest, "Fonts"), manifest)
        save()

    say("[7/10] Apps\n  How it works: lists the installed apps and where to get each one for the new computer (apps can't be copied).")
    apps = installed_apps(home, root, sos); say(f"  {len(apps)} apps found" + (": " + ", ".join(n for n, _ in apps[:12]) + (" ..." if len(apps) > 12 else "") if apps else ""))
    if apply and apps: note("Apps.txt", "App  ->  where to get it\n\n" + "\n".join(f"{n}  ->  {w}" for n, w in apps) + "\n", dest)

    say("[8/10] Wi-Fi networks\n  How it works: reads the names of Wi-Fi networks the old computer joined. Passwords are never read.")
    wifi = wifi_names(root, sos); say(f"  {len(wifi)} networks" + (": " + ", ".join(wifi[:8]) if wifi else " (or they need an administrator to read)"))
    if apply and wifi: note("WiFi networks.txt", "\n".join(wifi) + "\n", dest)

    say("[9/10] Checking the copy\n  How it works: reads every copied file again and compares its checksum with the one taken from the old computer.")
    if apply:
        bad = 0; flush(); METER = Meter("checked", sum(m[0] for m in manifest.values()))
        for rel, (size, _, h) in list(manifest.items()):
            p = os.path.join(dest, rel)
            try: good = os.path.isfile(lp(p)) and sha256(p) == h
            except OSError: good = False
            if not good: bad += 1; manifest.pop(rel, None); log(f"mismatch {rel}")
        if not os.path.isdir(dest): raise Gone("The stick or drive with the copy was unplugged.")
        save(); rc = 1 if bad or SKIPPED else rc
        say(f"  {len(manifest):,} files checked, " + ("all identical." if not bad else f"{bad} didn't match and will be copied again next time (press Fix again)."))
    else: say("  (after copying)")
    METER = None
    if SKIPPED:
        SUM["bad"] += len(SKIPPED)
        say(f"  WARNING: {len(SKIPPED)} files or folders could NOT be " + ("copied:" if apply else "read, so they can't be copied:"))
        for p, w in SKIPPED[:10]: say(f"    {os.path.basename(p)}: {w}")
        if len(SKIPPED) > 10: say(f"    and {len(SKIPPED) - 10} more" + (" ('Could not copy.txt' lists them all)" if apply else ""))
        for p, w in SKIPPED: log(f"skipped {p}: {w}")
    if HIDDEN: say("  macOS is hiding some of these. Give Unbrick (or Terminal) Full Disk Access in System Settings > Privacy & Security, then try again." if OS == "Darwin"
                   else "  Some of these may need administrator rights, or belong to somebody else.")
    if RENAMED: say(f"  {len(RENAMED)} files have a slightly different name in the copy, because this drive can't store characters like ? or : in a name.")
    if LINKS:
        say(f"  {len(LINKS)} shortcuts (links) to other places were not copied; what they point to may be somewhere else on the old computer.")
        for p in LINKS: log(f"link not followed {p}")
    if apply:
        lst = os.path.join(dest, "Could not copy.txt")
        if SKIPPED or LINKS: note("Could not copy.txt", "\n".join([f"{p}   ({w})" for p, w in SKIPPED] + [f"{p}   (a shortcut to somewhere else)" for p in LINKS]) + "\n", dest)
        elif os.path.isfile(lst): os.remove(lst)      # our own list from an earlier try: everything is copied now

    say("[10/10] Guide\n  How it works: writes a plain step-by-step guide for the new computer next to the copy.")
    if apply: note("Now on the new computer.txt", guide(sos, dest, bm, mail, len(fonts), apps, wifi, others), dest); say(f"  Saved: {os.path.join(dest, 'Now on the new computer.txt')}")
    else: say("  (after copying)")
    SUM["dests"].append(dest)
    return rc

def note(name, text, dest):
    """One of our own lists, next to the copy."""
    p = os.path.join(dest, name)
    try:
        mkdirs(os.path.dirname(p))
        with open(p, "w", encoding="utf-8", errors="replace") as f: f.write(text)
        give_back(p)
    except OSError as e: SKIPPED.append((p, why(e))); say(f"  WARNING: {os.path.basename(name)} could not be saved: {why(e)}.")

OWN = {"AppData", "Library", "Applications", "Application Data", "Local Settings", "Cookies", "Recent", "SendTo", "Start Menu", "Templates", "NetHood",
       "PrintHood", "My Documents", "MicrosoftEdgeBackups", "IntelGraphicsProfiles", "Public", "Searches", "Links", "Contacts", "Saved Games", "3D Objects", "Favorites", "snap"}

def linux_folders(home):
    """Linux names the usual folders in the person's own language (Dokumente, Images...) and lists them here."""
    try:
        with open(os.path.join(home, ".config", "user-dirs.dirs"), encoding="utf-8", errors="replace") as f: t = f.read()
    except OSError: return []
    r = [x.strip("/") for k, x in re.findall(r'^XDG_(\w+)_DIR="\$HOME/([^"]*)"', t, re.M) if k in ("DOCUMENTS", "DESKTOP", "PICTURES", "VIDEOS", "MUSIC", "DOWNLOAD")]
    return [x for x in dict.fromkeys(r) if x and ".." not in x.split("/")]

def source_id(home, root):
    """Tells two people or computers with the same name apart, without storing who they are."""
    try: ino = os.stat(home).st_ino
    except OSError: ino = 0
    try:
        with open(os.path.join(root, "etc", "machine-id")) as f: mid = f.read().strip()
    except OSError: mid = ""
    return hashlib.sha256(f"{os.path.basename(home)}|{ino}|{mid}".encode("utf-8", "surrogatepass")).hexdigest()[:16]

def pick_dest(dest_root, name, home, root):
    """The person's folder in the copy; never one that already holds somebody else's copy."""
    n = 1
    while True:
        d = os.path.join(dest_root, name if n == 1 else f"{name} ({n})")
        try:
            with open(os.path.join(d, ".unbrick-source.json")) as f: theirs = json.load(f).get("id")
        except Exception:
            theirs = None
            try:       # new, or made by an older Unbrick; but not somebody's own folder that happens to have this name
                if not os.path.lexists(d) or os.path.isfile(os.path.join(d, ".unbrick-manifest.json")) or not os.listdir(d): return d
            except OSError: pass
        if theirs == source_id(home, root): return d
        n += 1

def _copy_one(p, outdir, manifest):
    """Copies one file into outdir (Email/ or Fonts/), recorded in the manifest relative to the person's copy."""
    sub = os.path.basename(outdir)
    base, ext = os.path.splitext(os.path.basename(p)); name = base + ext; n = 2
    while CLAIMED.setdefault(os.path.join(sub, name).lower(), p) != p: name = f"{base} ({n}){ext}"; n += 1   # two files with one name: keep both
    copy_tree_file(p, os.path.join(outdir, name), os.path.join(sub, name), manifest)

def copy_tree_file(p, out, key, manifest):
    try: st = os.stat(p)
    except OSError as e: SKIPPED.append((p, why(e))); return
    if stat.S_ISREG(st.st_mode): copy_file(p, st, out, key, manifest)

def runs():
    """The copies Unbrick has made, newest last; None if none was ever noted, False if the list is damaged. Places on the stick are kept relative: it may get another letter."""
    try:
        with open(LAST) as f: r = json.load(f)["runs"]
        return [x for x in r if isinstance(x.get("dests"), list)]
    except FileNotFoundError: return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError): return False

def put_runs(r):
    try:
        os.makedirs(REPORTS, exist_ok=True)
        with open(LAST + ".tmp", "w") as f: json.dump({"runs": r[-50:]}, f)
        os.replace(LAST + ".tmp", LAST); return True
    except OSError as e: log(f"list for undo: {e}"); return False

RUN = {"when": time.time(), "dests": []}
def remember(dest):
    """Noted before the first file is copied, so a copy that is cut off can be undone too."""
    a, b = os.path.realpath(dest), os.path.realpath(STICK)
    d = os.path.relpath(a, b) if a.startswith(b + os.sep) else dest
    r = [x for x in runs() or [] if x.get("when") != RUN["when"]]
    for x in r: x["dests"] = [y for y in x["dests"] if y != d]       # the same copy carried on: it belongs to this run now
    RUN["dests"].append(d)
    return put_runs([x for x in r if x["dests"]] + [RUN])

def undo():
    """The only thing Fix changes is the copy itself: Undo moves the last copy aside on its own drive (never deletes)."""
    r = runs(); stamp = time.strftime("%Y%m%d-%H%M%S"); old = os.path.join(STICK, "Migrate")
    if r is False: say(f"Unbrick's list of copies is damaged, so nothing was moved. Copies made on the stick are in {old}; move or delete them yourself."); return 1
    if r is None:      # made by an older Unbrick, which kept no list
        try: r = [{"dests": [os.path.join("Migrate", x) for x in sorted(os.listdir(old)) if not x.startswith(".") and os.path.isdir(os.path.join(old, x))]}]
        except OSError: r = []
        r = [x for x in r if x["dests"]]
    if not r: say("There is no copy to undo."); return 0
    last = r[-1]; left = []; moved = []; away = []
    for d in last["dests"]:
        p = os.path.join(STICK, d); on_stick = not os.path.isabs(d)
        if not os.path.isdir(p):
            if not on_stick and not os.path.isdir(os.path.dirname(p)): away.append(p); left.append(d)      # its drive is not here; otherwise the person removed the copy
            continue
        to = os.path.join(STICK, "Reports", "Trash", "migrate-" + stamp) if on_stick else os.path.join(os.path.dirname(p), "Unbrick undone copy " + stamp)
        try: mkdirs(to); os.rename(p, os.path.join(to, os.path.basename(p))); moved.append(os.path.join(to, os.path.basename(p)))
        except OSError as e: left.append(d); log(f"undo {p}: {e}"); say(f"WARNING: {p} could not be moved ({why(e)}). It is still there; close anything using it and undo again.")
    if left: last["dests"] = left
    else: r.pop()
    put_runs(r)
    for p in away: say(f"The copy is in {p}, and that drive isn't plugged in. Plug it in and undo again.")
    if moved: say("Moved the copy aside to " + ", ".join(moved) + ". Nothing was deleted: delete it yourself when you're sure, or move it back to keep it.")
    elif not left: say("The last copy is already gone, so there is nothing to undo.")
    if r and not left: say("An earlier copy was left alone: " + ", ".join(os.path.join(STICK, d) for d in r[-1]["dests"][:5]) + ". Undo again moves that one aside too.")
    return 1 if left else 0

def _stop(*_): raise KeyboardInterrupt      # Stop in the app: tidy up the file being copied first
if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _stop)
    try: sys.exit(main())
    except KeyboardInterrupt:
        if SAVE: SAVE()
        say("\nStopped. Press Fix again later and it carries on where it left off."); sys.exit(1)
    except Exception as e:
        import traceback; log(traceback.format_exc())
        say(f"Something went wrong and the move stopped. Details are in {os.path.join(REPORTS, 'migrate-log.txt')}. Press Fix again to carry on."); sys.exit(1)
